# BIS – Transfers

Sources:
- https://developers.tbcbank.ge/docs/bis-transfers.md
- https://developers.tbcbank.ge/docs/bis-import-single-transfer.md
- https://developers.tbcbank.ge/docs/bis-import-batch-transfers.md
- https://developers.tbcbank.ge/docs/bis-get-transfer-status.md
- https://developers.tbcbank.ge/docs/bis-get-single-transfer-id.md
- https://developers.tbcbank.ge/docs/bis-get-batch-transfer-id.md
- https://developers.tbcbank.ge/reference/bis-transfers-api-overview.md

Every call needs `Authorization: Bearer <token>` with the `bab_transfers` scope. In production, the integration needs the **Initiate transactions** permission.

> The API **creates** a transfer order. Whether it's **executed** depends on the signing, authorization, and confirmation rules set up in Business Internet Banking.

## Transfer types (`transferType`)

| Value | Meaning |
| --- | --- |
| `TransferToOwnAccount` | Between the client's own accounts |
| `TransferWithinBank` | To another TBC Bank account |
| `TransferToOtherBankNationalCurrency` | To another bank in GEL |
| `TransferToOtherBankForeignCurrency` | To another bank in a foreign currency |
| `TreasuryTransfer` | Treasury (budget) payment. Add `taxpayerCode`/`taxpayerName` to pay on behalf of a third person |

Field requirements by type:

| Field | Own | Within bank | Other bank GEL | Other bank FX | Treasury |
| --- | --- | --- | --- | --- | --- |
| `creditAccount` | ✔ | ✔ | ✔ | ✔ | not used |
| `description` (≤140) | ✔ | ✔ | ✔ | ✔ | ✔ |
| `beneficiaryName` | – | ✔ | ✔ | ✔ | – |
| `beneficiaryAddress` | – | – | – | ✔ | – |
| `beneficiaryBankCode` | – | – | – | ✔ | – |
| `chargeDetails` (`SHA`/`OUR`) | – | – | – | ✔ | – |
| `treasuryCode` (9 digits) | – | – | – | – | ✔ |
| `taxpayerCode`, `taxpayerName` | – | – | – | – | for a third person |

Shared objects:
- `AccountIdentification`: `{ "accountNumber": "<IBAN>", "accountCurrencyCode": "GEL" }`
- `Money`: `{ "amount": 10.00, "currency": "GEL" }`. `amount` must be greater than 0.

Optional fields: `transferExternalId`, `documentNumber` (integer), `position` (integer), `additionalDescription` (≤210), `beneficiaryTaxCode`, `beneficiaryBankName`, `intermediaryBankCode`, `intermediaryBankName`.

`beneficiaryTaxCode`: if you fill it in, the bank checks it against the beneficiary account holder. On a mismatch, the order ends up with the *Errors* status in Internet Banking. If you leave it empty, there's no check.

## Import single transfers

`POST /bab/v1/transfers/single`

```json
{
  "singleTransferOrders": [
    {
      "transferType": "TransferWithinBank",
      "transferExternalId": "<UNIQUE_ID_FROM_YOUR_SYSTEM>",
      "position": 1,
      "debitAccount":  { "accountNumber": "<DEBIT_IBAN>",  "accountCurrencyCode": "GEL" },
      "creditAccount": { "accountNumber": "<CREDIT_IBAN>", "accountCurrencyCode": "GEL" },
      "amount": { "amount": 125.50, "currency": "GEL" },
      "description": "Invoice <INVOICE_NO>",
      "beneficiaryName": "<BENEFICIARY_NAME>"
    }
  ]
}
```

Rules:
- `singleTransferOrders` can't be empty. **Maximum 10** per request.
- `transferExternalId` must be unique within the request. Reusing one that the bank already has returns `DUPLICATED_SINGLE_TRANSFER_REQUEST`.
- If any order has `position`, all orders need one. Positions must be unique and greater than 0.
- `TreasuryTransfer` must be in GEL with a 9-digit `treasuryCode`.

Response: **`207 Multi-Status`**. Valid orders go through and invalid ones are rejected individually.

```json
{
  "succeeded": [ { "position": 1, "transferId": 0 } ],
  "failed":    [ { "position": 2, "errors": ["'Amount' must not be empty."] } ]
}
```

> ⚠️ **Inconsistent docs.** The guide's field table says `succeed`, while the examples and OpenAPI say `succeeded`. The guide and sandbox examples name the ID `transferId`, but the OpenAPI schema says `id`. Parse defensively: `list = body.succeeded ?? body.succeed ?? []` and `id = item.transferId ?? item.id`.

## Import a batch

`POST /bab/v1/transfers/batch`

```json
{
  "batchTransferExternalId": "<UNIQUE_BATCH_ID>",
  "batchName": "Payroll <PERIOD>",
  "debitAccount": { "accountNumber": "<DEBIT_IBAN>", "accountCurrencyCode": "GEL" },
  "transferOrders": [
    {
      "transferType": "TransferWithinBank",
      "position": 1,
      "amount": { "amount": 100.00, "currency": "GEL" },
      "description": "Salary <PERIOD>",
      "beneficiaryName": "<BENEFICIARY_NAME>",
      "creditAccount": { "accountNumber": "<CREDIT_IBAN>", "accountCurrencyCode": "GEL" }
    }
  ]
}
```

Rules: one batch per request, **maximum 1000** `transferOrders`, and one shared `debitAccount` at the top level. The `position` rule is the same as for single transfers. Response: `{ "batchTransferId": <integer> }` (the sandbox returns `201 Created`).

## Status

- `GET /bab/v1/transfers/single/{transferId}/status`
- `GET /bab/v1/transfers/batch/{batchId}/status`

Response: `status` (overall), plus `singleTransferData` (object) or `batchTransferData` (array). Each item has `position`, `transferId`, `transferStatus`, `errorDetailEN`, `errorDetailGE`, `failureReasonEn`, and `failureReasonGe`.

| Single transfer status | Batch status |
| --- | --- |
| Initial state, Draft, Registered, Deleted, Waiting for certification, In progress, Error, Finished, Failed, Cancelled | Uploading, Registered, Waiting for certification, In progress, Finished, Finished with errors, Failed, Cancelled, Error |

Terminal states: `Finished`, `Finished with errors`, `Failed`, `Cancelled`, `Error`, `Deleted`. Poll with backoff, for example 5 s → 15 s → 60 s, capped. Some examples show `"Completed"`, so treat unknown strings as non-terminal and log them.

## Recovery by external ID (idempotency)

Use these when your request reached the bank but you never got the response (timeout or network failure):

- `GET /bab/v1/transfers/single/{transferExternalId}` → `{ "transferId": <integer> }`
- `GET /bab/v1/transfers/batch/{batchTransferExternalId}` → `{ "batchId": <integer> }`

Recommended flow:
1. Generate the external ID and **save it** with status `PENDING_SUBMIT`.
2. POST the transfer.
3. If the outcome is unknown, call the lookup endpoint.
   - Found → save the ID and continue.
   - `ObjectNotFound` → safe to resubmit with the **same** external ID.
4. Poll status until it reaches a terminal state.
