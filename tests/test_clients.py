"""Unit tests for ERP and WMS HTTP clients."""

from unittest.mock import MagicMock
import pytest
import requests

from integration_app.erp_client import ErpClient
from integration_app.errors import PermanentError, TransientError
from integration_app.wms_client import WmsClient, WmsResult


def _mock_response(status_code: int, json_data=None, text: str = "", json_error: bool = False):
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    if json_error:
        resp.json.side_effect = ValueError("invalid json")
    else:
        resp.json.return_value = json_data
    return resp


def test_timeout_becomes_transient_error():
    session = MagicMock()
    session.get.side_effect = requests.Timeout("timed out")
    client = ErpClient("http://erp", timeout=1.0, session=session)
    with pytest.raises(TransientError):
        client.fetch_orders()


def test_connection_error_becomes_transient_error():
    session = MagicMock()
    session.post.side_effect = requests.ConnectionError("refused")
    client = WmsClient("http://wms", timeout=1.0, session=session)
    with pytest.raises(TransientError):
        client.submit_order({"externalOrderReference": "ORD1001"})


def test_500_becomes_transient_error():
    session = MagicMock()
    session.post.return_value = _mock_response(500, {"code": "ERR", "message": "boom"}, text="boom")
    client = WmsClient("http://wms", timeout=1.0, session=session)
    with pytest.raises(TransientError):
        client.submit_order({"externalOrderReference": "ORD1001"})


def test_429_becomes_transient_error():
    session = MagicMock()
    session.post.return_value = _mock_response(429, {"message": "rate limit"}, text="rate limit")
    client = WmsClient("http://wms", timeout=1.0, session=session)
    with pytest.raises(TransientError):
        client.submit_order({"externalOrderReference": "ORD1001"})


def test_422_with_code_becomes_permanent_error():
    session = MagicMock()
    session.post.return_value = _mock_response(
        422, {"code": "UNKNOWN_SKU", "message": "Unknown SKU: SKU999"}, text="Unknown SKU"
    )
    client = WmsClient("http://wms", timeout=1.0, session=session)
    with pytest.raises(PermanentError) as exc:
        client.submit_order({"externalOrderReference": "ORD1004"})
    assert exc.value.code == "UNKNOWN_SKU"


def test_422_with_only_detail_becomes_permanent_error_http_422():
    session = MagicMock()
    session.post.return_value = _mock_response(422, {"detail": [{"msg": "missing"}]}, text='{"detail": "bad"}')
    client = WmsClient("http://wms", timeout=1.0, session=session)
    with pytest.raises(PermanentError) as exc:
        client.submit_order({"externalOrderReference": "ORD1001"})
    assert exc.value.code == "HTTP_422"


def test_find_order_404_returns_none():
    session = MagicMock()
    session.get.return_value = _mock_response(404, {"code": "NOT_FOUND", "message": "missing"})
    client = WmsClient("http://wms", timeout=1.0, session=session)
    assert client.find_order("ORD1001") is None


def test_find_order_200_returns_wms_result():
    session = MagicMock()
    session.get.return_value = _mock_response(200, {"wmsOrderId": "WMS-123", "externalOrderReference": "ORD1001"})
    client = WmsClient("http://wms", timeout=1.0, session=session)
    res = client.find_order("ORD1001")
    assert isinstance(res, WmsResult)
    assert res.wms_order_id == "WMS-123"


def test_invalid_json_becomes_transient_error():
    session = MagicMock()
    session.get.return_value = _mock_response(200, text="<html>oops</html>", json_error=True)
    client = ErpClient("http://erp", timeout=1.0, session=session)
    with pytest.raises(TransientError):
        client.fetch_orders()


def test_fetch_orders_dict_instead_of_list_becomes_transient_error():
    session = MagicMock()
    session.get.return_value = _mock_response(200, {"error": "not a list"})
    client = ErpClient("http://erp", timeout=1.0, session=session)
    with pytest.raises(TransientError):
        client.fetch_orders()


def test_update_shipment_404_becomes_permanent_error():
    session = MagicMock()
    session.put.return_value = _mock_response(404, {"code": "NOT_FOUND", "message": "Order not found"})
    client = ErpClient("http://erp", timeout=1.0, session=session)
    with pytest.raises(PermanentError) as exc:
        client.update_shipment("ORD9999", {"shipmentId": "SHIP1"})
    assert exc.value.code == "NOT_FOUND"
