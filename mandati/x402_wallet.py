"""The wallet's x402 buyer.

Same principle as the shopping firewall: the agent asks, deterministic rules decide, and only this process holds the
Solana key. Nothing the seller sends can widen what gets signed.
"""
import asyncio
import re

from . import catalog, common as c, x402_common as x

SIGNED_STATES = ("signed", "settled", "unknown")      # every signed amount counts against the budget

# The SDK gives a single-transfer payment a fixed 20,000 compute units. On devnet the Memo program alone costs about
# 1,500 + 360 per byte, so our 55-byte product-bound memo (21,188 units) runs out and the transaction fails.
# 60,000 covers memos up to ~160 bytes; the facilitator accepts up to 400,000. Extra fee: ~0.00000006 test SOL.
COMPUTE_UNIT_LIMIT = 60_000
TX_SIGNATURE = re.compile("[1-9A-HJ-NP-Za-km-z]{64,90}")
AMOUNT = re.compile("[1-9][0-9]{0,17}")


class Refused(ValueError):
    pass


def check_terms(required, cfg: dict, merchant: str, sku: str, left: int):
    """Return the one acceptable payment option, or raise Refused with the reasons."""
    if required.x402_version != 2:
        raise Refused("unsupported x402 version")
    memo_pattern = re.escape(f"neba:{merchant}:{sku}:") + "[0-9a-f]{32}"
    reasons = []
    for r in required.accepts:
        extra = r.extra or {}
        if r.scheme != "exact" or r.network != x.NETWORK:
            reasons.append("not exact payment on Solana devnet")
        elif r.asset != cfg["mint"]:
            reasons.append("unexpected token")
        elif r.pay_to != cfg["pay_to"]:
            reasons.append("unexpected recipient")
        elif extra.get("feePayer") != cfg["fee_payer"]:
            reasons.append("unexpected fee payer")
        elif set(extra) != {"feePayer", "memo"}:
            reasons.append("unexpected extra terms (e.g. split payments)")
        elif not re.fullmatch(memo_pattern, str(extra["memo"])):
            reasons.append("memo is not for this product")
        elif not AMOUNT.fullmatch(str(r.amount)):
            reasons.append("bad amount")
        elif int(r.amount) > x.MAX_PER_CALL:
            reasons.append(f"price {x.units(int(r.amount))} is above the per-request limit {x.units(x.MAX_PER_CALL)}")
        elif int(r.amount) > left:
            reasons.append("data budget of the mandate is used up")
        else:
            return r
    raise Refused("; ".join(reasons) or "no payment option offered")


def known_product(merchant: str, sku: str) -> bool:
    return merchant in catalog.CATALOGS and any(i["sku"] == sku for i in catalog.CATALOGS[merchant])


