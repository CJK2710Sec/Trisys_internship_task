"""Tests for the WMS simulator."""

from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
import pytest
import requests

from wms_simulator.main import create_app


@pytest.fixture
def wms_client(tmp_path):
    db_path = str(tmp_path / "wms.db")
    app = create_app(
        db_path=db_path,
        integration_base_url="http://localhost:9999",
        drop_sleep_seconds=0.3,
    )
    return TestClient(app)


def _sample_wms_order(ref="ORD1001", sku="SKU100", warehouse="BLR01"):
    return {
        "externalOrderReference": ref,
        "customerReference": "CUST101",
        "warehouseCode": warehouse,
        "requestedDeliveryDate": "2026-12-05",
        "products": [
            {"productCode": sku, "requestedQuantity": 50, "unitOfMeasure": "EA"},
            {"productCode": "SKU200", "requestedQuantity": 20, "unitOfMeasure": "EA"},
        ],
    }


def test_create_order_and_duplicate(wms_client):
    r1 = wms_client.post("/wms/orders", json=_sample_wms_order())
    assert r1.status_code == 201
    data1 = r1.json()
    assert data1["duplicate"] is False
    assert data1["wmsOrderId"].startswith("WMS-")

    r2 = wms_client.post("/wms/orders", json=_sample_wms_order())
    assert r2.status_code == 200
    data2 = r2.json()
    assert data2["duplicate"] is True
    assert data2["wmsOrderId"] == data1["wmsOrderId"]


def test_unknown_sku_and_warehouse_return_422(wms_client):
    r_sku = wms_client.post("/wms/orders", json=_sample_wms_order(ref="ORD1004", sku="SKU999"))
    assert r_sku.status_code == 422
    assert r_sku.json()["code"] == "UNKNOWN_SKU"
    assert wms_client.get("/wms/orders/ORD1004").status_code == 404

    r_wh = wms_client.post("/wms/orders", json=_sample_wms_order(ref="ORD1005", warehouse="XYZ99"))
    assert r_wh.status_code == 422
    assert r_wh.json()["code"] == "UNKNOWN_WAREHOUSE"


def test_http500_mode_counts_down(wms_client):
    wms_client.post("/admin/mode", json={"mode": "http500", "count": 2})
    assert wms_client.post("/wms/orders", json=_sample_wms_order()).status_code == 500
    assert wms_client.post("/wms/orders", json=_sample_wms_order()).status_code == 500
    assert wms_client.post("/wms/orders", json=_sample_wms_order()).status_code == 201


def test_drop_response_saves_order_and_does_not_block_get(wms_client):
    wms_client.post("/admin/mode", json={"mode": "drop_response", "count": 1})
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_post = pool.submit(wms_client.post, "/wms/orders", json=_sample_wms_order(ref="ORD_DROP"))
        fut_get = pool.submit(wms_client.get, "/health")
        assert fut_get.result().status_code == 200
        assert fut_post.result().status_code == 201

    stored = wms_client.get("/wms/orders/ORD_DROP")
    assert stored.status_code == 200
    assert stored.json()["externalOrderReference"] == "ORD_DROP"


def test_ship_full_partial_invalid_and_callback_failed(wms_client, monkeypatch):
    wms_client.post("/wms/orders", json=_sample_wms_order(ref="ORD1001"))
    wms_client.post("/wms/orders", json=_sample_wms_order(ref="ORD1002"))

    captured = []

    class FakeResp:
        status_code = 200

        def json(self):
            return {"erpUpdateStatus": "ERP_UPDATED"}

    def fake_post(url, json=None, timeout=None):
        captured.append((url, json))
        return FakeResp()

    monkeypatch.setattr("wms_simulator.shipper.requests.post", fake_post)

    r_full = wms_client.post("/wms/orders/ORD1001/ship")
    assert r_full.status_code == 200
    body = r_full.json()
    assert body["callbackStatus"] == 200
    assert body["shipment"]["shippedQuantity"] == 70
    assert body["shipment"]["status"] == "SHIPPED"

    # Shipping an already fully shipped order is rejected with 422.
    assert wms_client.post("/wms/orders/ORD1001/ship").status_code == 422

    r_partial = wms_client.post("/wms/orders/ORD1002/ship", json={"quantity": 30})
    assert r_partial.status_code == 200
    assert r_partial.json()["shipment"]["status"] == "PARTIALLY_SHIPPED"
    assert r_partial.json()["shipment"]["shippedQuantity"] == 30

    assert wms_client.post("/wms/orders/ORD1002/ship", json={"quantity": 0}).status_code == 422
    assert wms_client.post("/wms/orders/ORD1002/ship", json={"quantity": 41}).status_code == 422
    assert wms_client.post("/wms/orders/NO_SUCH/ship").status_code == 404

    def fail_post(url, json=None, timeout=None):
        raise requests.ConnectionError("unreachable")

    monkeypatch.setattr("wms_simulator.shipper.requests.post", fail_post)
    r_fail = wms_client.post("/wms/orders/ORD1002/ship")
    assert r_fail.status_code == 502
    assert r_fail.json()["code"] == "CALLBACK_FAILED"
