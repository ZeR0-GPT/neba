"""Simulated order tracking."""
import time
import httpx
from test_e2e import cart, pay, c, env      # noqa: F401  (env is a fixture)
from mandati.merchant import journey

def test_stages_advance_with_time():
    assert [e["status"] for e in journey(100, 20, 100)] == ["confirmed"]
    assert [e["status"] for e in journey(100, 20, 145)] == ["confirmed", "packed", "shipped"]
    assert journey(100, 20, 10_000)[-1]["status"] == "out_for_delivery"      # delivery itself is never automatic

def test_tracking_shows_progress_and_final_outcome(env):
    h, s = env
    first, second = pay(s, cart("mtasport", "MS-RUN-2")), pay(s, cart("ezomarket", "EZ-COF-1"))
    rows = h.get("/user/orders").json()["orders"]
    assert [r["order_id"] for r in rows] == [second["order_id"], first["order_id"]]
    assert rows[0]["tracking"]["status"] == "confirmed" and rows[0]["tracking"]["simulated"]
    h.post("/user/deliver", json={"order_id": first["order_id"], "scenario": "ok"}).raise_for_status()
    h.post("/user/deliver", json={"order_id": second["order_id"], "scenario": "lost"}).raise_for_status()
    lost, ok = [r["tracking"] for r in h.get("/user/orders").json()["orders"]]
    assert [e["status"] for e in ok["events"]] == ["confirmed", "packed", "shipped", "out_for_delivery", "delivered"]
    assert [e["status"] for e in lost["events"]] == ["confirmed", "packed", "shipped", "lost"]
    assert all(a["t"] <= b["t"] for a, b in zip(ok["events"], ok["events"][1:]))

def test_tracking_is_limited(env):
    h, s = env
    p = pay(s, cart("mtasport", "MS-RUN-2"))
    assert httpx.get(c.url("wallet") + "/user/orders", headers={"x-agent-token": s["agent_token"]}, trust_env=False).status_code == 401
    public = httpx.get(f"{c.url('mtasport')}/orders/{p['order_id']}/tracking", trust_env=False).json()
    assert "address" not in public and "items" not in public
