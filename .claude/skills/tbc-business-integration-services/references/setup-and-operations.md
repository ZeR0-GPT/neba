# BIS – setup, authentication, errors, testing, and going live

Sources:
- https://developers.tbcbank.ge/docs/bis-overview.md
- https://developers.tbcbank.ge/docs/bis-authentication.md
- https://developers.tbcbank.ge/docs/bis-errors.md
- https://developers.tbcbank.ge/docs/bis-test-environment.md
- https://developers.tbcbank.ge/docs/bis-test-scenarios-accounts.md
- https://developers.tbcbank.ge/docs/bis-test-scenarios-transfers.md
- https://developers.tbcbank.ge/docs/bis-production-environment.md
- Full docs index: https://developers.tbcbank.ge/llms.txt (add `.md` to any docs URL for Markdown)

## Environments

| Environment | `{BASE_URL}` | Credentials from |
| --- | --- | --- |
| Test / Sandbox | `https://test-api.tbcbank.ge` | Developer portal app with **BIS - Accounts - Test** and/or **BIS - Transfers - Test** enabled: app **Key** = `client_id`, **Secret** = `client_secret` |
| Production | `https://api.tbcbank.ge` | Business Internet Banking → API Integration (see [Production](#production)) |

The token endpoint is `{BASE_URL}/oauth/token`. Test and production credentials differ and can't be swapped; keep the base URL in config.

## Data format notes

- JSON in UTF-8; text can contain Georgian. Missing values can be `null`.
- `exchangeRate`, when present, is a string such as `"1 EUR = 3.175 GEL"`.
- Dates are ISO 8601 (`2026-04-22T00:00:00`); only the date part of `PeriodFrom`/`PeriodTo` filters.
- Use a decimal type for amounts. For .NET, prefer the NuGet package `TBC.OpenAPI.SDK.BusinessIntegrationServices`.

## Authentication

OAuth 2.0 **Client Credentials**. Every BIS call needs `Authorization: Bearer <access_token>`.

```http
POST {BASE_URL}/oauth/token
Authorization: Basic base64(<CLIENT_ID>:<CLIENT_SECRET>)
Content-Type: application/x-www-form-urlencoded

grant_type=client_credentials&scope=bab_accounts%20bab_transfers
```

Scopes (space-separated, request only what you need): `bab_accounts` (history, statements, balances) and `bab_transfers` (transfer import, status, lookups).

Response: `access_token`, `token_type` (`Bearer`), `scope`, `issued_at` and `expires_in` (both in **seconds**, usually `3600`). Expiry = `issued_at + expires_in`; refresh about 60 s early, and on `401` refresh once and retry once.

Implementation notes:
- Cache one token per scope set in memory; use the current time when `issued_at` is missing.
- Send the client ID and secret as HTTP Basic auth, with a request timeout (for example 30 s).

### Quick sandbox check

```bash
curl https://test-api.tbcbank.ge/oauth/token -sS --fail-with-body --config tbc-basic.curlrc \
  -d grant_type=client_credentials -d scope=bab_accounts

curl "https://test-api.tbcbank.ge/bab/v1/accounts/movements?PeriodFrom=<FROM>&PeriodTo=<TO>&PageIndex=0&PageSize=700" \
  -sS --fail-with-body -H @tbc-bearer.txt
```

`tbc-basic.curlrc` holds `user = "<CLIENT_ID>:<CLIENT_SECRET>"` and `tbc-bearer.txt` holds `Authorization: Bearer <ACCESS_TOKEN>`. Keep both git-ignored and readable only by you, so secrets never appear on the command line or in shell history. Use sandbox credentials only. Needs version 7.76 or later.

Never put credentials in source code; never log the token or Basic header; never turn off TLS certificate validation.

## Errors

Errors are `application/problem+json` with `type`, `title`, `status`, `detail`, `code` (**branch on this**), `traceId` (give it to TBC support), `errors` (field-level validation, for example `{ "PageSize": ["..."] }`), and, for some 400s, `objectType`/`objectId`.

### Accounts

| HTTP | `code` | `title` | Meaning / action |
| --- | --- | --- | --- |
| 400 | `ValidationError` | `INCORRECT_INPUT_DATA` | Fix the parameters (see `errors`); don't retry |
| 400 | `DomainError` | `INVALID_ACCOUNT` | Account/currency not found or not available to this integration |
| 400 | `DomainError` | `USER_IS_DELETED` / `USER_IS_NOT_ACTIVE` / `USER_IS_BLOCKED` | Linked Internet Banking user is deleted, inactive, or blocked; fix or re-link it in Business Internet Banking |
| 403 | `ForbiddenError` | `NOT_AUTHORIZED` | User lacks the permission in Business Internet Banking |
| 500 | `SystemError` | `GENERAL_ERROR` | Retry with backoff; report `traceId` if it persists |

### Transfers

| HTTP | `code` | Meaning / action |
| --- | --- | --- |
| 400 | `ValidationError` / `VALIDATION_ERROR` / `DomainError` | Request, business, or domain validation failed. Fix it; don't retry |
| 400 | `DUPLICATED_SINGLE_TRANSFER_REQUEST` | Already received. Look up the `transferId` by external ID; **don't** resend |
| 400 | `ObjectNotFound` | Transfer, batch, or external ID not found |
| 401 | `Unauthorized` | Token missing, expired, invalid, or lacks the scope. Refresh once |
| 500 | `SystemError` / `ApplicationError` | Server-side. For **POST**, check by external ID before resending |

### Retry policy

| Situation | Retry? |
| --- | --- |
| 400 / 403 | No. Fix the request or permissions |
| 401 | New token, then retry **once** |
| 429 / 5xx on **GET** | Yes, exponential backoff with jitter |
| 5xx / timeout on **POST** transfers | Only after an external-ID lookup shows the transfer doesn't exist |

Log `status`, `code`, `title`, and `traceId` only: no bodies with IBANs, names, or tax codes, and never tokens.

## Testing and going live

### Sandbox

The sandbox is **mocked**: predefined data, no real money, and **only the exact documented requests** give defined results. This skill **deliberately doesn't copy** the test IBANs, IDs, and periods: fetch them from the scenario pages into test config (for example `tests/fixtures/tbc-sandbox.json` or CI variables), never production code.

- [Accounts scenarios](https://developers.tbcbank.ge/docs/bis-test-scenarios-accounts.md): movements (GEL/USD, paging, period only, none), a movement by ID (`.1`/`.2` debit/credit pairs), an empty result, `403`, `500`, `400 USER_IS_NOT_ACTIVE` (separate test credentials: load from your test secret store), statements, and balances (standard, overdraft, blocked funds).
- [Transfers scenarios](https://developers.tbcbank.ge/docs/bis-test-scenarios-transfers.md): each `transferType`, multiple single orders, a batch, single and batch status, and recovery by external ID.

Test checklist:
- [ ] Token: valid, wrong secret (401), missing scope
- [ ] Movements: paging to the end (`total` stays constant, last page empty), empty result, account without currency (validation error)
- [ ] Balances: all three states, using `availableBalance` as returned
- [ ] Transfers: every type, mixed valid/invalid orders (207 with both lists), duplicate external ID, batch then status
- [ ] Lost response: timeout after POST, recovered by external ID without a duplicate
- [ ] 403, 500, and inactive user each map to a clear user message

### Production

1. A company admin opens **Business Internet Banking → API Integration** (https://tbconline.ge/business/).
2. Creates the integration: a name, an active Internet Banking user to link, and the permissions (*View transaction history and statements* and/or *Initiate transactions*). That user must also hold the matching permissions in Internet Banking.
3. Agrees to the terms and confirms with SMS. The `client_id` and `client_secret` are shown; store them in a secret manager right away (only the linked user can view them later).
4. Set `TBC_BIS_BASE_URL` to `https://api.tbcbank.ge` with the production credentials.

Before go-live: no sandbox values left in production config, alerts on 401/403/5xx rates with `traceId` captured, and secrets rotatable without a redeploy.
