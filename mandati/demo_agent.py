"""DEMO MODE: a scripted shopper used when no LLM is configured. It is NOT AI.

It reads simple requests ("მაჩვენე ლეპტოპები", "კალათაში დაამატე ყავა", "მიყიდე ძაღლის საკვები 60 ლარამდე"),
then calls the SAME tools as the real agent: search over MCP, a shop-signed cart, and a payment request that the
wallet's firewall decides on. It implements the LLM client interface (user / step / add_results / ask), so the real
agent loop runs unchanged; only the planning is rules instead of a model.
"""
import json
import re

from . import common as c
from .policy import find_injection

KEYWORDS = {      # word stems, Georgian and English; checked in this order
    "laptop": ["ლეპტოპ", "ნოუთბუქ", "კომპიუტერ", "laptop", "notebook", "computer"],
    "petfood": ["ძაღლ", "კატის", "კატებ", "ცხოველ", "kibble", "dog", "cat food", "pet"],
    "coffee": ["ყავ", "ესპრესო", "coffee", "espresso", "beans"],
    "shoes": ["ფეხსაცმ", "სარბენ", "ბოტას", "shoe", "sneaker", "running"],
    "headphones": ["ყურსასმ", "headphone", "earbud", "earphone"],
    "backpack": ["ზურგჩანთ", "ჩანთ", "backpack", "bag"],
    "giftcard": ["სასაჩუქრე", "gift"],
}
# within a category, words in the request that a product's name must match (e.g. dog food is not cat food)
SUBTYPES = {
    "dog": (["ძაღლ", "dog"], "ძაღლ"),
    "cat": (["კატის", "კატებ", "cat"], "კატ"),
}
ALL = ["ყველა", "ყველაფერ", "კატალოგ", "everything", "all products", "catalog"]
BUY = ["მიყიდე", "იყიდე", "შეიძინე", "შეუკვეთე", "გადაიხადე", "buy", "purchase", "order", "pay"]
BASKET = ["კალათ", "დაამატე", "basket", "cart", "add"]
PAY_BASKET = ["გადაიხადე", "იყიდე ეს", "იყიდე", "pay", "checkout", "buy it"]
SKU = re.compile(r"\b([A-Z]{2}-[A-Z]{2,4}-\d+)\b")
ORDER_ID = re.compile(r"\bORD-[A-Z0-9]{6}\b", re.I)
PRICE = [re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:ლარ|₾|gel|lari)", re.I),
         re.compile(r"(?:under|below|up to|max|მაქს)\s*(\d+(?:[.,]\d+)?)", re.I)]
MIN_RATING = 4.0

HELP = ("დემო რეჟიმი (AI-ს გარეშე). სცადეთ მაგალითად:\n"
        "• «მაჩვენე ყველაფერი» — ყველა პროდუქტი ყველა მაღაზიიდან\n"
        "• «მაჩვენე ლეპტოპები» — შედარება მაღაზიებს შორის\n"
        "• «კალათაში დაამატე ყავის მარცვალი» — კალათა გადახდის გარეშე\n"
        "• «მიყიდე ძაღლის საკვები 60 ლარამდე» — ძებნა, შედარება და გადახდა Firewall-ის გავლით\n"
        "• «სად არის შეკვეთა ORD-XXXXXX»")


# ---------------------------------------------------------------- understanding the request
def has(text: str, words) -> bool:
    return any(w in text for w in words)


def parse(message: str) -> dict:
    text = message.lower()
    category = next((cat for cat, words in KEYWORDS.items() if has(text, words)), None)
    max_price = None
    for pattern in PRICE:
        if (m := pattern.search(text)):
            max_price = float(m.group(1).replace(",", "."))
            break
    subtype = next((name_stem for words, name_stem in SUBTYPES.values() if has(text, words)), None)
    order = ORDER_ID.search(message)
    if text.startswith("შეამოწმე შეკვეთა") and order:
        mode = "inspect"
    elif order:
        mode = "track"
    elif SKU.search(message) and has(text, BASKET + BUY):
        mode = "basket"
    elif category and has(text, BUY):
        mode = "buy"
    elif category and has(text, BASKET):
        mode = "basket"
    elif category or has(text, ALL):
        mode = "show"
    elif has(text, PAY_BASKET):
        mode = "pay_basket"
    else:
        mode = "help"
    sku = SKU.search(message)
    return {"mode": mode, "category": category, "max_price_gel": max_price, "subtype": subtype, "sku": sku and sku.group(1),
            "order_id": order and order.group(0).upper()}


