"""Shipment confirmation builder and callback sender for the WMS simulator."""

import requests

from wms_simulator.store import WmsStore


class ErpRejectedCallbackError(Exception):
    """Raised when integration reports that the ERP rejected the shipment."""


class Shipper:
    """Generates persistent shipment payloads and posts them to the integration callback."""

    def __init__(self, integration_base_url: str, store: WmsStore, timeout: float = 5.0) -> None:
        self._base_url = integration_base_url.rstrip("/")
        self._store = store
        self._timeout = timeout

    def ship_order(self, order: dict, quantity: int | None = None) -> tuple[int, dict]:
        """Build a shipment payload for the order and POST it to the integration app."""
        ref = order["externalOrderReference"]
        total = sum(p["requestedQuantity"] for p in order.get("products", []))
        already_shipped = self._store.get_shipped_total(ref)
        remaining = total - already_shipped
        if remaining <= 0:
            raise ValueError(f"Order {ref} is already fully shipped")

        if quantity is None:
            shipped_qty = remaining
        elif isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0 or quantity > remaining:
            raise ValueError(f"quantity must be an integer between 1 and {remaining}")
        else:
            shipped_qty = quantity

        seq = self._store.next_shipment_seq()
        shipment_id = f"SHIP{seq}"
        tracking = f"TRK{seq + 7344}"
        status = "SHIPPED" if (already_shipped + shipped_qty) == total else "PARTIALLY_SHIPPED"
        payload = {
            "orderId": ref,
            "shipmentId": shipment_id,
            "status": status,
            "shippedQuantity": shipped_qty,
            "trackingNumber": tracking,
        }
        resp = requests.post(
            f"{self._base_url}/integration/shipments",
            json=payload,
            timeout=self._timeout,
        )
        try:
            cb_body = resp.json() if hasattr(resp, "json") else {}
        except ValueError:
            cb_body = {}
        if isinstance(cb_body, dict) and cb_body.get("erpUpdateStatus") == "ERP_REJECTED":
            raise ErpRejectedCallbackError(f"ERP rejected shipment {shipment_id}")
        if 200 <= resp.status_code < 300:
            self._store.record_shipment(ref, shipment_id, shipped_qty)
        return resp.status_code, payload
