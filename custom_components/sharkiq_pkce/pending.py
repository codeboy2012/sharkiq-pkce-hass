"""Track recently written values while the robot reports the old value."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
import time

PENDING_TTL = 90.0


def _bool_like(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"true", "on", "yes"}:
            return True
        if text in {"false", "off", "no"}:
            return False
    return None


def _values_equal(first: Any, second: Any) -> bool:
    """Compare values across bool, number, and string forms."""
    first_bool = _bool_like(first)
    second_bool = _bool_like(second)
    if first_bool is not None or second_bool is not None:
        if first_bool is None:
            try:
                first_bool = bool(int(float(first)))
            except (TypeError, ValueError):
                first_bool = bool(first)
        if second_bool is None:
            try:
                second_bool = bool(int(float(second)))
            except (TypeError, ValueError):
                second_bool = bool(second)
        return first_bool == second_bool
    try:
        first_number = float(first.strip() if isinstance(first, str) else first)
        second_number = float(second.strip() if isinstance(second, str) else second)
    except (TypeError, ValueError):
        pass
    else:
        return first_number == second_number
    if isinstance(first, str) and isinstance(second, str):
        return first.strip() == second.strip()
    return first == second


class PendingValue:
    """Keep a written value visible until the robot reports it back."""

    def __init__(self, ttl: float = PENDING_TTL) -> None:
        self._ttl = ttl
        self._has_value = False
        self._value: Any = None
        self._expires = 0.0

    @property
    def value(self) -> Any | None:
        """Return the pending value, or None when no write is pending."""
        if not self._has_value:
            return None
        if time.monotonic() >= self._expires:
            self.clear()
            return None
        return self._value

    def set(self, value: Any) -> None:
        """Hold a newly written value for up to the pending timeout."""
        self._value = value
        self._has_value = True
        self._expires = time.monotonic() + self._ttl

    def clear(self) -> None:
        """Forget the pending value."""
        self._has_value = False
        self._value = None
        self._expires = 0.0

    def clear_if_matches(
        self,
        actual: Any,
        convert: Callable[[Any], Any] | None = None,
    ) -> None:
        """Clear the pending value when the robot reports the same value."""
        pending = self.value
        if pending is None:
            return
        if convert is not None:
            actual = convert(actual)
        if actual is not None and _values_equal(actual, pending):
            self.clear()
