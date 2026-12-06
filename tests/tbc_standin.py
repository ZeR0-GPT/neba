"""TEST DOUBLE of the documented TBC endpoints. It checks our requests against the docs' shapes; it is not TBC."""
import base64, uuid
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

state = {"payments": {}, "apps": {}, "calls": [], "expire_token_once": False}
KEY = "standin-key"

def bad(code): return JSONResponse({"status": code, "systemCode": f"standin.{code}"}, status_code=code)

async def rates(r):
    if r.headers.get("apikey") != KEY: return bad(401)
    return JSONResponse({"base": "GEL", "commercialRatesList": [{"currency": "USD", "buy": 2.68, "sell": 2.72}, {"currency": "EUR", "buy": 3.1, "sell": 3.2}]})

async def oauth(r):
    form = await r.form()
    expected = "Basic " + base64.b64encode(f"{KEY}:s".encode()).decode()
    if r.headers.get("authorization") != expected or form["scope"] != "online_installments": return bad(401)
    return JSONResponse({"access_token": "tok", "token_type": "BearerToken"})

def authed(r):
    if state["expire_token_once"]: state["expire_token_once"] = False; return False
    return r.headers.get("authorization") == "Bearer tok"

async def create_app(r):
    b = await r.json()
    if not authed(r): return bad(401)
    if round(sum(p["price"] * p["quantity"] for p in b["products"]), 2) != b["priceTotal"] or b["merchantKey"] != "mk": return bad(400)
    sid = str(uuid.uuid4()); state["apps"][sid] = 0
    return JSONResponse({"sessionId": sid}, status_code=201, headers={"location": "http://127.0.0.1/standin-installment"})

async def app_status(r):
    if not authed(r): return bad(401)
    if (await r.json())["merchantKey"] != "mk": return bad(404)
    return JSONResponse({"statusId": state["apps"][r.path_params["sid"]]})

async def app_decide(r):
    if not authed(r): return bad(401)
    state["apps"][r.path_params["sid"]] = 8 if r.path_params["action"] == "confirm" else 7
    return JSONResponse({"id": None})

async def tpay_token(r):
    form = await r.form()
    if r.headers.get("apikey") != KEY or form["client_id"] != "cid" or form["client_secret"] != "s": return bad(400)
    return JSONResponse({"access_token": "tok", "token_type": "Bearer", "expires_in": "86400"})

async def tpay_create(r):
    if not authed(r) or r.headers.get("apikey") != KEY: return bad(401)
    b = await r.json(); pid = "tpay" + uuid.uuid4().hex[:10]
    assert b["amount"]["currency"] == "GEL" and len(b["description"]) <= 30 and b["returnurl"]
    state["payments"][pid] = {"payId": pid, "status": "Created", "currency": "GEL", "amount": b["amount"]["total"]}
    return JSONResponse({"payId": pid, "status": "Created", "links": [{"uri": "http://127.0.0.1/standin-pay", "method": "REDIRECT", "rel": "approval_url"}]})

async def tpay_get(r):
    return JSONResponse(state["payments"][r.path_params["pid"]]) if authed(r) else bad(401)

async def tpay_cancel(r):
    if not authed(r): return bad(401)
    p = state["payments"][r.path_params["pid"]]; assert (await r.json())["amount"] == p["amount"]
    p["status"] = "Returned"; return Response(status_code=200)

async def control(r):        # the test plays the customer / the bank
    b = await r.json()
    for p in state["payments"].values(): p.update(b.get("payment", {}))
    if "installment" in b:
        for k in state["apps"]: state["apps"][k] = b["installment"]
    state["expire_token_once"] = b.get("expire", False)
    return JSONResponse({})

app = Starlette(routes=[
    Route("/v1/exchange-rates/commercial", rates), Route("/oauth/token", oauth, methods=["POST"]),
    Route("/v1/online-installments/applications", create_app, methods=["POST"]),
    Route("/v1/online-installments/applications/{sid}/status", app_status),
    Route("/v1/online-installments/applications/{sid}/{action}", app_decide, methods=["POST"]),
    Route("/v1/tpay/access-token", tpay_token, methods=["POST"]), Route("/v1/tpay/payments", tpay_create, methods=["POST"]),
    Route("/v1/tpay/payments/{pid}", tpay_get), Route("/v1/tpay/payments/{pid}/cancel", tpay_cancel, methods=["POST"]),
    Route("/_control", control, methods=["POST"])])
