# Exchange Rates – API details

Sources:
- https://developers.tbcbank.ge/docs/exchangerates-get-commercial-rates.md
- https://developers.tbcbank.ge/docs/exchangerates-convert-with-commercial-rates.md
- https://developers.tbcbank.ge/docs/exchangerates-get-official-rates.md
- https://developers.tbcbank.ge/docs/exchangerates-convert-with-official-rates.md
- https://developers.tbcbank.ge/reference/exchangerates-get-commercial-rates-api.md
- https://developers.tbcbank.ge/docs/error-code-description.md
- https://developers.tbcbank.ge/docs/exchangerates-overview.md
- https://developers.tbcbank.ge/reference/exchangerates-api-overview.md
- Full docs index: https://developers.tbcbank.ge/llms.txt (add `.md` to any docs URL for Markdown)

## Environments and authentication

| Environment | `{BASE}` |
| --- | --- |
| Test | `https://test-api.tbcbank.ge/v1/exchange-rates` |
| Production | `https://api.tbcbank.ge/v1/exchange-rates` |

Header on every request: `apikey: <YOUR_API_KEY>`. The key is the developer app **Key** from https://developers.tbcbank.ge (create an app and add the Exchange Rates product). There's no OAuth token. The docs label the authorization type "None", but the `apikey` **is still a credential**: keep it on the server.

## Endpoints

| Purpose | Method + path | Query parameters |
| --- | --- | --- |
| Commercial rates list | `GET /commercial` | `currency` (optional, comma-separated ISO codes, for example `USD,EUR`) |
| Convert with commercial rates | `GET /commercial/convert` | `amount`, `from`, `to` (all required) |
| Official NBG rates list | `GET /nbg` | `currency` (optional), `date` (optional, `YYYY-MM-DD`) |
| Convert with official rates | `GET /nbg/convert` | `amount`, `from`, `to` (all required) |

## Choosing the right rate

| Use case | Endpoint |
| --- | --- |
| Show a shop's prices in USD/EUR the way TBC would convert them | `/commercial/convert` or `/commercial` (`buy`/`sell`) |
| Accounting, tax, or reporting at the official rate | `/nbg` (with `date` for historical) |
| Convert at the official rate | `/nbg/convert` |

With commercial rates, `buy` is the rate at which **the bank buys** the foreign currency (the customer sells it) and `sell` is the rate at which **the bank sells** it (the customer buys it).

## Caching

Rates don't change on every request. Cache commercial rates for a short TTL (for example 1–5 minutes). Cache NBG rates per `date`; historical dates never change, so cache them indefinitely. Retry `5xx` with backoff, and fall back to the last cached value with its timestamp shown.

## GET /commercial

TBC commercial rates for GEL. If you leave out `currency`, you get every available currency.

```http
GET {BASE}/commercial?currency=USD,EUR
apikey: <YOUR_API_KEY>
```

```json
{
  "base": "GEL",
  "commercialRatesList": [
    { "currency": "EUR", "buy": 3.6180, "sell": 3.7460 },
    { "currency": "USD", "buy": 3.0800, "sell": 3.1560 }
  ]
}
```

> The guide's field table calls the list `commercialRates`, but the sample and OpenAPI schema use **`commercialRatesList`**. Read `commercialRatesList` and fall back to `commercialRates`.

## GET /commercial/convert

```http
GET {BASE}/commercial/convert?amount=10&from=USD&to=GEL
apikey: <YOUR_API_KEY>
```

```json
{ "from": "USD", "to": "GEL", "amount": 10, "value": 31.5 }
```

## GET /nbg

Official National Bank of Georgia rates. Use `date=YYYY-MM-DD` for a historical day (one guide sample shows `DD/MM/YYYY`, but the parameter table says `YYYY-MM-DD`, so use that).

```http
GET {BASE}/nbg?currency=USD,EUR&date=2026-01-15
apikey: <YOUR_API_KEY>
```

The response is a **top-level array**:

```json
[
  { "currency": "EUR", "value": 3.2515 },
  { "currency": "USD", "value": 2.9770 }
]
```

## GET /nbg/convert

Same parameters and response shape as `/commercial/convert`, but at the official rate.

## Errors

Errors come back as problem JSON:

```json
{
  "type": "https://developers.tbcbank.ge/error-reference#type-401",
  "title": "Invalid Api Key",
  "status": 401,
  "detail": "Please make sure api key is valid",
  "systemCode": "System code for problem is exchange-rates.401.001",
  "code": ""
}
```

| HTTP | Typical cause | Action |
| --- | --- | --- |
| 400 | Invalid input parameter | Fix the query. Don't retry |
| 401 | Missing or invalid `apikey`, or the product isn't enabled for the app | Check the app setup. Don't retry |
| 404 | Wrong path or base URL | Check `{BASE}` includes `/v1/exchange-rates` |
| 500 | Invalid currency code (for example `AAA`) **or** a server fault | Validate ISO codes first. Retry only for real 5xx faults |

Log `status` and `systemCode`. Never log the `apikey`.

## Implementation notes

- Run on the server. Read the key and `{BASE}` from config (`TBC_EXCHANGE_RATES_API_KEY`, `TBC_EXCHANGE_RATES_BASE_URL`) and fail at startup if either is missing; don't default to an environment.
- Send `apikey` and `Accept: application/json` with a timeout (for example 10 s). Uppercase currency codes.
- Cache by path + sorted query: commercial for 1–5 minutes, NBG with a `date` indefinitely, latest NBG for a few minutes.
- Read `commercialRatesList`, falling back to `commercialRates`. `/nbg` returns a top-level array.
- Parse rates into a decimal type from their text form (for example Python `Decimal(str(x))`), never binary float.

## Quick test-environment check

```bash
curl "https://test-api.tbcbank.ge/v1/exchange-rates/commercial?currency=USD,EUR" \
  -sS --fail-with-body -H @tbc-rates-key.txt
```

`tbc-rates-key.txt` holds `apikey: <YOUR_API_KEY>`. Keep it git-ignored and readable only by you, so the key never appears on the command line or in shell history. Needs version 7.76 or later.

## Showing rates in a browser

```text
Browser ──GET /api/rates──▶ Your backend (adds apikey, caches) ──▶ TBC Exchange Rates API
```

Return only the numbers you need (currency, buy/sell/value, fetchedAt), never the key.
