"""SQLite connection helper and schema initializer."""

from pathlib import Path
import sqlite3

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS integration_transactions (
  transaction_id TEXT PRIMARY KEY,
  order_id       TEXT NOT NULL UNIQUE,
  status         TEXT NOT NULL CHECK (status IN ('PENDING','PROCESSING','SUCCESS','FAILED')),
  attempts       INTEGER NOT NULL DEFAULT 0,
  failure_type   TEXT CHECK (failure_type IN ('VALIDATION','WMS_REJECTED','TRANSIENT')),
  retryable      INTEGER NOT NULL DEFAULT 0 CHECK (retryable IN (0,1)),
  error_message  TEXT,
  payload_hash   TEXT,
  erp_payload    TEXT,
  wms_payload    TEXT,
  wms_order_id   TEXT,
  wms_response   TEXT,
  created_at     TEXT NOT NULL,
  updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transaction_events (
  event_id       INTEGER PRIMARY KEY AUTOINCREMENT,
  transaction_id TEXT NOT NULL REFERENCES integration_transactions(transaction_id),
  event_time     TEXT NOT NULL,
  event_type     TEXT NOT NULL,
  detail         TEXT
);

CREATE TABLE IF NOT EXISTS shipment_confirmations (
  shipment_id       TEXT PRIMARY KEY,
  order_id          TEXT NOT NULL,
  tracking_number   TEXT,
  shipped_quantity  INTEGER NOT NULL,
  erp_update_status TEXT NOT NULL CHECK (erp_update_status IN ('PENDING_ERP','ERP_UPDATED','ERP_REJECTED')),
  attempts          INTEGER NOT NULL DEFAULT 0,
  last_error        TEXT,
  received_at       TEXT NOT NULL,
  payload           TEXT
);
"""


def _ensure_parent_dir(path: str) -> None:
    if path != ":memory:":
        parent = Path(path).parent
        if str(parent) and str(parent) != ".":
            parent.mkdir(parents=True, exist_ok=True)


def get_connection(path: str) -> sqlite3.Connection:
    """Open a per-request SQLite connection with Row factory and foreign keys enabled."""
    _ensure_parent_dir(path)
    conn = sqlite3.connect(path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    # Foreign keys are off by default in SQLite; enable them on every connection.
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db(path: str) -> None:
    """Create the integration database tables if they do not exist."""
    conn = get_connection(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()
