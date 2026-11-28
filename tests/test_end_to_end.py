"""End-to-end tests running all three FastAPI services over HTTP."""

import json
import requests


def _by_order(txns: list[dict]) -> dict[str, dict]:
    return {t["order_id"]: t for t in txns}


def test_e2e_seed_data_sync(running_stack):
    r = requests.post(f"{running_stack['integration']}/integration/sync", timeout=5)
    assert r.status_code == 200
    assert r.json() == {"total": 6, "success": 2, "failed": 4, "duplicates_skipped": 0, "erp_error": None}

    txns = _by_order(requests.get(f"{running_stack['integration']}/integration/transactions", timeout=5).json())
    assert txns["ORD1001"]["status"] == "SUCCESS"
    assert txns["ORD1002"]["status"] == "SUCCESS"
    assert txns["ORD1003"]["failure_type"] == "VALIDATION"
    assert txns["ORD1004"]["failure_type"] == "WMS_REJECTED"
    assert txns["ORD1005"]["failure_type"] == "VALIDATION"
    assert txns["ORD1006"]["failure_type"] == "VALIDATION"


def test_e2e_second_sync_is_idempotent(running_stack):
    requests.post(f"{running_stack['integration']}/integration/sync", timeout=5)
    r2 = requests.post(f"{running_stack['integration']}/integration/sync", timeout=5)
    assert r2.json() == {"total": 6, "success": 0, "failed": 0, "duplicates_skipped": 6, "erp_error": None}


def test_e2e_duplicate_feed(running_stack):
    requests.post(f"{running_stack['erp']}/admin/mode", json={"mode": "duplicate_feed"}, timeout=5)
    r = requests.post(f"{running_stack['integration']}/integration/sync", timeout=5)
    assert r.json() == {"total": 7, "success": 2, "failed": 4, "duplicates_skipped": 1, "erp_error": None}


def test_e2e_unknown_sku_ord1004(running_stack):
    requests.post(f"{running_stack['integration']}/integration/sync", timeout=5)
    txns = _by_order(requests.get(f"{running_stack['integration']}/integration/transactions", timeout=5).json())
    assert txns["ORD1004"]["status"] == "FAILED"
    assert txns["ORD1004"]["failure_type"] == "WMS_REJECTED"
    assert txns["ORD1004"]["retryable"] == 0
    assert requests.get(f"{running_stack['wms']}/wms/orders/ORD1004", timeout=5).status_code == 404


def test_e2e_wms_http500_then_success(running_stack):
    requests.post(f"{running_stack['wms']}/admin/mode", json={"mode": "http500", "count": 2}, timeout=5)
    r = requests.post(f"{running_stack['integration']}/integration/sync", timeout=10)
    assert r.json()["success"] == 2
    txns = _by_order(requests.get(f"{running_stack['integration']}/integration/transactions", timeout=5).json())
    assert txns["ORD1001"]["attempts"] == 3
    assert txns["ORD1001"]["status"] == "SUCCESS"


def test_e2e_wms_down_then_retry_failed(running_stack):
    requests.post(f"{running_stack['wms']}/admin/mode", json={"mode": "http500", "count": 20}, timeout=5)
    r1 = requests.post(f"{running_stack['integration']}/integration/sync", timeout=10)
    assert r1.json()["success"] == 0

    requests.post(f"{running_stack['wms']}/admin/mode", json={"mode": "normal"}, timeout=5)
    r2 = requests.post(f"{running_stack['integration']}/integration/retry-failed", timeout=10)
    assert r2.json() == {"retried": 3, "success": 2, "failed": 1}


def test_e2e_drop_response_reconciles(running_stack):
    requests.post(f"{running_stack['wms']}/admin/mode", json={"mode": "drop_response", "count": 1}, timeout=5)
    r = requests.post(f"{running_stack['integration']}/integration/sync", timeout=10)
    assert r.json()["success"] == 2

    txns = _by_order(requests.get(f"{running_stack['integration']}/integration/transactions", timeout=5).json())
    detail = requests.get(
        f"{running_stack['integration']}/integration/transactions/{txns['ORD1001']['transaction_id']}", timeout=5
    ).json()
    assert any(e["event_type"] == "RECONCILED_FOUND" for e in detail["events"])
    assert requests.get(f"{running_stack['wms']}/wms/orders/ORD1001", timeout=5).status_code == 200


def test_e2e_erp_down(running_stack):
    requests.post(f"{running_stack['erp']}/admin/mode", json={"mode": "down"}, timeout=5)
    r = requests.post(f"{running_stack['integration']}/integration/sync", timeout=5)
    assert r.json()["erp_error"] is not None
    assert r.json()["total"] == 0
    assert requests.get(f"{running_stack['integration']}/integration/transactions", timeout=5).json() == []


def test_e2e_partial_failure_mixed_batch(running_stack):
    r = requests.post(f"{running_stack['integration']}/integration/sync", timeout=5)
    data = r.json()
    assert data["success"] == 2
    assert data["failed"] == 4


def test_e2e_ship_and_confirm_round_trip(running_stack):
    requests.post(f"{running_stack['integration']}/integration/sync", timeout=5)
    ship_resp = requests.post(f"{running_stack['wms']}/wms/orders/ORD1001/ship", timeout=5)
    assert ship_resp.status_code == 200
    assert ship_resp.json()["callbackStatus"] == 200

    erp_order = requests.get(f"{running_stack['erp']}/erp/orders/ORD1001", timeout=5).json()
    assert erp_order["status"] == "SHIPPED"


def test_e2e_partial_then_full_shipment(running_stack):
    requests.post(f"{running_stack['integration']}/integration/sync", timeout=5)
    requests.post(f"{running_stack['wms']}/wms/orders/ORD1001/ship", json={"quantity": 50}, timeout=5)
    erp1 = requests.get(f"{running_stack['erp']}/erp/orders/ORD1001", timeout=5).json()
    assert erp1["status"] == "PARTIALLY_SHIPPED"

    requests.post(f"{running_stack['wms']}/wms/orders/ORD1001/ship", json={"quantity": 20}, timeout=5)
    erp2 = requests.get(f"{running_stack['erp']}/erp/orders/ORD1001", timeout=5).json()
    assert erp2["status"] == "SHIPPED"


def test_e2e_shipment_while_erp_down_then_push_pending(running_stack):
    requests.post(f"{running_stack['integration']}/integration/sync", timeout=5)
    requests.post(f"{running_stack['erp']}/admin/mode", json={"mode": "down"}, timeout=5)

    requests.post(f"{running_stack['wms']}/wms/orders/ORD1001/ship", timeout=5)
    shipments = requests.get(f"{running_stack['integration']}/integration/shipments", timeout=5).json()
    assert shipments[0]["erp_update_status"] == "PENDING_ERP"

    requests.post(f"{running_stack['erp']}/admin/mode", json={"mode": "normal"}, timeout=5)
    push = requests.post(f"{running_stack['integration']}/integration/shipments/push-pending", timeout=5).json()
    assert push == {"pushed": 1, "still_pending": 0}
    erp_order = requests.get(f"{running_stack['erp']}/erp/orders/ORD1001", timeout=5).json()
    assert erp_order["status"] == "SHIPPED"
