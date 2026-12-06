"""TBC integration tests against tests/tbc_standin.py (no real TBC calls)."""
import asyncio, subprocess, sys, time
from pathlib import Path
import httpx, pytest
import test_e2e as t
import run
from mandati import common as c, tbc

PORT = 8960
STAND = f"http://127.0.0.1:{PORT}"
TBC_ENV = {"TBC_EXCHANGE_RATES_BASE_URL": STAND + "/v1/exchange-rates", "TBC_EXCHANGE_RATES_API_KEY": "standin-key",
           "TBC_API_BASE_URL": STAND, "TBC_INSTALLMENT_CLIENT_ID": "standin-key", "TBC_INSTALLMENT_CLIENT_SECRET": "s",
           "TBC_INSTALLMENT_MERCHANT_KEY": "mk", "TBC_CHECKOUT_BASE_URL": STAND, "TBC_CHECKOUT_API_KEY": "standin-key",
           "TBC_CHECKOUT_CLIENT_ID": "cid", "TBC_CHECKOUT_CLIENT_SECRET": "s"}

@pytest.fixture()
def env(monkeypatch):
    for k, v in TBC_ENV.items(): monkeypatch.setenv(k, v)
    stand = subprocess.Popen([sys.executable, "-m", "uvicorn", "tbc_standin:app", "--port", str(PORT), "--log-level", "error"], cwd=Path(__file__).parent)
    for _ in range(100):
        try: httpx.get(STAND, trust_env=False); break
        except httpx.HTTPError: time.sleep(0.1)
    procs, s = run.start_all({"USER_PIN": "123456", "LLM_API_KEY": "", "CALLBACK_WAIT": "1.5"}, quiet=True)
    h = httpx.Client(base_url=c.url("wallet"), headers={"x-user-pin": "123456"}, timeout=30, trust_env=False)
    h.post("/user/mandate", json=t.MANDATE).raise_for_status()
    yield h, s
    run.stop(procs); stand.terminate(); stand.wait()
    t.remove_db()

def bank(**body): httpx.post(STAND + "/_control", json=body, trust_env=False).raise_for_status()
def check(h, p): return h.post("/user/check", json={"id": p["id"]}).json()

def test_production_and_unknown_hosts_are_refused():
    for url in ("https://api.tbcbank.ge", "https://API.TBCBANK.GE./v1", "https://openbanking.tbcbank.ge", "https://evil.example", "http://test-api.tbcbank.ge"):
        with pytest.raises(tbc.TBCError): tbc.sandbox_base(url)
    assert tbc.sandbox_base("https://test-api.tbcbank.ge/") == "https://test-api.tbcbank.ge"

def test_rates_reach_user_and_agent(env):
    h, s = env
    assert h.get("/user/tbc").json()["rates"]["rates"]["USD"] == {"buy": "2.68", "sell": "2.72"}
    r = httpx.get(c.url("wallet") + "/agent/rates", headers={"x-agent-token": s["agent_token"]}, trust_env=False).json()
    assert r["available"] and r["base"] == "GEL"

def test_checkout_pay_verify_order_refund(env):
    h, s = env
    h.post("/user/rail", json={"rail": "tbc_checkout"}).raise_for_status()
    p = t.pay(s, t.cart("mtasport", "MS-RUN-2"))
    assert p["status"] == "awaiting_bank" and "redirect_url" not in p          # the agent never gets the payment link
    httpx.post(c.url("wallet") + "/callbacks/tbc", json={"PaymentId": "forged"}, trust_env=False)
    assert check(h, p)["status"] == "awaiting_bank"                              # a callback body alone changes nothing
    bank(payment={"status": "Succeeded"}, expire=True)                           # and one expired token on the way
    done = check(h, p)
    assert done["status"] == "captured" and done["order_id"]
    h.post("/user/deliver", json={"order_id": done["order_id"], "scenario": "lost"}).raise_for_status()
    claim = httpx.post(c.url("wallet") + "/agent/claim", json={"order_id": done["order_id"], "reason": "lost", "explanation": "x", "confidence": 1},
                       headers={"x-agent-token": s["agent_token"]}, timeout=30, trust_env=False).json()
    assert claim["status"] == "auto_refunded"

def test_checkout_wrong_amount_failure_and_kill_switch(env):
    h, s = env
    h.post("/user/rail", json={"rail": "tbc_checkout"}).raise_for_status()
    p = t.pay(s, t.cart("mtasport", "MS-RUN-2"))
    bank(payment={"status": "Succeeded", "amount": 1})
    assert check(h, p)["status"] == "unknown" and not check(h, p)["order_id"]
    p2 = t.pay(s, t.cart("ezomarket", "EZ-COF-1"))
    bank(payment={"status": "Failed"})
    assert check(h, p2)["status"] == "declined"
    p3 = t.pay(s, t.cart("ezomarket", "EZ-COF-2"))
    h.post("/user/kill", json={})
    bank(payment={"status": "Succeeded", "amount": 52.0})
    assert check(h, p3)["status"] == "refunded"

def test_installment_is_user_only_and_ships_only_after_disbursement(env):
    h, s = env
    p = t.pay(s, t.cart("gadgetebi", "GE-HP-1"))
    assert p["status"] == "awaiting_approval"
    assert httpx.post(c.url("wallet") + "/user/installment", json={"id": p["id"]}, headers={"x-agent-token": s["agent_token"]}, trust_env=False).status_code == 401
    code = h.post("/user/sms_code", json={"id": p["id"]}).json()["code"]          # simulated SMS step
    assert h.post("/user/installment", json={"id": p["id"], "sms_code": code}).json()["status"] == "awaiting_bank"
    assert h.post("/user/installment/decide", json={"id": p["id"], "confirm": True}).status_code == 400   # customer not done yet
    bank(installment=5)
    waiting = check(h, p)
    assert waiting["needs_decision"] and not waiting["order_id"]
    done = h.post("/user/installment/decide", json={"id": p["id"], "confirm": True}).json()
    assert done["status"] == "captured" and done["order_id"]

def test_unsigned_request_to_shop_is_rejected(env):
    r = httpx.post(c.url("mtasport") + "/tbc", json={"action": "status", "cart_id": "x", "merchant": "mtasport", "at": c.now(), "sig": "AAAA"}, trust_env=False)
    assert r.status_code == 403
