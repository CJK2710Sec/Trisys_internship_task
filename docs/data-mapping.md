# Data Mapping & Validation

## ERP to WMS Field Mapping

Defined as plain data in `integration_app/field_map.py` and executed by `integration_app/mapper.py`.

| ERP Field | WMS Field | Transform / Rule |
|---|---|---|
| `orderId` | `externalOrderReference` | `identity` (also serves as the idempotency key) |
| `customerId` | `customerReference` | `identity` |
| `warehouse` | `warehouseCode` | `identity` |
| `deliveryDate` | `requestedDeliveryDate` | `identity` (validated `YYYY-MM-DD`) |
| `items[]` | `products[]` | `ITEMS_KEY = ("items", "products")`, order preserved |
| `items[].sku` | `products[].productCode` | `identity` |
| `items[].quantity` | `products[].requestedQuantity` | `identity` (validated positive integer) |
| `items[].unit` | `products[].unitOfMeasure` | `identity` |

### Deliberately Not Mapped
- `customerName`, `orderDate`, `items[].description`: The WMS does not require these fields, so they are omitted from the WMS payload while remaining preserved in `integration_transactions.erp_payload`.

## Validation Rules (`integration_app/validator.py`)

Validation runs on the raw ERP dict before Pydantic or mapping so all errors are collected and returned together:
- Order entry must be a JSON object (`dict`).
- `orderId` and `customerId`: non-empty strings (whitespace-only rejected).
- `warehouse`: must be in `ALLOWED_WAREHOUSES` (`BLR01`, `DEL01`, `MUM01`).
- `orderDate` and `deliveryDate`: strict `YYYY-MM-DD` (`[0-9]{4}-[0-9]{2}-[0-9]{2}`) and valid calendar date; `deliveryDate >= orderDate`.
- `items`: non-empty list of dicts.
- `items[].sku`: matches `SKU[0-9]+` (ASCII digits only, no trailing newline) and no duplicate SKUs within the same order.
- `items[].quantity`: real `int` > 0 (rejects `bool`, `float`, `str`, `0`, negatives).
- `items[].unit`: in `UNITS = {"EA", "CS", "BOX"}` (documented assumption).

## How to Add a Field or Transform

Edit `integration_app/field_map.py` only—`mapper.py` does not need changes:
```python
# Add a new order-level field:
ORDER_FIELD_MAP["priority"] = ("orderPriority", identity)

# Or apply a transform to an existing field:
ORDER_FIELD_MAP["warehouse"] = ("warehouseCode", str.upper)
```
