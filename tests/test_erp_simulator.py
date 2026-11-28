"""Tests for the ERP simulator."""

from pathlib import Path
from fastapi.testclient import TestClient
import pytest

from erp_simulator.main import create_app


@pytest.fixture
def erp_client(tmp_path):
    seed_path = Path("erp_simulator/data/orders.seed.json")
    data_path = tmp_path / "orders.json"
    app = create_app(data_path=str(data_path), seed_path=str(seed_path))
    return TestClient(app)


def test_list_returns_seed_orders(erp_client):
    resp = erp_client.get("/erp/orders")
    assert resp.status_code == 200
    orders = resp.json()
    assert len(orders) == 6
    assert [o["orderId"] for o in orders] == ["ORD1001", "ORD1002", "ORD1003", "ORD1004", "ORD1005", "ORD1006"]


def test_unknown_order_returns_404(erp_client):
    assert erp_client.get("/erp/orders/ORD9999").status_code == 404


def test_down_mode_returns_503_but_admin_and_health_work(erp_client):
    assert erp_client.post("/admin/mode", json={"mode": "down"}).status_code == 200
    assert erp_client.get("/erp/orders").status_code == 503
    assert erp_client.get("/erp/orders/ORD1001").status_code == 503
    assert erp_client.get("/health").status_code == 200

    assert erp_client.post("/admin/mode", json={"mode": "normal"}).status_code == 200
    assert erp_client.get("/erp/orders").status_code == 200


def test_duplicate_feed_mode_repeats_first_order(erp_client):
    erp_client.post("/admin/mode", json={"mode": "duplicate_feed"})
    orders = erp_client.get("/erp/orders").json()
    assert len(orders) == 7
    assert orders[0]["orderId"] == "ORD1001"
    assert orders[1]["orderId"] == "ORD1001"


def test_full_and_partial_and_over_shipment(erp_client):
    r1 = erp_client.put(
        "/erp/orders/ORD1001/shipment",
        json={"orderId": "ORD1001", "shipmentId": "SHIP1", "status": "SHIPPED", "shippedQuantity": 50, "trackingNumber": "TRK1"},
    )
    assert r1.status_code == 200
    assert r1.json() == {"orderId": "ORD1001", "status": "PARTIALLY_SHIPPED", "shippedTotal": 50, "duplicate": False}

    r2 = erp_client.put(
        "/erp/orders/ORD1001/shipment",
        json={"orderId": "ORD1001", "shipmentId": "SHIP2", "status": "SHIPPED", "shippedQuantity": 20, "trackingNumber": "TRK2"},
    )
    assert r2.status_code == 200
    assert r2.json() == {"orderId": "ORD1001", "status": "SHIPPED", "shippedTotal": 70, "duplicate": False}

    # Over-shipment rejected
    r_over = erp_client.put(
        "/erp/orders/ORD1001/shipment",
        json={"orderId": "ORD1001", "shipmentId": "SHIP3", "status": "SHIPPED", "shippedQuantity": 1, "trackingNumber": "TRK3"},
    )
    assert r_over.status_code == 422
    assert r_over.json()["code"] == "OVER_SHIPMENT"

    # Duplicate shipmentId returns 200 duplicate: true
    r_dup = erp_client.put(
        "/erp/orders/ORD1001/shipment",
        json={"orderId": "ORD1001", "shipmentId": "SHIP1", "status": "SHIPPED", "shippedQuantity": 50, "trackingNumber": "TRK1"},
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["duplicate"] is True


@pytest.mark.parametrize("bad_qty", [0, -5, 2.5, "50", True])
def test_shipment_invalid_quantity_returns_422(erp_client, bad_qty):
    resp = erp_client.put(
        "/erp/orders/ORD1001/shipment",
        json={"orderId": "ORD1001", "shipmentId": "SHIP1", "shippedQuantity": bad_qty},
    )
    assert resp.status_code == 422


def test_shipment_unknown_order_returns_404(erp_client):
    resp = erp_client.put(
        "/erp/orders/ORD9999/shipment",
        json={"orderId": "ORD9999", "shipmentId": "SHIP1", "shippedQuantity": 10},
    )
    assert resp.status_code == 404
