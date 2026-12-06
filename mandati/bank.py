"""MOCK Georgian bank payment sandbox. No real money, cards or bank APIs.

Verifies the whole mandate chain itself, sends signed callbacks, and can simulate declines, timeouts and lost callbacks.

Also the ESCROW AGENT of the Solana rail (devnet, tGEL test tokens): the only process that loads the escrow key.
It moves escrowed money only on a wallet-signed instruction, and only after reading the deposit back from the chain.
"""
import asyncio
import hmac
import json
import os

import httpx
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import common as c, solana_pay as sp, x402_common as x

INSTRUMENTS = {"tok_test_ok": None, "tok_test_decline": "card_declined", "tok_test_insufficient": "insufficient_funds"}
FAULT_MODES = ("none", "lost_callback", "timeout")
RECEIPT_FIELDS = ("payment_id", "key", "status", "amount", "currency", "merchant", "cart_hash", "reason", "refunded")

payments: dict[str, dict] = {}      # idempotency key (payment mandate id) -> payment
faults = {"mode": "none"}           # applies to the next payment only
_background: set[asyncio.Task] = set()


def error(message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def check_chain(pm: dict, cart: dict, intent: dict) -> str | None:
    """The bank trusts nobody: it verifies every signature and every link itself."""
    if not c.verify(pm, "wallet"):
        return "payment mandate not signed by the wallet"
    if not c.verify(intent, "user"):
        return "intent mandate not signed by the user"
    if not c.verify(cart, str(cart.get("merchant"))):
        return "cart not signed by the merchant"
    if pm["intent_hash"] != c.digest(intent) or pm["cart_hash"] != c.digest(cart):
        return "mandates do not reference each other"
    if pm["amount"] != cart["total"] or pm["merchant"] != cart["merchant"] or pm["currency"] != "GEL":
        return "amount or merchant mismatch"
    if min(pm["expires_at"], cart["expires_at"], intent["expires_at"]) < c.now():
        return "mandate expired"
    return None


def receipt(p: dict) -> dict:
    return c.sign({k: p[k] for k in RECEIPT_FIELDS}, "bank")


async def send_callback(p: dict) -> None:
    await asyncio.sleep(0.3)
    try:
        async with httpx.AsyncClient(timeout=5, trust_env=False) as http:
            await http.post(c.url("wallet") + "/callbacks/bank", json=receipt(p))
    except httpx.HTTPError:
        pass        # the wallet reconciles by asking for the status


def in_background(coro) -> None:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)


async def create(request):
    try:
        body = await request.json()
        pm, cart, intent, token = body["payment_mandate"], body["cart"], body["intent"], body["instrument"]
        key = pm["id"]
        if key in payments:
            return JSONResponse(receipt(payments[key]))         # idempotent retry
        problem = check_chain(pm, cart, intent)
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        return error(f"malformed request: {type(e).__name__}", 400)
    if problem:
        return error(problem, 403)
    if token not in INSTRUMENTS:
        return error("only sandbox test tokens are accepted", 400)

    reason = INSTRUMENTS[token]
    p = payments[key] = {
        "payment_id": c.new_id("pay"), "key": key, "status": "declined" if reason else "captured",
        "amount": pm["amount"], "currency": "GEL", "merchant": pm["merchant"], "cart_hash": pm["cart_hash"],
        "reason": reason, "refunded": 0, "refund_keys": [],
    }
    mode, faults["mode"] = faults["mode"], "none"
    if mode == "timeout":
        return error("gateway timeout", 504)                   # processed, but the answer is lost
    if mode != "lost_callback":
        in_background(send_callback(p))
    return JSONResponse({"status": "processing", "key": key}, status_code=202)


async def status(request):
    p = payments.get(request.path_params["key"])
    return JSONResponse(receipt(p)) if p else error("not found", 404)


async def refund(request):
    try:
        req = await request.json()
    except ValueError:
        return error("malformed request", 400)
    if not c.verify(req, "wallet"):
        return error("refund not signed by the wallet", 403)
    p = payments.get(req.get("payment_key"))
    if not p or p["status"] not in ("captured", "refunded"):
        return error("nothing to refund", 404)
    amount = req.get("amount")
    if req.get("refund_id") not in p["refund_keys"]:             # a repeated refund id changes nothing
        if not isinstance(amount, int) or not 0 < amount <= p["amount"] - p["refunded"]:
            return error("refund exceeds captured amount", 409)
        p["refunded"] += amount
        p["refund_keys"].append(req["refund_id"])
        if p["refunded"] == p["amount"]:
            p["status"] = "refunded"
    return JSONResponse(receipt(p))


async def set_fault(request):
    admin = os.environ.get("ADMIN_TOKEN", "")
    if not admin or not hmac.compare_digest(request.headers.get("x-admin-token", ""), admin):
        return error("forbidden", 403)
    mode = (await request.json()).get("mode", "none")
    if mode not in FAULT_MODES:
        return error("unknown fault mode", 400)
    faults["mode"] = mode
    return JSONResponse(faults)


