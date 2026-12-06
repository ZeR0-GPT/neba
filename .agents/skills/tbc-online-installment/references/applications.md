# Online Installment – applications

Sources:
- https://developers.tbcbank.ge/docs/installment-initiate-online-installment-application.md
- https://developers.tbcbank.ge/docs/initiate-qr-installment-application.md
- https://developers.tbcbank.ge/docs/installment-confirm-application.md
- https://developers.tbcbank.ge/docs/installment-cancel-application.md
- https://developers.tbcbank.ge/reference/online-installments-api-reference.md

Every request needs `Authorization: Bearer <token>` and `Content-Type: application/json`.

## End-to-end flow

1. **Backend** gets a token (`scope=online_installments`, see [setup-and-go-live.md](setup-and-go-live.md)).
2. **Backend** creates the application with `merchantKey`, `priceTotal`, `products[]`, and optional `campaignId`/`invoiceId`. The response is `201` with `{ sessionId }` and a **`Location` header**.
3. Save `sessionId` against your order, then **redirect the customer** to the `Location` URL. For QR, show the returned `qrCode` image instead.
4. Track progress: poll `/status-changes` (then acknowledge with `/status-changes-sync`), or poll `/applications/{sessionId}/status` (see [statuses.md](statuses.md)).
5. When the status is **5 – Waiting for merchant decision**, check stock and then **confirm**, or **cancel** if you can't deliver.
6. Hand over the goods only after the status reaches **8 – Disbursed**. For status 9, check the details with the bank before shipping.

Decide what to do with the order from the API status, never from the customer arriving back on your site.

Treat `sessionId` as an opaque, non-public reference: don't put it in public URLs or logs, and don't log tokens, secrets, or `merchantKey`.

## Create an application (redirect flow)

`POST {BASE_URL}/v1/online-installments/applications`

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `merchantKey` | string | ✔ | From config/secret store |
| `campaignId` | string | | Installment campaign |
| `invoiceId` | string | | Your order or invoice reference |
| `priceTotal` | decimal | ✔ | GEL, 2 decimals, **= Σ(price × quantity)** |
| `products[]` | array | ✔ | At least one item |
| `products[].name` | string | | Product description (Georgian text is OK) |
| `products[].price` | decimal | ✔ | GEL, 2 decimals |
| `products[].quantity` | int32 | ✔ | ≥ 1 |

```json
{
  "merchantKey": "<MERCHANT_KEY>",
  "campaignId": "<CAMPAIGN_ID>",
  "invoiceId": "<ORDER_ID>",
  "priceTotal": 150.33,
  "products": [ { "name": "<PRODUCT_NAME>", "price": 150.33, "quantity": 1 } ]
}
```

Response: **`201 Created`**
- Body: `{ "sessionId": "<uuid>" }`. Save it with your order, because every later call needs it.
- Header: **`Location`** is the TBC URL to redirect the customer to.

## Create a QR application

`POST {BASE_URL}/v1/online-installments/applications/qr`

Body: `merchantKey` (required), `priceTotal` (required), `invoiceId` (optional). There's no products array.

Response (2xx; the guide says 200 and the reference says 201): `{ "sessionId": "<uuid>", "qrCode": "<base64 image bytes>" }`. Show `qrCode` as an image (`data:image/png;base64,...`) for the customer to scan.

## Confirm

`POST {BASE_URL}/v1/online-installments/applications/{sessionId}/confirm` with body `{ "merchantKey": "<MERCHANT_KEY>" }`.

Call it when the status is **5 (Waiting for merchant decision)** and you can deliver the goods. Success is HTTP **200** with `{ "id": null }`. The `null` is normal; **only the status code matters**.

## Cancel

`POST {BASE_URL}/v1/online-installments/applications/{sessionId}/cancel` with body `{ "merchantKey": "<MERCHANT_KEY>" }`.

Use it when goods are unavailable or the order is cancelled. Success is **200** with `{ "id": null }`.

Common rejection: `401` *"Active installment with sessionId not exists"* (wrong, expired, or already final session). Confirming can also fail with *"Cannot confirm installment. Expired confirmation date."*

## Implementation notes

- Run on the server. Read `TBC_API_BASE_URL`, `TBC_INSTALLMENT_MERCHANT_KEY`, and optional `TBC_INSTALLMENT_CAMPAIGN_ID` from env or a vault.
- Do the money math in integer tetri (or a decimal type), then derive each `price` and `priceTotal`, so `priceTotal` equals Σ(`price` × `quantity`) exactly.
- Send your order ID as `invoiceId`.
- Treat only `201` as success. Read `sessionId` from the body and the redirect URL from the `Location` header; fail if either is missing.
- Save `sessionId` against the order **before** you 302 the customer to the `Location` URL.
