"""Turning source JSON scalars into typed values, or refusing to.

A portal is free to put "call for price" where a number belongs. Coercing that
to zero would put a wrong price on a dashboard with no trace, so an unreadable
value raises `CoercionError` and the caller decides what to do about it. An
absent value is not an error: it returns None.
"""

from datetime import date, datetime
from typing import Any

_THOUSANDS_SEPARATOR = ","
_PERCENT_SIGN = "%"
_TRUE_STRINGS = frozenset({"true", "yes", "1"})
_FALSE_STRINGS = frozenset({"false", "no", "0"})
_UTC_SUFFIX = "Z"
_UTC_OFFSET = "+00:00"


class CoercionError(ValueError):
    """A value was present but could not be read as the expected type."""


def _absent(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def as_text(value: Any) -> str | None:
    """The value as trimmed text, or None when absent."""
    if _absent(value):
        return None
    return str(value).strip()


def as_number(value: Any) -> float | None:
    """The value as a float, or None when absent. Raises when unreadable."""
    if _absent(value):
        return None
    if isinstance(value, bool):
        raise CoercionError(f"expected a number, got the boolean {value!r}")
    if isinstance(value, int | float):
        return float(value)
    cleaned = (
        str(value).replace(_THOUSANDS_SEPARATOR, "").replace(_PERCENT_SIGN, "").strip()
    )
    try:
        return float(cleaned)
    except ValueError as exc:
        raise CoercionError(f"expected a number, got {value!r}") from exc


def as_int(value: Any) -> int | None:
    """The value as an int, or None when absent. A fractional value raises."""
    number = as_number(value)
    if number is None:
        return None
    if number != int(number):
        raise CoercionError(f"expected a whole number, got {value!r}")
    return int(number)


def as_bool(value: Any) -> bool | None:
    """The value as a bool, or None when absent. Raises when unreadable."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return bool(value)
    lowered = str(value).strip().lower()
    if not lowered:
        return None
    if lowered in _TRUE_STRINGS:
        return True
    if lowered in _FALSE_STRINGS:
        return False
    raise CoercionError(f"expected a boolean, got {value!r}")


def as_date(value: Any) -> date | None:
    """The value as a date, or None when absent. Raises when unparseable."""
    if _absent(value):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip().replace(_UTC_SUFFIX, _UTC_OFFSET)
    try:
        return datetime.fromisoformat(text).date()
    except ValueError as exc:
        raise CoercionError(f"expected a date, got {value!r}") from exc
