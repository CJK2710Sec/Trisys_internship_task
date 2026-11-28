"""Unit tests for the order orchestrator."""

import copy
import pytest

from integration_app.config import Settings
from integration_app.db import get_connection, init_db
from integration_app.errors import ConflictError, PermanentError, TransientError
from integration_app.orchestrator import process_order, retry_failed, retry_transaction, run_sync
from integration_app import transactions
from integration_app.wms_client import WmsResult


def _settings(db_path: str) -> Settings:
    return Settings(
        erp_base_url="http://erp",
        wms_base_url="http://wms",
        db_path=db_path,
        timeout_seconds=1.0,
        retry_max_attempts=3,
        retry_base_delay=0.0,
        allowed_warehouses={"BLR01", "DEL01", "MUM01"},
    )


def _valid_order(order_id="ORD1001", qty=50, sku="SKU100"):
    return {
        "orderId": order_id,
        "customerId": "CUST101",
        "customerName": "ABC Distributors",
        "warehouse": "BLR01",
        "orderDate": "2026-11-25",
        "deliveryDate": "2026-12-05",
        "items": [{"sku": sku, "description": "Product A", "quantity": qty, "unit": "EA"}],
    }


class FakeErp:
    def __init__(self, orders=None, error=None):
        self._orders = orders if orders is not None else []
        self._error = error

    def fetch_orders(self):
        if self._error:
            raise self._error
        return self._orders


class FakeWms:
    def __init__(self, submit_outcomes=None, find_outcomes=None):
        self.submit_calls = []
        self.find_calls = []
        self._submit_outcomes = list(submit_outcomes or [])
        self._find_outcomes = list(find_outcomes or [])

    def submit_order(self, payload):
        self.submit_calls.append(payload)
        if self._submit_outcomes:
            outcome = self._submit_outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        ref = payload["externalOrderReference"]
        return WmsResult(wms_order_id=f"WMS-{ref}", duplicate=False, raw={"wmsOrderId": f"WMS-{ref}", "duplicate": False})

    def find_order(self, reference):
        self.find_calls.append(reference)
        if self._find_outcomes:
            outcome = self._find_outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return None


@pytest.fixture
def conn(tmp_path):
    db_file = str(tmp_path / "test.db")
    init_db(db_file)
    c = get_connection(db_file)
    yield c
    c.close()


