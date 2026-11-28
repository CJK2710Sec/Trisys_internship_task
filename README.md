# ERP to WMS Order Integration

Three independent FastAPI services demonstrating enterprise application integration between an **ERP Simulator (System A, port 8001)**, an **Integration Application (port 8000)**, and a **WMS Simulator (System B, port 8002)**, backed by SQLite.

## Prerequisites

- **Python 3.11+** (tested on Python 3.14)
- **Git**

## Installation

```bash
python -m venv venv
# Windows:
venv\Scripts\activate
# macOS / Linux:
# source venv/bin/activate

pip install -r requirements.txt
```

## Configuration (`.env`)

All settings have defaults in code (`integration_app/config.py`) so the project runs without a `.env` file. To customize, copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

Key variables:
- `ERP_BASE_URL=http://localhost:8001`
- `WMS_BASE_URL=http://localhost:8002`
- `INTEGRATION_BASE_URL=http://localhost:8000`
- `HTTP_TIMEOUT_SECONDS=5`
- `RETRY_MAX_ATTEMPTS=3`
- `RETRY_BASE_DELAY_SECONDS=1`
- `WMS_DROP_SLEEP_SECONDS=8`
- `ALLOWED_WAREHOUSES=BLR01,DEL01,MUM01`

## Database Setup & Reset

The SQLite databases (`integration.db` and `wms.db`) are created automatically on startup. To reset all data back to the 6 seed orders in `erp_simulator/data/orders.seed.json`:

> **Important:** Stop all running servers before running `reset_data.py` (on Windows, open SQLite database files cannot be deleted).

```bash
python scripts/reset_data.py
```

## Starting the Application

```bash
python scripts/run_all.py
```

This starts all three servers and prints their interactive Swagger UI URLs:
- **Integration App:** http://localhost:8000/docs
- **ERP Simulator:** http://localhost:8001/docs
- **WMS Simulator:** http://localhost:8002/docs

Press `Ctrl+C` to stop all three servers cleanly.

## Running & Testing Scenarios

### 1. Run automated tests
```bash
pytest -v
```

### 2. Sync orders (Normal + Validation + Unknown SKU)
```bash
curl -X POST http://localhost:8000/integration/sync
```
Expected: `ORD1001`, `ORD1002` -> `SUCCESS`; `ORD1003`, `ORD1005`, `ORD1006` -> `FAILED` (`VALIDATION`); `ORD1004` -> `FAILED` (`WMS_REJECTED`).

### 3. Inspect transactions & event history
```bash
curl http://localhost:8000/integration/transactions
curl http://localhost:8000/integration/transactions/<transaction_id>
```

### 4. Simulate Duplicate Feed
```bash
curl -X POST http://localhost:8001/admin/mode -H "Content-Type: application/json" -d '{"mode":"duplicate_feed"}'
curl -X POST http://localhost:8000/integration/sync
curl -X POST http://localhost:8001/admin/mode -H "Content-Type: application/json" -d '{"mode":"normal"}'
```
Expected: `total: 7` with `duplicates_skipped: 1` because `ORD1001` appears twice in the feed.

### 5. Simulate WMS HTTP 500 & Retry
```bash
curl -X POST http://localhost:8002/admin/mode -H "Content-Type: application/json" -d '{"mode":"http500","count":10}'
curl -X POST http://localhost:8000/integration/sync
curl -X POST http://localhost:8002/admin/mode -H "Content-Type: application/json" -d '{"mode":"normal"}'
curl -X POST http://localhost:8000/integration/retry-failed
```

### 6. Simulate Lost Response (Reconciliation)
```bash
curl -X POST http://localhost:8002/admin/mode -H "Content-Type: application/json" -d '{"mode":"drop_response","count":1}'
curl -X POST http://localhost:8000/integration/sync
```

### 7. Simulate ERP Down
```bash
curl -X POST http://localhost:8001/admin/mode -H "Content-Type: application/json" -d '{"mode":"down"}'
curl -X POST http://localhost:8000/integration/sync
curl -X POST http://localhost:8001/admin/mode -H "Content-Type: application/json" -d '{"mode":"normal"}'
```

### 8. Shipment Confirmation (Full & Partial)
```bash
curl -X POST http://localhost:8002/wms/orders/ORD1001/ship -H "Content-Type: application/json" -d '{"quantity":50}'
curl -X POST http://localhost:8002/wms/orders/ORD1001/ship -H "Content-Type: application/json" -d '{"quantity":20}'
curl http://localhost:8001/erp/orders/ORD1001
```
