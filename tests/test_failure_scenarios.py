"""Tests for the six failure scenarios from section F of the brief."""

import pytest

from integration_app.config import Settings
from integration_app.db import get_connection, init_db
from integration_app.errors import PermanentError, TransientError
from integration_app.orchestrator import process_order, retry_transaction, run_sync
from integration_app import transactions
from integration_app.wms_client import WmsResult
from tests.test_orchestrator import FakeErp, FakeWms, _settings, _valid_order


@pytest.fixture
def conn(tmp_path):
    db_file = str(tmp_path / "test.db")
    init_db(db_file)
    c = get_connection(db_file)
    yield c
    c.close()


def test_erp_down_creates_no_transactions(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    erp = FakeErp(error=TransientError("ERP_CONNECTION_ERROR", "refused"))
    res = run_sync(conn, erp, FakeWms(), settings, sleep=lambda s: None)
    assert res["erp_error"] is not None
    assert res["total"] == 0
    assert transactions.list_transactions(conn) == []


def test_wms_500_twice_then_success_records_3_attempts(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    wms = FakeWms(
        submit_outcomes=[
            TransientError("HTTP_500", "err1"),
            TransientError("HTTP_500", "err2"),
            WmsResult("WMS-OK", False, {"wmsOrderId": "WMS-OK", "duplicate": False}),
        ]
    )
    assert process_order(conn, _valid_order(), wms, settings, sleep=lambda s: None) == "SUCCESS"
    row = transactions.get_by_order_id(conn, "ORD1001")
    assert row["attempts"] == 3
    assert row["status"] == "SUCCESS"


def test_wms_500_forever_marks_transient_retryable_after_3_attempts(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    wms = FakeWms(submit_outcomes=[TransientError("HTTP_500", "down")] * 3)
    assert process_order(conn, _valid_order(), wms, settings, sleep=lambda s: None) == "FAILED"
    row = transactions.get_by_order_id(conn, "ORD1001")
    assert row["attempts"] == 3
    assert row["status"] == "FAILED"
    assert row["failure_type"] == "TRANSIENT"
    assert row["retryable"] == 1


def test_unknown_sku_marks_wms_rejected_not_retryable(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    wms = FakeWms(submit_outcomes=[PermanentError("UNKNOWN_SKU", "Unknown SKU: SKU999")])
    assert process_order(conn, _valid_order(sku="SKU999"), wms, settings, sleep=lambda s: None) == "FAILED"
    row = transactions.get_by_order_id(conn, "ORD1001")
    assert row["failure_type"] == "WMS_REJECTED"
    assert row["retryable"] == 0


def test_invalid_quantity_fails_without_calling_wms(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    wms = FakeWms()
    assert process_order(conn, _valid_order(qty=0), wms, settings, sleep=lambda s: None) == "FAILED"
    assert len(wms.submit_calls) == 0
    row = transactions.get_by_order_id(conn, "ORD1001")
    assert row["failure_type"] == "VALIDATION"
    assert row["retryable"] == 0


def test_timeout_after_wms_accepted_reconciles_instead_of_creating_duplicate(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    wms = FakeWms(
        submit_outcomes=[TransientError("WMS_CONNECTION_ERROR", "timed out")],
        find_outcomes=[WmsResult("WMS-FOUND", True, {"wmsOrderId": "WMS-FOUND"})],
    )
    assert process_order(conn, _valid_order(), wms, settings, sleep=lambda s: None) == "SUCCESS"
    assert len(wms.submit_calls) == 1
    assert wms.find_calls == ["ORD1001"]
    row = transactions.get_by_order_id(conn, "ORD1001")
    events = [e["event_type"] for e in transactions.get_events(conn, row["transaction_id"])]
    assert "RECONCILED_FOUND" in events


def test_manual_retry_after_exhausted_timeouts_reconciles_first(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    wms_fail = FakeWms(submit_outcomes=[TransientError("WMS_CONNECTION_ERROR", "timeout")] * 3)
    assert process_order(conn, _valid_order(), wms_fail, settings, sleep=lambda s: None) == "FAILED"
    row = transactions.get_by_order_id(conn, "ORD1001")

    wms_recover = FakeWms(find_outcomes=[WmsResult("WMS-REC", True, {"wmsOrderId": "WMS-REC"})])
    assert retry_transaction(conn, row["transaction_id"], wms_recover, settings, sleep=lambda s: None) == "SUCCESS"
    assert wms_recover.find_calls == ["ORD1001"]
    assert len(wms_recover.submit_calls) == 0


def test_reconcile_lookup_failure_counts_as_failed_attempt(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    wms = FakeWms(
        submit_outcomes=[TransientError("WMS_CONNECTION_ERROR", "t1")],
        find_outcomes=[
            TransientError("WMS_CONNECTION_ERROR", "find_failed_2"),
            TransientError("WMS_CONNECTION_ERROR", "find_failed_3"),
        ],
    )
    assert process_order(conn, _valid_order(), wms, settings, sleep=lambda s: None) == "FAILED"
    row = transactions.get_by_order_id(conn, "ORD1001")
    assert row["attempts"] == 3
    assert row["failure_type"] == "TRANSIENT"
    assert row["retryable"] == 1
