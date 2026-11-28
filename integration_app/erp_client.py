"""HTTP client for the ERP simulator."""

import threading
from urllib.parse import quote
import requests

from integration_app.errors import PermanentError, TransientError


def _parse_json_or_transient(resp: requests.Response) -> object:
    try:
        return resp.json()
    except ValueError as exc:
        raise TransientError("INVALID_JSON", f"ERP returned invalid JSON (status {resp.status_code})") from exc


def _raise_for_status(resp: requests.Response) -> None:
    status = resp.status_code
    if 200 <= status < 300:
        return
    if status >= 500 or status in (408, 429):
        raise TransientError(f"HTTP_{status}", resp.text[:200])
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if isinstance(body, dict) and body.get("code"):
        raise PermanentError(str(body["code"]), str(body.get("message") or resp.text[:200]))
    raise PermanentError(f"HTTP_{status}", resp.text[:200])


class ErpClient:
    """Synchronous REST client for System A (ERP)."""

    def __init__(self, base_url: str, timeout: float = 5.0, session: requests.Session | None = None) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be > 0")
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._injected_session = session
        # requests.Session is not thread-safe; keep one session per worker thread.
        self._local = threading.local()

    def _get_session(self) -> requests.Session:
        if self._injected_session is not None:
            return self._injected_session
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            self._local.session = session
        return session

    def fetch_orders(self) -> list:
        """Fetch all customer orders from the ERP simulator."""
        try:
            resp = self._get_session().get(f"{self._base_url}/erp/orders", timeout=self._timeout)
        except requests.RequestException as exc:
            raise TransientError("ERP_CONNECTION_ERROR", str(exc)) from exc
        _raise_for_status(resp)
        data = _parse_json_or_transient(resp)
        if not isinstance(data, list):
            raise TransientError("INVALID_ERP_PAYLOAD", "Expected a JSON list from ERP /erp/orders")
        return data

    def update_shipment(self, order_id: str, shipment: dict) -> None:
        """Send a shipment confirmation update to the ERP simulator."""
        encoded_id = quote(order_id, safe="")
        try:
            resp = self._get_session().put(
                f"{self._base_url}/erp/orders/{encoded_id}/shipment",
                json=shipment,
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            raise TransientError("ERP_CONNECTION_ERROR", str(exc)) from exc
        _raise_for_status(resp)
        if resp.status_code != 204 and resp.text.strip():
            _parse_json_or_transient(resp)
