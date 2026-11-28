"""Unit tests for the order mapper."""

from integration_app import field_map
from integration_app.mapper import map_order


def test_maps_brief_example_to_wms_format():
    erp_order = {
        "orderId": "ORD1001",
        "customerId": "CUST101",
        "customerName": "ABC Distributors",
        "warehouse": "BLR01",
        "orderDate": "2026-11-25",
        "deliveryDate": "2026-12-05",
        "items": [
            {"sku": "SKU100", "description": "Product A", "quantity": 50, "unit": "EA"},
            {"sku": "SKU200", "description": "Product B", "quantity": 20, "unit": "EA"},
        ],
    }
    expected = {
        "externalOrderReference": "ORD1001",
        "customerReference": "CUST101",
        "warehouseCode": "BLR01",
        "requestedDeliveryDate": "2026-12-05",
        "products": [
            {"productCode": "SKU100", "requestedQuantity": 50, "unitOfMeasure": "EA"},
            {"productCode": "SKU200", "requestedQuantity": 20, "unitOfMeasure": "EA"},
        ],
    }
    result = map_order(erp_order)
    assert result == expected
    assert "customerName" not in result
    assert "orderDate" not in result
    for product in result["products"]:
        assert "description" not in product


def test_adding_field_to_map_changes_output(monkeypatch):
    monkeypatch.setitem(field_map.ORDER_FIELD_MAP, "priority", ("orderPriority", field_map.identity))
    erp_order = {
        "orderId": "ORD1001",
        "customerId": "CUST101",
        "warehouse": "BLR01",
        "deliveryDate": "2026-12-05",
        "priority": "HIGH",
        "items": [],
    }
    result = map_order(erp_order)
    assert result["orderPriority"] == "HIGH"


def test_transform_is_applied(monkeypatch):
    monkeypatch.setitem(field_map.ORDER_FIELD_MAP, "warehouse", ("warehouseCode", str.upper))
    erp_order = {
        "orderId": "ORD1001",
        "customerId": "CUST101",
        "warehouse": "blr01",
        "deliveryDate": "2026-12-05",
        "items": [],
    }
    result = map_order(erp_order)
    assert result["warehouseCode"] == "BLR01"


def test_item_order_preserved():
    erp_order = {
        "orderId": "ORD1001",
        "customerId": "CUST101",
        "warehouse": "BLR01",
        "deliveryDate": "2026-12-05",
        "items": [
            {"sku": "SKU300", "quantity": 1, "unit": "EA"},
            {"sku": "SKU100", "quantity": 2, "unit": "CS"},
            {"sku": "SKU200", "quantity": 3, "unit": "BOX"},
        ],
    }
    result = map_order(erp_order)
    assert [p["productCode"] for p in result["products"]] == ["SKU300", "SKU100", "SKU200"]
