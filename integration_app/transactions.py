"""SQLite repository for integration transactions and events."""

from datetime import datetime, timezone
import hashlib
import json
import sqlite3
import uuid


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_payload(payload: dict) -> str:
    """Return SHA-256 hex digest of sorted-key JSON; default=repr handles odd values."""
    encoded = json.dumps(payload, sort_keys=True, default=repr).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def create_pending(conn: sqlite3.Connection, order_id: str, erp_payload: dict, payload_hash: str) -> str:
    """Insert a new PENDING transaction and return its generated transaction_id."""
    txn_id = f"TXN-{uuid.uuid4().hex[:8]}"
    now = _now_iso()
    conn.execute(
        """
        INSERT INTO integration_transactions
        (transaction_id, order_id, status, attempts, retryable, payload_hash, erp_payload, created_at, updated_at)
        VALUES (?, ?, 'PENDING', 0, 0, ?, ?, ?, ?)
        """,
        (txn_id, order_id, payload_hash, json.dumps(erp_payload, default=repr), now, now),
    )
    conn.commit()
    return txn_id


def get_by_order_id(conn: sqlite3.Connection, order_id: str) -> sqlite3.Row | None:
    """Fetch a transaction row by ERP orderId."""
    return conn.execute(
        "SELECT * FROM integration_transactions WHERE order_id = ?",
        (order_id,),
    ).fetchone()


def get_by_id(conn: sqlite3.Connection, txn_id: str) -> sqlite3.Row | None:
    """Fetch a transaction row by transaction_id."""
    return conn.execute(
        "SELECT * FROM integration_transactions WHERE transaction_id = ?",
        (txn_id,),
    ).fetchone()


def update_payload(conn: sqlite3.Connection, txn_id: str, erp_payload: dict, payload_hash: str) -> None:
    """Update the stored ERP payload and hash when changed data is reprocessed."""
    conn.execute(
        """
        UPDATE integration_transactions
        SET erp_payload = ?, payload_hash = ?, updated_at = ?
        WHERE transaction_id = ?
        """,
        (json.dumps(erp_payload, default=repr), payload_hash, _now_iso(), txn_id),
    )
    conn.commit()


def claim_pending(conn: sqlite3.Connection, txn_id: str) -> bool:
    """Atomically claim a PENDING row for processing so concurrent syncs cannot double-run."""
    cur = conn.execute(
        """
        UPDATE integration_transactions
        SET status = 'PROCESSING', updated_at = ?
        WHERE transaction_id = ? AND status = 'PENDING'
        """,
        (_now_iso(), txn_id),
    )
    conn.commit()
    return cur.rowcount == 1


def claim_for_retry(conn: sqlite3.Connection, txn_id: str) -> bool:
    """Atomically claim a retryable FAILED row for processing; return False on conflict."""
    cur = conn.execute(
        """
        UPDATE integration_transactions
        SET status = 'PROCESSING',
            failure_type = NULL,
            retryable = 0,
            error_message = NULL,
            updated_at = ?
        WHERE transaction_id = ? AND status = 'FAILED' AND retryable = 1
        """,
        (_now_iso(), txn_id),
    )
    conn.commit()
    return cur.rowcount == 1


def mark_processing(conn: sqlite3.Connection, txn_id: str, wms_payload: dict) -> None:
    """Set status to PROCESSING and clear any previous failure fields."""
    conn.execute(
        """
        UPDATE integration_transactions
        SET status = 'PROCESSING',
            wms_payload = ?,
            failure_type = NULL,
            retryable = 0,
            error_message = NULL,
            updated_at = ?
        WHERE transaction_id = ?
        """,
        (json.dumps(wms_payload, default=repr), _now_iso(), txn_id),
    )
    conn.commit()


def increment_attempts(conn: sqlite3.Connection, txn_id: str) -> int:
    """Increment attempts by 1 and return the new attempt count."""
    conn.execute(
        """
        UPDATE integration_transactions
        SET attempts = attempts + 1, updated_at = ?
        WHERE transaction_id = ?
        """,
        (_now_iso(), txn_id),
    )
    conn.commit()
    row = conn.execute(
        "SELECT attempts FROM integration_transactions WHERE transaction_id = ?",
        (txn_id,),
    ).fetchone()
    return int(row["attempts"])


def mark_success(conn: sqlite3.Connection, txn_id: str, wms_order_id: str, response: dict) -> None:
    """Set status to SUCCESS and store the WMS order ID and JSON response."""
    conn.execute(
        """
        UPDATE integration_transactions
        SET status = 'SUCCESS',
            wms_order_id = ?,
            wms_response = ?,
            failure_type = NULL,
            retryable = 0,
            error_message = NULL,
            updated_at = ?
        WHERE transaction_id = ?
        """,
        (wms_order_id, json.dumps(response, default=repr), _now_iso(), txn_id),
    )
    conn.commit()


def mark_failed(
    conn: sqlite3.Connection,
    txn_id: str,
    failure_type: str,
    message: str,
    retryable: bool,
) -> None:
    """Set status to FAILED with failure classification and retryability."""
    conn.execute(
        """
        UPDATE integration_transactions
        SET status = 'FAILED',
            failure_type = ?,
            error_message = ?,
            retryable = ?,
            updated_at = ?
        WHERE transaction_id = ?
        """,
        (failure_type, message, 1 if retryable else 0, _now_iso(), txn_id),
    )
    conn.commit()


def add_event(conn: sqlite3.Connection, txn_id: str, event_type: str, detail: str) -> None:
    """Append an audit event for a transaction."""
    conn.execute(
        """
        INSERT INTO transaction_events (transaction_id, event_time, event_type, detail)
        VALUES (?, ?, ?, ?)
        """,
        (txn_id, _now_iso(), event_type, detail),
    )
    conn.commit()


def list_transactions(conn: sqlite3.Connection, status: str | None = None) -> list[sqlite3.Row]:
    """List transactions, optionally filtered by status, newest first."""
    if status is not None:
        return conn.execute(
            "SELECT * FROM integration_transactions WHERE status = ? ORDER BY created_at DESC",
            (status,),
        ).fetchall()
    return conn.execute(
        "SELECT * FROM integration_transactions ORDER BY created_at DESC"
    ).fetchall()


def get_events(conn: sqlite3.Connection, txn_id: str) -> list[sqlite3.Row]:
    """Return all events for a transaction in insertion order."""
    return conn.execute(
        "SELECT * FROM transaction_events WHERE transaction_id = ? ORDER BY event_id ASC",
        (txn_id,),
    ).fetchall()
