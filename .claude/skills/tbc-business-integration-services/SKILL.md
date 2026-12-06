---
name: tbc-business-integration-services
description: >-
  Build ERP or treasury integrations with TBC Bank Business
  Integration Services (BIS). USE FOR: OAuth client-credentials tokens,
  account movements, statements, balances, single or batch transfers, transfer
  status, BIS errors, sandbox tests, SOAP migration. DO NOT USE FOR: personal
  or retail banking, card acquiring, other banks' APIs, exchange rates,
  installment loans. FOR SINGLE OPERATIONS: call one endpoint with a bearer
  token.
---

# TBC Bank – Business Integration Services (BIS)

Server-side REST APIs for business account data and transfer import.

## Workflow

1. Get a token (`POST /oauth/token`, Basic auth) with only needed scopes; cache it, refresh once on `401` ([setup-and-operations.md](references/setup-and-operations.md)).
2. Read `/bab/v1/accounts/...`, paging movements with `PageSize` ≤ 700 ([accounts.md](references/accounts.md)).
3. Save a unique `transferExternalId` / `batchTransferExternalId` **before** `POST /bab/v1/transfers/...` ([transfers.md](references/transfers.md)).
4. Handle every `succeeded[]` and `failed[]` item of the `207`, then poll status until terminal.

## Rules

- Server-side only. Load `TBC_BIS_CLIENT_ID`, `TBC_BIS_CLIENT_SECRET`, `TBC_BIS_BASE_URL` from env or a vault; use placeholders like `<CLIENT_SECRET>`.
- After a timeout, look a transfer up by external ID; never resend blindly.
- Creating a transfer isn't executing it; Internet Banking signing rules apply.
- Don't log tokens, IBANs, or personal data. Use decimals. Check the docs instead of guessing.

## Examples

- "Import bank statements into our ERP" → paged movements per account and currency.
- "Pay 300 salaries" → one batch, then poll batch status.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `401` | Refresh the token once; check scopes |
| `403 NOT_AUTHORIZED` | Linked user lacks the permission |
| `DUPLICATED_SINGLE_TRANSFER_REQUEST` | Look up the existing `transferId` |
| Odd sandbox data | Send the exact documented test requests |
