"""FastAPI app factory and startup initialization for the integration app."""

from fastapi import FastAPI

from integration_app.config import Settings, get_settings
from integration_app.db import init_db
from integration_app.erp_client import ErpClient
from integration_app.routes import build_router
from integration_app.wms_client import WmsClient


def create_app(
    settings: Settings | None = None,
    erp_client: ErpClient | None = None,
    wms_client: WmsClient | None = None,
) -> FastAPI:
    """Create the integration FastAPI app, initialize SQLite, and mount routes."""
    cfg = settings or get_settings()
    init_db(cfg.db_path)
    erp = erp_client or ErpClient(cfg.erp_base_url, timeout=cfg.timeout_seconds)
    wms = wms_client or WmsClient(cfg.wms_base_url, timeout=cfg.timeout_seconds)

    app = FastAPI(title="ERP to WMS Integration Application")
    app.include_router(build_router(cfg, erp, wms))
    return app


app = create_app()
