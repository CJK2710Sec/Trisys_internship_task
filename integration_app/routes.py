"""HTTP route definitions for the integration app."""

from fastapi import APIRouter, Body, Query
from fastapi.responses import JSONResponse

from integration_app.config import Settings
from integration_app.db import get_connection
from integration_app.erp_client import ErpClient
from integration_app.errors import ConflictError
from integration_app.orchestrator import retry_failed, retry_transaction, run_sync
from integration_app.shipments import list_shipments, push_pending_shipments, receive_shipment
from integration_app import transactions
from integration_app.wms_client import WmsClient

VALID_STATUSES = {"PENDING", "PROCESSING", "SUCCESS", "FAILED"}


def build_router(settings: Settings, erp: ErpClient, wms: WmsClient) -> APIRouter:
    """Create the integration API router with plain synchronous routes."""
    router = APIRouter()

    @router.get("/health")
    def health():
        return {"status": "ok", "service": "integration_app"}

    @router.post("/integration/sync")
    def sync_orders():
        conn = get_connection(settings.db_path)
        try:
            return run_sync(conn, erp, wms, settings)
        finally:
            conn.close()

    @router.get("/integration/transactions")
    def get_transactions(status: str | None = Query(default=None)):
        if status is not None and status not in VALID_STATUSES:
            return JSONResponse(status_code=422, content={"code": "INVALID_STATUS", "message": f"Invalid status: {status}"})
        conn = get_connection(settings.db_path)
        try:
            return [dict(row) for row in transactions.list_transactions(conn, status)]
        finally:
            conn.close()

    @router.get("/integration/transactions/{txn_id}")
    def get_transaction_detail(txn_id: str):
        conn = get_connection(settings.db_path)
        try:
            row = transactions.get_by_id(conn, txn_id)
            if row is None:
                return JSONResponse(status_code=404, content={"code": "NOT_FOUND", "message": "Transaction not found"})
            data = dict(row)
            data["events"] = [dict(e) for e in transactions.get_events(conn, txn_id)]
            return data
        finally:
            conn.close()

    @router.post("/integration/transactions/{txn_id}/retry")
    def retry_one(txn_id: str):
        conn = get_connection(settings.db_path)
        try:
            outcome = retry_transaction(conn, txn_id, wms, settings)
            return {"transactionId": txn_id, "outcome": outcome}
        except LookupError as exc:
            return JSONResponse(status_code=404, content={"code": "NOT_FOUND", "message": str(exc)})
        except ConflictError as exc:
            return JSONResponse(status_code=409, content={"code": "CONFLICT", "message": exc.message})
        finally:
            conn.close()

    @router.post("/integration/retry-failed")
    def retry_all_failed():
        conn = get_connection(settings.db_path)
        try:
            return retry_failed(conn, wms, settings)
        finally:
            conn.close()

    @router.post("/integration/shipments")
    def post_shipment(shipment: dict = Body(...)):
        conn = get_connection(settings.db_path)
        try:
            return receive_shipment(conn, shipment, erp)
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"code": "INVALID_SHIPMENT", "message": str(exc)})
        except LookupError as exc:
            return JSONResponse(status_code=404, content={"code": "NOT_FOUND", "message": str(exc)})
        except ConflictError as exc:
            return JSONResponse(status_code=409, content={"code": "CONFLICT", "message": exc.message})
        finally:
            conn.close()

    @router.get("/integration/shipments")
    def get_shipments():
        conn = get_connection(settings.db_path)
        try:
            return [dict(row) for row in list_shipments(conn)]
        finally:
            conn.close()

    @router.post("/integration/shipments/push-pending")
    def post_push_pending():
        conn = get_connection(settings.db_path)
        try:
            return push_pending_shipments(conn, erp)
        finally:
            conn.close()

    return router
