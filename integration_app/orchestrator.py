"""Core order integration orchestrator."""

import json
import sqlite3
import time
from typing import Callable

from integration_app.config import Settings
from integration_app.erp_client import ErpClient
from integration_app.errors import ConflictError, PermanentError, TransientError
from integration_app.mapper import map_order
from integration_app.retry import run_with_retry
from integration_app import transactions
from integration_app.validator import validate_order
from integration_app.wms_client import WmsClient, WmsResult


def _order_definition(payload: dict) -> dict:
    """Exclude ERP fulfillment fields so shipping updates do not look like order edits."""
    return {k: v for k, v in payload.items() if k not in ("status", "shipments")}


def _resolve_key(erp_entry: object) -> tuple[str, dict, str]:
    """Extract trimmed ERP orderId or generate a deterministic UNKNOWN- key."""
    if isinstance(erp_entry, dict) and isinstance(erp_entry.get("orderId"), str) and erp_entry["orderId"].strip():
        order_id = erp_entry["orderId"].strip()
        stored_payload = erp_entry
        payload_hash = transactions.hash_payload(_order_definition(stored_payload))
        return order_id, stored_payload, payload_hash

    stored_payload = erp_entry if isinstance(erp_entry, dict) else {"_invalid_entry": repr(erp_entry)}
    payload_hash = transactions.hash_payload(_order_definition(stored_payload))
    return f"UNKNOWN-{payload_hash[:8]}", stored_payload, payload_hash


def _normalized_for_map(stored_payload: dict, order_id: str) -> dict:
    """Normalize trimmed order/customer IDs before mapping so WMS matches our key."""
    normalized = dict(stored_payload)
    normalized["orderId"] = order_id
    if isinstance(normalized.get("customerId"), str):
        normalized["customerId"] = normalized["customerId"].strip()
    return normalized


def _handle_existing(
    conn: sqlite3.Connection, row: sqlite3.Row, stored_payload: dict, payload_hash: str
) -> str | None:
    txn_id = row["transaction_id"]
    status = row["status"]
    if status in ("SUCCESS", "PROCESSING"):
        transactions.add_event(conn, txn_id, "DUPLICATE_SKIPPED", f"Already {status}")
        if row["payload_hash"] != payload_hash:
            transactions.add_event(conn, txn_id, "DUPLICATE_CONFLICT", "Payload changed for completed/active order")
        return None
    if status == "PENDING":
        if not transactions.claim_pending(conn, txn_id):
            transactions.add_event(conn, txn_id, "DUPLICATE_SKIPPED", "Already claimed by concurrent worker")
            return None
        if row["payload_hash"] != payload_hash:
            transactions.update_payload(conn, txn_id, stored_payload, payload_hash)
        transactions.add_event(conn, txn_id, "REPROCESSING", "resuming")
        return txn_id
    if row["retryable"] == 1:
        if not transactions.claim_for_retry(conn, txn_id):
            transactions.add_event(conn, txn_id, "DUPLICATE_SKIPPED", "Already claimed by concurrent worker")
            return None
        if row["payload_hash"] != payload_hash:
            transactions.update_payload(conn, txn_id, stored_payload, payload_hash)
        transactions.add_event(conn, txn_id, "REPROCESSING", "retry")
        return txn_id
    if row["payload_hash"] == payload_hash:
        transactions.add_event(conn, txn_id, "DUPLICATE_SKIPPED", "Permanent failure with unchanged payload")
        return None
    transactions.update_payload(conn, txn_id, stored_payload, payload_hash)
    transactions.add_event(conn, txn_id, "REPROCESSING", "data changed")
    return txn_id


def _decide(conn: sqlite3.Connection, order_id: str, stored_payload: dict, payload_hash: str) -> str | None:
    """Decide whether to create, resume, reprocess, or skip an order safely under concurrency."""
    row = transactions.get_by_order_id(conn, order_id)
    if row is None:
        try:
            txn_id = transactions.create_pending(conn, order_id, stored_payload, payload_hash)
            transactions.add_event(conn, txn_id, "CREATED", f"Order {order_id} received")
            if not transactions.claim_pending(conn, txn_id):
                transactions.add_event(conn, txn_id, "DUPLICATE_SKIPPED", "Already claimed by concurrent worker")
                return None
            return txn_id
        except sqlite3.IntegrityError:
            conn.rollback()
            row = transactions.get_by_order_id(conn, order_id)
            if row is None:
                raise
    return _handle_existing(conn, row, stored_payload, payload_hash)


def _validate(conn: sqlite3.Connection, txn_id: str, erp_entry: object, allowed_warehouses: set[str]) -> bool:
    """Validate raw ERP entry; record VALIDATION failure and return False on issues."""
    issues = validate_order(erp_entry, allowed_warehouses)
    if not issues:
        return True
    message = "; ".join(issue.message for issue in issues)
    transactions.mark_failed(conn, txn_id, "VALIDATION", message, False)
    transactions.add_event(conn, txn_id, "VALIDATION_FAILED", message)
    return False


