# Commerce adapters and the external sandbox contract

Tools never call a commerce platform directly. They go through `app/tools/commerce`:

| Adapter | When it is used | Data source |
|---|---|---|
| `MockCommerceAdapter` | Default, and always in the demo workspace | ResolveAI's own `orders` / `commerce_requests` tables. Tracking events are derived from order timestamps, so they are consistent and reproducible |
| `RestCommerceAdapter` | When the workspace has a **connected** `rest_commerce` integration | Any HTTP service that implements the contract below (for example a staging store or a mock server) |

Shopify and HubSpot adapters arrive with the integrations module (Phase 8) and implement the same interface.

## Connecting a sandbox
1. Run a service that implements the contract, for example a [Prism](https://github.com/stoplightio/prism) mock from your
   OpenAPI file, a small FastAPI app, or your store's staging API behind a thin proxy.
2. Create an `integrations` row: `provider="rest_commerce"`, `category="ecommerce"`,
   `config={"base_url": "https://sandbox.example.com/api"}`, `encrypted_credentials=encrypt("<api key>")` and
   status `connected`. The Integrations UI (Phase 8) does this for you. Until then, use a Python shell with
   `app.core.crypto.encrypt`.
3. From then on, every order tool in that workspace reads from and writes to the sandbox. Customers are matched
   by `customers.external_id` = the sandbox's `customer_id`.

## Contract
All requests send `Authorization: Bearer <api key>`. Write requests also send `Idempotency-Key`, which ResolveAI
derives per order and amount, so a retried call never creates a second refund.

| Method & path | Response |
|---|---|
| `GET /orders/{order_number}` | `{order_number, customer_id, status, total_amount, refunded_amount?, currency?, placed_at, shipped_at?, estimated_delivery_at?, delivered_at?, carrier?, tracking_number?, payment_transaction_ids?, line_items?:[{sku,name,quantity,unit_price}]}`; `404` if unknown |
| `GET /orders/{order_number}/tracking` | `{status, carrier?, tracking_number?, estimated_delivery_at?, delivered_at?, events:[{at, status, location?, detail?}]}` |
| `POST /refunds` `{order_number, amount, reason}` | `201 {id, status: "submitted" \| "completed"}` |
| `POST /returns` `{order_number, items, reason}` | `201 {id, status}` |
| `GET /returns/{id}` | `{id, status, ...}` |

`status` values for orders: `pending, paid, processing, shipped, in_transit, out_for_delivery, delivered, delayed, lost,
cancelled, refunded, returned`. Timestamps are ISO-8601. A `4xx`/`5xx` response or a network error makes the tool call
fail visibly (`tool_calls.status = failed`, error recorded). Nothing is retried silently.

## Safety rules that apply whatever adapter is in use
- Refund eligibility is decided by deterministic rules (`app/tools/policy.py`) and re-checked at execution time.
- `create_refund_request` always needs approval from someone holding `approvals:decide_financial`, and that
  person can't be the one who asked for it. The only exception is the workspace opting into
  `settings.ai.auto_refund_max_amount`, which covers only damage or lost-parcel cases up to that amount.
- The AI may call order and refund tools only with identifiers verified for the current customer.
