"""TBC Bank API clients (server side only), following developers.tbcbank.ge and github.com/TBCBank/ai.

  Exchange Rates      GET  /v1/exchange-rates/commercial          (apikey header)
  Online Installment  POST /oauth/token, /v1/online-installments/...
  Checkout (TPay)     POST /v1/tpay/access-token, /v1/tpay/payments, GET {payId}, POST {payId}/cancel

All credentials come from the environment. Production hosts are refused: this project uses the test environment only.
Errors never contain response bodies, tokens or secrets.
"""
import os
import time
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

import httpx

PRODUCTION_HOSTS = {"api.tbcbank.ge", "openbanking.tbcbank.ge"}
SANDBOX_HOSTS = {"test-api.tbcbank.ge", "127.0.0.1", "localhost"}
LOCAL_HOSTS = {"127.0.0.1", "localhost"}
TIMEOUT = 15


class TBCError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def sandbox_base(url: str) -> str:
    """The base URL without a trailing slash, or TBCError when it is not a known sandbox host."""
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower().rstrip(".")
    extra = {h.strip().lower() for h in os.environ.get("TBC_SANDBOX_HOSTS", "").split(",") if h.strip()}
    if host in PRODUCTION_HOSTS:
        raise TBCError(f"REFUSED: {host} is TBC production")
    if host not in SANDBOX_HOSTS | extra:
        raise TBCError(f"REFUSED: {host or url!r} is not a known sandbox host "
                       "(set TBC_SANDBOX_HOSTS if TBC or the organisers gave you one)")
    if parsed.scheme != "https" and host not in LOCAL_HOSTS:
        raise TBCError("REFUSED: https required")
    return url.rstrip("/")


def gel_number(tetri: int) -> float:
    return float(Decimal(tetri) / 100)


def _env(*names) -> list[str | None]:
    return [(os.environ.get(n) or "").strip() or None for n in names]


class _Client:
    def __init__(self, base):
        self.base = sandbox_base(base)

    async def send(self, method, path, **kw) -> httpx.Response:
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as http:
                return await http.request(method, self.base + path, **kw)
        except httpx.HTTPError as e:
            raise TBCError(f"TBC unreachable: {type(e).__name__}") from None

    @staticmethod
    def check(r: httpx.Response, *ok) -> httpx.Response:
        if r.status_code in ok:
            return r
        try:
            j = r.json()
            info = (j.get("systemCode") or j.get("code") or j.get("title") or "") if isinstance(j, dict) else ""
        except ValueError:
            info = ""
        raise TBCError(f"TBC answered {r.status_code} {info}".strip(), r.status_code)

    @staticmethod
    def json(r: httpx.Response) -> dict:
        try:
            j = r.json()
        except ValueError:
            raise TBCError("TBC answered with invalid JSON") from None
        if not isinstance(j, dict):
            raise TBCError("TBC answered with an unexpected shape")
        return j


class ExchangeRates(_Client):
    TTL = 120

    def __init__(self, base, api_key):
        super().__init__(base)
        self.key, self.cache = api_key, None

    @classmethod
    def from_env(cls):
        base, key = _env("TBC_EXCHANGE_RATES_BASE_URL", "TBC_EXCHANGE_RATES_API_KEY")
        return cls(base, key) if base and key else None

    async def commercial(self) -> dict:
        if self.cache and time.time() - self.cache["fetched_at"] < self.TTL:
            return self.cache
        try:
            r = self.check(await self.send("GET", "/commercial", params={"currency": "USD,EUR"},
                                           headers={"apikey": self.key, "accept": "application/json"}), 200)
            j = self.json(r)
            rows = j.get("commercialRatesList") or j.get("commercialRates") or []
            rates = {x["currency"]: {"buy": str(Decimal(str(x["buy"]))), "sell": str(Decimal(str(x["sell"])))} for x in rows}
        except (KeyError, TypeError, InvalidOperation):
            return self._stale_or_raise(TBCError("TBC rates have an unexpected shape"))
        except TBCError as e:
            return self._stale_or_raise(e)
        self.cache = {"base": "GEL", "fetched_at": time.time(), "rates": rates}
        return self.cache

    def _stale_or_raise(self, e):
        if self.cache:
            return self.cache | {"stale": True}
        raise e


class _OAuth(_Client):
    token = None

    async def fetch_token(self) -> str:
        raise NotImplementedError

    async def authed(self, method, path, **kw) -> httpx.Response:
        """Bearer call. On 401 get a new token and retry exactly once (the docs' expires_in units are ambiguous)."""
        extra = kw.pop("headers", {})
        for attempt in (1, 2):
            if not self.token:
                self.token = await self.fetch_token()
            r = await self.send(method, path, headers={**extra, "authorization": f"Bearer {self.token}"}, **kw)
            if r.status_code != 401 or attempt == 2:
                return r
            self.token = None

    def _token_from(self, r: httpx.Response) -> str:
        token = self.json(r).get("access_token")
        if not token:
            raise TBCError("TBC token response lacks access_token")
        return token


