"""Merchant-side use of TBC payment APIs. They are merchant APIs, so the shop holds the credentials.

The wallet reaches these routes only with signed requests; the agent has no access.
States: unknown | pending | merchant_decision | paid | failed | refunded
"""
from decimal import Decimal, InvalidOperation

from starlette.responses import JSONResponse

from . import common as c, tbc

REQUEST_MAX_AGE = 60        # seconds a signed wallet request stays valid
VIEW_FIELDS = ("rail", "state", "redirect_url", "order_id", "raw", "error")


class Rails:
    def __init__(self, store):
        self.store, self.sessions, self.errors, self.clients = store, {}, [], {}
        for name, cls in (("tbc_checkout", tbc.Checkout), ("tbc_installment", tbc.Installments)):
            try:
                client = cls.from_env()
            except tbc.TBCError as e:
                self.errors.append(f"{name}: {e}")
                continue
            if client:
                self.clients[name] = client

    def session(self, cart_id) -> dict:
        s = self.sessions.get(cart_id)
        if not s:
            raise ValueError("no TBC payment for this cart")
        return s

    async def start(self, rail, cart):
        existing = self.sessions.get(cart["id"])
        if existing:                                        # never create a second payment for the same cart
            if existing["rail"] != rail:
                raise ValueError("this cart already has a payment on another rail")
            return self.view(existing)
        client = self.clients.get(rail)
        if not client:
            raise ValueError(f"{rail} is not configured")
        s = self.sessions[cart["id"]] = {"rail": rail, "cart": cart, "state": "unknown", "redirect_url": None,
                                         "ref": None, "order_id": None, "raw": None}
        try:
            if rail == "tbc_checkout":
                r = await client.create(cart["id"], cart["total"], c.url("wallet") + "/")
                s["ref"] = r["pay_id"]
            else:
                r = await client.create(cart["id"], cart["items"])
                s["ref"] = r["session_id"]
        except tbc.TBCError as e:
            if e.status and 400 <= e.status < 500:
                s["state"] = "failed"                       # a clear rejection; otherwise the outcome is unknown: no resend
            s["error"] = str(e)
            return self.view(s)
        s.update(state="pending", redirect_url=r["redirect_url"])
        return self.view(s)

    async def refresh(self, cart_id):
        s = self.session(cart_id)
        if not s["ref"] or s["state"] in ("failed", "refunded"):
            return self.view(s)
        client = self.clients[s["rail"]]
        try:
            if s["rail"] == "tbc_checkout":
                self._apply_checkout(s, await client.details(s["ref"]))
            else:
                code = await client.status(s["ref"])
                s["raw"] = code
                s["state"] = ("paid" if code == client.PAID else "failed" if code in client.FINAL_FAILED
                              else "merchant_decision" if code == client.MERCHANT_DECISION else "pending")
            s.pop("error", None)
        except tbc.TBCError as e:
            s["error"] = str(e)
        if s["state"] == "paid" and not s["order_id"]:      # goods only after TBC says the money is there
            s["order_id"] = self.store.confirm_order(s["cart"])["order_id"]
        return self.view(s)

    @staticmethod
    def _apply_checkout(s, details):
        s["raw"] = details.get("status")
        if s["raw"] in ("Succeeded", "PartialReturned", "Returned"):
            try:
                amount_ok = Decimal(str(details.get("amount"))) * 100 == s["cart"]["total"]
            except InvalidOperation:
                amount_ok = False
            if details.get("currency") != "GEL" or not amount_ok:
                s["state"] = "unknown"
                raise tbc.TBCError("amount mismatch reported by TBC")
            s["state"] = "refunded" if s["raw"] == "Returned" else "paid"
        elif s["raw"] in ("Failed", "Expired"):
            s["state"] = "failed"
        else:
            s["state"] = "pending"

    async def decide(self, cart_id, confirm):
        s = self.session(cart_id)
        await self.refresh(cart_id)
        if s["rail"] != "tbc_installment" or (confirm and s["state"] != "merchant_decision"):
            raise ValueError("installment is not waiting for a decision")
        await self.clients[s["rail"]].decide(s["ref"], confirm)
        return await self.refresh(cart_id)

    async def refund(self, cart_id, amount):
        s = self.session(cart_id)
        if s["rail"] != "tbc_checkout":
            raise ValueError("installment refunds are handled by TBC staff, not by this API")
        await self.refresh(cart_id)
        if s["state"] != "refunded":
            await self.clients[s["rail"]].cancel(s["ref"], amount)
            await self.refresh(cart_id)
        if s["state"] != "refunded":
            raise ValueError("TBC has not confirmed the refund")
        return self.view(s)

    @staticmethod
    def view(s):
        """TBC ids and credentials never leave the shop."""
        return {k: s.get(k) for k in VIEW_FIELDS}

    async def handle(self, request):
        """Single wallet-signed entry point: {action, merchant, at, rail?, cart?|cart_id, amount?, confirm?}"""
        try:
            b = await request.json()
            fresh = isinstance(b.get("at"), (int, float)) and abs(c.now() - b["at"]) <= REQUEST_MAX_AGE
            if not c.verify(b, "wallet") or b.get("merchant") != self.store.id or not fresh:
                return JSONResponse({"error": "not signed by the wallet"}, status_code=403)
            action = b["action"]
            if action == "start":
                cart = b["cart"]
                if not c.verify(cart, self.store.id):
                    return JSONResponse({"error": "cart not signed by this shop"}, status_code=403)
                return JSONResponse(await self.start(b["rail"], cart))
            if action == "status":
                return JSONResponse(await self.refresh(b["cart_id"]))
            if action == "decide":
                return JSONResponse(await self.decide(b["cart_id"], bool(b["confirm"])))
            if action == "refund":
                return JSONResponse(await self.refund(b["cart_id"], b["amount"]))
            raise ValueError("unknown action")
        except (ValueError, KeyError, TypeError, AttributeError, tbc.TBCError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
