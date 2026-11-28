"""Failure mode controller for the ERP simulator."""

import threading


class FailureModeController:
    """Thread-safe holder for ERP failure simulation mode."""

    VALID_MODES = {"normal", "down", "duplicate_feed"}

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._mode = "normal"

    def get_mode(self) -> str:
        with self._lock:
            return self._mode

    def set_mode(self, mode: object) -> str:
        if not isinstance(mode, str) or mode not in self.VALID_MODES:
            raise ValueError(f"Unsupported mode: {mode!r}")
        with self._lock:
            self._mode = mode
            return self._mode
