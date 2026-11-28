"""Exponential backoff retry helper for transient errors."""

import time
from typing import Callable, TypeVar

from integration_app.errors import TransientError

T = TypeVar("T")


def run_with_retry(
    fn: Callable[[int], T],
    max_attempts: int,
    base_delay: float,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Call fn(attempt) up to max_attempts times, retrying only TransientError."""
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    for attempt in range(1, max_attempts + 1):
        try:
            return fn(attempt)
        except TransientError:
            if attempt >= max_attempts:
                raise
            delay = base_delay * (2 ** (attempt - 1))
            sleep(delay)
    raise AssertionError("unreachable")
