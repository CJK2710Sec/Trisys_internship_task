"""Unit tests for retry logic."""

import pytest

from integration_app.errors import PermanentError, TransientError
from integration_app.retry import run_with_retry


def test_retry_waits_1s_then_2s_for_three_attempts():
    sleeps = []
    attempts = []

    def fn(attempt):
        attempts.append(attempt)
        raise TransientError("HTTP_500", "boom")

    with pytest.raises(TransientError):
        run_with_retry(fn, max_attempts=3, base_delay=1.0, sleep=sleeps.append)

    assert attempts == [1, 2, 3]
    assert sleeps == [1.0, 2.0]


def test_permanent_error_not_retried():
    sleeps = []
    attempts = []

    def fn(attempt):
        attempts.append(attempt)
        raise PermanentError("UNKNOWN_SKU", "bad sku")

    with pytest.raises(PermanentError):
        run_with_retry(fn, max_attempts=3, base_delay=1.0, sleep=sleeps.append)

    assert attempts == [1]
    assert sleeps == []


def test_success_on_second_attempt():
    sleeps = []
    attempts = []

    def fn(attempt):
        attempts.append(attempt)
        if attempt == 1:
            raise TransientError("HTTP_503", "busy")
        return "ok"

    result = run_with_retry(fn, max_attempts=3, base_delay=1.0, sleep=sleeps.append)
    assert result == "ok"
    assert attempts == [1, 2]
    assert sleeps == [1.0]
