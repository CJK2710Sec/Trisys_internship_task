# Technical Explanation

## 1. Architecture
The solution consists of three independent FastAPI services communicating over REST/JSON:
- **ERP Simulator (System A, port 8001):** Serves customer orders from an atomically written JSON store (`orders.json`) and accepts shipment updates (`PUT /erp/orders/{orderId}/shipment`).
- **Integration Application (port 8000):** Pulls orders from ERP, validates raw payloads, maps them to the WMS schema, sends them to WMS with retry and reconciliation, and persists every transaction, event, and shipment in SQLite (`integration.db`).
- **WMS Simulator (System B, port 8002):** Validates SKU/warehouse catalog, stores accepted orders idempotently in `wms.db`, and posts shipment callbacks back to the integration app.

See `docs/architecture.html` for the interactive diagram.

## 2. Why This Tech Stack
- **Python 3.11+ & FastAPI:** Concise, readable code that is easy to explain and modify live during a technical discussion.
- **SQLite (`sqlite3`, plain SQL, no ORM):** Zero external database setup; per-request connections with `PRAGMA foreign_keys = ON` avoid cross-thread `ProgrammingError` and keep SQL explicit.
- **`requests` (synchronous):** Synchronous HTTP calls in plain `def` routes make retry, backoff, and reconciliation control flow straightforward without freezing FastAPI's threadpool.
- **`pytest`:** Fast unit tests with fakes plus a `running_stack` fixture that launches all three real `uvicorn` servers on free ports.

## 3. How the Integration Works
1. `POST /integration/sync` calls `run_sync` -> `erp.fetch_orders()`.
2. Each order goes through `process_order`:
   - `_resolve_key`: Extracts `orderId` or assigns `UNKNOWN-<hash>` so malformed entries still get a transaction record.
   - `_decide`: Checks `integration_transactions` by `order_id`. Skips `SUCCESS`/`PROCESSING` (logging `DUPLICATE_CONFLICT` if payload hash changed) and unchanged permanent failures; resumes `PENDING`, retries `retryable=1`, and reprocesses permanent failures if data changed.
   - `_validate`: Validates raw fields and collects all errors (`VALIDATION`, non-retryable).
   - `map_order`: Applies `field_map.py` tables to produce the WMS payload.
   - `_send_and_record`: Marks `PROCESSING`, then runs `run_with_retry` (up to 3 attempts, 1s then 2s delay). Whenever stored `attempts > 1`, calls `wms.find_order` first to reconcile before resending.
3. **Shipment flow:** WMS posts to `POST /integration/shipments`, which validates, verifies the order is `SUCCESS`, stores `PENDING_ERP`, and pushes to ERP. `POST /integration/shipments/push-pending` retries any `PENDING_ERP` rows.

## 4. Failure Handling
- **ERP unavailable:** `fetch_orders` raises `TransientError`; `run_sync` returns `erp_error` and creates 0 transactions.
- **WMS 5xx / 408 / 429 / timeouts:** Classified as `TransientError`, retried with exponential backoff, and marked `FAILED` (`TRANSIENT`, `retryable=1`) if exhausted.
- **Lost response (`drop_response`):** `find_order` checks WMS before any retry or manual retry, logging `RECONCILED_FOUND` and avoiding duplicate orders.
- **WMS 4xx (e.g. `UNKNOWN_SKU`):** Classified as `PermanentError` -> `FAILED` (`WMS_REJECTED`, `retryable=0`).
- **Duplicate orders / shipments:** Prevented via `order_id` uniqueness in `integration.db`, `externalOrderReference` uniqueness in `wms.db`, and `shipmentId` idempotency in both `integration.db` and ERP.

## 5. Improvements for a Real Enterprise Implementation
1. **Message queue & worker:** Decouple ingestion from WMS delivery using RabbitMQ/Kafka/SQS and background workers instead of in-request retries.
2. **Persistent retry schedule & dead-letter queue:** Schedule retries asynchronously and route exhausted/permanent failures to a DLQ with alerting.
3. **Authentication & transport security:** Add mTLS, OAuth2/JWT, or API key headers between ERP, integration, and WMS.
4. **Monitoring & alerts:** Emit structured logs, Prometheus metrics, and alerts on stuck/failed transactions.
5. **Recovery of orders stuck in `PROCESSING`:** Add a sweeper job with lease timeouts to recover rows orphaned by process crashes.
6. **Schema versioning:** Version ERP/WMS contracts and mapping tables explicitly.
7. **Per-line status:** Support partial order acceptance if the WMS allows line-level success/rejection.
8. **ERP status write-back:** Push `WMS_ACCEPTED` / `FAILED` acknowledgements back to the ERP.
9. **PostgreSQL:** Replace SQLite with PostgreSQL for concurrent multi-instance writes and row-level locking.

## 6. Assumptions
1. The ERP `orderId` is the idempotency key on both sides.
2. An order is one unit. If any line is bad, the whole order is rejected and nothing is split. The brief's "partial failure" scenario is read as "some orders in a batch succeed while others fail". Per-line acceptance would need a status per line and a WMS that supports partial acceptance.
3. Allowed units are `EA`, `CS`, `BOX`. The brief does not list units, so this is our choice and lives in one constant in `validator.py`.
4. Quantities must be real integers. The string `"50"` is rejected rather than converted, because the ERP contract says number.
5. Delivery date must not be earlier than the order date. It is not compared with today's date, so old orders stay valid.
6. A bad or missing `orderId` still gets a record under a generated `UNKNOWN-...` key.
7. A permanently failed order is reprocessed when the ERP sends changed data for it. Unchanged data is skipped.
8. An order stuck in PROCESSING (for example after a crash) is skipped as a duplicate. Recovery is listed as an improvement.
9. `WMS_REJECTED` is not retried automatically, because the same order would be rejected again until the WMS catalog is fixed.
10. Any 4xx from the WMS is permanent, except 408 and 429, which are treated as transient.
11. The ERP owns the order status. It adds up quantities across distinct shipments and rejects shipping more than was ordered. The `status` field sent by the WMS is informational.
12. Customer name, order date and item descriptions are not sent to the WMS.
13. Retries run inside the sync request with a short backoff. A production system would use a queue and a worker.
14. Warehouse codes are checked in the integration app (fast fail) and again by the WMS (the authority). The two lists are configured separately on purpose.
