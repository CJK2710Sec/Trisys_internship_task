"""Shared pytest fixtures for unit and end-to-end tests."""

from pathlib import Path
import shutil
import socket
import threading
import time
import pytest
import uvicorn

from erp_simulator.main import create_app as create_erp_app
from integration_app.config import Settings
from integration_app.main import create_app as create_integration_app
from wms_simulator.main import create_app as create_wms_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_server(app, port: int) -> tuple[uvicorn.Server, threading.Thread]:
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10.0
    while not server.started:
        if time.time() > deadline:
            server.should_exit = True
            raise RuntimeError(f"Server on port {port} failed to start")
        time.sleep(0.02)
    return server, thread


@pytest.fixture
def running_stack(tmp_path):
    """Start isolated ERP, WMS, and integration servers on free ports."""
    erp_port = _free_port()
    wms_port = _free_port()
    int_port = _free_port()

    erp_url = f"http://127.0.0.1:{erp_port}"
    wms_url = f"http://127.0.0.1:{wms_port}"
    int_url = f"http://127.0.0.1:{int_port}"

    seed_path = Path("erp_simulator/data/orders.seed.json")
    erp_data = tmp_path / "orders.json"
    shutil.copyfile(seed_path, erp_data)

    erp_app = create_erp_app(data_path=str(erp_data), seed_path=str(seed_path))
    wms_app = create_wms_app(
        db_path=str(tmp_path / "wms.db"),
        integration_base_url=int_url,
        drop_sleep_seconds=2.0,
    )
    settings = Settings(
        erp_base_url=erp_url,
        wms_base_url=wms_url,
        db_path=str(tmp_path / "integration.db"),
        timeout_seconds=1.0,
        retry_max_attempts=3,
        retry_base_delay=0.01,
        allowed_warehouses={"BLR01", "DEL01", "MUM01"},
    )
    int_app = create_integration_app(settings=settings)

    servers = [
        _start_server(erp_app, erp_port),
        _start_server(wms_app, wms_port),
        _start_server(int_app, int_port),
    ]
    try:
        yield {
            "erp": erp_url,
            "wms": wms_url,
            "integration": int_url,
            "erp_data_path": erp_data,
        }
    finally:
        for server, _thread in servers:
            server.should_exit = True
        for _server, thread in servers:
            thread.join(timeout=5.0)
