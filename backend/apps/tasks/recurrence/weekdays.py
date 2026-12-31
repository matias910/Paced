"""ISO-8601 weekday adapters (1=Mon..7=Sun <-> Python 0=Mon..6=Sun).

Database (`recurrence_segments.weekdays`) and OpenAPI contracts store canonical
ascending distinct ISO weekdays `1..7`. Python's `date.weekday()` uses `0..6`.
All conversions go through these adapters so off-by-one weekday bugs cannot
leak across boundaries.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime

ISO_WEEKDAY_MIN = 1
ISO_WEEKDAY_MAX = 7


def _validate_int_not_bool(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    return value


def date_to_iso_weekday(value: date) -> int:
    """Return ISO weekday (1=Mon..7=Sun) for a calendar `date`."""
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError("value must be a calendar date.")
    return value.isoweekday()


def iso_to_python_weekday(iso_day: int) -> int:
    """Convert ISO weekday (1=Mon..7=Sun) to Python weekday (0=Mon..6=Sun)."""
    day = _validate_int_not_bool(iso_day, "iso_day")
    if not (ISO_WEEKDAY_MIN <= day <= ISO_WEEKDAY_MAX):
        raise ValueError("ISO weekday must be between 1 (Monday) and 7 (Sunday).")
    return day - 1


def python_to_iso_weekday(py_day: int) -> int:
    """Convert Python weekday (0=Mon..6=Sun) to ISO weekday (1=Mon..7=Sun)."""
    day = _validate_int_not_bool(py_day, "py_day")
    if not (0 <= day <= 6):
        raise ValueError("Python weekday must be between 0 (Monday) and 6 (Sunday).")
    return day + 1


def normalize_iso_weekdays(
    weekdays: Iterable[int] | None,
    *,
    default_date: date | None = None,
) -> tuple[int, ...]:
    """Validate, deduplicate, and sort ISO weekdays (`1..7`) in ascending order.

    If `weekdays` is `None`, falls back to `(default_date.isoweekday(),)` when
    `default_date` is provided; otherwise raises `ValueError`.
    """
    if weekdays is None:
        if default_date is None:
            raise ValueError("weekdays cannot be None without a default_date.")
        return (date_to_iso_weekday(default_date),)

    if isinstance(weekdays, (str, bytes)):
        raise ValueError("weekdays must be an iterable of ISO integers 1 to 7.")

    try:
        iterator = iter(weekdays)
    except TypeError as exc:
        raise ValueError(
            "weekdays must be an iterable of ISO integers 1 to 7."
        ) from exc

    seen: set[int] = set()
    for raw in iterator:
        day = _validate_int_not_bool(raw, "weekday")
        if not (ISO_WEEKDAY_MIN <= day <= ISO_WEEKDAY_MAX):
            raise ValueError("weekdays must contain ISO integers between 1 and 7.")
        seen.add(day)

    if not seen:
        raise ValueError("weekdays must not be empty.")

    return tuple(sorted(seen))


def iso_to_python_weekdays(iso_weekdays: Iterable[int]) -> tuple[int, ...]:
    """Normalize ISO weekdays (`1..7`) and return canonical Python weekdays (`0..6`)."""
    canonical_iso = normalize_iso_weekdays(iso_weekdays)
    return tuple(day - 1 for day in canonical_iso)


def python_to_iso_weekdays(py_weekdays: Iterable[int]) -> tuple[int, ...]:
    """Validate and sort Python weekdays (`0..6`) and return canonical ISO (`1..7`)."""
    if isinstance(py_weekdays, (str, bytes)):
        raise ValueError("py_weekdays must be an iterable of integers 0 to 6.")
    try:
        iterator = iter(py_weekdays)
    except TypeError as exc:
        raise ValueError("py_weekdays must be an iterable of integers 0 to 6.") from exc

    seen: set[int] = set()
    for raw in iterator:
        seen.add(python_to_iso_weekday(raw))

    if not seen:
        raise ValueError("py_weekdays must not be empty.")

    return tuple(sorted(seen))
