"""FastAPI app factory and routes for the ERP simulator."""

import os
from dotenv import load_dotenv
from fastapi import Body, FastAPI
from fastapi.responses import JSONResponse

from erp_simulator.failure_mode import FailureModeController
from erp_simulator.store import ErpStore, OverShipmentError


def create_app(data_path: str | None = None, seed_path: str | None = None) -> FastAPI:
    """Create an isolated ERP simulator FastAPI application."""
    load_dotenv()
    resolved_data = data_path or os.getenv("ERP_DATA_PATH", "erp_simulator/data/orders.json")
    resolved_seed = seed_path or os.getenv("ERP_SEED_PATH", "erp_simulator/data/orders.seed.json")

    store = ErpStore(resolved_data, resolved_seed)
    mode_ctrl = FailureModeController()
    app = FastAPI(title="ERP Simulator (System A)")

    @app.get("/health")
    def health():
        return {"status": "ok", "service": "erp_simulator", "mode": mode_ctrl.get_mode()}

    @app.post("/admin/mode")
    def set_mode(body: dict = Body(...)):
        mode = body.get("mode")
        try:
            updated = mode_ctrl.set_mode(mode)
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"code": "INVALID_MODE", "message": str(exc)})
        return {"mode": updated}

    @app.get("/erp/orders")
    def list_orders():
        mode = mode_ctrl.get_mode()
        if mode == "down":
            return JSONResponse(status_code=503, content={"code": "ERP_DOWN", "message": "ERP unavailable"})
        orders = store.list_orders()
        if mode == "duplicate_feed" and orders:
            return [orders[0]] + orders
        return orders

    @app.get("/erp/orders/{order_id}")
    def get_order(order_id: str):
        if mode_ctrl.get_mode() == "down":
            return JSONResponse(status_code=503, content={"code": "ERP_DOWN", "message": "ERP unavailable"})
        order = store.get_order(order_id)
        if order is None:
            return JSONResponse(status_code=404, content={"code": "NOT_FOUND", "message": "Order not found"})
        return order

    @app.put("/erp/orders/{order_id}/shipment")
    def update_shipment(order_id: str, shipment: dict = Body(...)):
        if mode_ctrl.get_mode() == "down":
            return JSONResponse(status_code=503, content={"code": "ERP_DOWN", "message": "ERP unavailable"})
        try:
            return store.apply_shipment(order_id, shipment)
        except LookupError as exc:
            return JSONResponse(status_code=404, content={"code": "NOT_FOUND", "message": str(exc)})
        except OverShipmentError as exc:
            return JSONResponse(status_code=422, content={"code": "OVER_SHIPMENT", "message": str(exc)})
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"code": "INVALID_SHIPMENT", "message": str(exc)})

    return app


app = create_app()
