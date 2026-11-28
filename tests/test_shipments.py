"""Tests for shipment confirmation handling."""

import pytest

from integration_app.db import get_connection, init_db
from integration_app.errors import ConflictError, PermanentError, TransientError
from integration_app.shipments import list_shipments, push_pending_shipments, receive_shipment
from integration_app import transactions


class FakeErpForShipments:
    def __init__(self, outcomes=None):
        self.calls = []
        self._outcomes = list(outcomes or [])

    def update_shipment(self, order_id, shipment):
        self.calls.append((order_id, shipment))
        if self._outcomes:
            outcome = self._outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome


@pytest.fixture
def conn(tmp_path):
    db_file = str(tmp_path / "test.db")
    init_db(db_file)
    c = get_connection(db_file)
    yield c
    c.close()


def _seed_success_order(conn, order_id="ORD1001"):
    txn_id = transactions.create_pending(conn, order_id, {"orderId": order_id}, "h1")
    transactions.mark_success(conn, txn_id, f"WMS-{order_id}", {"wmsOrderId": f"WMS-{order_id}"})
    return txn_id


def _shipment(order_id="ORD1001", shipment_id="SHIP5001", qty=70):
    return {
        "orderId": order_id,
        "shipmentId": shipment_id,
        "status": "SHIPPED",
        "shippedQuantity": qty,
        "trackingNumber": "TRK12345",
    }


def test_happy_path_sets_erp_updated(conn):
    _seed_success_order(conn)
    erp = FakeErpForShipments()
    res = receive_shipment(conn, _shipment(), erp)
    assert res == {"shipmentId": "SHIP5001", "erpUpdateStatus": "ERP_UPDATED"}
    assert len(erp.calls) == 1


def test_unknown_order_raises_lookup_error(conn):
    with pytest.raises(LookupError):
        receive_shipment(conn, _shipment(order_id="ORD9999"), FakeErpForShipments())


def test_failed_order_raises_conflict_error(conn):
    txn_id = transactions.create_pending(conn, "ORD1003", {"orderId": "ORD1003"}, "h1")
    transactions.mark_failed(conn, txn_id, "VALIDATION", "bad qty", False)
    with pytest.raises(ConflictError):
        receive_shipment(conn, _shipment(order_id="ORD1003"), FakeErpForShipments())


def test_repeated_shipment_id_calls_erp_once(conn):
    _seed_success_order(conn)
    erp = FakeErpForShipments()
    r1 = receive_shipment(conn, _shipment(), erp)
    r2 = receive_shipment(conn, _shipment(), erp)
    assert r1 == r2
    assert len(erp.calls) == 1


def test_erp_down_leaves_pending_then_push_pending_updates(conn):
    _seed_success_order(conn)
    erp_down = FakeErpForShipments(outcomes=[TransientError("ERP_CONNECTION_ERROR", "down")])
    res = receive_shipment(conn, _shipment(), erp_down)
    assert res == {"shipmentId": "SHIP5001", "erpUpdateStatus": "PENDING_ERP"}

    rows = list_shipments(conn)
    assert rows[0]["attempts"] == 1
    assert "down" in rows[0]["last_error"]

    erp_ok = FakeErpForShipments()
    pushed = push_pending_shipments(conn, erp_ok)
    assert pushed == {"pushed": 1, "still_pending": 0}
    assert list_shipments(conn)[0]["erp_update_status"] == "ERP_UPDATED"


def test_permanent_error_sets_erp_rejected_and_push_pending_skips(conn):
    _seed_success_order(conn)
    erp_reject = FakeErpForShipments(outcomes=[PermanentError("OVER_SHIPMENT", "too many")])
    res = receive_shipment(conn, _shipment(), erp_reject)
    assert res == {"shipmentId": "SHIP5001", "erpUpdateStatus": "ERP_REJECTED"}

    erp_ok = FakeErpForShipments()
    pushed = push_pending_shipments(conn, erp_ok)
    assert pushed == {"pushed": 0, "still_pending": 0}
    assert len(erp_ok.calls) == 0


@pytest.mark.parametrize("bad_qty", [-1, 0, 2.5, "70", True, False])
def test_invalid_quantity_raises_value_error(conn, bad_qty):
    _seed_success_order(conn)
    with pytest.raises(ValueError):
        receive_shipment(conn, _shipment(qty=bad_qty), FakeErpForShipments())


def test_missing_shipment_id_raises_value_error(conn):
    _seed_success_order(conn)
    bad = _shipment()
    del bad["shipmentId"]
    with pytest.raises(ValueError):
        receive_shipment(conn, bad, FakeErpForShipments())
