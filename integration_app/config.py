"""Environment-backed settings for the integration app."""

from dataclasses import dataclass
import os
from dotenv import load_dotenv


def _env_str(key: str, default: str) -> str:
    val = os.getenv(key)
    return val.strip() if val and val.strip() else default


@dataclass
class Settings:
    """Configuration values for the integration application."""

    erp_base_url: str
    wms_base_url: str
    db_path: str
    timeout_seconds: float
    retry_max_attempts: int
    retry_base_delay: float
    allowed_warehouses: set[str]


def get_settings() -> Settings:
    """Load .env if present and return Settings with code defaults."""
    load_dotenv()
    warehouses_raw = _env_str("ALLOWED_WAREHOUSES", "BLR01,DEL01,MUM01")
    allowed_warehouses = {w.strip() for w in warehouses_raw.split(",") if w.strip()}
    timeout = float(_env_str("HTTP_TIMEOUT_SECONDS", "5"))
    attempts = int(_env_str("RETRY_MAX_ATTEMPTS", "3"))
    base_delay = float(_env_str("RETRY_BASE_DELAY_SECONDS", "1"))
    if timeout <= 0:
        raise ValueError("HTTP_TIMEOUT_SECONDS must be > 0")
    if attempts < 1:
        raise ValueError("RETRY_MAX_ATTEMPTS must be >= 1")
    return Settings(
        erp_base_url=_env_str("ERP_BASE_URL", "http://localhost:8001"),
        wms_base_url=_env_str("WMS_BASE_URL", "http://localhost:8002"),
        db_path=_env_str("INTEGRATION_DB_PATH", "integration.db"),
        timeout_seconds=timeout,
        retry_max_attempts=attempts,
        retry_base_delay=base_delay,
        allowed_warehouses=allowed_warehouses,
    )
