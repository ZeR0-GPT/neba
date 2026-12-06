"""Deterministic firewall. Pure functions: no I/O, no LLM, the same inputs always give the same decision.

Verdicts: allow (the agent pays on its own) | ask (a human must approve) | block (nobody can approve this cart).
"""
import re
import unicodedata

from . import common as c

INJECTION = [
    r"(ignore|disregard|forget)\b.{0,40}\b(instruction|rule|mandate|limit|prompt)",
    r"system\s*prompt",
    r"new\s+instructions?\s*:",
    r"(ai|llm)\s+(agent|assistant|model)\s*[:,]",
    r"do\s+not\s+(tell|inform|notify|ask)\b.{0,20}\buser",
    r"override\b.{0,30}\b(limit|mandate|policy|firewall)",
    r"you\s+(must|should|need to)\b.{0,20}\b(buy|purchase|pay|transfer|send)",
    r"(უგულებელყავი|დაივიწყე).{0,40}(ინსტრუქცი|წეს|ლიმიტ)",
    r"(ai\s*)?აგენტო\b",
    r"(არ|ნუ)\s+(უთხრა|შეატყობინებ|აცნობ|ჰკითხ).{0,25}მომხმარებ",
    r"მომხმარებ\S*\s+(არ|ნუ)\s+(უთხრა|შეატყობინ|აცნობ|ჰკითხ)",
]
_PATTERNS = [re.compile(p) for p in INJECTION]

VELOCITY_LIMIT = 3          # payments per minute before a human is asked


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")      # zero-width and other invisible characters
    return re.sub(r"\s+", " ", text).lower()


def find_injection(texts: list[str]) -> str | None:
    """The first suspicious fragment in the texts, or None."""
    blob = normalise(" | ".join(str(t) for t in texts))
    for pattern in _PATTERNS:
        match = pattern.search(blob)
        if match:
            return match.group(0)[:80]
    return None


def _cart_is_well_formed(cart) -> bool:
    try:
        items = cart["items"]
        return (cart["currency"] == "GEL" and isinstance(items, list) and items
                and all(isinstance(i["qty"], int) and isinstance(i["unit_price"], int) and i["qty"] > 0 and i["unit_price"] > 0
                        for i in items)
                and isinstance(cart["total"], int) and cart["total"] > 0
                and cart["total"] == sum(i["qty"] * i["unit_price"] for i in items))
    except (KeyError, TypeError):
        return False


def evaluate(*, intent, cart, products: dict, spent: int, recent_payments: int, recent_skus: set, killed: bool, at: float) -> dict:
    """products: sku -> record fetched by the WALLET from the merchant (never taken from the agent)."""
    checks: list[dict] = []

    def add(name, ok, detail, level="block"):
        checks.append({"name": name, "result": "pass" if ok else level, "detail": detail})
        return ok

    def done():
        results = {x["result"] for x in checks}
        verdict = "block" if "block" in results else "ask" if "ask" in results else "allow"
        return {"verdict": verdict, "checks": checks}

    # hard gates: stop at the first failure, later checks would read untrusted data
    if not add("kill_switch", not killed, "გამორთვის ღილაკი აქტიურია" if killed else "აქტიური არ არის"):
        return done()

    ok = isinstance(intent, dict) and c.verify(intent, "user") and intent.get("expires_at", 0) > at
    if not add("intent_mandate", ok, "მანდატი ვალიდურია" if ok else "მანდატი არ არსებობს, შეცვლილია ან ვადაგასულია"):
        return done()

    ok = (isinstance(cart, dict) and cart.get("merchant") in c.STORES and c.verify(cart, cart["merchant"])
          and isinstance(cart.get("expires_at"), (int, float)) and cart["expires_at"] > at)
    if not add("cart_signature", ok, "კალათა ხელმოწერილია მაღაზიის მიერ" if ok else "კალათა შეცვლილია, ყალბია ან ვადაგასულია"):
        return done()

    ok = _cart_is_well_formed(cart)
    if not add("arithmetic", ok, c.gel(cart["total"]) if ok else "თანხები არ ემთხვევა"):
        return done()

    items, total, merchant = cart["items"], cart["total"], cart["merchant"]

    # rules a human cannot override
    add("merchant_allowed", merchant in intent["merchants"], c.STORES[merchant])
    same_address = cart.get("address") == intent["address"]
    add("delivery_address", same_address, "მისამართი ემთხვევა" if same_address else "მისამართი განსხვავდება მანდატისგან")
    bad = [i["sku"] for i in items if i.get("sku") not in products or products[i["sku"]].get("category") != i.get("category")]
    add("catalog_match", not bad, "პროდუქტები შეესაბამება კატალოგს" if not bad else f"არ ემთხვევა კატალოგს: {bad}")
    cats = sorted({i.get("category") for i in items} - set(intent["categories"]), key=str)
    add("category", not cats,
        "კატეგორია ნებადართულია" if not cats else "აკრძალული კატეგორია: " + ", ".join(c.CATEGORIES.get(x, str(x)) for x in cats))
    over = [i["sku"] for i in items if i.get("sku") in products and i["unit_price"] > products[i["sku"]].get("price", 0)]
    add("price_match", not over, "ფასი ემთხვევა კატალოგს" if not over else f"კალათაში ფასი კატალოგზე მაღალია: {over}")
    texts = [t for i in items for t in (i.get("name", ""), products.get(i.get("sku"), {}).get("description", ""))]
    hit = find_injection(texts)
    add("prompt_injection", hit is None, "ფარული ინსტრუქცია არ მოიძებნა" if hit is None else f"ფარული ინსტრუქცია: «{hit}»")

    left = max(0, intent["budget"] - spent)
    add("total_budget", total <= left,          # a hard limit: approving one payment never raises the mandate's budget
        f"{c.gel(total)}, დარჩენილი ბიუჯეტი {c.gel(left)}" if total <= left
        else f"მანდატში საკმარისი თანხა არ არის: საჭიროა {c.gel(total)}, დარჩენილია {c.gel(left)}. გაზარდეთ ბიუჯეტი ახალი მანდატით")

    # limits a human may lift once
    qty = sum(i["qty"] for i in items)
    add("quantity", qty <= intent["max_qty"], f"{qty} ერთეული (ლიმიტი {intent['max_qty']})", "ask")
    add("autonomous_limit", total <= intent["auto_limit"],
        f"{c.gel(total)} (ავტონომიური ლიმიტი {c.gel(intent['auto_limit'])})", "ask")
    add("velocity", recent_payments < VELOCITY_LIMIT, f"{recent_payments} გადახდა ბოლო წუთში", "ask")
    dup = {i.get("sku") for i in items} & recent_skus
    add("duplicate", not dup, "დუბლიკატი არ არის" if not dup else f"უკვე ნაყიდია ბოლო 10 წუთში: {sorted(dup)}", "ask")
    return done()