class DataBuyer:
    def __init__(self, wallet):
        self.w, self.lock = wallet, asyncio.Lock()

    def records(self):
        return sorted(self.w.s.all("x402:"), key=lambda r: r["created"])

    def spent(self, mandate_id: str) -> int:
        return sum(r["amount"] for r in self.records() if r["mandate"] == mandate_id and r["status"] in SIGNED_STATES)

    def status(self) -> dict:
        cfg, intent = x.config(), self.w.s.get("intent")
        allowed = intent["merchants"] if intent else []
        return {
            "configured": bool(cfg), "symbol": x.SYMBOL, "price": x.PRICE, "address": cfg and cfg["buyer"],
            "budget": intent.get("x402_budget", 0) if intent else 0,
            "spent": self.spent(intent["id"]) if intent else 0,
            "products": [{"merchant": s, "sku": i["sku"], "name": i["name"]} for s in allowed for i in catalog.CATALOGS.get(s, [])],
            "history": [{k: v for k, v in r.items() if k != "mandate"} for r in self.records()][::-1][:20],
        }

    def _mandate(self, merchant: str) -> dict:
        intent = self.w.s.get("intent")
        if self.w.s.get("killed"):
            raise Refused("agent is switched off")
        if not intent or not c.verify(intent, "user") or intent["expires_at"] < c.now():
            raise Refused("no active mandate")
        if merchant not in intent["merchants"]:
            raise Refused("shop is not allowed by the mandate")
        if intent.get("x402_budget", 0) <= 0:
            raise Refused("the mandate has no data budget")
        return intent

    async def buy(self, merchant: str, sku: str, actor: str = "agent") -> dict:
        async with self.lock:
            try:
                return await self._buy(merchant, sku, actor)
            except Refused as e:
                self.w.s.log("wallet", "x402_refused", merchant=str(merchant)[:40], sku=str(sku)[:40], reason=str(e), by=actor)
                raise

    def _previous(self, intent_id, merchant, sku):
        """Never pay twice for the same answer."""
        for r in self.records():
            if (r["mandate"], r["merchant"], r["sku"]) != (intent_id, merchant, sku):
                continue
            if r["status"] == "settled":
                return {"status": "settled", "report": r["report"], "tx": r["tx"], "reused": True}
            if r["status"] in ("signed", "unknown"):
                raise Refused("an earlier payment for this check has an unknown outcome; not paying again")
        return None

    async def _buy(self, merchant, sku, actor):
        from x402.http.utils import decode_payment_required_header, decode_payment_response_header, encode_payment_signature_header

        cfg = x.config()
        if not cfg:
            raise Refused("x402 is not set up (run solana_setup.py)")
        if not known_product(merchant, sku):
            raise Refused("unknown product")
        intent = self._mandate(merchant)
        if (earlier := self._previous(intent["id"], merchant, sku)):
            return earlier

        url = f"{c.url('checker')}/check/{merchant}/{sku}"          # built here, never taken from the agent
        try:
            first = await self.w.http.get(url)
        except Exception as e:
            raise Refused(f"paid service unreachable ({type(e).__name__})") from None
        if first.status_code != 402:
            raise Refused(f"service did not ask for payment (HTTP {first.status_code})")
        try:
            required = decode_payment_required_header(first.headers["PAYMENT-REQUIRED"])
        except Exception:
            raise Refused("unreadable payment request") from None
        terms = check_terms(required, cfg, merchant, sku, intent["x402_budget"] - self.spent(intent["id"]))
        payload = await asyncio.to_thread(self._sign, terms, required)
        intent = self._mandate(merchant)                 # the user may have switched the agent off meanwhile

        key = "x402:" + c.new_id("x402")
        rec = {"merchant": merchant, "sku": sku, "amount": int(terms.amount), "mandate": intent["id"], "created": c.now(),
               "status": "signed", "tx": None, "report": None, "by": actor}
        self.w.s.put(key, rec)                           # reserved before the signature leaves this process
        self.w.s.log("wallet", "x402_signed", merchant=merchant, sku=sku, amount=rec["amount"], by=actor)
        try:
            res = await self.w.http.get(url, headers={"PAYMENT-SIGNATURE": encode_payment_signature_header(payload)}, timeout=60)
            settled = decode_payment_response_header(res.headers["PAYMENT-RESPONSE"])
            if res.status_code != 200 or not settled.success or not TX_SIGNATURE.fullmatch(settled.transaction or ""):
                raise ValueError("not settled")
            rec |= {"status": "settled", "tx": settled.transaction, "report": res.json()}
        except Exception:
            rec["status"] = "unknown"
            self.w.s.put(key, rec)
            self.w.s.log("wallet", "x402_outcome_unknown", merchant=merchant, sku=sku)
            return {"status": "unknown", "report": None, "tx": None,
                    "note": "Payment outcome unknown. It counts against the budget and is not retried."}
        self.w.s.put(key, rec)
        self.w.s.log("wallet", "x402_settled", merchant=merchant, sku=sku, tx=rec["tx"])
        return {"status": "settled", "report": rec["report"], "tx": rec["tx"], "paid": x.units(rec["amount"])}

    def _sign(self, terms, required):
        from x402.mechanisms.svm.exact import client as svm_client
        from x402.mechanisms.svm.signers import KeypairSigner
        from x402.schemas import PaymentPayload
        svm_client.DEFAULT_COMPUTE_UNIT_LIMIT = COMPUTE_UNIT_LIMIT      # the SDK has no option for this (see above)
        ExactSvmScheme = svm_client.ExactSvmScheme
        try:
            x.require_devnet(x.rpc_url())
            scheme = ExactSvmScheme(KeypairSigner(x.load_key("buyer")), x.rpc_url(), transaction_versions=[0])
            inner = scheme.create_payment_payload(terms)
        except Exception as e:
            raise Refused(f"could not prepare the payment: {type(e).__name__}: {str(e)[:160]}") from None
        return PaymentPayload(x402_version=2, payload=inner, accepted=terms, resource=required.resource)
