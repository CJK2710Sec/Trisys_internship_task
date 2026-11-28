"""Typed exceptions for transient, permanent, and conflict errors."""


class TransientError(Exception):
    """Error where retrying the operation may succeed (timeouts, 5xx, 408, 429)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class PermanentError(Exception):
    """Error where retrying with the same data will fail again (4xx except 408/429)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class ConflictError(Exception):
    """Error raised when a state transition or retry is not allowed (HTTP 409)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message
