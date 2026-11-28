"""Launcher script that starts ERP, integration, and WMS servers."""

from pathlib import Path
import subprocess
import sys
import time
import requests

ROOT = Path(__file__).resolve().parent.parent

SERVICES = [
    ("ERP Simulator", "erp_simulator.main:app", 8001),
    ("Integration App", "integration_app.main:app", 8000),
    ("WMS Simulator", "wms_simulator.main:app", 8002),
]


def _wait_for_health(proc: subprocess.Popen, port: int, name: str, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    url = f"http://127.0.0.1:{port}/health"
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{name} exited prematurely with code {proc.returncode}")
        try:
            resp = requests.get(url, timeout=1.0)
            if resp.status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"{name} on port {port} did not become healthy within {timeout}s")


def main() -> None:
    procs: list[subprocess.Popen] = []
    try:
        for name, target, port in SERVICES:
            proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", target, "--host", "127.0.0.1", "--port", str(port)],
                cwd=str(ROOT),
            )
            procs.append(proc)

        for proc, (name, _target, port) in zip(procs, SERVICES):
            _wait_for_health(proc, port, name)

        print("All services are running:")
        for name, _target, port in SERVICES:
            print(f"  {name:18s} http://localhost:{port}/docs")
        print("Press Ctrl+C to stop all services.")

        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\nStopping services...")
    finally:
        for proc in procs:
            proc.terminate()
        for proc in procs:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
