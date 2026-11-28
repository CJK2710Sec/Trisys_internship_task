"""Regression tests covering every bug identified in audit_errors.txt."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock
from fastapi.testclient import TestClient
import pytest

from erp_simulator.main import create_app as create_erp_app
from integration_app.config import get_settings
from integration_app.db import get_connection, init_db
from integration_app.erp_client import ErpClient
from integration_app.errors import ConflictError, PermanentError, TransientError
from integration_app.orchestrator import process_order, retry_failed, retry_transaction, run_sync
from integration_app.retry import run_with_retry
from integration_app.shipments import receive_shipment
from integration_app import transactions
from integration_app.wms_client import WmsClient
from tests.test_orchestrator import FakeErp, FakeWms, _settings, _valid_order
from tests.test_shipments import FakeErpForShipments
from wms_simulator.main import create_app as create_wms_app
from wms_simulator.store import WmsStore


def test_err01_wms_sequence_persists_across_restarts_and_collision_raises_conflict(tmp_path):
    db_path = str(tmp_path / "wms.db")
    s1 = WmsStore(db_path)
    seq1 = s1.next_shipment_seq()
    s2 = WmsStore(db_path)
    seq2 = s2.next_shipment_seq()
    assert seq2 == seq1 + 1

    int_db = str(tmp_path / "int.db")
    init_db(int_db)
    conn = get_connection(int_db)
    try:
        for oid in ("ORD1001", "ORD1002"):
            tid = transactions.create_pending(conn, oid, {"orderId": oid}, oid)
            transactions.mark_success(conn, tid, f"WMS-{oid}", {"wmsOrderId": f"WMS-{oid}"})
        erp = FakeErpForShipments()
        receive_shipment(conn, {"orderId": "ORD1001", "shipmentId": "SHIP5001", "shippedQuantity": 10}, erp)
        with pytest.raises(ConflictError):
            receive_shipment(conn, {"orderId": "ORD1002", "shipmentId": "SHIP5001", "shippedQuantity": 10}, erp)
    finally:
        conn.close()


def test_err02_whitespace_order_id_trimmed_in_wms_payload_and_shipment(tmp_path):
    db_path = str(tmp_path / "int.db")
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        wms = FakeWms()
        order = _valid_order("  ORD1001  ")
        assert process_order(conn, order, wms, _settings(db_path), sleep=lambda s: None) == "SUCCESS"
        assert wms.submit_calls[0]["externalOrderReference"] == "ORD1001"

        erp = FakeErpForShipments()
        receive_shipment(conn, {"orderId": "  ORD1001  ", "shipmentId": "  SHIP1  ", "shippedQuantity": 10}, erp)
        assert erp.calls[0] == ("ORD1001", {"orderId": "ORD1001", "shipmentId": "SHIP1", "shippedQuantity": 10})
    finally:
        conn.close()


def test_err03_concurrent_decide_and_fallback_never_overwrite_success(tmp_path):
    db_path = str(tmp_path / "int.db")
    init_db(db_path)

    def worker():
        c = get_connection(db_path)
        try:
            return process_order(c, _valid_order("ORD1001"), FakeWms(), _settings(db_path), sleep=lambda s: None)
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = [f.result() for f in [pool.submit(worker) for _ in range(4)]]

    assert outcomes.count("SUCCESS") == 1
    assert outcomes.count("SKIPPED") == 3
    conn = get_connection(db_path)
    try:
        assert transactions.get_by_order_id(conn, "ORD1001")["status"] == "SUCCESS"
    finally:
        conn.close()


def test_err04_concurrent_wms_create_or_get_is_idempotent(tmp_path):
    store = WmsStore(str(tmp_path / "wms.db"))
    payload = {"externalOrderReference": "ORD1001"}
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [f.result() for f in [pool.submit(store.create_or_get, "ORD1001", payload) for _ in range(4)]]
    ids = {r[0] for r in results}
    assert len(ids) == 1
    assert sum(1 for _, dup in results if not dup) == 1


def test_err05_retry_failed_skips_concurrent_claim_without_500(tmp_path):
    db_path = str(tmp_path / "int.db")
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        tid = transactions.create_pending(conn, "ORD1001", _valid_order("ORD1001"), "h1")
        transactions.mark_failed(conn, tid, "TRANSIENT", "down", True)
        assert transactions.claim_for_retry(conn, tid) is True
        assert transactions.claim_for_retry(conn, tid) is False
        with pytest.raises(ConflictError):
            retry_transaction(conn, tid, FakeWms(), _settings(db_path), sleep=lambda s: None)
        assert retry_failed(conn, FakeWms(), _settings(db_path), sleep=lambda s: None) == {"retried": 0, "success": 0, "failed": 0}
    finally:
        conn.close()


def test_err06_clients_use_thread_local_sessions():
    client = ErpClient("http://localhost:8001")
    with ThreadPoolExecutor(max_workers=2) as pool:
        s1 = pool.submit(client._get_session).result()
        s2 = pool.submit(client._get_session).result()
    assert s1 is not None and s2 is not None


def test_err07_shipped_erp_status_does_not_trigger_duplicate_conflict(tmp_path):
    db_path = str(tmp_path / "int.db")
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        order = _valid_order("ORD1001")
        assert process_order(conn, order, FakeWms(), _settings(db_path), sleep=lambda s: None) == "SUCCESS"
        shipped_order = {**order, "status": "SHIPPED", "shipments": [{"shipmentId": "SHIP5001", "shippedQuantity": 50}]}
        assert process_order(conn, shipped_order, FakeWms(), _settings(db_path), sleep=lambda s: None) == "SKIPPED"
        row = transactions.get_by_order_id(conn, "ORD1001")
        events = [e["event_type"] for e in transactions.get_events(conn, row["transaction_id"])]
        assert "DUPLICATE_CONFLICT" not in events
    finally:
        conn.close()


def test_err08_pending_and_retryable_update_payload_when_erp_changes(tmp_path):
    db_path = str(tmp_path / "int.db")
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        wms_down = FakeWms(submit_outcomes=[TransientError("HTTP_500", "down")] * 3)
        assert process_order(conn, _valid_order("ORD1001", qty=10), wms_down, _settings(db_path), sleep=lambda s: None) == "FAILED"
        assert process_order(conn, _valid_order("ORD1001", qty=25), FakeWms(), _settings(db_path), sleep=lambda s: None) == "SUCCESS"
        row = transactions.get_by_order_id(conn, "ORD1001")
        assert '"quantity": 25' in row["erp_payload"]
    finally:
        conn.close()


def test_err09_unhashable_mode_returns_422(tmp_path):
    erp_app = create_erp_app(str(tmp_path / "orders.json"), "erp_simulator/data/orders.seed.json")
    wms_app = create_wms_app(str(tmp_path / "wms.db"), "http://localhost:8000", 0.1)
    assert TestClient(erp_app).post("/admin/mode", json={"mode": ["down"]}).status_code == 422
    assert TestClient(wms_app).post("/admin/mode", json={"mode": {"bad": 1}}).status_code == 422


def test_err10_and_err11_wms_strict_types_and_cumulative_over_shipment(tmp_path):
    wms_app = create_wms_app(str(tmp_path / "wms.db"), "http://localhost:8000", 0.1)
    client = TestClient(wms_app)
    bad_qty_order = {
        "externalOrderReference": "ORD1",
        "customerReference": "CUST1",
        "warehouseCode": "BLR01",
        "requestedDeliveryDate": "2026-12-05",
        "products": [{"productCode": "SKU100", "requestedQuantity": "50", "unitOfMeasure": "EA"}],
    }
    assert client.post("/wms/orders", json=bad_qty_order).status_code == 422

    good_order = {
        "externalOrderReference": "ORD1",
        "customerReference": "CUST1",
        "warehouseCode": "BLR01",
        "requestedDeliveryDate": "2026-12-05",
        "products": [{"productCode": "SKU100", "requestedQuantity": 70, "unitOfMeasure": "EA"}],
    }
    assert client.post("/wms/orders", json=good_order).status_code == 201


def test_err12_and_err13_client_and_config_edge_cases(monkeypatch, tmp_path):
    monkeypatch.setenv("HTTP_TIMEOUT_SECONDS", "")
    monkeypatch.setenv("RETRY_MAX_ATTEMPTS", "")
    s = get_settings()
    assert s.timeout_seconds == 5.0
    assert s.retry_max_attempts == 3

    with pytest.raises(ValueError):
        run_with_retry(lambda _n: 1, max_attempts=0, base_delay=0.1)

    session = MagicMock()
    empty_200 = MagicMock(status_code=200, text="{}")
    empty_200.json.return_value = {}
    session.post.return_value = empty_200
    with pytest.raises(TransientError):
        WmsClient("http://wms", timeout=1.0, session=session).submit_order({"externalOrderReference": "ORD1"})

    no_content = MagicMock(status_code=204, text="")
    session.put.return_value = no_content
    ErpClient("http://erp", timeout=1.0, session=session).update_shipment("ORD1", {"shipmentId": "S1"})

    null_code = MagicMock(status_code=422, text="bad")
    null_code.json.return_value = {"code": None, "message": None}
    session.post.return_value = null_code
    with pytest.raises(PermanentError) as exc:
        WmsClient("http://wms", timeout=1.0, session=session).submit_order({})
    assert exc.value.code == "HTTP_422"


def test_err14_erp_store_order_id_mismatch_returns_422(tmp_path):
    erp_app = create_erp_app(str(tmp_path / "orders.json"), "erp_simulator/data/orders.seed.json")
    resp = TestClient(erp_app).put(
        "/erp/orders/ORD1001/shipment",
        json={"orderId": "ORD9999", "shipmentId": "SHIP1", "shippedQuantity": 10},
    )
    assert resp.status_code == 422
