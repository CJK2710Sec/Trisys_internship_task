"""API route tests for the integration app."""

from fastapi.testclient import TestClient
import pytest

from integration_app.config import Settings
from integration_app.main import create_app
from tests.test_orchestrator import FakeErp, FakeWms, _valid_order


@pytest.fixture
def api_client(tmp_path):
    db_file = str(tmp_path / "integration.db")
    settings = Settings(
        erp_base_url="http://erp",
        wms_base_url="http://wms",
        db_path=db_file,
        timeout_seconds=1.0,
        retry_max_attempts=3,
        retry_base_delay=0.0,
        allowed_warehouses={"BLR01", "DEL01", "MUM01"},
    )
    erp = FakeErp([_valid_order("ORD1001"), _valid_order("ORD1002", qty=0)])
    # Add update_shipment on FakeErp for shipment route tests
    erp.update_shipment = lambda order_id, shipment: None
    wms = FakeWms()
    app = create_app(settings=settings, erp_client=erp, wms_client=wms)
    return TestClient(app)


def test_health_returns_ok(api_client):
    resp = api_client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_sync_and_transactions_and_events(api_client):
    sync_resp = api_client.post("/integration/sync")
    assert sync_resp.status_code == 200
    summary = sync_resp.json()
    assert summary["total"] == summary["success"] + summary["failed"] + summary["duplicates_skipped"]
    assert summary["success"] == 1
    assert summary["failed"] == 1

    txns = api_client.get("/integration/transactions").json()
    assert len(txns) == 2

    success_txn = api_client.get("/integration/transactions?status=SUCCESS").json()[0]
    detail = api_client.get(f"/integration/transactions/{success_txn['transaction_id']}").json()
    assert "events" in detail and len(detail["events"]) > 0

    assert api_client.get("/integration/transactions/TXN-NOPE").status_code == 404
    assert api_client.post(f"/integration/transactions/{success_txn['transaction_id']}/retry").status_code == 409
    assert api_client.get("/integration/transactions?status=BOGUS").status_code == 422


def test_shipment_routes_and_push_pending(api_client):
    api_client.post("/integration/sync")
    assert api_client.post("/integration/shipments", json={"orderId": "ORD9999", "shipmentId": "S1", "shippedQuantity": 10}).status_code == 404
    assert api_client.post("/integration/shipments", json={"orderId": "ORD1002", "shipmentId": "S2", "shippedQuantity": 10}).status_code == 409
    assert api_client.post("/integration/shipments", json={"orderId": "ORD1001", "shipmentId": "", "shippedQuantity": 0}).status_code == 422

    ok = api_client.post("/integration/shipments", json={"orderId": "ORD1001", "shipmentId": "S3", "shippedQuantity": 50})
    assert ok.status_code == 200
    assert ok.json() == {"shipmentId": "S3", "erpUpdateStatus": "ERP_UPDATED"}

    push = api_client.post("/integration/shipments/push-pending")
    assert push.status_code == 200
    assert push.json() == {"pushed": 0, "still_pending": 0}