# ---------------------------------------------------------------- Solana escrow agent
escrow_lock = asyncio.Lock()


def ledger_path():
    return x.folder() / "escrow_ledger.json"


def load_ledger() -> dict:
    try:
        return json.loads(ledger_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_ledger(ledger: dict) -> None:
    c._write_atomic(ledger_path(), json.dumps(ledger, indent=1).encode())


def escrow_receipt(e: dict) -> dict:
    return c.sign({"payment_id": e["payment_id"], "action": e["action"], "tx": e["tx"], "amount": e["amount"],
                   "status": "released" if e["action"] == "release" else "refunded"}, "bank")


async def escrow(request):
    """POST /escrow/release or /escrow/refund with a wallet-signed {action, payment_id, tx (the deposit), cart}."""
    action = request.path_params["action"]
    if action not in ("release", "refund"):
        return error("unknown escrow action", 404)
    try:
        req = await request.json()
    except ValueError:
        return error("malformed request", 400)
    if not isinstance(req, dict) or not c.verify(req, "wallet") or req.get("action") != action:
        return error("instruction not signed by the wallet", 403)
    cfg, cart, pid = sp.config(), req.get("cart"), str(req.get("payment_id"))
    if not cfg:
        return error("Solana escrow is not set up (run solana_setup.py)", 503)
    if not isinstance(cart, dict) or not c.verify(cart, str(cart.get("merchant"))) or not isinstance(cart.get("total"), int):
        return error("cart not signed by the shop", 403)

    def our_deposit(memo):
        m = sp.PAY_MEMO.fullmatch(memo)
        return bool(m) and m[1] == pid and m[2] == c.digest(cart)[:16]

    async with escrow_lock, httpx.AsyncClient(timeout=30, trust_env=False) as http:
        ledger = load_ledger()
        entry = ledger.get(pid)
        if entry and entry["status"] == "done":
            return JSONResponse(escrow_receipt(entry)) if entry["action"] == action else error(f"escrow already {entry['action']}d", 409)
        if entry:                                   # sent before, outcome never learned: find out, never send twice
            state = await sp.wait(http, entry["tx"], entry["last_valid"])
            if state == "confirmed":
                entry["status"] = "done"
                save_ledger(ledger)
                return JSONResponse(escrow_receipt(entry)) if entry["action"] == action else error(f"escrow already {entry['action']}d", 409)
            if state == "pending":
                return error("an earlier escrow transfer is still pending", 503)
            ledger.pop(pid)                         # failed or expired: nothing moved
        problem = await sp.verify_transfer(http, req.get("tx"), mint=cfg["gel_mint"], to_owner=cfg["escrow"], amount=cart["total"],
                                           from_owner=cfg["buyer"], memo_ok=our_deposit)
        if problem:
            return error(f"deposit not verified: {problem}", 403)
        to = cfg["buyer"] if action == "refund" else cfg["merchants"].get(cart.get("merchant"))
        if not to:
            return error("unknown shop", 403)
        try:
            prepared = await sp.prepare(http, x.load_key("escrow"), cfg["gel_mint"], to, cart["total"], f"neba:{action}:{pid}")
        except Exception as e:
            return error(f"could not prepare the escrow transfer ({type(e).__name__})", 502)
        entry = ledger[pid] = {"payment_id": pid, "action": action, "tx": prepared.signature, "last_valid": prepared.last_valid,
                               "amount": cart["total"], "merchant": cart.get("merchant"), "status": "sending",
                               "reason": str(req.get("reason", ""))[:200], "at": c.now()}
        save_ledger(ledger)                         # recorded before it leaves this process
        try:
            await sp.submit(http, prepared)
        except sp.ChainError as e:
            ledger.pop(pid)
            save_ledger(ledger)
            return error(f"escrow transfer refused by the chain: {e}", 502)
        except httpx.HTTPError:
            pass                                    # maybe sent: the status check decides
        state = await sp.wait(http, prepared.signature, prepared.last_valid)
        if state == "confirmed":
            entry["status"] = "done"
            save_ledger(ledger)
            return JSONResponse(escrow_receipt(entry))
        if state in ("failed", "expired"):
            ledger.pop(pid)
            save_ledger(ledger)
            return error("escrow transfer did not land; nothing moved", 502)
        return error("escrow transfer pending", 503)


async def health(_request):
    return JSONResponse({"service": "bank", "mock": True})


app = Starlette(routes=[
    Route("/", health),
    Route("/payments", create, methods=["POST"]),
    Route("/payments/{key}", status),
    Route("/refunds", refund, methods=["POST"]),
    Route("/admin/fault", set_fault, methods=["POST"]),
    Route("/escrow/{action:str}", escrow, methods=["POST"]),
])

if __name__ == "__main__":
    import uvicorn
    c.ensure_all_keys()
    uvicorn.run(app, host="127.0.0.1", port=c.port("bank"), log_level="warning")