def _run_wms_attempt(
    conn: sqlite3.Connection, txn_id: str, order_id: str, wms_payload: dict, wms: WmsClient
) -> tuple[WmsResult, bool]:
    """Execute one WMS attempt, reconciling via find_order if stored attempts > 1."""
    stored_attempts = transactions.increment_attempts(conn, txn_id)
    if stored_attempts > 1:
        try:
            existing = wms.find_order(order_id)
        except TransientError as exc:
            transactions.add_event(conn, txn_id, "ATTEMPT_FAILED", f"attempt {stored_attempts} reconcile: {exc.message}")
            raise
        if existing is not None:
            return existing, True

    transactions.add_event(conn, txn_id, "SENT", f"attempt {stored_attempts}")
    try:
        result = wms.submit_order(wms_payload)
    except TransientError as exc:
        transactions.add_event(conn, txn_id, "ATTEMPT_FAILED", f"attempt {stored_attempts}: {exc.message}")
        raise
    return result, False


def _send_and_record(
    conn: sqlite3.Connection,
    txn_id: str,
    order_id: str,
    wms_payload: dict,
    wms: WmsClient,
    settings: Settings,
    sleep: Callable[[float], None],
) -> str:
    """Send transformed order to WMS with retry + reconcile, recording the outcome."""
    transactions.mark_processing(conn, txn_id, wms_payload)
    try:
        result, reconciled = run_with_retry(
            lambda _n: _run_wms_attempt(conn, txn_id, order_id, wms_payload, wms),
            settings.retry_max_attempts,
            settings.retry_base_delay,
            sleep=sleep,
        )
    except PermanentError as exc:
        transactions.mark_failed(conn, txn_id, "WMS_REJECTED", f"{exc.code}: {exc.message}", False)
        transactions.add_event(conn, txn_id, "FAILED", exc.message)
        return "FAILED"
    except TransientError as exc:
        transactions.mark_failed(conn, txn_id, "TRANSIENT", f"{exc.code}: {exc.message}", True)
        transactions.add_event(conn, txn_id, "FAILED", exc.message)
        return "FAILED"

    if reconciled:
        transactions.add_event(conn, txn_id, "RECONCILED_FOUND", result.wms_order_id)
    transactions.mark_success(conn, txn_id, result.wms_order_id, result.raw)
    transactions.add_event(conn, txn_id, "SUCCESS", result.wms_order_id)
    return "SUCCESS"


def process_order(
    conn: sqlite3.Connection,
    erp_entry: object,
    wms: WmsClient,
    settings: Settings,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Process one ERP order entry end-to-end and return SUCCESS, FAILED, or SKIPPED."""
    order_id, stored_payload, payload_hash = _resolve_key(erp_entry)
    txn_id = _decide(conn, order_id, stored_payload, payload_hash)
    if txn_id is None:
        return "SKIPPED"
    if not _validate(conn, txn_id, erp_entry, settings.allowed_warehouses):
        return "FAILED"
    wms_payload = map_order(_normalized_for_map(stored_payload, order_id))
    return _send_and_record(conn, txn_id, order_id, wms_payload, wms, settings, sleep)


def run_sync(
    conn: sqlite3.Connection,
    erp: ErpClient,
    wms: WmsClient,
    settings: Settings,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """Pull all orders from ERP and process each independently."""
    try:
        orders = erp.fetch_orders()
    except TransientError as exc:
        return {
            "total": 0,
            "success": 0,
            "failed": 0,
            "duplicates_skipped": 0,
            "erp_error": f"{exc.code}: {exc.message}",
        }

    counts = {"SUCCESS": 0, "FAILED": 0, "SKIPPED": 0}
    for entry in orders:
        try:
            outcome = process_order(conn, entry, wms, settings, sleep=sleep)
            counts[outcome] += 1
        except Exception as exc:
            order_id, _, _ = _resolve_key(entry)
            row = transactions.get_by_order_id(conn, order_id)
            if row is not None and row["status"] not in ("SUCCESS", "PROCESSING"):
                transactions.mark_failed(conn, row["transaction_id"], "TRANSIENT", str(exc), True)
                transactions.add_event(conn, row["transaction_id"], "FAILED", str(exc))
            counts["FAILED"] += 1

    return {
        "total": len(orders),
        "success": counts["SUCCESS"],
        "failed": counts["FAILED"],
        "duplicates_skipped": counts["SKIPPED"],
        "erp_error": None,
    }


def retry_transaction(
    conn: sqlite3.Connection,
    txn_id: str,
    wms: WmsClient,
    settings: Settings,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Atomically claim and retry a single retryable FAILED transaction."""
    row = transactions.get_by_id(conn, txn_id)
    if row is None:
        raise LookupError(f"Transaction {txn_id} not found")
    if not transactions.claim_for_retry(conn, txn_id):
        raise ConflictError(f"Transaction {txn_id} is not a retryable failure")

    erp_payload = json.loads(row["erp_payload"])
    transactions.add_event(conn, txn_id, "REPROCESSING", "manual retry")
    wms_payload = map_order(_normalized_for_map(erp_payload, row["order_id"]))
    return _send_and_record(conn, txn_id, row["order_id"], wms_payload, wms, settings, sleep)


def retry_failed(
    conn: sqlite3.Connection,
    wms: WmsClient,
    settings: Settings,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """Retry all FAILED transactions where retryable = 1, skipping concurrent state changes."""
    rows = conn.execute(
        "SELECT transaction_id FROM integration_transactions WHERE status = 'FAILED' AND retryable = 1"
    ).fetchall()
    retried = 0
    success = 0
    failed = 0
    for row in rows:
        try:
            outcome = retry_transaction(conn, row["transaction_id"], wms, settings, sleep=sleep)
        except ConflictError:
            continue
        retried += 1
        if outcome == "SUCCESS":
            success += 1
        else:
            failed += 1
    return {"retried": retried, "success": success, "failed": failed}