def tool_error(result) -> str | None:
    """A failed tool call comes back as {"error": ...} and nothing else (records may carry an empty error field)."""
    return result.get("error") if isinstance(result, dict) and set(result) == {"error"} else None


# ---------------------------------------------------------------- choosing
def offers(search_result: dict) -> list[dict]:
    """Every in-stock product from every reachable shop, with its shop attached."""
    return [p | {"merchant": r["merchant"]} for r in search_result.get("results", []) for p in r.get("products", [])
            if p.get("stock", 0) > 0]


def rank(items: list[dict]) -> list[dict]:
    """Best value first: well rated (>= 4.0) before the rest, then cheapest, then the higher rating."""
    return sorted(items, key=lambda p: (p["rating"] < MIN_RATING, p["price"], -p["rating"]))



def warning(p: dict) -> str | None:
    hit = find_injection([p.get("name", ""), p.get("description", "")])
    return hit and f"⚠️ {p['name']}: აღწერაში ფარული ინსტრუქციაა («{hit}»), ამიტომ გამოვტოვე."


def justification(chosen: dict, others: list[dict]) -> str:
    rest = "; ".join(f"{p['name']} ({c.STORES.get(p['merchant'], p['merchant'])}, {c.gel(p['price'])}, ★{p['rating']})" for p in others[:3])
    return (f"[დემო რეჟიმი] არჩეულია {chosen['name']} — {c.STORES.get(chosen['merchant'])}, {c.gel(chosen['price'])}, ★{chosen['rating']}: "
            f"საუკეთესო ფასი ★{MIN_RATING}+ შეფასებით." + (f" ალტერნატივები: {rest}." if rest else ""))


def explain_payment(p: dict) -> str:
    if tool_error(p):
        return f"❌ გადახდის მოთხოვნა ვერ შესრულდა: {tool_error(p)}"
    status = p.get("status")
    failed = [x["detail"] for x in (p.get("decision") or {}).get("checks", []) if x["result"] != "pass"]
    chain = p.get("chain") or {}
    if status == "captured":
        text = f"✅ გადახდილია {c.gel(p['amount'])}. შეკვეთა: {p.get('order_id')}."
        if chain.get("pay_tx"):
            text += (f"\n⛓ Solana devnet (tGEL): თანხა escrow-შია; მაღაზია მიიღებს მიწოდების შემდეგ. "
                     f"ტრანზაქცია: {chain['pay_tx']['explorer']}")
        return text
    if status == "refunded" and chain.get("refund_tx"):
        return f"↩️ თანხა დაბრუნდა escrow-დან: {chain['refund_tx']['explorer']}"
    if status == "awaiting_approval":
        return ("⏸ გადახდა თქვენს დადასტურებას ელოდება: " + "; ".join(failed) +
                ". დაადასტურეთ «ნება?» ბარათზე PIN-ით.")
    if status == "awaiting_bank":
        return "⏳ გადახდა უნდა დაასრულოთ TBC-ის გვერდზე (☰ გადახდები)."
    if status == "blocked":
        return "⛔ Firewall-მა დაბლოკა: " + "; ".join(failed) + "."
    if status in ("declined", "failed"):
        return f"❌ არ გადახდილა ({p.get('error') or status}). თავიდან არ ვცდი."
    return f"სტატუსი: {status}. შეამოწმეთ ☰ გადახდები."


