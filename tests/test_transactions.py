"""Unit tests for database schema and transaction repository."""

import sqlite3
import pytest

from integration_app.config import get_settings
from integration_app.db import get_connection, init_db


def test_init_db_creates_all_three_tables(tmp_path):
    db_file = str(tmp_path / "test.db")
    init_db(db_file)
    conn = get_connection(db_file)
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        names = {row["name"] for row in rows}
        assert {
            "integration_transactions",
            "transaction_events",
            "shipment_confirmations",
        }.issubset(names)
    finally:
        conn.close()


def test_invalid_status_raises_integrity_error(tmp_path):
    db_file = str(tmp_path / "test.db")
    init_db(db_file)
    conn = get_connection(db_file)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO integration_transactions
                (transaction_id, order_id, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("TXN-00000001", "ORD1001", "UNKNOWN", "2026-11-27T00:00:00+00:00", "2026-11-27T00:00:00+00:00"),
            )
    finally:
        conn.close()


def test_invalid_retryable_raises_integrity_error(tmp_path):
    db_file = str(tmp_path / "test.db")
    init_db(db_file)
    conn = get_connection(db_file)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO integration_transactions
                (transaction_id, order_id, status, retryable, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("TXN-00000001", "ORD1001", "FAILED", 2, "2026-11-27T00:00:00+00:00", "2026-11-27T00:00:00+00:00"),
            )
    finally:
        conn.close()


def test_event_for_missing_transaction_raises_integrity_error(tmp_path):
    db_file = str(tmp_path / "test.db")
    init_db(db_file)
    conn = get_connection(db_file)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO transaction_events
                (transaction_id, event_time, event_type, detail)
                VALUES (?, ?, ?, ?)
                """,
                ("TXN-DOESNTEXIST", "2026-11-27T00:00:00+00:00", "CREATED", "test"),
            )
    finally:
        conn.close()


def test_get_settings_defaults_and_override(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ERP_BASE_URL", raising=False)
    monkeypatch.delenv("ALLOWED_WAREHOUSES", raising=False)

    defaults = get_settings()
    assert defaults.erp_base_url == "http://localhost:8001"
    assert defaults.wms_base_url == "http://localhost:8002"
    assert defaults.allowed_warehouses == {"BLR01", "DEL01", "MUM01"}
    assert defaults.timeout_seconds == 5.0
    assert defaults.retry_max_attempts == 3
    assert defaults.retry_base_delay == 1.0

    monkeypatch.setenv("ERP_BASE_URL", "http://localhost:9999")
    monkeypatch.setenv("ALLOWED_WAREHOUSES", "HYD01, CHE01")
    overridden = get_settings()
    assert overridden.erp_base_url == "http://localhost:9999"
    assert overridden.allowed_warehouses == {"HYD01", "CHE01"}


import json
import time
from integration_app import transactions


def test_duplicate_order_id_raises_integrity_error(tmp_path):
    db_file = str(tmp_path / "test.db")
    init_db(db_file)
    conn = get_connection(db_file)
    try:
        payload = {"orderId": "ORD1001"}
        h = transactions.hash_payload(payload)
        txn_id = transactions.create_pending(conn, "ORD1001", payload, h)
        assert txn_id.startswith("TXN-") and len(txn_id) == 12
        with pytest.raises(sqlite3.IntegrityError):
            transactions.create_pending(conn, "ORD1001", payload, h)
    finally:
        conn.close()


def test_status_changes_update_updated_at_and_clear_failures(tmp_path):
    db_file = str(tmp_path / "test.db")
    init_db(db_file)
    conn = get_connection(db_file)
    try:
        payload = {"orderId": "ORD1001"}
        txn_id = transactions.create_pending(conn, "ORD1001", payload, transactions.hash_payload(payload))
        row0 = transactions.get_by_id(conn, txn_id)
        time.sleep(0.01)

        transactions.mark_failed(conn, txn_id, "TRANSIENT", "timeout", True)
        row1 = transactions.get_by_id(conn, txn_id)
        assert row1["status"] == "FAILED"
        assert row1["failure_type"] == "TRANSIENT"
        assert row1["retryable"] == 1
        assert row1["error_message"] == "timeout"
        assert row1["updated_at"] > row0["updated_at"]

        time.sleep(0.01)
        transactions.mark_processing(conn, txn_id, {"externalOrderReference": "ORD1001"})
        row2 = transactions.get_by_id(conn, txn_id)
        assert row2["status"] == "PROCESSING"
        assert row2["failure_type"] is None
        assert row2["retryable"] == 0
        assert row2["error_message"] is None
        assert row2["updated_at"] > row1["updated_at"]

        time.sleep(0.01)
        wms_resp = {"wmsOrderId": "WMS-1", "duplicate": False}
        transactions.mark_success(conn, txn_id, "WMS-1", wms_resp)
        row3 = transactions.get_by_id(conn, txn_id)
        assert row3["status"] == "SUCCESS"
        assert row3["wms_order_id"] == "WMS-1"
        assert json.loads(row3["wms_response"]) == wms_resp
        assert row3["updated_at"] > row2["updated_at"]
    finally:
        conn.close()


def test_hash_payload_order_independent_and_sensitive_to_changes():
    a = {"b": 2, "a": 1, "items": [{"x": 10, "y": 20}]}
    b = {"items": [{"y": 20, "x": 10}], "a": 1, "b": 2}
    c = {"b": 3, "a": 1, "items": [{"x": 10, "y": 20}]}
    assert transactions.hash_payload(a) == transactions.hash_payload(b)
    assert transactions.hash_payload(a) != transactions.hash_payload(c)


def test_events_insertion_order_and_increment_attempts(tmp_path):
    db_file = str(tmp_path / "test.db")
    init_db(db_file)
    conn = get_connection(db_file)
    try:
        txn_id = transactions.create_pending(conn, "ORD1001", {"orderId": "ORD1001"}, "abc")
        assert transactions.increment_attempts(conn, txn_id) == 1
        assert transactions.increment_attempts(conn, txn_id) == 2
        assert transactions.increment_attempts(conn, txn_id) == 3

        transactions.add_event(conn, txn_id, "CREATED", "first")
        transactions.add_event(conn, txn_id, "SENT", "second")
        transactions.add_event(conn, txn_id, "SUCCESS", "third")
        events = transactions.get_events(conn, txn_id)
        assert [e["event_type"] for e in events] == ["CREATED", "SENT", "SUCCESS"]
    finally:
        conn.close()
