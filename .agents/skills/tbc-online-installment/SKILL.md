---
name: tbc-online-installment
description: >-
  Build merchant checkout integrations with TBC Bank Online Installment (TBC
  განვადება). USE FOR: create redirect or QR installment applications, confirm
  or cancel, track statusId 0-13, sync status changes, test and go live. DO
  NOT USE FOR: card or e-commerce acquiring, other lenders' BNPL, BIS
  transfers, exchange rates. FOR SINGLE OPERATIONS: call one endpoint with a
  bearer token.
---

# TBC Bank – Online Installment

The merchant starts a TBC installment application; the customer finishes it on a TBC page or via QR; the merchant confirms or cancels. Paths are relative to `{BASE_URL}/v1/online-installments`.

## Workflow

1. Get a token with `scope=online_installments` ([setup-and-go-live.md](references/setup-and-go-live.md)).
2. `POST /applications`, save `sessionId`, redirect to `Location` (QR: show `qrCode`) ([applications.md](references/applications.md)).
3. Poll `status-changes`, then acknowledge with `status-changes-sync` ([statuses.md](references/statuses.md)).
4. Status **5** → confirm the same day or cancel. Ship only at **8**.

## Rules

- Server-side only: token, secret, and `merchantKey` come from env vars or a vault, never the browser. Use placeholders like `<MERCHANT_KEY>`.
- `priceTotal` = Σ(`price` × `quantity`) in GEL with decimal math.
- Trust the API status, not the browser return.
- Status calls are GET **with a JSON body**; use a client that allows it.
- Never log secrets. Check the docs instead of guessing.

## Examples

- "Add TBC installment to checkout" → create, 302 to `Location`, background status worker.
- "Status 10?" → missed same-day confirm; wait for the customer to re-accept.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `400` prices don't match | Recompute `priceTotal` with decimal rounding |
| `401 Active installment ... not exists` | Wrong, expired, or final `sessionId` |
| `404 Merchant was not found` | `merchantKey` is from the other environment |
