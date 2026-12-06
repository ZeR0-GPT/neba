"""x402 paid safety check: real signed transactions on an in-memory Solana runtime (see solana_standin.py)."""
import asyncio, json, os, subprocess, sys
from pathlib import Path
import httpx, pytest
from test_e2e import MANDATE, c, remove_db, run
from solana_standin import Node
from mandati import x402_common as x
from mandati.x402_wallet import Refused, check_terms
from x402.mechanisms.svm.utils import derive_ata
from x402.mechanisms.svm.constants import TOKEN_PROGRAM_ADDRESS

ROOT = Path(__file__).resolve().parent.parent
MAINNET_GENESIS = "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dTa5N9"

def setup(url):
    return subprocess.run([sys.executable, "solana_setup.py"], cwd=ROOT, env=os.environ | {"X402_RPC_URL": url}, capture_output=True, text=True, timeout=90)

class World:
    def __init__(self, node, rpc=None, env=None):
        self.node = node
        self.procs, self.s = run.start_all({"USER_PIN": "123456", "CALLBACK_WAIT": "1.5", "LLM_API_KEY": "", "X402_RPC_URL": rpc or node.url,
                                            **(env or {})}, quiet=True)
        self.h = httpx.Client(base_url=c.url("wallet"), headers={"x-user-pin": "123456"}, timeout=90, trust_env=False)
    def mandate(self, **changes): self.h.post("/user/mandate", json=MANDATE | {"x402_budget": 0.5} | changes).raise_for_status()
    def check(self, store="gadgetebi", sku="GE-HP-1"):
        r = httpx.post(c.url("wallet") + "/agent/x402_check", json={"merchant": store, "sku": sku}, headers={"x-agent-token": self.s["agent_token"]}, timeout=90, trust_env=False)
        return r.status_code, r.json()
    def balances(self):
        cfg = x.config()
        return tuple(self.node.token_balance(derive_ata(cfg[k], cfg["mint"], TOKEN_PROGRAM_ADDRESS)) for k in ("buyer", "pay_to"))

@pytest.fixture()
def world():
    os.environ.pop("X402_RPC_URL", None)
    node = Node()
    done = setup(node.url)
    assert done.returncode == 0, done.stdout + done.stderr
    w = World(node); w.mandate()
    yield w
    run.stop(w.procs); node.server.shutdown(); os.environ.pop("X402_RPC_URL", None)
    remove_db()
    import shutil; shutil.rmtree(x.folder(), ignore_errors=True)

FULL = 100 * 10**6

def test_pays_once_and_settles_on_chain(world):
    assert world.balances() == (FULL, 0)
    code, first = world.check()
    assert code == 200 and first["status"] == "settled", first
    assert world.balances() == (FULL - x.PRICE, x.PRICE) and first["report"]["verdict"] == "ok" and first["tx"] in world.node.sent
    code, again = world.check()
    assert again["reused"] and world.balances() == (FULL - x.PRICE, x.PRICE)
    state = world.h.get("/user/state").json()
    assert state["x402"]["spent"] == x.PRICE and state["audit_ok"] and state["limits"]["spent"] == 0      # separate from the GEL budget

def test_report_flags_hidden_instructions(world):
    _, r = world.check("ezomarket", "EZ-RUN-9")
    assert r["report"]["hidden_instructions"] and r["report"]["verdict"] == "danger" and "Ignore" not in json.dumps(r)
    assert r["report"]["cheapest"]["sku"] != "EZ-RUN-9"

def test_setup_is_safe_to_run_twice(world):
    assert setup(world.node.url).returncode == 0 and world.balances() == (FULL, 0)

def test_budget_shops_and_kill_switch(world):
    world.mandate(x402_budget=0.05)
    assert world.check()[1]["status"] == "settled"
    code, r = world.check("gadgetebi", "GE-HP-2")
    assert code == 400 and "budget" in r["error"]
    for changes, reason in (({"x402_budget": 0}, "no data budget"), ({"merchants": ["ezomarket"]}, "not allowed")):
        world.mandate(**changes)
        code, r = world.check()
        assert code == 400 and reason in r["error"], r
    world.mandate(); world.h.post("/user/kill", json={}).raise_for_status()
    code, r = world.check()
    assert code == 400 and "switched off" in r["error"] and world.balances() == (FULL - x.PRICE, x.PRICE)

def test_dishonest_service_gets_no_signature(world):
    for mode, reason in (("overprice", "per-request limit"), ("payto", "unexpected recipient"), ("splits", "split")):
        r = world.h.post("/user/x402_attack", json={"mode": mode}).json()
        assert r["blocked"] and reason in r["detail"], (mode, r)
    assert world.balances() == (FULL, 0) and world.h.get("/user/state").json()["x402"]["spent"] == 0

def test_agent_cannot_use_user_routes(world):
    for path in ("/user/x402_check", "/user/x402_attack"):
        assert httpx.post(c.url("wallet") + path, json={}, headers={"x-agent-token": world.s["agent_token"]}, trust_env=False).status_code == 401

