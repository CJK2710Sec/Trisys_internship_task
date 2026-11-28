"""HTTP client for the WMS simulator."""

from dataclasses import dataclass
import threading
from urllib.parse import quote
import requests

from integration_app.errors import PermanentError, TransientError


@dataclass
class WmsResult:
    """Normalized response from WMS order submission or lookup."""

    wms_order_id: str
    duplicate: bool
    raw: dict


def _parse_json_or_transient(resp: requests.Response) -> dict:
    try:
        data = resp.json()
    except ValueError as exc:
        raise TransientError("INVALID_JSON", f"WMS returned invalid JSON (status {resp.status_code})") from exc
    if not isinstance(data, dict):
        raise TransientError("INVALID_JSON", "WMS returned non-object JSON")
    return data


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


def _extract_wms_order_id(data: dict) -> str:
    wms_id = data.get("wmsOrderId")
    if not isinstance(wms_id, str) or not wms_id.strip():
        raise TransientError("INVALID_WMS_RESPONSE", "Missing wmsOrderId in WMS response")
    return wms_id


class WmsClient:
    """Synchronous REST client for System B (WMS)."""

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

    def submit_order(self, payload: dict) -> WmsResult:
        """Submit a transformed order to POST /wms/orders."""
        try:
            resp = self._get_session().post(
                f"{self._base_url}/wms/orders",
                json=payload,
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            raise TransientError("WMS_CONNECTION_ERROR", str(exc)) from exc
        _raise_for_status(resp)
        data = _parse_json_or_transient(resp)
        return WmsResult(
            wms_order_id=_extract_wms_order_id(data),
            duplicate=bool(data.get("duplicate", False)),
            raw=data,
        )

    def find_order(self, reference: str) -> WmsResult | None:
        """Look up an existing WMS order by externalOrderReference; return None on 404."""
        encoded_ref = quote(reference, safe="")
        try:
            resp = self._get_session().get(
                f"{self._base_url}/wms/orders/{encoded_ref}",
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            raise TransientError("WMS_CONNECTION_ERROR", str(exc)) from exc
        if resp.status_code == 404:
            return None
        _raise_for_status(resp)
        data = _parse_json_or_transient(resp)
        return WmsResult(
            wms_order_id=_extract_wms_order_id(data),
            duplicate=True,
            raw=data,
        )
