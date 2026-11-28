"""Order mapper applying field_map tables to build WMS payloads."""

from integration_app import field_map


def map_order(erp_order: dict) -> dict:
    """Transform a validated ERP order dict into the WMS payload format."""
    wms_order: dict = {}
    for erp_key, (wms_key, transform) in field_map.ORDER_FIELD_MAP.items():
        if erp_key in erp_order:
            wms_order[wms_key] = transform(erp_order[erp_key])

    erp_items_key, wms_items_key = field_map.ITEMS_KEY
    raw_items = erp_order.get(erp_items_key, [])
    wms_products: list[dict] = []
    for item in raw_items:
        mapped_item: dict = {}
        for erp_key, (wms_key, transform) in field_map.ITEM_FIELD_MAP.items():
            if erp_key in item:
                mapped_item[wms_key] = transform(item[erp_key])
        wms_products.append(mapped_item)

    wms_order[wms_items_key] = wms_products
    return wms_order
