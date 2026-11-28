"""Failure mode controller for the WMS simulator."""

import threading


class FailureModeController:
    """Thread-safe failure mode state that counts down per POST /wms/orders call."""

    VALID_MODES = {"normal", "http500", "drop_response"}

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._mode = "normal"
        self._remaining = 0

    def get_state(self) -> tuple[str, int]:
        with self._lock:
            return self._mode, self._remaining

    def set_mode(self, mode: object, count: object = 1) -> tuple[str, int]:
        if not isinstance(mode, str) or mode not in self.VALID_MODES:
            raise ValueError(f"Unsupported mode: {mode!r}")
        if mode == "normal":
            resolved_count = 0
        elif isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise ValueError("count must be a positive integer")
        else:
            resolved_count = count
        with self._lock:
            self._mode = mode
            self._remaining = resolved_count
            return self._mode, self._remaining

    def consume(self) -> str:
        """Return the mode for the current request and decrement the counter."""
        with self._lock:
            current = self._mode
            if current != "normal" and self._remaining > 0:
                self._remaining -= 1
                if self._remaining == 0:
                    self._mode = "normal"
            return current
