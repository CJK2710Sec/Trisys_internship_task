"""JSON file store for ERP orders with atomic writes and shipment updates."""

import json
import os
from pathlib import Path
import shutil
import tempfile
import threading


class OverShipmentError(Exception):
    """Raised when a shipment would exceed the total ordered quantity."""


def _validate_shipment_input(order_id: str, shipment: dict) -> tuple[str, int]:
    body_order_id = shipment.get("orderId")
    if body_order_id is not None:
        if not isinstance(body_order_id, str) or body_order_id.strip() != order_id:
            raise ValueError("orderId in body does not match URL")
    shipment_id = shipment.get("shipmentId")
    qty = shipment.get("shippedQuantity")
    if not isinstance(shipment_id, str) or not shipment_id.strip():
        raise ValueError("shipmentId must be a non-empty string")
    if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
        raise ValueError("shippedQuantity must be a positive integer")
    return shipment_id.strip(), qty


def _ordered_total(target: dict) -> int:
    total = 0
    for item in target.get("items", []):
        qty = item.get("quantity", 0) if isinstance(item, dict) else 0
        if isinstance(qty, bool) or not isinstance(qty, int):
            raise ValueError("Order contains non-integer item quantity")
        total += qty
    return total


class ErpStore:
    """Thread-safe JSON file repository for ERP orders."""

    def __init__(self, data_path: str, seed_path: str) -> None:
        self._data_path = Path(data_path)
        self._seed_path = Path(seed_path)
        self._lock = threading.Lock()
        self._ensure_data_file()

    def _ensure_data_file(self) -> None:
        if not self._data_path.exists():
            self._data_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self._seed_path, self._data_path)

    def _read_orders(self) -> list[dict]:
        self._ensure_data_file()
        with self._data_path.open("r", encoding="utf-8") as f:
            return json.load(f)

    def _write_orders_atomic(self, orders: list[dict]) -> None:
        self._data_path.parent.mkdir(parents=True, exist_ok=True)
        # Write to a temp file in the same directory so os.replace is atomic.
        fd, tmp_name = tempfile.mkstemp(dir=str(self._data_path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(orders, f, indent=2)
            os.replace(tmp_name, self._data_path)
        except Exception:
            if os.path.exists(tmp_name):
                os.remove(tmp_name)
            raise

    def list_orders(self) -> list[dict]:
        with self._lock:
            return self._read_orders()

    def get_order(self, order_id: str) -> dict | None:
        with self._lock:
            for order in self._read_orders():
                if order.get("orderId") == order_id:
                    return order
            return None

    def apply_shipment(self, order_id: str, shipment: dict) -> dict:
        """Apply a shipment idempotently and update the ERP order status."""
        shipment_id, qty = _validate_shipment_input(order_id, shipment)
        with self._lock:
            orders = self._read_orders()
            target = next((o for o in orders if o.get("orderId") == order_id), None)
            if target is None:
                raise LookupError(f"Order {order_id} not found")

            shipments = target.setdefault("shipments", [])
            shipped_total = sum(s["shippedQuantity"] for s in shipments)
            if any(s["shipmentId"] == shipment_id for s in shipments):
                return {"orderId": order_id, "status": target.get("status", "NEW"), "shippedTotal": shipped_total, "duplicate": True}

            ordered_total = _ordered_total(target)
            new_total = shipped_total + qty
            if new_total > ordered_total:
                raise OverShipmentError(f"Shipped total {new_total} exceeds ordered total {ordered_total}")

            shipments.append({"shipmentId": shipment_id, "shippedQuantity": qty, "trackingNumber": shipment.get("trackingNumber")})
            new_status = "SHIPPED" if new_total == ordered_total else "PARTIALLY_SHIPPED"
            target["status"] = new_status
            self._write_orders_atomic(orders)
            return {"orderId": order_id, "status": new_status, "shippedTotal": new_total, "duplicate": False}
