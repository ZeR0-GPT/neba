"""Agent-ready Georgian test shop: MCP endpoint, UCP-style discovery profile, order and delivery API.

One process per shop:  python -m mandati.merchant <store_id>
"""
import hmac
import io
import os
import sys

from mcp.server.mcpserver import MCPServer
from PIL import Image, ImageDraw, ImageFont
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

import httpx

from . import catalog, common as c, solana_pay as sp, tbc_rails

STAGES = ("confirmed", "packed", "shipped", "out_for_delivery")     # SIMULATED courier: advances with time
SCENARIOS = ("ok", "damaged", "wrong_item", "lost")
CART_TTL = 900
MAX_QTY = 50


# ---------------------------------------------------------------- simulated courier
def delivery_photo(scenario: str, label: str) -> bytes:
    """Synthetic courier photo (test data): a parcel with a shipping label, visibly damaged in the 'damaged' case."""
    img = Image.new("RGB", (640, 480), (214, 208, 198))
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=26)
    except TypeError:
        font = ImageFont.load_default()
    box = [(110, 110), (530, 110), (530, 390), (110, 390)]
    if scenario == "damaged":
        box = [(110, 140), (300, 190), (520, 105), (500, 300), (540, 395), (330, 360), (120, 400), (175, 260)]
    d.polygon(box, fill=(181, 134, 84), outline=(92, 62, 35), width=5)
    d.rectangle([295, 112, 345, 388], fill=(205, 176, 128))
    if scenario == "damaged":
        for line in ([(150, 180), (260, 260), (230, 330), (320, 390)], [(480, 130), (410, 220), (470, 280), (400, 370)]):
            d.line(line, fill=(45, 28, 15), width=9)
        d.polygon([(420, 300), (505, 285), (480, 370), (400, 345)], fill=(40, 28, 20))
    d.rectangle([140, 285, 380, 345], fill="white")
    d.text((152, 300), f"SKU {label}", fill="black", font=font)
    d.text((20, 440), "TEST DATA - synthetic courier photo", fill=(60, 60, 60), font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def journey(created: float, step: float, now: float) -> list[dict]:
    reached = max(0, min(len(STAGES) - 1, int((now - created) // step)))
    return [{"t": created + i * step, "status": s} for i, s in enumerate(STAGES[:reached + 1])]


def track_step() -> float:
    try:
        return max(1.0, float(os.environ.get("TRACK_STEP_SECONDS") or 20))
    except ValueError:
        return 20.0


# ---------------------------------------------------------------- shop
class Store:
    def __init__(self, store_id: str):
        self.id, self.name = store_id, c.STORES[store_id]
        self.items = {i["sku"]: dict(i) for i in catalog.CATALOGS[store_id]}
        self.checkouts, self.orders, self.messages = {}, {}, {}

    def create_checkout(self, items: list[dict], address: str) -> dict:
        if not isinstance(items, list) or not items:
            raise ValueError("items and address are required")
        if not isinstance(address, str) or not address.strip():
            raise ValueError("items and address are required")
        lines = []
        for it in items:
            if not isinstance(it, dict):
                raise ValueError("each item needs a sku and a qty")
            prod = self.items.get(str(it.get("sku", "")))
            if not prod:
                raise ValueError(f"unknown sku {it.get('sku')}")
            try:
                qty = int(it.get("qty", 1))
            except (TypeError, ValueError):
                raise ValueError("qty must be a whole number") from None
            if not 1 <= qty <= MAX_QTY:
                raise ValueError(f"qty must be 1..{MAX_QTY}")
            if prod["stock"] < qty:
                raise ValueError(f"{prod['sku']} is out of stock")
            lines.append({"sku": prod["sku"], "name": prod["name"], "category": prod["category"], "qty": qty, "unit_price": prod["price"]})
        cart = c.sign({"type": "CartMandate", "id": c.new_id("cart"), "merchant": self.id, "items": lines, "currency": "GEL",
                       "total": sum(line["qty"] * line["unit_price"] for line in lines), "address": address,
                       "expires_at": c.now() + CART_TTL}, self.id)
        self.checkouts[cart["id"]] = cart
        return cart

    def create_order(self, receipt: dict, cart: dict) -> dict:
        """Only a bank-signed receipt for a cart this shop signed creates an order. Idempotent per cart."""
        if not c.verify(receipt, "bank") or receipt.get("status") != "captured":
            raise PermissionError("no valid bank receipt")
        if not c.verify(cart, self.id) or receipt.get("cart_hash") != c.digest(cart) or receipt.get("amount") != cart["total"]:
            raise PermissionError("receipt does not match cart")
        return self.confirm_order(cart)

    async def create_order_solana(self, signature: str, cart: dict) -> dict:
        """Solana rail: the shop reads the payment back from the chain itself. It must be exactly this cart's total in
        tGEL, paid into escrow, with a memo bound to this cart. Idempotent per cart."""
        if not c.verify(cart, self.id):
            raise PermissionError("cart was not signed by this shop")
        cfg = sp.config()
        if not cfg:
            raise PermissionError("Solana payments are not set up")
        if cart["id"] in self.orders:
            return self.public(self.orders[cart["id"]])
        expected = c.digest(cart)[:16]

        def for_this_cart(memo):
            m = sp.PAY_MEMO.fullmatch(memo)
            return bool(m) and m[2] == expected
        async with httpx.AsyncClient(timeout=30, trust_env=False) as http:
            problem = await sp.verify_transfer(http, signature, mint=cfg["gel_mint"], to_owner=cfg["escrow"],
                                               amount=cart["total"], memo_ok=for_this_cart)
        if problem and problem.startswith("chain unreachable"):
            raise ConnectionError(problem)
        if problem:
            raise PermissionError(f"payment not verified on-chain: {problem}")
        order = self.confirm_order(cart)
        self.orders[cart["id"]]["payment"] = {"rail": "solana", "tx": signature}
        return order

    def confirm_order(self, cart: dict) -> dict:
        """Call only after the payment is verified. Calling it again returns the same order."""
        if cart["id"] not in self.orders:
            for line in cart["items"]:
                item = self.items[line["sku"]]
                item["stock"] = max(0, item["stock"] - line["qty"])     # already paid: ship, never refuse here
            self.orders[cart["id"]] = {
                "order_id": "ORD-" + cart["id"][-6:].upper(), "cart_id": cart["id"], "merchant": self.id,
                "items": cart["items"], "total": cart["total"], "address": cart["address"], "status": "confirmed",
                "delivered_sku": None, "photo": None, "events": [{"t": c.now(), "status": "confirmed"}],
            }
        return self.public(self.orders[cart["id"]])

    def find(self, order_id: str) -> dict:
        for o in self.orders.values():
            if o["order_id"] == order_id:
                return o
        raise KeyError("unknown order")

    def tracking(self, o: dict) -> dict:
        """Status and history. Delivered and lost are final and only set by the lab; earlier stages are time based."""
        step, created = track_step(), o["events"][0]["t"]
        final = o["status"] in ("delivered", "lost")
        events = o["events"] if final else journey(created, step, c.now())
        return {"order_id": o["order_id"], "number": "TRK-" + o["order_id"][4:], "courier": "სატესტო კურიერი", "simulated": True,
                "status": events[-1]["status"], "events": events, "eta": None if final else created + len(STAGES) * step}

    def public(self, o: dict) -> dict:
        t = self.tracking(o)
        return {k: v for k, v in o.items() if k != "photo"} | {
            "has_photo": o["photo"] is not None, "status": t["status"], "events": t["events"],
            "tracking_number": t["number"], "courier": t["courier"], "simulated_tracking": True}

    def simulate_delivery(self, order_id: str, scenario: str) -> dict:
        if scenario not in SCENARIOS:
            raise ValueError("unknown scenario")
        o = self.find(order_id)
        sku = o["items"][0]["sku"]
        o["status"] = "lost" if scenario == "lost" else "delivered"
        o["delivered_sku"] = None if scenario == "lost" else (sku + "-ALT" if scenario == "wrong_item" else sku)
        o["photo"] = None if scenario == "lost" else delivery_photo(scenario, o["delivered_sku"])
        now, created = c.now(), o["events"][0]["t"]
        passed = STAGES[:3] if scenario == "lost" else STAGES          # a lost parcel never goes out for delivery
        gap = (now - created) / (len(passed) + 1)
        o["events"] = [{"t": created + i * gap, "status": s} for i, s in enumerate(passed)] + [{"t": now, "status": o["status"]}]
        return self.public(o)

    def contact(self, order_id: str, message: str) -> list[dict]:
        self.find(order_id)
        thread = self.messages.setdefault(order_id, [])
        thread.append({"from": "buyer-agent", "text": str(message)[:1000], "t": c.now()})
        thread.append({"from": "merchant", "text": "მოთხოვნა მიღებულია. გთხოვთ ატვირთოთ მტკიცებულება.", "t": c.now()})
        return thread


# ---------------------------------------------------------------- HTTP + MCP
def build_app(store_id: str):
    store = Store(store_id)
    mcp = MCPServer(f"mandati-{store_id}", instructions=f"Georgian test shop '{store.name}'. Prices are in tetri (1 GEL = 100).")

    @mcp.tool()
    def search_products(query: str = "", category: str = "", max_price_gel: float | None = None) -> dict:
        """Search the catalog. category: shoes|headphones|coffee|backpack|giftcard"""
        hits = catalog.search(store_id, query, category, max_price_gel)
        return {"merchant": store_id, "products": [h | {"stock": store.items[h["sku"]]["stock"]} for h in hits]}

    @mcp.tool()
    def get_product(sku: str) -> dict:
        """Full product record."""
        if sku not in store.items:
            raise ValueError("unknown sku")
        return {k: v for k, v in store.items[sku].items() if k != "keywords"}

    @mcp.tool()
    def create_checkout(items: list[dict], address: str) -> dict:
        """Create a merchant-signed cart. items: [{"sku": str, "qty": int}]"""
        return store.create_checkout(items, address)

    @mcp.tool()
    def get_order(order_id: str) -> dict:
        """Order status and tracking."""
        return store.public(store.find(order_id))

    @mcp.tool()
    def contact_merchant(order_id: str, message: str) -> dict:
        """Send a support message about an order. Returns the thread."""
        return {"thread": store.contact(order_id, message)}

    rails = tbc_rails.Rails(store)
    for problem in rails.errors:
        print(f"[{store_id}] TBC config: {problem}", file=sys.stderr)
    mcp.custom_route("/tbc", methods=["POST"])(rails.handle)

    def admin_ok(r: Request) -> bool:
        admin = os.environ.get("ADMIN_TOKEN", "")
        return bool(admin) and hmac.compare_digest(r.headers.get("x-admin-token", ""), admin)

    @mcp.custom_route("/", methods=["GET"])
    async def health(_r: Request):
        return JSONResponse({"service": store_id, "name": store.name})

    @mcp.custom_route("/tbc/config", methods=["GET"])
    async def tbc_config(_r: Request):
        return JSONResponse({"rails": sorted(rails.clients), "errors": rails.errors})

    @mcp.custom_route("/.well-known/ucp", methods=["GET"])
    async def ucp_profile(_r: Request):
        return JSONResponse({
            "ucp": {"version": "imitation-1", "note": "Imitation of a UCP discovery profile, not a certified implementation"},
            "merchant": {"id": store_id, "name": store.name}, "currency": "GEL",
            "services": [{"transport": "mcp", "endpoint": c.url(store_id) + "/mcp"}],
            "capabilities": ["catalog.search", "checkout.create", "order.get", "order.support"],
            "payment_handlers": [{"id": "mock_bank", "type": "signed_receipt"},
                                 {"id": "solana_tgel", "network": "solana:devnet", "asset": sp.SYMBOL, "settlement": "escrow",
                                  "verification": "on-chain transferChecked + memo bound to the cart hash"}]})

    @mcp.custom_route("/orders", methods=["POST"])
    async def orders(r: Request):
        try:
            body = await r.json()
            if "solana_tx" in body:
                return JSONResponse(await store.create_order_solana(body["solana_tx"], body["cart"]))
            return JSONResponse(store.create_order(body["receipt"], body["cart"]))
        except ConnectionError as e:
            return JSONResponse({"error": str(e)}, status_code=503)        # the wallet retries
        except (PermissionError, KeyError, ValueError, TypeError, AttributeError) as e:
            return JSONResponse({"error": str(e)}, status_code=403)

    @mcp.custom_route("/admin/orders/{order_id}/deliver", methods=["POST"])
    async def deliver(r: Request):
        if not admin_ok(r):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        try:
            return JSONResponse(store.simulate_delivery(r.path_params["order_id"], (await r.json())["scenario"]))
        except (KeyError, ValueError, TypeError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    @mcp.custom_route("/orders/{order_id}/tracking", methods=["GET"])
    async def tracking(r: Request):                    # like a courier link: status only, no address or items
        try:
            return JSONResponse(store.tracking(store.find(r.path_params["order_id"])))
        except KeyError:
            return JSONResponse({"error": "unknown order"}, status_code=404)

    @mcp.custom_route("/orders/{order_id}/photo", methods=["GET"])
    async def photo(r: Request):
        try:
            data = store.find(r.path_params["order_id"])["photo"]
        except KeyError:
            data = None
        return Response(data, media_type="image/png") if data else Response(status_code=404)

    return mcp.streamable_http_app(stateless_http=True, json_response=True), store


if __name__ == "__main__":
    import uvicorn
    sid = sys.argv[1] if len(sys.argv) > 1 else ""
    if sid not in c.STORES:
        sys.exit(f"usage: python -m mandati.merchant <{'|'.join(c.STORES)}>")
    c.ensure_all_keys()
    uvicorn.run(build_app(sid)[0], host="127.0.0.1", port=c.port(sid), log_level="warning")
