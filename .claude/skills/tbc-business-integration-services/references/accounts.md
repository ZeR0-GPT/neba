# BIS – Accounts

Sources:
- https://developers.tbcbank.ge/docs/bis-accounts.md
- https://developers.tbcbank.ge/docs/bis-get-account-movements.md
- https://developers.tbcbank.ge/docs/bis-get-account-movement-by-id.md
- https://developers.tbcbank.ge/docs/bis-get-account-statement.md
- https://developers.tbcbank.ge/docs/bis-get-account-balance.md
- https://developers.tbcbank.ge/reference/bis-accounts-api-overview.md

Every call needs `Authorization: Bearer <token>` with the `bab_accounts` scope. In production, the integration needs the **View transaction history and statements** permission, which also covers balances.

## Get account movements

`GET /bab/v1/accounts/movements`

| Query parameter | Type | Notes |
| --- | --- | --- |
| `AccountNumber` | string | Account IBAN. If you send it, you must also send `AccountCurrencyCode` |
| `AccountCurrencyCode` | string | ISO currency |
| `PeriodFrom` | date-time | Only the date part is used |
| `PeriodTo` | date-time | Only the date part is used |
| `PageIndex` | integer | Starts at 0 |
| `PageSize` | integer | Up to **700** |

Valid filter combinations:

| Combination | Result |
| --- | --- |
| `PeriodFrom` + `PeriodTo` + paging | All accounts' movements for the period |
| `AccountNumber` + `AccountCurrencyCode` + `PeriodFrom` + `PeriodTo` + paging | One account and currency |
| `AccountNumber` without `AccountCurrencyCode` | ❌ validation error |

Response:

```json
{
  "transactions": [ /* Movement objects */ ],
  "pager": [ { "pageIndex": 0, "pageSize": 700 } ],
  "total": 1500
}
```

`pager` is an **array**. Loop through pages until `(PageIndex + 1) * PageSize >= total` or an empty `transactions` page comes back.

### Movement object (main fields)

| Field | Type | Notes |
| --- | --- | --- |
| `movementId` | string | Unique ID. The suffix `.1`/`.2` tells the debit and credit legs apart |
| `paymentId` | string/null | Set only for transfers created through the API Integration (null before Feb 2024) |
| `externalPaymentId` | string | Payment order ID from non-digital channels (POS, PAYBOX, ATM, cash) |
| `amount` | number | Use a decimal type |
| `currency` | string | ISO code |
| `purpose` | string | Description |
| `isDebit` | boolean | `true` means outgoing |
| `customerAccountInfo` | object | `accountName`, `accountIban` |
| `partnerAccountInfo` | object | `accountIban`, `bankCode`, `bankName`, `treasuryCode`, `partnerName`, `docTypeId`, `personalNumber`, `documentNumber`, `taxCode` |
| `documentDate`, `date` | date-time | |
| `exchangeRate` | string/null | For example `"1 EUR = 3.175 GEL"` |
| `additionalInformation`, `additionalDescription` | string/null | |
| `opCode` | string/null | Operation code |
| `intermediaryBankCode`, `intermediaryBankName` | string/null | |
| `statusCode` | integer | 0 Authorized, 1 Waiting for second authorization, 2 Waiting for authorization |
| `parentExternalPaymentId` | integer | Links a commission to its main transaction |
| `transactionReference`, `documentNumber` | string/null | |
| `chargeDetail` | string/null | `SHA` / `OUR` (SWIFT) |
| `taxpayerCode`, `taxpayerName` | string/null | |
| `transactionType` | integer | See below |

`transactionType` values: `1` own-account transfer, `5` currency conversion, `20` credit/income, `30` outgoing transfer or cash withdrawal, `31` utility/mobile/fine payment, `32` budget transfer, `33` other expense including commission.

`partnerAccountInfo.docTypeId` is an identity-document type code (for example `1` Georgian citizen ID, `2` Georgian passport, `3` foreign passport, and so on). See the full list in the source page. **`personalNumber` and `documentNumber` are personal data**, so mask or drop them in logs and analytics.

