# Online Installment – setup, authentication, errors, and going live

Sources:
- https://developers.tbcbank.ge/docs/installment-overview.md
- https://developers.tbcbank.ge/docs/installment-get-access-token.md
- https://developers.tbcbank.ge/docs/installment-registering-merchant-account.md
- https://developers.tbcbank.ge/docs/installment-getting-merchant-credentials.md
- https://developers.tbcbank.ge/docs/installment-testing-with-postman.md
- https://developers.tbcbank.ge/docs/installment-go-live.md
- https://developers.tbcbank.ge/docs/error-code-description.md
- Full docs index: https://developers.tbcbank.ge/llms.txt (add `.md` to any docs URL for Markdown)

## Environments

| Environment | `{BASE_URL}` |
| --- | --- |
| Test | `https://test-api.tbcbank.ge` |
| Production | `https://api.tbcbank.ge` |

Resource paths are relative to `{BASE_URL}/v1/online-installments`.

## Credentials

| Value | What it is | Where it comes from |
| --- | --- | --- |
| API Key + Secret | OAuth client credentials | Developer portal app (https://developers.tbcbank.ge) |
| `merchantKey` | Merchant ID in the installment module (required in most request bodies) | Test value: docs page *Test merchantKey and campaignId*. Production value: from TBC at go-live |
| `campaignId` | Installment campaign (optional) | Same as `merchantKey` |

Load them from env vars or a secret manager, for example `TBC_INSTALLMENT_CLIENT_ID`, `TBC_INSTALLMENT_CLIENT_SECRET`, `TBC_INSTALLMENT_MERCHANT_KEY`, `TBC_INSTALLMENT_CAMPAIGN_ID`, and `TBC_API_BASE_URL`. Don't copy test merchant credentials into source code or this repo.

## Authentication

OAuth 2.0 **Client Credentials** flow. The developer app Key is the `client_id` and the Secret is the `client_secret`. Send both in an HTTP Basic header.

```http
POST {BASE_URL}/oauth/token
Authorization: Basic base64(<API_KEY>:<API_SECRET>)
Content-Type: application/x-www-form-urlencoded

grant_type=client_credentials&scope=online_installments
```

Response fields: `access_token`, `token_type` (the docs show `BearerToken`), `scope`, `issued_at`, `expires_in`.

Send the token on every installment call as `Authorization: Bearer <access_token>`.

> ⚠️ The docs describe `expires_in` as milliseconds, but the example value (`7775999`) looks like seconds (about 90 days). Don't rely on the unit. Cache the token, refresh it on the first `401`, and retry once.

Keep the configuration values in user secrets, environment variables, or a vault, never in config files checked into git.

### Quick sandbox check

```bash
curl https://test-api.tbcbank.ge/oauth/token -sS --fail-with-body --config tbc-basic.curlrc \
  -d grant_type=client_credentials -d scope=online_installments

curl https://test-api.tbcbank.ge/v1/online-installments/applications/<SESSION_ID>/status \
  -sS --fail-with-body -X GET -H @tbc-bearer.txt -H "Content-Type: application/json" \
  --data @status-body.json
```

`tbc-basic.curlrc` holds `user = "<API_KEY>:<API_SECRET>"`, `tbc-bearer.txt` holds `Authorization: Bearer <ACCESS_TOKEN>`, and `status-body.json` holds `{ "merchantKey": "<MERCHANT_KEY>" }`. Keep them git-ignored and readable only by you, so secrets never appear on the command line or in shell history. Use test credentials only. Needs version 7.76 or later. The status call is a **GET with a JSON body**, hence `-X GET --data`.

## Onboarding steps

1. Register as a merchant through the registration form on https://tbcganvadeba.ge. A TBC representative follows up.
2. Create a developer account and app on https://developers.tbcbank.ge to get the API Key and Secret.
3. Get the **test** `merchantKey` and `campaignId` from the docs page *Test merchantKey and campaignId* (installment-getting-merchant-credentials). These work **only in the test environment**. Keep them in local or CI config, **not in source code**.
4. Integrate and test against `https://test-api.tbcbank.ge`. TBC offers a Postman collection: download it from the developer portal (see the testing page) and enter your own credentials in the Postman *environment*. Never commit that environment file.
5. After testing, TBC asks for one **completed** and one **cancelled** test `sessionId`, sent to the installment team email given on the testing page.
6. Go live: ask the installment team (contact on the Go LIVE page) for the **production** `merchantKey` and `campaignId`. TBC also asks for the company logo, company email, and the final handover method.

## Error format

Errors come back as problem JSON: `type`, `title`, `status`, `detail`, `systemCode`, `code`. Log `status` and `systemCode`, and give `systemCode` to TBC support. Some endpoints use a different error shape (`code`, `userMessage`, `systemMessage`, `info`), so parse both.

## Known errors

| HTTP | Message | Cause / fix |
| --- | --- | --- |
| 400 | FullPriceInCoins is missing | `priceTotal` wasn't sent |
| 400 | FullPriceInCoins is invalid. Value must be greater than zero. | `priceTotal` ≤ 0 |
| 400 | Product(s) was not specified | `products` empty or missing |
| 400 | Product price is missing | A product has no `price` |
| 400 | Product quantity is missing / invalid (must be 1 or more) | Fix `quantity` |
| 400 | Product price and full prices does not match. | `priceTotal` ≠ Σ(price × quantity). Check rounding |
| 400 | Invalid SynchronizationRequestId parameter value | Wrong ID passed to sync |
| 401 | Active installment with sessionId not exists | Wrong, expired, or already final `sessionId` |
| 401 | Cannot confirm installment. Expired confirmation date. | Confirmed too late. Check status 10/3 |
| 401 | (token) | Token expired or invalid. Refresh and retry once |
| 404 | Merchant was not found | Wrong `merchantKey` for this environment |
| 404 | Merchant is deactivated | Contact TBC |

## Test checklist

- [ ] Create → redirect → customer completes → status 5 → confirm → status 8/9
- [ ] Create → cancel → status 7
- [ ] Rounding: several products with 2-decimal prices add up exactly to `priceTotal`
- [ ] Token expiry: a forced 401 refreshes once and retries
- [ ] Status-changes worker: idempotent save, sync only after commit
- [ ] QR flow: `qrCode` shows as a scannable image
- [ ] No `merchantKey`, secret, or token in front-end bundles, logs, or git history
