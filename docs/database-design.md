# Database Design

The solution uses two SQLite databases: `integration.db` (Integration Application) and `wms.db` (WMS Simulator). Both enable `PRAGMA busy_timeout = 5000` and `PRAGMA journal_mode = WAL`, and `integration.db` runs `PRAGMA foreign_keys = ON` on every per-request connection.

> **Note on `docs/architecture.html`:** The supplied v2 `architecture.html` diagram labels the ERP JSON file `erp_orders.json` (actual path: `erp_simulator/data/orders.json`).

---

## 1. `integration.db`

### Entity Relationship Summary
- `integration_transactions` (1) ──< (N) `transaction_events` via `transaction_id`
- `shipment_confirmations` links logically to `integration_transactions` via `order_id` (only `SUCCESS` orders accept shipments).

### Table: `integration_transactions`

| Column | Type | Constraints | Description |
|---|---|---|---|
| `transaction_id` | TEXT | PRIMARY KEY | Generated ID (`TXN-<8 hex chars>`) |
| `order_id` | TEXT | NOT NULL UNIQUE | ERP `orderId` (or `UNKNOWN-<hash>` for malformed entries) |
| `status` | TEXT | NOT NULL, CHECK | `PENDING`, `PROCESSING`, `SUCCESS`, or `FAILED` |
| `attempts` | INTEGER | NOT NULL DEFAULT 0 | Total WMS send/reconcile attempts |
| `failure_type` | TEXT | CHECK | `VALIDATION`, `WMS_REJECTED`, `TRANSIENT`, or NULL |
| `retryable` | INTEGER | NOT NULL DEFAULT 0, CHECK (0,1) | `1` for transient failures, `0` otherwise |
| `error_message` | TEXT | NULL | Human-readable error summary |
| `payload_hash` | TEXT | NULL | SHA-256 of sorted-key ERP order definition JSON |
| `erp_payload` | TEXT | NULL | Raw ERP order JSON |
| `wms_payload` | TEXT | NULL | Mapped WMS order JSON |
| `wms_order_id` | TEXT | NULL | ID returned by WMS on success/reconcile |
| `wms_response` | TEXT | NULL | Full JSON response from WMS |
| `created_at` | TEXT | NOT NULL | UTC ISO 8601 creation timestamp |
| `updated_at` | TEXT | NOT NULL | UTC ISO 8601 last update timestamp |

### Table: `transaction_events`

| Column | Type | Constraints | Description |
|---|---|---|---|
| `event_id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Insertion-order event ID |
| `transaction_id` | TEXT | NOT NULL REFERENCES `integration_transactions` | Parent transaction |
| `event_time` | TEXT | NOT NULL | UTC ISO 8601 timestamp |
| `event_type` | TEXT | NOT NULL | Lifecycle event (`CREATED`, `SENT`, `ATTEMPT_FAILED`, `RECONCILED_FOUND`, `SUCCESS`, `FAILED`, `DUPLICATE_SKIPPED`, `DUPLICATE_CONFLICT`, `REPROCESSING`, `VALIDATION_FAILED`) |
| `detail` | TEXT | NULL | Event context or error detail |

### Table: `shipment_confirmations`

| Column | Type | Constraints | Description |
|---|---|---|---|
| `shipment_id` | TEXT | PRIMARY KEY | WMS shipment ID (e.g. `SHIP5001`) |
| `order_id` | TEXT | NOT NULL | ERP `orderId` |
| `tracking_number` | TEXT | NULL | Carrier tracking number |
| `shipped_quantity` | INTEGER | NOT NULL | Quantity in this shipment |
| `erp_update_status` | TEXT | NOT NULL, CHECK | `PENDING_ERP`, `ERP_UPDATED`, or `ERP_REJECTED` |
| `attempts` | INTEGER | NOT NULL DEFAULT 0 | ERP update attempt count |
| `last_error` | TEXT | NULL | Last ERP error if pending or rejected |
| `received_at` | TEXT | NOT NULL | UTC ISO 8601 receipt timestamp |
| `payload` | TEXT | NULL | Raw shipment JSON payload |

---

## 2. `wms.db`

### Table: `wms_orders`

| Column | Type | Constraints | Description |
|---|---|---|---|
| `wms_order_id` | TEXT | PRIMARY KEY | Generated WMS order ID (`WMS-<8 hex chars>`) |
| `external_order_reference` | TEXT | NOT NULL UNIQUE | ERP `orderId` idempotency key |
| `payload` | TEXT | NOT NULL | Accepted WMS order JSON |
| `created_at` | TEXT | NOT NULL | UTC ISO 8601 creation timestamp |

### Table: `wms_sequences`

| Column | Type | Constraints | Description |
|---|---|---|---|
| `name` | TEXT | PRIMARY KEY | Sequence name (`shipment`) |
| `value` | INTEGER | NOT NULL | Persistent counter (starts at `5000`, so first shipment is `SHIP5001`) |

### Table: `wms_shipments`

| Column | Type | Constraints | Description |
|---|---|---|---|
| `shipment_id` | TEXT | PRIMARY KEY | Generated shipment ID (`SHIP5001`, ...) |
| `external_order_reference` | TEXT | NOT NULL | Order reference being shipped |
| `shipped_quantity` | INTEGER | NOT NULL | Quantity shipped in this dispatch |
| `created_at` | TEXT | NOT NULL | UTC ISO 8601 timestamp |
