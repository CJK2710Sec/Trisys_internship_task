"""Raw ERP order validator returning all validation issues."""

from dataclasses import dataclass
from datetime import date
import re

# Assumption: the brief does not specify allowed units, so we define them in one constant.
UNITS = {"EA", "CS", "BOX"}

_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_SKU_RE = re.compile(r"SKU[0-9]+")


@dataclass
class ValidationIssue:
    """Single validation problem found on an ERP order."""

    field: str
    code: str
    message: str


def _is_non_empty_str(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _parse_strict_date(value: object) -> date | None:
    """Parse YYYY-MM-DD strictly; reject single-digit parts or non-calendar dates."""
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    year, month, day = (int(part) for part in value.split("-"))
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _validate_item(idx: int, item: object, seen_skus: set[str]) -> list[ValidationIssue]:
    """Validate one line item and return all issues found."""
    prefix = f"items[{idx}]"
    if not isinstance(item, dict):
        return [ValidationIssue(prefix, "INVALID_ITEM", f"{prefix} must be an object")]

    issues: list[ValidationIssue] = []
    sku = item.get("sku")
    if not isinstance(sku, str) or not _SKU_RE.fullmatch(sku):
        issues.append(ValidationIssue(f"{prefix}.sku", "INVALID_SKU", f"{prefix}.sku must match SKU<digits>"))
    elif sku in seen_skus:
        issues.append(ValidationIssue(f"{prefix}.sku", "DUPLICATE_SKU", f"Duplicate SKU {sku} in order"))
    else:
        seen_skus.add(sku)

    qty = item.get("quantity")
    # bool is a subclass of int in Python, so reject it explicitly.
    if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
        issues.append(
            ValidationIssue(f"{prefix}.quantity", "INVALID_QUANTITY", f"{prefix}.quantity must be a positive integer")
        )

    unit = item.get("unit")
    if not isinstance(unit, str) or unit not in UNITS:
        issues.append(
            ValidationIssue(f"{prefix}.unit", "INVALID_UNIT", f"{prefix}.unit must be one of {sorted(UNITS)}")
        )
    return issues


def validate_order(order: object, allowed_warehouses: set[str]) -> list[ValidationIssue]:
    """Validate a raw ERP order dict and return every validation issue found."""
    if not isinstance(order, dict):
        return [ValidationIssue("order", "INVALID_TYPE", "Order entry must be a JSON object")]

    issues: list[ValidationIssue] = []
    if not _is_non_empty_str(order.get("orderId")):
        issues.append(ValidationIssue("orderId", "MISSING_ORDER_ID", "orderId must be a non-empty string"))
    if not _is_non_empty_str(order.get("customerId")):
        issues.append(ValidationIssue("customerId", "MISSING_CUSTOMER_ID", "customerId must be a non-empty string"))

    warehouse = order.get("warehouse")
    if not isinstance(warehouse, str) or warehouse not in allowed_warehouses:
        issues.append(ValidationIssue("warehouse", "INVALID_WAREHOUSE", f"Unknown warehouse: {warehouse!r}"))

    order_dt = _parse_strict_date(order.get("orderDate"))
    if order_dt is None:
        issues.append(ValidationIssue("orderDate", "INVALID_DATE", "orderDate must be YYYY-MM-DD"))

    delivery_dt = _parse_strict_date(order.get("deliveryDate"))
    if delivery_dt is None:
        issues.append(ValidationIssue("deliveryDate", "INVALID_DATE", "deliveryDate must be YYYY-MM-DD"))
    elif order_dt is not None and delivery_dt < order_dt:
        issues.append(
            ValidationIssue("deliveryDate", "DELIVERY_BEFORE_ORDER", "deliveryDate cannot be earlier than orderDate")
        )

    items = order.get("items")
    if not isinstance(items, list) or len(items) == 0:
        issues.append(ValidationIssue("items", "MISSING_ITEMS", "items must be a non-empty list"))
    else:
        seen_skus: set[str] = set()
        for idx, item in enumerate(items):
            issues.extend(_validate_item(idx, item, seen_skus))

    return issues
