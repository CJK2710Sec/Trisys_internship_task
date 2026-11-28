"""Reset script that removes SQLite databases and restores ERP seed orders."""

import os
from pathlib import Path
import shutil
import sys
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


def _env_path(key: str, default: str) -> Path:
    val = os.getenv(key)
    return ROOT / (val.strip() if val and val.strip() else default)


def _remove_if_exists(path: Path) -> bool:
    if not path.exists():
        return True
    try:
        path.unlink()
        print(f"Deleted {path}")
        return True
    except PermissionError as exc:
        print(f"WARNING: Could not delete {path} (stop running servers first): {exc}")
        return False


def main() -> None:
    load_dotenv(ROOT / ".env")
    integration_db = _env_path("INTEGRATION_DB_PATH", "integration.db")
    wms_db = _env_path("WMS_DB_PATH", "wms.db")
    erp_data = _env_path("ERP_DATA_PATH", "erp_simulator/data/orders.json")
    erp_seed = _env_path("ERP_SEED_PATH", "erp_simulator/data/orders.seed.json")

    ok1 = _remove_if_exists(integration_db)
    ok2 = _remove_if_exists(wms_db)
    # Also remove SQLite WAL sidecar files if present.
    _remove_if_exists(Path(f"{integration_db}-wal"))
    _remove_if_exists(Path(f"{integration_db}-shm"))
    _remove_if_exists(Path(f"{wms_db}-wal"))
    _remove_if_exists(Path(f"{wms_db}-shm"))

    if not (ok1 and ok2):
        print("Aborting orders.json reset so ERP data does not go out of sync with locked databases.")
        sys.exit(1)

    erp_data.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(erp_seed, erp_data)
    print(f"Restored {erp_data} from {erp_seed}")


if __name__ == "__main__":
    main()
