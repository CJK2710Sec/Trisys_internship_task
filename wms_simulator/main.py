"""FastAPI app factory and routes for the WMS simulator."""

import os
import time
from dotenv import load_dotenv
from fastapi import Body, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictInt, field_validator
import requests

from wms_simulator.catalog import KNOWN_SKUS, KNOWN_WAREHOUSES
from wms_simulator.failure_mode import FailureModeController
from wms_simulator.shipper import ErpRejectedCallbackError, Shipper
from wms_simulator.store import WmsStore


def _require_non_blank(v: str) -> str:
    stripped = v.strip()
    if not stripped:
        raise ValueError("must not be blank")
    return stripped


class WmsProductIn(BaseModel):
    """Single product line expected by the WMS."""

    productCode: str = Field(min_length=1)
    requestedQuantity: StrictInt = Field(gt=0)
    unitOfMeasure: str = Field(min_length=1)

    @field_validator("productCode", "unitOfMeasure")
    @classmethod
    def check_non_blank(cls, v: str) -> str:
        return _require_non_blank(v)


class WmsOrderIn(BaseModel):
    """Order payload expected by POST /wms/orders."""

    externalOrderReference: str = Field(min_length=1)
    customerReference: str = Field(min_length=1)
    warehouseCode: str = Field(min_length=1)
    requestedDeliveryDate: str = Field(min_length=1)
    products: list[WmsProductIn] = Field(min_length=1)

    @field_validator("externalOrderReference", "customerReference", "warehouseCode", "requestedDeliveryDate")
    @classmethod
    def check_non_blank(cls, v: str) -> str:
        return _require_non_blank(v)


def create_app(
    db_path: str | None = None,
    integration_base_url: str | None = None,
    drop_sleep_seconds: float | None = None,
) -> FastAPI:
    """Create an isolated WMS simulator FastAPI application."""
    load_dotenv()
    resolved_db = db_path or os.getenv("WMS_DB_PATH") or "wms.db"
    resolved_cb = integration_base_url or os.getenv("INTEGRATION_BASE_URL") or "http://localhost:8000"
    resolved_sleep = (
        drop_sleep_seconds
        if drop_sleep_seconds is not None
        else float(os.getenv("WMS_DROP_SLEEP_SECONDS") or "8")
    )

    store = WmsStore(resolved_db)
    mode_ctrl = FailureModeController()
    shipper = Shipper(resolved_cb, store)
    app = FastAPI(title="WMS Simulator (System B)")

    @app.exception_handler(RequestValidationError)
    def validation_exception_handler(_request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={"code": "INVALID_BODY", "message": str(exc)})

    @app.get("/health")
    def health():
        mode, remaining = mode_ctrl.get_state()
        return {"status": "ok", "service": "wms_simulator", "mode": mode, "remaining": remaining}

    @app.post("/admin/mode")
    def set_mode(body: dict = Body(...)):
        mode = body.get("mode")
        count = body.get("count", 1)
        try:
            updated_mode, remaining = mode_ctrl.set_mode(mode, count)
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"code": "INVALID_MODE", "message": str(exc)})
        return {"mode": updated_mode, "remaining": remaining}

    @app.post("/wms/orders")
    def create_order(order: WmsOrderIn):
        mode = mode_ctrl.consume()
        if mode == "http500":
            return JSONResponse(status_code=500, content={"code": "WMS_INTERNAL_ERROR", "message": "Simulated 500"})

        if order.warehouseCode not in KNOWN_WAREHOUSES:
            return JSONResponse(
                status_code=422,
                content={"code": "UNKNOWN_WAREHOUSE", "message": f"Unknown warehouse: {order.warehouseCode}"},
            )
        for product in order.products:
            if product.productCode not in KNOWN_SKUS:
                return JSONResponse(
                    status_code=422,
                    content={"code": "UNKNOWN_SKU", "message": f"Unknown SKU: {product.productCode}"},
                )

        wms_id, duplicate = store.create_or_get(order.externalOrderReference, order.model_dump())
        if mode == "drop_response":
            # Save first, then sleep past the client timeout to simulate a lost response.
            time.sleep(resolved_sleep)
        status_code = 200 if duplicate else 201
        return JSONResponse(status_code=status_code, content={"wmsOrderId": wms_id, "duplicate": duplicate})

    @app.get("/wms/orders/{ref}")
    def get_order(ref: str):
        order = store.get_by_reference(ref)
        if order is None:
            return JSONResponse(status_code=404, content={"code": "NOT_FOUND", "message": "Order not found"})
        return order

    @app.post("/wms/orders/{ref}/ship")
    def ship_order(ref: str, body: dict | None = Body(default=None)):
        order = store.get_by_reference(ref)
        if order is None:
            return JSONResponse(status_code=404, content={"code": "NOT_FOUND", "message": "Order not found"})
        qty = body.get("quantity") if isinstance(body, dict) else None
        try:
            callback_status, shipment = shipper.ship_order(order, qty)
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"code": "INVALID_QUANTITY", "message": str(exc)})
        except ErpRejectedCallbackError as exc:
            return JSONResponse(status_code=422, content={"code": "ERP_REJECTED", "message": str(exc)})
        except requests.RequestException as exc:
            return JSONResponse(status_code=502, content={"code": "CALLBACK_FAILED", "message": str(exc)})
        return {"callbackStatus": callback_status, "shipment": shipment}

    return app


app = create_app()
