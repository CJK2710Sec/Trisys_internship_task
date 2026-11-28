"""SQLite store for WMS orders, shipments, and persistent sequences."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import uuid


class WmsStore:
    """Per-request SQLite store for orders accepted by the WMS."""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        if self._db_path != ":memory:":
            parent = Path(self._db_path).parent
            if str(parent) and str(parent) != ".":
                parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self._db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS wms_orders (
                  wms_order_id             TEXT PRIMARY KEY,
                  external_order_reference TEXT NOT NULL UNIQUE,
                  payload                  TEXT NOT NULL,
                  created_at               TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS wms_sequences (
                  name  TEXT PRIMARY KEY,
                  value INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS wms_shipments (
                  shipment_id              TEXT PRIMARY KEY,
                  external_order_reference TEXT NOT NULL,
                  shipped_quantity         INTEGER NOT NULL,
                  created_at               TEXT NOT NULL
                );
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO wms_sequences (name, value) VALUES ('shipment', 5000)"
            )
            conn.commit()
        finally:
            conn.close()

    def create_or_get(self, ref: str, payload: dict) -> tuple[str, bool]:
        """Insert a new WMS order or return the existing wmsOrderId if duplicate."""
        conn = self._connect()
        try:
            existing = conn.execute(
                "SELECT wms_order_id FROM wms_orders WHERE external_order_reference = ?",
                (ref,),
            ).fetchone()
            if existing is not None:
                return existing["wms_order_id"], True

            wms_id = f"WMS-{uuid.uuid4().hex[:8]}"
            now = datetime.now(timezone.utc).isoformat()
            try:
                conn.execute(
                    """
                    INSERT INTO wms_orders (wms_order_id, external_order_reference, payload, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (wms_id, ref, json.dumps(payload), now),
                )
                conn.commit()
                return wms_id, False
            except sqlite3.IntegrityError:
                conn.rollback()
                existing = conn.execute(
                    "SELECT wms_order_id FROM wms_orders WHERE external_order_reference = ?",
                    (ref,),
                ).fetchone()
                if existing is not None:
                    return existing["wms_order_id"], True
                raise
        finally:
            conn.close()

    def get_by_reference(self, ref: str) -> dict | None:
        """Fetch a stored WMS order by its externalOrderReference."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT wms_order_id, payload, created_at FROM wms_orders WHERE external_order_reference = ?",
                (ref,),
            ).fetchone()
            if row is None:
                return None
            data = json.loads(row["payload"])
            data["wmsOrderId"] = row["wms_order_id"]
            data["createdAt"] = row["created_at"]
            return data
        finally:
            conn.close()

    def next_shipment_seq(self) -> int:
        """Atomically increment and return the persistent shipment sequence number."""
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE wms_sequences SET value = value + 1 WHERE name = 'shipment'")
            row = conn.execute("SELECT value FROM wms_sequences WHERE name = 'shipment'").fetchone()
            conn.commit()
            return int(row["value"])
        finally:
            conn.close()

    def get_shipped_total(self, ref: str) -> int:
        """Return total quantity already shipped for an order reference."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COALESCE(SUM(shipped_quantity), 0) AS total FROM wms_shipments WHERE external_order_reference = ?",
                (ref,),
            ).fetchone()
            return int(row["total"])
        finally:
            conn.close()

    def record_shipment(self, ref: str, shipment_id: str, quantity: int) -> None:
        """Persist a dispatched shipment so restarts cannot double-ship or collide."""
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO wms_shipments (shipment_id, external_order_reference, shipped_quantity, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (shipment_id, ref, quantity, datetime.now(timezone.utc).isoformat()),
            )
            conn.commit()
        finally:
            conn.close()