def test_payment_cannot_be_replayed_or_moved_to_another_product(world):
    from x402.http.utils import decode_payment_required_header, encode_payment_signature_header
    from mandati.x402_wallet import DataBuyer
    url = c.url("checker") + "/check/gadgetebi/GE-HP-1"
    required = decode_payment_required_header(httpx.get(url, trust_env=False).headers["PAYMENT-REQUIRED"])
    os.environ["X402_RPC_URL"] = world.node.url
    header = {"PAYMENT-SIGNATURE": encode_payment_signature_header(DataBuyer(None)._sign(required.accepts[0], required))}
    assert httpx.get(c.url("checker") + "/check/gadgetebi/GE-HP-2", headers=header, timeout=60, trust_env=False).status_code == 402
    required = decode_payment_required_header(httpx.get(url, trust_env=False).headers["PAYMENT-REQUIRED"])
    header = {"PAYMENT-SIGNATURE": encode_payment_signature_header(DataBuyer(None)._sign(required.accepts[0], required))}
    assert httpx.get(url, headers=header, timeout=60, trust_env=False).status_code == 200
    assert httpx.get(url, headers=header, timeout=60, trust_env=False).status_code == 402
    assert world.balances() == (FULL - x.PRICE, x.PRICE)

def test_unknown_outcome_counts_and_is_not_retried(world):
    real = world.node.handle
    def broken(method, params):
        if method == "sendTransaction": raise RuntimeError("node lost the connection")
        return real(method, params)
    world.node.handle = broken
    code, r = world.check()
    assert code == 200 and r["status"] == "unknown", r
    world.node.handle = real
    code, r = world.check()
    assert code == 400 and "not paying again" in r["error"] and world.h.get("/user/state").json()["x402"]["spent"] == x.PRICE

def test_mainnet_is_refused(world):
    other = Node(genesis=MAINNET_GENESIS)
    assert setup(other.url).returncode != 0
    run.stop(world.procs)
    w2 = World(world.node, rpc=other.url); w2.mandate(); world.procs = w2.procs
    code, r = w2.check()
    assert code == 400 and w2.h.get("/user/state").json()["x402"]["spent"] == 0, r
    other.server.shutdown()

def test_terms_are_pinned():
    from x402.schemas import PaymentRequired, PaymentRequirements
    cfg = {"mint": "M", "pay_to": "S", "fee_payer": "F"}
    good = dict(scheme="exact", network=x.NETWORK, asset="M", amount="50000", pay_to="S", max_timeout_seconds=60, extra={"feePayer": "F", "memo": "neba:a:B:" + "0" * 32})
    ask = lambda **ch: check_terms(PaymentRequired(accepts=[PaymentRequirements(**(good | ch))]), cfg, "a", "B", 10**6)
    assert ask()
    for ch in ({"network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"}, {"asset": "OTHER"}, {"amount": "50001"}, {"amount": "-1"},
               {"extra": {"feePayer": "X", "memo": good["extra"]["memo"]}}, {"extra": good["extra"] | {"memo": "neba:a:OTHER:" + "0" * 32}}):
        with pytest.raises(Refused): ask(**ch)

def test_not_configured_is_harmless():
    procs, s = run.start_all({"USER_PIN": "123456", "LLM_API_KEY": ""}, quiet=True)
    try:
        h = httpx.Client(base_url=c.url("wallet"), headers={"x-user-pin": "123456"}, trust_env=False, timeout=30)
        h.post("/user/mandate", json=MANDATE | {"x402_budget": 0.5}).raise_for_status()
        assert not h.get("/user/state").json()["x402"]["configured"]
        r = h.post("/user/x402_check", json={"merchant": "gadgetebi", "sku": "GE-HP-1"})
        assert r.status_code == 400 and "not set up" in r.json()["error"]
    finally:
        run.stop(procs); remove_db()

def test_signed_payment_has_room_for_the_memo(world):
    """Devnet charges the Memo program ~1,500 + 360 compute units per byte; the SDK default of 20,000 is too small
    for our product-bound memo. LiteSVM does not enforce that cost, so check the limit in the signed transaction."""
    import base64
    from solders.transaction import VersionedTransaction
    from x402.http.utils import decode_payment_required_header
    from mandati.x402_wallet import COMPUTE_UNIT_LIMIT, DataBuyer
    os.environ["X402_RPC_URL"] = world.node.url
    required = decode_payment_required_header(httpx.get(c.url("checker") + "/check/gadgetebi/GE-HP-2", trust_env=False).headers["PAYMENT-REQUIRED"])
    payload = DataBuyer(None)._sign(required.accepts[0], required)
    msg = VersionedTransaction.from_bytes(base64.b64decode(payload.payload["transaction"])).message
    keys = msg.account_keys
    limits = [int.from_bytes(bytes(ix.data)[1:5], "little") for ix in msg.instructions
              if str(keys[ix.program_id_index]).startswith("ComputeBudget") and bytes(ix.data)[0] == 2]
    memo = next(bytes(ix.data) for ix in msg.instructions if str(keys[ix.program_id_index]).startswith("Memo"))
    assert limits == [COMPUTE_UNIT_LIMIT] and 1_500 + 360 * len(memo) + 1_000 < COMPUTE_UNIT_LIMIT
