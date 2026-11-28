"""Shipment confirmation receiver and ERP updater."""

from datetime import datetime, timezone
import json
import sqlite3

from integration_app.erp_client import ErpClient
from integration_app.errors import ConflictError, PermanentError, TransientError
from integration_app import transactions


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_shipment(shipment: object) -> tuple[str, str, int]:
    if not isinstance(shipment, dict):
        raise ValueError("Shipment payload must be a JSON object")
    order_id = shipment.get("orderId")
    shipment_id = shipment.get("shipmentId")
    qty = shipment.get("shippedQuantity")
    if not isinstance(order_id, str) or not order_id.strip():
        raise ValueError("orderId must be a non-empty string")
    if not isinstance(shipment_id, str) or not shipment_id.strip():
        raise ValueError("shipmentId must be a non-empty string")
    if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
        raise ValueError("shippedQuantity must be a positive integer")
    return order_id.strip(), shipment_id.strip(), qty


def _check_existing_match(existing: sqlite3.Row, order_id: str, qty: int) -> dict:
    if existing["order_id"] != order_id or existing["shipped_quantity"] != qty:
        raise ConflictError(
            f"Shipment ID {existing['shipment_id']} already exists for another order or quantity"
        )
    return {
        "shipmentId": existing["shipment_id"],
        "erpUpdateStatus": existing["erp_update_status"],
    }


def _push_one(conn: sqlite3.Connection, shipment_id: str, order_id: str, payload: dict, erp: ErpClient) -> str:
    """Attempt to push one shipment to the ERP and update its status."""
    try:
        erp.update_shipment(order_id, payload)
    except TransientError as exc:
        conn.execute(
            """
            UPDATE shipment_confirmations
            SET erp_update_status = 'PENDING_ERP', attempts = attempts + 1, last_error = ?
            WHERE shipment_id = ?
            """,
            (f"{exc.code}: {exc.message}", shipment_id),
        )
        conn.commit()
        return "PENDING_ERP"
    except PermanentError as exc:
        conn.execute(
            """
            UPDATE shipment_confirmations
            SET erp_update_status = 'ERP_REJECTED', attempts = attempts + 1, last_error = ?
            WHERE shipment_id = ?
            """,
            (f"{exc.code}: {exc.message}", shipment_id),
        )
        conn.commit()
        return "ERP_REJECTED"

    conn.execute(
        """
        UPDATE shipment_confirmations
        SET erp_update_status = 'ERP_UPDATED', attempts = attempts + 1, last_error = NULL
        WHERE shipment_id = ?
        """,
        (shipment_id,),
    )
    conn.commit()
    return "ERP_UPDATED"


def receive_shipment(conn: sqlite3.Connection, shipment: dict, erp: ErpClient) -> dict:
    """Validate, store, and forward a WMS shipment confirmation to the ERP."""
    order_id, shipment_id, qty = _validate_shipment(shipment)
    normalized = {**shipment, "orderId": order_id, "shipmentId": shipment_id}

    txn = transactions.get_by_order_id(conn, order_id)
    if txn is None:
        raise LookupError(f"Order {order_id} not found in integration transactions")
    if txn["status"] != "SUCCESS":
        raise ConflictError(f"Order {order_id} is in status {txn['status']}, not SUCCESS")

    existing = conn.execute(
        "SELECT shipment_id, order_id, shipped_quantity, erp_update_status FROM shipment_confirmations WHERE shipment_id = ?",
        (shipment_id,),
    ).fetchone()
    if existing is not None:
        return _check_existing_match(existing, order_id, qty)

    try:
        conn.execute(
            """
            INSERT INTO shipment_confirmations
            (shipment_id, order_id, tracking_number, shipped_quantity, erp_update_status, attempts, received_at, payload)
            VALUES (?, ?, ?, ?, 'PENDING_ERP', 0, ?, ?)
            """,
            (
                shipment_id,
                order_id,
                normalized.get("trackingNumber"),
                qty,
                _now_iso(),
                json.dumps(normalized, default=repr),
            ),
        )
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        existing = conn.execute(
            "SELECT shipment_id, order_id, shipped_quantity, erp_update_status FROM shipment_confirmations WHERE shipment_id = ?",
            (shipment_id,),
        ).fetchone()
        if existing is not None:
            return _check_existing_match(existing, order_id, qty)
        raise

    status = _push_one(conn, shipment_id, order_id, normalized, erp)
    return {"shipmentId": shipment_id, "erpUpdateStatus": status}


def push_pending_shipments(conn: sqlite3.Connection, erp: ErpClient) -> dict:
    """Retry all shipments currently in PENDING_ERP status."""
    rows = conn.execute(
        "SELECT shipment_id, order_id, payload FROM shipment_confirmations WHERE erp_update_status = 'PENDING_ERP'"
    ).fetchall()
    pushed = 0
    still_pending = 0
    for row in rows:
        payload = json.loads(row["payload"])
        status = _push_one(conn, row["shipment_id"], row["order_id"], payload, erp)
        if status == "ERP_UPDATED":
            pushed += 1
        elif status == "PENDING_ERP":
            still_pending += 1
    return {"pushed": pushed, "still_pending": still_pending}


def list_shipments(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return all stored shipment confirmations, newest first."""
    return conn.execute(
        "SELECT * FROM shipment_confirmations ORDER BY received_at DESC"
    ).fetchall()