def test_valid_order_success(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    wms = FakeWms()
    outcome = process_order(conn, _valid_order(), wms, settings, sleep=lambda s: None)
    assert outcome == "SUCCESS"
    row = transactions.get_by_order_id(conn, "ORD1001")
    assert row["status"] == "SUCCESS"
    assert row["wms_order_id"] == "WMS-ORD1001"
    events = [e["event_type"] for e in transactions.get_events(conn, row["transaction_id"])]
    assert "CREATED" in events and "SENT" in events and "SUCCESS" in events


def test_second_sync_skips_already_successful_orders(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    erp = FakeErp([_valid_order()])
    wms = FakeWms()
    r1 = run_sync(conn, erp, wms, settings, sleep=lambda s: None)
    r2 = run_sync(conn, erp, wms, settings, sleep=lambda s: None)
    assert r1 == {"total": 1, "success": 1, "failed": 0, "duplicates_skipped": 0, "erp_error": None}
    assert r2 == {"total": 1, "success": 0, "failed": 0, "duplicates_skipped": 1, "erp_error": None}
    assert len(wms.submit_calls) == 1


def test_duplicate_order_in_same_run_skipped(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    order = _valid_order()
    erp = FakeErp([order, copy.deepcopy(order)])
    wms = FakeWms()
    res = run_sync(conn, erp, wms, settings, sleep=lambda s: None)
    assert res == {"total": 2, "success": 1, "failed": 0, "duplicates_skipped": 1, "erp_error": None}


def test_duplicate_with_changed_payload_logs_conflict(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    wms = FakeWms()
    assert process_order(conn, _valid_order(qty=50), wms, settings, sleep=lambda s: None) == "SUCCESS"
    assert process_order(conn, _valid_order(qty=99), wms, settings, sleep=lambda s: None) == "SKIPPED"
    row = transactions.get_by_order_id(conn, "ORD1001")
    events = [e["event_type"] for e in transactions.get_events(conn, row["transaction_id"])]
    assert "DUPLICATE_SKIPPED" in events
    assert "DUPLICATE_CONFLICT" in events


def test_pending_row_is_resumed(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    order = _valid_order()
    txn_id = transactions.create_pending(conn, "ORD1001", order, transactions.hash_payload(order))
    wms = FakeWms()
    assert process_order(conn, order, wms, settings, sleep=lambda s: None) == "SUCCESS"
    events = [e["event_type"] for e in transactions.get_events(conn, txn_id)]
    assert "REPROCESSING" in events


def test_permanent_failure_with_same_data_is_skipped(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    bad_order = _valid_order(qty=0)
    wms = FakeWms()
    assert process_order(conn, bad_order, wms, settings, sleep=lambda s: None) == "FAILED"
    assert process_order(conn, bad_order, wms, settings, sleep=lambda s: None) == "SKIPPED"


def test_permanent_failure_reprocessed_when_data_changed(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    wms = FakeWms()
    assert process_order(conn, _valid_order(qty=0), wms, settings, sleep=lambda s: None) == "FAILED"
    assert process_order(conn, _valid_order(qty=10), wms, settings, sleep=lambda s: None) == "SUCCESS"
    row = transactions.get_by_order_id(conn, "ORD1001")
    assert row["status"] == "SUCCESS"
    assert row["failure_type"] is None


def test_missing_order_id_still_gets_a_record(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    order = _valid_order()
    del order["orderId"]
    wms = FakeWms()
    assert process_order(conn, order, wms, settings, sleep=lambda s: None) == "FAILED"
    rows = transactions.list_transactions(conn)
    assert len(rows) == 1
    assert rows[0]["order_id"].startswith("UNKNOWN-")
    assert rows[0]["failure_type"] == "VALIDATION"


def test_non_dict_entry_gets_a_record(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    wms = FakeWms()
    assert process_order(conn, "bad-entry", wms, settings, sleep=lambda s: None) == "FAILED"
    rows = transactions.list_transactions(conn)
    assert len(rows) == 1
    assert rows[0]["order_id"].startswith("UNKNOWN-")


def test_malformed_order_does_not_stop_other_orders(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    erp = FakeErp(["not-a-dict", _valid_order("ORD1001")])
    wms = FakeWms()
    res = run_sync(conn, erp, wms, settings, sleep=lambda s: None)
    assert res == {"total": 2, "success": 1, "failed": 1, "duplicates_skipped": 0, "erp_error": None}


def test_empty_erp_list_returns_zero_totals(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    res = run_sync(conn, FakeErp([]), FakeWms(), settings, sleep=lambda s: None)
    assert res == {"total": 0, "success": 0, "failed": 0, "duplicates_skipped": 0, "erp_error": None}


def test_summary_adds_up(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    erp = FakeErp([_valid_order("ORD1001"), _valid_order("ORD1002", qty=0), _valid_order("ORD1001")])
    res = run_sync(conn, erp, FakeWms(), settings, sleep=lambda s: None)
    assert res["total"] == res["success"] + res["failed"] + res["duplicates_skipped"]


def test_mixed_batch_independent_outcomes(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    erp = FakeErp([
        _valid_order("ORD1001"),
        _valid_order("ORD1002", qty=0),
        _valid_order("ORD1003", sku="SKU999"),
    ])
    wms = FakeWms(submit_outcomes=[
        WmsResult("WMS-1", False, {"wmsOrderId": "WMS-1", "duplicate": False}),
        PermanentError("UNKNOWN_SKU", "bad sku"),
    ])
    res = run_sync(conn, erp, wms, settings, sleep=lambda s: None)
    assert res == {"total": 3, "success": 1, "failed": 2, "duplicates_skipped": 0, "erp_error": None}


def test_retry_failed_only_retries_retryable(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    process_order(conn, _valid_order("ORD_VAL", qty=0), FakeWms(), settings, sleep=lambda s: None)
    wms_fail = FakeWms(submit_outcomes=[TransientError("HTTP_500", "e1"), TransientError("HTTP_500", "e2"), TransientError("HTTP_500", "e3")])
    process_order(conn, _valid_order("ORD_TRANSIENT"), wms_fail, settings, sleep=lambda s: None)

    wms_ok = FakeWms()
    res = retry_failed(conn, wms_ok, settings, sleep=lambda s: None)
    assert res == {"retried": 1, "success": 1, "failed": 0}


def test_retry_failed_succeeds_after_wms_recovers(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    wms_down = FakeWms(submit_outcomes=[TransientError("HTTP_500", "down")] * 3)
    process_order(conn, _valid_order("ORD1001"), wms_down, settings, sleep=lambda s: None)
    res = retry_failed(conn, FakeWms(), settings, sleep=lambda s: None)
    assert res == {"retried": 1, "success": 1, "failed": 0}


def test_retry_unknown_transaction_raises_lookup_error(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    with pytest.raises(LookupError):
        retry_transaction(conn, "TXN-NOPE", FakeWms(), settings, sleep=lambda s: None)


def test_retry_non_retryable_raises_conflict(conn, tmp_path):
    settings = _settings(str(tmp_path / "test.db"))
    process_order(conn, _valid_order("ORD1001"), FakeWms(), settings, sleep=lambda s: None)
    row = transactions.get_by_order_id(conn, "ORD1001")
    with pytest.raises(ConflictError):
        retry_transaction(conn, row["transaction_id"], FakeWms(), settings, sleep=lambda s: None)
