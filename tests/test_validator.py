"""Unit tests for the order validator."""

import copy
import pytest

from integration_app.validator import validate_order

WAREHOUSES = {"BLR01", "DEL01", "MUM01"}


def _valid_order():
    return {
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


def test_valid_order_returns_no_issues():
    assert validate_order(_valid_order(), WAREHOUSES) == []


def test_non_dict_order_rejected():
    issues = validate_order(["not", "a", "dict"], WAREHOUSES)
    assert len(issues) == 1
    assert issues[0].field == "order"


def test_missing_order_id():
    order = _valid_order()
    order["orderId"] = "   "
    issues = validate_order(order, WAREHOUSES)
    assert any(i.field == "orderId" for i in issues)


def test_non_string_order_id_rejected():
    order = _valid_order()
    order["orderId"] = 1001
    issues = validate_order(order, WAREHOUSES)
    assert any(i.field == "orderId" for i in issues)


def test_missing_customer_id():
    order = _valid_order()
    del order["customerId"]
    issues = validate_order(order, WAREHOUSES)
    assert any(i.field == "customerId" for i in issues)


def test_invalid_warehouse():
    order = _valid_order()
    order["warehouse"] = "XYZ99"
    issues = validate_order(order, WAREHOUSES)
    assert any(i.field == "warehouse" for i in issues)


@pytest.mark.parametrize("bad_qty", [0, -3, 2.5, "50", True, False, None])
def test_quantity_zero_negative_float_string_bool_rejected(bad_qty):
    order = _valid_order()
    order["items"][0]["quantity"] = bad_qty
    issues = validate_order(order, WAREHOUSES)
    assert any("quantity" in i.field for i in issues)


@pytest.mark.parametrize("bad_date", ["2026-13-45", "05/12/2026", "2026-1-5", "20261205", 20261205])
def test_bad_date_formats_rejected(bad_date):
    order = _valid_order()
    order["deliveryDate"] = bad_date
    issues = validate_order(order, WAREHOUSES)
    assert any(i.field == "deliveryDate" for i in issues)


def test_delivery_before_order_date_rejected():
    order = _valid_order()
    order["orderDate"] = "2026-12-05"
    order["deliveryDate"] = "2026-11-25"
    issues = validate_order(order, WAREHOUSES)
    assert any(i.field == "deliveryDate" for i in issues)


def test_empty_items_rejected():
    order = _valid_order()
    order["items"] = []
    issues = validate_order(order, WAREHOUSES)
    assert any(i.field == "items" for i in issues)


def test_item_not_a_dict_rejected():
    order = _valid_order()
    order["items"] = ["SKU100"]
    issues = validate_order(order, WAREHOUSES)
    assert any("items[0]" in i.field for i in issues)


def test_duplicate_sku_in_order_rejected():
    order = _valid_order()
    order["items"][1]["sku"] = "SKU100"
    issues = validate_order(order, WAREHOUSES)
    assert any("sku" in i.field for i in issues)


@pytest.mark.parametrize("bad_sku", ["SKU100\n", "SKU१००", "BAD100", ""])
def test_sku_with_newline_or_unicode_digits_rejected(bad_sku):
    order = _valid_order()
    order["items"][0]["sku"] = bad_sku
    issues = validate_order(order, WAREHOUSES)
    assert any("sku" in i.field for i in issues)


def test_bad_unit_rejected():
    order = _valid_order()
    order["items"][0]["unit"] = "KG"
    issues = validate_order(order, WAREHOUSES)
    assert any("unit" in i.field for i in issues)


def test_missing_items_key_does_not_crash():
    order = _valid_order()
    del order["items"]
    issues = validate_order(order, WAREHOUSES)
    assert any(i.field == "items" for i in issues)


def test_multiple_problems_all_reported():
    order = {
        "orderId": "",
        "customerId": "",
        "warehouse": "BAD",
        "orderDate": "bad",
        "deliveryDate": "bad",
        "items": [{"sku": "BAD", "quantity": -1, "unit": "KG"}],
    }
    issues = validate_order(order, WAREHOUSES)
    fields = {i.field for i in issues}
    assert "orderId" in fields
    assert "customerId" in fields
    assert "warehouse" in fields
    assert "orderDate" in fields
    assert "deliveryDate" in fields
    assert any("sku" in f for f in fields)
    assert any("quantity" in f for f in fields)
    assert any("unit" in f for f in fields)
