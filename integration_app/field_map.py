"""Data-driven ERP to WMS field mapping table."""

from typing import Any, Callable


def identity(value: Any) -> Any:
    """Return the input value unchanged."""
    return value


ITEMS_KEY = ("items", "products")

ORDER_FIELD_MAP: dict[str, tuple[str, Callable[[Any], Any]]] = {
    "orderId": ("externalOrderReference", identity),
    "customerId": ("customerReference", identity),
    "warehouse": ("warehouseCode", identity),
    "deliveryDate": ("requestedDeliveryDate", identity),
}

ITEM_FIELD_MAP: dict[str, tuple[str, Callable[[Any], Any]]] = {
    "sku": ("productCode", identity),
    "quantity": ("requestedQuantity", identity),
    "unit": ("unitOfMeasure", identity),
}