class Installments(_OAuth):
    ROOT = "/v1/online-installments/applications"
    FINAL_FAILED = {3, 4, 6, 7}
    PAID = 8
    MERCHANT_DECISION = 5

    def __init__(self, base, client_id, secret, merchant_key, campaign=None):
        super().__init__(base)
        self.auth, self.merchant_key, self.campaign = (client_id, secret), merchant_key, campaign

    @classmethod
    def from_env(cls):
        values = _env("TBC_API_BASE_URL", "TBC_INSTALLMENT_CLIENT_ID", "TBC_INSTALLMENT_CLIENT_SECRET", "TBC_INSTALLMENT_MERCHANT_KEY")
        return cls(*values, _env("TBC_INSTALLMENT_CAMPAIGN_ID")[0]) if all(values) else None

    async def fetch_token(self):
        r = await self.send("POST", "/oauth/token", auth=self.auth,
                            data={"grant_type": "client_credentials", "scope": "online_installments"})
        return self._token_from(self.check(r, 200))

    async def create(self, invoice_id, lines) -> dict:
        body = {
            "merchantKey": self.merchant_key, "invoiceId": invoice_id,
            "priceTotal": gel_number(sum(line["unit_price"] * line["qty"] for line in lines)),
            "products": [{"name": line["name"], "price": gel_number(line["unit_price"]), "quantity": line["qty"]} for line in lines],
        }
        if self.campaign:
            body["campaignId"] = self.campaign
        r = self.check(await self.authed("POST", self.ROOT, json=body), 201)
        session, location = self.json(r).get("sessionId"), r.headers.get("location")
        if not session or not location:
            raise TBCError("TBC response lacks sessionId or Location")
        return {"session_id": session, "redirect_url": location}

    async def status(self, session_id) -> int:
        # documented as a GET with a JSON body
        r = self.check(await self.authed("GET", f"{self.ROOT}/{session_id}/status", json={"merchantKey": self.merchant_key}), 200)
        try:
            return int(self.json(r)["statusId"])
        except (KeyError, TypeError, ValueError):
            raise TBCError("TBC status response lacks statusId") from None

    async def decide(self, session_id, confirm: bool):
        action = "confirm" if confirm else "cancel"
        self.check(await self.authed("POST", f"{self.ROOT}/{session_id}/{action}", json={"merchantKey": self.merchant_key}), 200)


class Checkout(_OAuth):
    def __init__(self, base, api_key, client_id, secret):
        super().__init__(base)
        self.key, self.client_id, self.secret = api_key, client_id, secret

    @classmethod
    def from_env(cls):
        """No default base URL on purpose: the public docs list only production for TPay."""
        values = _env("TBC_CHECKOUT_BASE_URL", "TBC_CHECKOUT_API_KEY", "TBC_CHECKOUT_CLIENT_ID", "TBC_CHECKOUT_CLIENT_SECRET")
        return cls(*values) if all(values) else None

    async def fetch_token(self):
        r = await self.send("POST", "/v1/tpay/access-token", headers={"apikey": self.key},
                            data={"client_id": self.client_id, "client_secret": self.secret})
        return self._token_from(self.check(r, 200))

    async def create(self, payment_ref, total, return_url) -> dict:
        body = {"amount": {"currency": "GEL", "total": gel_number(total)}, "returnurl": return_url,
                "merchantPaymentId": payment_ref, "language": "KA", "expirationMinutes": 12, "description": "Mandati sandbox"}
        j = self.json(self.check(await self.authed("POST", "/v1/tpay/payments", json=body, headers={"apikey": self.key}), 200, 201))
        link = next((x.get("uri") for x in j.get("links") or [] if isinstance(x, dict) and x.get("rel") == "approval_url"), None)
        if not j.get("payId") or not link:
            raise TBCError("TBC response lacks payId or approval_url")
        return {"pay_id": j["payId"], "redirect_url": link}

    async def details(self, pay_id) -> dict:
        return self.json(self.check(await self.authed("GET", f"/v1/tpay/payments/{pay_id}", headers={"apikey": self.key}), 200))

    async def cancel(self, pay_id, amount):
        r = await self.authed("POST", f"/v1/tpay/payments/{pay_id}/cancel", json={"amount": gel_number(amount)}, headers={"apikey": self.key})
        self.check(r, 200)
