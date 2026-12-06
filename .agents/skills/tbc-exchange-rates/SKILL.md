---
name: tbc-exchange-rates
description: >-
  Build server-side integrations with the TBC Bank Exchange Rates API (GEL
  commercial and official NBG rates). USE FOR: fetch GEL rates, convert
  amounts, historical NBG rates, multi-currency prices, review rate clients.
  DO NOT USE FOR: non-TBC rate APIs, generic currency math, BIS transfers,
  installment loans. FOR SINGLE OPERATIONS: call one endpoint with an apikey
  header.
---

# TBC Bank – Exchange Rates

Read-only TBC commercial and NBG rates against GEL. Read [references/api.md](references/api.md) before writing code.

## Workflow

1. Pick the rate: TBC commercial (`/commercial*`) for customer prices, NBG (`/nbg*`) for accounting or historical dates.
2. Call from the **server** with an `apikey` header. Load key and base URL from config (`TBC_EXCHANGE_RATES_API_KEY`, `TBC_EXCHANGE_RATES_BASE_URL`).
3. Cache results: commercial for minutes, NBG per `date`.
4. Send the browser only currency, rate, and fetch time.

## Rules

- Never expose the `apikey` in front-end code, apps, or repos. Never copy sample keys from the docs; use `<YOUR_API_KEY>`.
- Send uppercase ISO 4217 codes and a positive `amount`.
- Use decimals for money; label the rate used. Don't guess fields: check the docs.

## Examples

- "Prices in USD and EUR" → backend calls `/commercial?currency=USD,EUR`, cached 2 minutes.
- "100 USD to GEL, official rate" → `GET /nbg/convert?amount=100&from=USD&to=GEL`.
- "NBG EUR rate on 2026-01-15" → `GET /nbg?currency=EUR&date=2026-01-15`, cached forever.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `401 Invalid Api Key` | Check the key and the app's Exchange Rates product |
| `404` | Base URL must include `/v1/exchange-rates` |
| `500 Invalid currency code` | Validate ISO codes first; don't retry |
| Empty commercial list | Read `commercialRatesList`, fall back to `commercialRates` |