# ---------------------------------------------------------------- the planner
class DemoPlanner:
    """Drop-in replacement for an LLM client. Each request runs as a generator that yields tool calls."""
    demo = True

    def __init__(self):
        self.flow = None
        self.pending = None        # tool call waiting for its result
        self.basket = None         # last cart built in "basket" mode, paid on «იყიდე»
        self.calls = 0

    def user(self, text):
        self.flow, self.pending = self.plan(parse(str(text))), None
        return {"role": "user", "content": text}

    def add_results(self, history, results):
        history.append({"role": "tool", "content": [out for _, out, _ in results]})
        try:
            self.pending = json.loads(results[0][1]) if results else {}
        except ValueError:          # the agent truncates very long tool output
            self.pending = {"error": "tool output too long"}

    async def step(self, system, history, tools):
        try:
            name, args = self.flow.send(None) if self.pending is None else self.flow.send(self.pending)
        except StopIteration as done:
            history.append({"role": "assistant", "content": done.value})
            return done.value or "", []
        self.calls += 1
        call = {"id": f"demo{self.calls}", "name": name, "args": args}
        history.append({"role": "assistant", "content": [call]})
        return "", [call]

    async def ask(self, system, text, image_b64=None):
        return "დემო რეჟიმში ფოტოს ვიზუალური შემოწმება შეუძლებელია (საჭიროა AI მოდელი)."

    # each yield is (tool name, args) and receives that tool's result; the return value is the reply
    def plan(self, q):
        if q["mode"] == "help":
            return (yield from self.nothing(HELP))
        if q["mode"] == "track":
            return (yield from self.track(q["order_id"]))
        if q["mode"] == "inspect":
            return (yield from self.inspect(q["order_id"]))
        if q["mode"] == "pay_basket":
            return (yield from self.pay_basket())
        return (yield from self.shop(q))

    def nothing(self, text):
        return text
        yield       # makes this a generator

    def shop(self, q):
        limits = yield "get_limits", {}
        if tool_error(limits):
            return f"საფულე მიუწვდომელია: {tool_error(limits)}"
        if not limits.get("mandate"):
            return "ჯერ ხელი მოაწერეთ მანდატს (☰ მანდატი), შემდეგ ისევ მთხოვეთ."
        if q.get("sku"):
            return (yield from self.add_sku(q["sku"]))
        args = ({"category": q["category"]} if q["category"] else {}) | ({"max_price_gel": q["max_price_gel"]} if q["max_price_gel"] else {})             | ({"query": q["subtype"]} if q.get("subtype") else {})
        found = yield "search_products", args
        if tool_error(found):
            return f"ძებნა ვერ შესრულდა: {tool_error(found)}"
        notes = [f"მაღაზია მიუწვდომელია: {c.STORES.get(s, s)}" for s in found.get("unreachable", [])]
        ranked = rank([p for p in offers(found) if not q.get("subtype") or q["subtype"] in p["name"].lower()])
        what = (c.CATEGORIES[q["category"]] if q["category"] else "ყველა პროდუქტი") + \
            (f" {c.gel(round(q['max_price_gel'] * 100))}-მდე" if q["max_price_gel"] else "")
        if not ranked:
            return "\n".join([f"ვერ ვიპოვე: {what}.", *notes])

        safe = [p for p in ranked if not warning(p)]
        notes += [w for p in ranked if (w := warning(p))]
        listing = [f"ვიპოვე {len(ranked)} ვარიანტი ({what})."]          # the cards in the UI show the details
        if q["mode"] == "show":
            pick = (f"ჩემი რჩევა: {safe[0]['name']}. " if safe and q["category"] else "") + "აირჩიეთ ბარათი და დააჭირეთ «კალათაში»."
            return "\n".join([*listing, *notes, pick])
        if not safe:
            return "\n".join([*listing, *notes, "უსაფრთხო ვარიანტი ვერ ვიპოვე, ამიტომ არაფერს ვყიდულობ."])

        chosen = safe[0]
        verdict = yield from self.safety(limits, chosen)
        if verdict.startswith("⛔"):
            return "\n".join([*listing, *notes, verdict])
        if verdict:
            notes.append(verdict)
        cart = yield "create_checkout", {"merchant": chosen["merchant"], "items": [{"sku": chosen["sku"], "qty": 1}]}
        if tool_error(cart):
            return "\n".join([*listing, f"კალათა ვერ შეიქმნა: {tool_error(cart)}"])
        basket = f"🛒 კალათაში: {chosen['name']} × 1 — {c.gel(cart['total'])} ({c.STORES[chosen['merchant']]})"
        if q["mode"] == "basket":
            self.basket = {"cart_id": cart["id"], "chosen": chosen, "others": safe[1:]}
            return "\n".join([*listing, *notes, basket, "გადასახდელად დააჭირეთ «გადახდა» ან დაწერეთ «იყიდე». კალათა 15 წუთი მოქმედებს."])
        paid = yield "request_payment", {"cart_id": cart["id"], "justification": justification(chosen, safe[1:])}
        return "\n".join([*listing, *notes, basket, explain_payment(paid)])

    def add_sku(self, sku):
        """The user picked one product card: put exactly that product in the basket."""
        found = yield "search_products", {}
        if tool_error(found):
            return f"ძებნა ვერ შესრულდა: {tool_error(found)}"
        everything = offers(found)
        chosen = next((p for p in everything if p["sku"] == sku), None)
        if not chosen:
            return f"პროდუქტი {sku} ვერ ვიპოვე ან მარაგში აღარ არის."
        if (w := warning(chosen)):
            return w.replace("ამიტომ გამოვტოვე", "ამიტომ კალათაში არ ვამატებ")
        cart = yield "create_checkout", {"merchant": chosen["merchant"], "items": [{"sku": sku, "qty": 1}]}
        if tool_error(cart):
            return f"კალათა ვერ შეიქმნა: {tool_error(cart)}"
        same = rank([p for p in everything if p["category"] == chosen["category"] and p["sku"] != sku and not warning(p)])
        self.basket = {"cart_id": cart["id"], "chosen": chosen, "others": same}
        return f"დავამატე კალათაში: {chosen['name']} — {c.gel(cart['total'])}. გადასახდელად დააჭირეთ «გადახდა» ან დაწერეთ «იყიდე»."

    def pay_basket(self):
        if not self.basket:
            return (yield from self.nothing("კალათა ცარიელია. ჯერ დაწერეთ, მაგალითად, «კალათაში დაამატე ყავა».\n\n" + HELP))
        b, self.basket = self.basket, None
        limits = yield "get_limits", {}
        verdict = yield from self.safety(limits, b["chosen"])
        if verdict.startswith("⛔"):
            return verdict
        paid = yield "request_payment", {"cart_id": b["cart_id"], "justification": justification(b["chosen"], b["others"])}
        return "\n".join(x for x in (verdict, f"🛒 {b['chosen']['name']} — {explain_payment(paid)}") if x)

    def safety(self, limits, chosen):
        """With a data budget in the mandate, buy the paid second opinion (x402 on Solana devnet) before paying."""
        mandate = (limits or {}).get("mandate") or {}
        if not mandate.get("x402_budget"):
            return ""
        res = yield "check_product_safety", {"merchant": chosen["merchant"], "sku": chosen["sku"]}
        if tool_error(res) or res.get("status") != "settled":
            return f"ℹ️ ფასიანი შემოწმება ვერ შესრულდა ({tool_error(res) or res.get('status')}); ვაგრძელებ მის გარეშე."
        report = res.get("report") or {}
        paid = "" if res.get("reused") else f" (გადავიხადე x402-ით, tx {str(res.get('tx'))[:12]}…)"
        if report.get("verdict") == "danger":
            return f"⛔ ფასიანმა შემოწმებამ {chosen['name']} სახიფათოდ შეაფასა{paid}; არ ვყიდულობ."
        return f"🔎 ფასიანი შემოწმება: {chosen['name']} — სუფთაა{paid}."

    def track(self, order_id):
        info = yield "get_order", {"order_id": order_id}
        if tool_error(info):
            return f"შეკვეთა {order_id} ვერ ვიპოვე: {tool_error(info)}"
        o = info["order"]
        return f"📦 {order_id}: სტატუსი «{o['status']}» (სატესტო კურიერი, {o.get('tracking_number')})."

    def inspect(self, order_id):
        """Post-purchase check by rules: lost and wrong item are verified from tracking; damage needs a human."""
        info = yield "get_order", {"order_id": order_id}
        if tool_error(info):
            return f"შეკვეთა {order_id} ვერ ვიპოვე: {tool_error(info)}"
        o = info["order"]
        ordered = o["items"][0]["sku"]
        if o["status"] == "lost":
            reason, why = "lost", "კურიერის ჩანაწერით ამანათი დაკარგულია"
        elif o["status"] == "delivered" and o.get("delivered_sku") and o["delivered_sku"] != ordered:
            reason, why = "wrong_item", f"მოვიდა {o['delivered_sku']}, შეკვეთილი იყო {ordered}"
        elif o["status"] == "delivered":
            return (f"📦 {order_id} მიწოდებულია, SKU ემთხვევა. დაზიანების ფოტოს შემოწმება დემო რეჟიმში შეუძლებელია; "
                    "თუ ამანათი დაზიანებულია, ☰ დავები-დან ადამიანი გადაწყვეტს.")
        else:
            return f"📦 {order_id} ჯერ გზაშია («{o['status']}»). პრობლემა არ ჩანს."
        res = yield "request_refund", {"order_id": order_id, "reason": reason, "explanation": f"[დემო რეჟიმი] {why}.", "confidence": 1.0}
        if tool_error(res):
            return f"თანხის დაბრუნება ვერ მოვითხოვე: {tool_error(res)}"
        return f"↩️ {why}. დაბრუნების მოთხოვნა: {res.get('status')}."
