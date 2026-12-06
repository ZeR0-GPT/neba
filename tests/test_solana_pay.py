"""Baskets paid on Solana in tGEL, held in escrow: real signed transactions on an in-memory Solana runtime
(see solana_standin.py). The shop, the wallet and the escrow agent each read the payment back from the chain."""
import os, shutil, time
import httpx, pytest
from test_e2e import MANDATE, c, cart, pay, remove_db, run
from test_x402 import World, setup
from solana_standin import Node
from mandati import solana_pay as sp, x402_common as x

START = 5_000 * 100            # tGEL minted to the buyer by solana_setup.py, in tetri


@pytest.fixture()
def sol():
    os.environ.pop("X402_RPC_URL", None)
    node = Node()
    done = setup(node.url)
    assert done.returncode == 0, done.stdout + done.stderr
    w = World(node, env={"ESCROW_HOLD_SECONDS": "1"})
    w.mandate()
    assert "solana" in w.h.get("/user/tbc").json()["rails"]["available"]
    w.h.post("/user/rail", json={"rail": "solana"}).raise_for_status()
    yield w
    run.stop(w.procs); node.server.shutdown(); os.environ.pop("X402_RPC_URL", None)
    remove_db()
    shutil.rmtree(x.folder(), ignore_errors=True)


def tgel(w):
    cfg = sp.config()
    owners = (cfg["buyer"], cfg["escrow"], cfg["merchants"]["mtasport"])
    return tuple(w.node.token_balance(sp.ata(o, cfg["gel_mint"])) for o in owners)


def memo_of(w, signature):
    return next(i["parsed"] for i in w.node.parsed(signature)["transaction"]["message"]["instructions"] if i["program"] == "spl-memo")


def payment(w, pid):
    return next(p for p in w.h.get("/user/state").json()["payments"] if p["id"] == pid)


def wait_for(w, pid, check, seconds=30):
    deadline = time.time() + seconds
    while time.time() < deadline:
        p = payment(w, pid)
        if check(p):
            return p
        time.sleep(0.3)
    raise AssertionError(payment(w, pid))


def test_pays_into_escrow_and_shop_verifies_on_chain(sol):
    assert tgel(sol) == (START, 0, 0)
    k = cart("mtasport", "MS-RUN-2")
    p = pay(sol.s, k)
    assert p["status"] == "captured" and p["order_id"] and p["escrow"] == "held" and p["rail"] == "solana", p
    tx = p["chain"]["pay_tx"]["tx"]
    assert tx in sol.node.sent and p["chain"]["pay_tx"]["explorer"].endswith("?cluster=devnet")
    assert memo_of(sol, tx) == f"neba:pay:{p['id']}:{c.digest(k)[:16]}:{memo_of(sol, tx).split(':')[4]}:auto"
    assert tgel(sol) == (START - 13500, 13500, 0)
    assert pay(sol.s, k)["id"] == p["id"] and tgel(sol) == (START - 13500, 13500, 0)          # idempotent
    state = sol.h.get("/user/state").json()
    assert state["audit_ok"] and state["solana"]["buyer_balance"] == START - 13500 and state["limits"]["spent"] == 13500


def test_escrow_pays_the_shop_after_delivery(sol):
    p = pay(sol.s, cart("mtasport", "MS-RUN-2"))
    assert sol.h.post("/user/release", json={"order_id": p["order_id"]}).status_code == 400      # not delivered yet
    sol.h.post("/user/deliver", json={"order_id": p["order_id"], "scenario": "ok"}).raise_for_status()
    done = wait_for(sol, p["id"], lambda q: q["escrow"] == "released")
    assert done["chain"]["release_tx"]["tx"] in sol.node.sent and tgel(sol) == (START - 13500, 0, 13500)
    assert memo_of(sol, done["chain"]["release_tx"]["tx"]) == f"neba:release:{p['id']}"


def test_lost_parcel_is_refunded_on_chain(sol):
    p = pay(sol.s, cart("mtasport", "MS-RUN-2"))
    sol.h.post("/user/deliver", json={"order_id": p["order_id"], "scenario": "lost"}).raise_for_status()
    r = httpx.post(c.url("wallet") + "/agent/claim", json={"order_id": p["order_id"], "reason": "lost", "explanation": "x", "confidence": 1},
                   headers={"x-agent-token": sol.s["agent_token"]}, timeout=120, trust_env=False).json()
    assert r["status"] == "auto_refunded", r
    q = payment(sol, p["id"])
    assert q["status"] == "refunded" and q["escrow"] == "refunded" and memo_of(sol, q["chain"]["refund_tx"]["tx"]) == f"neba:refund:{p['id']}"
    assert tgel(sol) == (START, 0, 0) and sol.h.get("/user/state").json()["limits"]["spent"] == 0


def test_not_enough_tgel_is_declined_and_nothing_moves(sol):
    sol.mandate(categories=["laptop"], budget_gel=10000, auto_limit_gel=10000)
    p = pay(sol.s, cart("gadgetebi", "GE-LAP-3", qty=2))        # 5,598 GEL > 5,000 tGEL in the wallet
    assert p["status"] == "declined" and not p["order_id"] and p["error"] == "not enough tGEL in the wallet", p
    assert p["chain"] is None                                    # never sent, so there is nothing to link to
    assert tgel(sol) == (START, 0, 0) and sol.h.get("/user/state").json()["limits"]["spent"] == 0


def test_lost_reply_is_reconciled_not_paid_twice(sol):
    sol.node.lose_next_reply = True                              # executed on-chain, but the answer is lost
    p = pay(sol.s, cart("mtasport", "MS-RUN-2"))
    assert p["status"] == "captured" and p["order_id"], p
    assert tgel(sol) == (START - 13500, 13500, 0)


def test_shop_refuses_a_payment_for_another_cart(sol):
    p = pay(sol.s, cart("mtasport", "MS-RUN-2"))
    other = cart("mtasport", "MS-RUN-2")
    for proof in (p["chain"]["pay_tx"]["tx"], "1" * 70, None):
        r = httpx.post(c.url("mtasport") + "/orders", json={"solana_tx": proof, "cart": other}, trust_env=False, timeout=30)
        assert r.status_code == 403, (proof, r.text)
    assert "memo" in httpx.post(c.url("mtasport") + "/orders", json={"solana_tx": p["chain"]["pay_tx"]["tx"], "cart": other},
                                trust_env=False, timeout=30).json()["error"]


def test_escrow_agent_needs_a_wallet_signature_and_a_matching_deposit(sol):
    p = pay(sol.s, cart("mtasport", "MS-RUN-2"))
    tx = p["chain"]["pay_tx"]["tx"]
    stored = c.sign({"type": "x"}, "user")       # any non-wallet signature
    k = cart("mtasport", "MS-RUN-2")
    tries = [
        {"action": "refund", "payment_id": p["id"], "tx": tx, "cart": k} | {"sig": stored["sig"]},            # not the wallet
        c.sign({"action": "refund", "payment_id": "pm_000000000000", "tx": tx, "cart": k}, "wallet"),        # someone else's deposit
        c.sign({"action": "release", "payment_id": p["id"], "tx": tx, "cart": k}, "wallet"),                 # cart does not match the memo
    ]
    for body in tries:
        r = httpx.post(f"{c.url('bank')}/escrow/{body['action']}", json=body, trust_env=False, timeout=60)
        assert r.status_code == 403, r.text
    assert tgel(sol) == (START - 13500, 13500, 0)
