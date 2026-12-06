# Online Installment – statuses and synchronization

Sources:
- https://developers.tbcbank.ge/docs/installment-get-application-status.md
- https://developers.tbcbank.ge/docs/installment-merchant-application-statuses.md
- https://developers.tbcbank.ge/docs/installment-merchant-application-status-sync.md

## Status of one application

`GET {BASE_URL}/v1/online-installments/applications/{sessionId}/status`. The JSON body must contain `{ "merchantKey": "<MERCHANT_KEY>" }`. It's a **GET with a body**, so call it from a server-side client that supports that.

> Browser `fetch` and the built-in Node.js `fetch` reject a GET with a body. Use .NET `HttpRequestMessage` with `Content`, Python `requests`, Java `HttpClient` with `.method("GET", body)`, `axios`, or Node `undici.request`.

Response: `{ "amount": 150.33, "contributionAmount": null, "statusId": 9, "description": "..." }`

## Status values

| statusId | Meaning | Merchant action |
| --- | --- | --- |
| 0 | Waiting for the customer to identify/authenticate at TBC | Wait |
| 1 | In progress (for example, income documents needed) | Wait |
| 2 | Approved by TBC (customer hasn't accepted the contract yet) | Wait |
| 3 | Expired (not at 2/11 within 24 h, or not final within 30 days after 2/11) | Release the reservation and mark the order failed |
| 4 | Cancelled (by the customer, or by the installment team at the customer's request) | Release the reservation |
| 5 | **Waiting for merchant decision.** The customer accepted the contract | **Confirm** if you can deliver, otherwise **Cancel** |
| 6 | Declined by TBC | Offer another payment method |
| 7 | Cancelled by the merchant | Final |
| 8 | **Disbursed.** Confirmed by both sides | Ship or hand over the goods |
| 9 | Waiting for disbursement (confirmed by both sides) | If it doesn't move to 8 on its own, check with the bank before shipping |
| 10 | Not confirmed by the merchant on the same day, so the customer must re-accept a renewed contract | Wait. Can be followed by 3, 4, 5, or 7 |
| 11 | Waiting for income documents upload | Wait |
| 12 | Waiting for income documents check (manual, about 30 min) | Wait |
| 13 | Income documents declined | Wait. Leads to cancelled, expired, or back to 11, then 2 |

Final statuses: **3, 4, 6, 7, 8**. The status endpoint's docs say "0–9", but the table and the status-changes feed use 0–13, so handle all of them and log unknown IDs.

> Confirm on the **same day** the customer accepts (status 5). Otherwise the application moves to status 10 and the customer has to accept a renewed contract.

## Status-changes feed (recommended for many orders)

`GET {BASE_URL}/v1/online-installments/merchant/applications/status-changes`. JSON body: `{ "merchantKey": "<MERCHANT_KEY>", "take": 50 }`. This is also a GET with a body.

```json
{
  "synchronizationRequestId": "<uuid>",
  "totalCount": 4,
  "statusChanges": [
    { "sessionId": "<uuid>", "statusId": 5, "statusDescription": "...", "changeDate": "2021-01-13T18:26:46.01", "amount": 150.33, "contributionAmount": 0.00 }
  ]
}
```

## Acknowledge (sync)

`POST {BASE_URL}/v1/online-installments/merchant/applications/status-changes-sync` with body `{ "merchantKey": "<MERCHANT_KEY>", "synchronizationRequestId": "<from the feed>" }`. Success is `200` with an empty body. `400` *"Invalid SynchronizationRequestId parameter value"* means the ID is wrong.

### Polling worker pattern

1. Call `status-changes` with `take = N`.
2. Save every change **idempotently**, keyed by (`sessionId`, `statusId`, `changeDate`), in one transaction.
3. Only after the save commits, call `status-changes-sync` with the `synchronizationRequestId`.
4. If `totalCount > N`, repeat right away. Otherwise sleep (for example 30–60 s).
5. For each change to **5**, start your confirm/cancel decision. For **8**, release the goods for shipping.

If the worker crashes before step 3, the same changes come back on the next poll. That's safe because of the idempotent save.