## Get account movement by ID

`GET /bab/v1/accounts/movements/{id}` returns `{ "transaction": { /* Movement */ } }`. The payload is wrapped in `transaction`.

## Get account statement

`GET /bab/v1/accounts/statements`. All four parameters are required: `AccountNumber`, `AccountCurrencyCode`, `PeriodFrom`, `PeriodTo`.

Response fields: `openingDate`, `openingBalance`, `closingDate`, `closingBalance`, `creditSum`, `debitSum`, `currency`, `accountNumber`.

## Get account balance

`GET /bab/v1/accounts/{iban}/balances/{currency}`

Response fields: `currentBalance`, `availableBalance`, `overdraftLimit` (null if there's no overdraft), `currency`.

> Treat `availableBalance` as the final spendable amount. **Don't compute it yourself** from `currentBalance + overdraftLimit`, because blocks and restrictions also affect it.

## Implementation notes

- Call from the server with `Authorization: Bearer <token>` and `Accept: application/json`; read `TBC_BIS_BASE_URL` from config.
- Page with `PageIndex` from 0 and `PageSize` ≤ 700. Stop when a page has no `transactions` or `(PageIndex + 1) × PageSize ≥ total`.
- When filtering by account, always send `AccountNumber` **and** `AccountCurrencyCode`.
- On a non-2xx response, branch on `code` from the problem JSON (see [setup-and-operations.md](setup-and-operations.md#errors)).

## Migrating from the SOAP GetAccountMovements service

Source: https://developers.tbcbank.ge/docs/bis-account-movements-soap-rest-map.md

This mapping covers **transaction history (Account Movements) only**. The REST equivalent is `GET /bab/v1/accounts/movements`.

| SOAP field | REST field |
| --- | --- |
| movementId | movementId |
| paymentId | paymentId |
| externalPaymentId | externalPaymentId |
| **debitCredit** | **isDebit** (boolean) |
| **valueDate** | **date** |
| **description** | **purpose** |
| **amount.amount** | **amount** |
| **amount.currency** | **currency** |
| **accountNumber** | **customerAccountInfo.accountIban** |
| **accountName** | **customerAccountInfo.accountName** |
| additionalInformation | additionalInformation |
| documentDate | documentDate |
| documentNumber | documentNumber |
| **partnerAccountNumber** | **partnerAccountInfo.accountIban** |
| **partnerName** | **partnerAccountInfo.partnerName** |
| **partnerTaxCode** | **partnerAccountInfo.taxCode** |
| **partnerBankCode** | **partnerAccountInfo.bankCode** |
| **partnerBank** | **partnerAccountInfo.bankName** |
| intermediaryBankCode | intermediaryBankCode |
| **intermediaryBank** | **intermediaryBankName** |
| chargeDetail | chargeDetail |
| taxpayerCode | taxpayerCode |
| taxpayerName | taxpayerName |
| **treasuryCode** | **partnerAccountInfo.treasuryCode** |
| **operationCode** | **opCode** |
| additionalDescription | additionalDescription |
| exchangeRate | exchangeRate |
| **partnerPersonalNumber** | **partnerAccountInfo.personalNumber** |
| **partnerDocumentType** | **partnerAccountInfo.docTypeId** |
| **partnerDocumentNumber** | **partnerAccountInfo.documentNumber** |
| parentExternalPaymentId | parentExternalPaymentId |
| statusCode | statusCode |
| transactionType | transactionType |

### Migration checklist

- [ ] Replace SOAP auth (username, password, OTP, digipass) with OAuth 2.0 client credentials (see [setup-and-operations.md](setup-and-operations.md#authentication))
- [ ] Replace XML parsing with JSON. Remember `pager` is an array and nullable fields can be `null`
- [ ] Convert `debitCredit` to the boolean `isDebit`
- [ ] Re-test paging with `PageSize` ≤ 700
- [ ] Map SOAP fault codes to REST `code` values (see [setup-and-operations.md](setup-and-operations.md#errors))
- [ ] Turn off the legacy credentials once the REST integration is live
