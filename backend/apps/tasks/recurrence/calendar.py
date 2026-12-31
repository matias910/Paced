"""Production bounded recurrence calendar, rank/select, identity, and DST logic.

Pure O(1) rank/select algorithms for Daily, Weekly (ISO 1..7 weekdays with
Monday-Sunday re-anchoring), Monthly (day clamping with preserved anchor day),
and Yearly (Feb 29 leap-year clamping). Never enumerates unbounded horizons
and never materializes future occurrences.
"""

from __future__ import annotations

from bisect import bisect_left
from calendar import monthrange
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apps.tasks.recurrence.weekdays import (
    iso_to_python_weekdays,
    normalize_iso_weekdays,
)

MIN_INTERVAL = 1
MAX_INTERVAL = 99
MIN_OCCURRENCES = 1
MAX_OCCURRENCES = 999
MAX_TIMED_DURATION_MINUTES = 23 * 60 + 59
VALID_FREQUENCIES = frozenset({"daily", "weekly", "monthly", "yearly"})
VALID_END_TYPES = frozenset({"never", "date", "count"})

_MAX_DATE_ORDINAL = date.max.toordinal()
_MAX_MONTH_INDEX = (date.max.year - 1) * 12 + (date.max.month - 1)


class RecurrenceRuleError(ValueError):
    """Raised when a recurrence rule configuration or boundary is invalid."""


@dataclass(frozen=True, slots=True)
class ResolvedRecurrenceRule:
    """Validated, immutable recurrence rule with precomputed rank/select bounds.

    `weekdays` is always stored in canonical ISO-8601 form (`1..7`) for weekly
    rules, and `None` for non-weekly rules.
    """

    frequency: str
    interval: int
    anchor_date: date
    first_occurrence_date: date
    weekdays: tuple[int, ...] | None
    end_type: str
    end_date: date | None
    end_count: int | None
    last_index: int
    # Internal precomputed coordinates for O(1) rank/select
    _py_weekdays: tuple[int, ...] = ()
    _first_ord: int = 0
    _anchor_monday_ord: int = 0
    _first_week_pos: int = 0
    _start_month_index: int = 0

    @property
    def total_count(self) -> int:
        """Total number of nominal occurrences representable before `date.max`."""
        return self.last_index + 1


@dataclass(frozen=True, slots=True)
class ResolvedTimedWindow:
    """UTC-normalized start/due instant pair for a timed occurrence."""

    start_at: datetime
    due_at: datetime
    dst_adjusted: bool = False


def _validate_calendar_date(value: object, name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise RecurrenceRuleError(f"{name} must be a calendar date.")
    return value


def _validate_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RecurrenceRuleError(f"{name} must be an integer.")
    return value


def _validate_index(value: object) -> int:
    idx = _validate_int(value, "index")
    if idx < 0:
        raise RecurrenceRuleError("index must be non-negative.")
    return idx


def _month_index(value: date) -> int:
    return (value.year - 1) * 12 + (value.month - 1)


def _weekly_unbounded_lower_bound(
    target_ord: int,
    *,
    first_ord: int,
    anchor_monday_ord: int,
    interval: int,
    py_weekdays: tuple[int, ...],
    first_week_pos: int,
) -> int:
    if target_ord <= first_ord:
        return 0

    days_since_anchor_monday = target_ord - anchor_monday_ord
    week_offset, target_wd = divmod(days_since_anchor_monday, 7)
    active_week, week_rem = divmod(week_offset, interval)
    per_week = len(py_weekdays)

    if week_rem == 0:
        pos = bisect_left(py_weekdays, target_wd)
        if pos < per_week:
            return active_week * per_week + pos - first_week_pos

    return (active_week + 1) * per_week - first_week_pos


def _monthly_unbounded_bound(
    target_date: date,
    *,
    start_date: date,
    start_month_index: int,
    anchor_day: int,
    interval: int,
    strict: bool,
) -> int:
    if target_date < start_date or (not strict and target_date == start_date):
        return 0

    month_delta = _month_index(target_date) - start_month_index
    quotient, remainder = divmod(month_delta, interval)
    if remainder != 0:
        return quotient + 1

    occ_day = min(anchor_day, monthrange(target_date.year, target_date.month)[1])
    if (target_date.day < occ_day) if strict else (target_date.day <= occ_day):
        return quotient
    return quotient + 1


def _yearly_unbounded_bound(
    target_date: date,
    *,
    start_date: date,
    anchor_month: int,
    anchor_day: int,
    interval: int,
    strict: bool,
) -> int:
    if target_date < start_date or (not strict and target_date == start_date):
        return 0

    year_delta = target_date.year - start_date.year
    quotient, remainder = divmod(year_delta, interval)
    if remainder != 0:
        return quotient + 1

    occ_day = min(anchor_day, monthrange(target_date.year, anchor_month)[1])
    target_md = (target_date.month, target_date.day)
    occ_md = (anchor_month, occ_day)
    if (target_md < occ_md) if strict else (target_md <= occ_md):
        return quotient
    return quotient + 1


def resolve_rule(
    *,
    frequency: str,
    interval: int,
    anchor_date: date,
    weekdays: Iterable[int] | None = None,
    end_type: str = "never",
    end_date: date | None = None,
    end_count: int | None = None,
) -> ResolvedRecurrenceRule:
    """Validate and resolve a recurrence rule into O(1) rank/select metadata.

    `weekdays` uses ISO-8601 values (`1=Mon..7=Sun`) when `frequency == 'weekly'`,
    and must be `None` for non-weekly frequencies.
    """
    if frequency not in VALID_FREQUENCIES:
        raise RecurrenceRuleError(
            f"Unsupported frequency {frequency!r}; expected daily, weekly, monthly, "
            "or yearly."
        )

    step = _validate_int(interval, "interval")
    if not (MIN_INTERVAL <= step <= MAX_INTERVAL):
        raise RecurrenceRuleError("interval must be between 1 and 99.")

    anchor = _validate_calendar_date(anchor_date, "anchor_date")

    if end_type not in VALID_END_TYPES:
        raise RecurrenceRuleError(
            f"Unsupported end_type {end_type!r}; expected never, date, or count."
        )

    resolved_end_date: date | None = None
    resolved_end_count: int | None = None

    if end_type == "never":
        if end_date is not None or end_count is not None:
            raise RecurrenceRuleError(
                "end_date and end_count must be None when end_type is 'never'."
            )
    elif end_type == "date":
        if end_date is None or end_count is not None:
            raise RecurrenceRuleError(
                "end_date is required and end_count must be None for end_type='date'."
            )
        resolved_end_date = _validate_calendar_date(end_date, "end_date")
    elif end_type == "count":
        if end_count is None or end_date is not None:
            raise RecurrenceRuleError(
                "end_count is required and end_date must be None for end_type='count'."
            )
        resolved_end_count = _validate_int(end_count, "end_count")
        if not (MIN_OCCURRENCES <= resolved_end_count <= MAX_OCCURRENCES):
            raise RecurrenceRuleError("end_count must be between 1 and 999.")

    if frequency != "weekly":
        if weekdays is not None:
            raise RecurrenceRuleError(
                "weekdays is only permitted for weekly recurrence."
            )
        canonical_iso_weekdays: tuple[int, ...] | None = None
        py_weekdays: tuple[int, ...] = ()
    else:
        try:
            canonical_iso_weekdays = normalize_iso_weekdays(
                weekdays, default_date=anchor
            )
            py_weekdays = iso_to_python_weekdays(canonical_iso_weekdays)
        except ValueError as exc:
            raise RecurrenceRuleError(str(exc)) from exc

    if frequency == "daily":
        first_occ = anchor
        if resolved_end_date is not None and resolved_end_date < first_occ:
            raise RecurrenceRuleError("end_date cannot be before the first occurrence.")
        bound_date = resolved_end_date if resolved_end_date is not None else date.max
        last_index = (bound_date - first_occ).days // step
        if resolved_end_count is not None:
            last_index = min(last_index, resolved_end_count - 1)
        return ResolvedRecurrenceRule(
            frequency=frequency,
            interval=step,
            anchor_date=anchor,
            first_occurrence_date=first_occ,
            weekdays=None,
            end_type=end_type,
            end_date=resolved_end_date,
            end_count=resolved_end_count,
            last_index=last_index,
        )

    if frequency == "weekly":
        start_wd = anchor.weekday()
        pos = bisect_left(py_weekdays, start_wd)
        if pos < len(py_weekdays):
            offset = py_weekdays[pos] - start_wd
            first_week_pos = pos
        else:
            offset = 7 - start_wd + py_weekdays[0]
            first_week_pos = 0

        if (date.max - anchor).days < offset:
            raise RecurrenceRuleError(
                "Weekly re-anchoring exceeds maximum supported date (9999-12-31)."
            )

        first_occ = anchor + timedelta(days=offset)
        if resolved_end_date is not None and resolved_end_date < first_occ:
            raise RecurrenceRuleError("end_date cannot be before the first occurrence.")

        first_ord = first_occ.toordinal()
        anchor_monday_ord = first_ord - first_occ.weekday()
        bound_ord = (
            resolved_end_date.toordinal()
            if resolved_end_date is not None
            else _MAX_DATE_ORDINAL
        )

        last_index = (
            _weekly_unbounded_lower_bound(
                bound_ord + 1,
                first_ord=first_ord,
                anchor_monday_ord=anchor_monday_ord,
                interval=step,
                py_weekdays=py_weekdays,
                first_week_pos=first_week_pos,
            )
            - 1
        )
        if resolved_end_count is not None:
            last_index = min(last_index, resolved_end_count - 1)

        return ResolvedRecurrenceRule(
            frequency=frequency,
            interval=step,
            anchor_date=anchor,
            first_occurrence_date=first_occ,
            weekdays=canonical_iso_weekdays,
            end_type=end_type,
            end_date=resolved_end_date,
            end_count=resolved_end_count,
            last_index=last_index,
            _py_weekdays=py_weekdays,
            _first_ord=first_ord,
            _anchor_monday_ord=anchor_monday_ord,
            _first_week_pos=first_week_pos,
        )

    if frequency == "monthly":
        first_occ = anchor
        if resolved_end_date is not None and resolved_end_date < first_occ:
            raise RecurrenceRuleError("end_date cannot be before the first occurrence.")
        start_month_index = _month_index(first_occ)
        if resolved_end_date is not None:
            last_index = (
                _monthly_unbounded_bound(
                    resolved_end_date,
                    start_date=first_occ,
                    start_month_index=start_month_index,
                    anchor_day=anchor.day,
                    interval=step,
                    strict=True,
                )
                - 1
            )
        else:
            last_index = (_MAX_MONTH_INDEX - start_month_index) // step

        if resolved_end_count is not None:
            last_index = min(last_index, resolved_end_count - 1)

        return ResolvedRecurrenceRule(
            frequency=frequency,
            interval=step,
            anchor_date=anchor,
            first_occurrence_date=first_occ,
            weekdays=None,
            end_type=end_type,
            end_date=resolved_end_date,
            end_count=resolved_end_count,
            last_index=last_index,
            _start_month_index=start_month_index,
        )

    # frequency == "yearly"
    first_occ = anchor
    if resolved_end_date is not None and resolved_end_date < first_occ:
        raise RecurrenceRuleError("end_date cannot be before the first occurrence.")
    if resolved_end_date is not None:
        last_index = (
            _yearly_unbounded_bound(
                resolved_end_date,
                start_date=first_occ,
                anchor_month=anchor.month,
                anchor_day=anchor.day,
                interval=step,
                strict=True,
            )
            - 1
        )
    else:
        last_index = (date.max.year - first_occ.year) // step

    if resolved_end_count is not None:
        last_index = min(last_index, resolved_end_count - 1)

    return ResolvedRecurrenceRule(
        frequency=frequency,
        interval=step,
        anchor_date=anchor,
        first_occurrence_date=first_occ,
        weekdays=None,
        end_type=end_type,
        end_date=resolved_end_date,
        end_count=resolved_end_count,
        last_index=last_index,
    )


def nominal_date_at(rule: ResolvedRecurrenceRule, index: int) -> date | None:
    """Return nominal date at zero-based `index`, or `None` if out of bounds."""
    resolved_index = _validate_index(index)
    if resolved_index > rule.last_index:
        return None

    if rule.frequency == "daily":
        return rule.first_occurrence_date + timedelta(
            days=resolved_index * rule.interval
        )

    if rule.frequency == "weekly":
        active_week, weekday_pos = divmod(
            resolved_index + rule._first_week_pos, len(rule._py_weekdays)
        )
        occ_ord = (
            rule._anchor_monday_ord
            + active_week * (rule.interval * 7)
            + rule._py_weekdays[weekday_pos]
        )
        return date.fromordinal(occ_ord)

    if rule.frequency == "monthly":
        year_zero, month_zero = divmod(
            rule._start_month_index + resolved_index * rule.interval, 12
        )
        target_year = year_zero + 1
        target_month = month_zero + 1
        target_day = min(rule.anchor_date.day, monthrange(target_year, target_month)[1])
        return date(target_year, target_month, target_day)

    # yearly
    target_year = rule.first_occurrence_date.year + resolved_index * rule.interval
    target_day = min(
        rule.anchor_date.day, monthrange(target_year, rule.anchor_date.month)[1]
    )
    return date(target_year, rule.anchor_date.month, target_day)


def index_for_exact_date(rule: ResolvedRecurrenceRule, target_date: date) -> int | None:
    """Return zero-based nominal index for `target_date`, or `None` if absent."""
    target = _validate_calendar_date(target_date, "target_date")

    if rule.frequency == "daily":
        delta_days = (target - rule.first_occurrence_date).days
        if delta_days < 0:
            return None
        idx, rem = divmod(delta_days, rule.interval)
        if rem != 0 or idx > rule.last_index:
            return None
        return idx

    if rule.frequency == "weekly":
        target_ord = target.toordinal()
        if target_ord < rule._first_ord:
            return None
        days_since_anchor_monday = target_ord - rule._anchor_monday_ord
        week_offset, target_wd = divmod(days_since_anchor_monday, 7)
        active_week, week_rem = divmod(week_offset, rule.interval)
        if week_rem != 0:
            return None
        pos = bisect_left(rule._py_weekdays, target_wd)
        if pos == len(rule._py_weekdays) or rule._py_weekdays[pos] != target_wd:
            return None
        idx = active_week * len(rule._py_weekdays) + pos - rule._first_week_pos
        if idx > rule.last_index:
            return None
        return idx

    if rule.frequency == "monthly":
        if target < rule.first_occurrence_date:
            return None
        month_delta = _month_index(target) - rule._start_month_index
        idx, rem = divmod(month_delta, rule.interval)
        if rem != 0 or idx > rule.last_index:
            return None
        expected_day = min(
            rule.anchor_date.day, monthrange(target.year, target.month)[1]
        )
        if target.day != expected_day:
            return None
        return idx

    # yearly
    if target < rule.first_occurrence_date:
        return None
    year_delta = target.year - rule.first_occurrence_date.year
    idx, rem = divmod(year_delta, rule.interval)
    if rem != 0 or idx > rule.last_index:
        return None
    if target.month != rule.anchor_date.month:
        return None
    expected_day = min(
        rule.anchor_date.day, monthrange(target.year, rule.anchor_date.month)[1]
    )
    if target.day != expected_day:
        return None
    return idx


def lower_bound(rule: ResolvedRecurrenceRule, target_date: date) -> int | None:
    """Return the smallest index whose nominal date is `>= target_date`, or `None`."""
    target = _validate_calendar_date(target_date, "target_date")

    if rule.frequency == "daily":
        delta_days = (target - rule.first_occurrence_date).days
        if delta_days <= 0:
            return 0
        idx = (delta_days + rule.interval - 1) // rule.interval
        return idx if idx <= rule.last_index else None

    if rule.frequency == "weekly":
        idx = _weekly_unbounded_lower_bound(
            target.toordinal(),
            first_ord=rule._first_ord,
            anchor_monday_ord=rule._anchor_monday_ord,
            interval=rule.interval,
            py_weekdays=rule._py_weekdays,
            first_week_pos=rule._first_week_pos,
        )
        return idx if idx <= rule.last_index else None

    if rule.frequency == "monthly":
        idx = _monthly_unbounded_bound(
            target,
            start_date=rule.first_occurrence_date,
            start_month_index=rule._start_month_index,
            anchor_day=rule.anchor_date.day,
            interval=rule.interval,
            strict=False,
        )
        return idx if idx <= rule.last_index else None

    # yearly
    idx = _yearly_unbounded_bound(
        target,
        start_date=rule.first_occurrence_date,
        anchor_month=rule.anchor_date.month,
        anchor_day=rule.anchor_date.day,
        interval=rule.interval,
        strict=False,
    )
    return idx if idx <= rule.last_index else None


def upper_bound(rule: ResolvedRecurrenceRule, target_date: date) -> int | None:
    """Return the smallest index whose nominal date is `> target_date`, or `None`."""
    target = _validate_calendar_date(target_date, "target_date")

    if rule.frequency == "daily":
        delta_days = (target - rule.first_occurrence_date).days
        if delta_days < 0:
            return 0
        idx = (delta_days // rule.interval) + 1
        return idx if idx <= rule.last_index else None

    if rule.frequency == "weekly":
        idx = _weekly_unbounded_lower_bound(
            target.toordinal() + 1,
            first_ord=rule._first_ord,
            anchor_monday_ord=rule._anchor_monday_ord,
            interval=rule.interval,
            py_weekdays=rule._py_weekdays,
            first_week_pos=rule._first_week_pos,
        )
        return idx if idx <= rule.last_index else None

    if rule.frequency == "monthly":
        idx = _monthly_unbounded_bound(
            target,
            start_date=rule.first_occurrence_date,
            start_month_index=rule._start_month_index,
            anchor_day=rule.anchor_date.day,
            interval=rule.interval,
            strict=True,
        )
        return idx if idx <= rule.last_index else None

    # yearly
    idx = _yearly_unbounded_bound(
        target,
        start_date=rule.first_occurrence_date,
        anchor_month=rule.anchor_date.month,
        anchor_day=rule.anchor_date.day,
        interval=rule.interval,
        strict=True,
    )
    return idx if idx <= rule.last_index else None


def _clip_index_range(
    rule: ResolvedRecurrenceRule,
    range_start: date,
    range_end: date,
    *,
    slice_start: int = 0,
    slice_end_exclusive: int | None = None,
) -> tuple[int, int]:
    """Compute effective `[lo, hi_exclusive)` index range within rule and slice."""
    start = _validate_calendar_date(range_start, "range_start")
    end = _validate_calendar_date(range_end, "range_end")
    lo_slice = _validate_index(slice_start)
    if slice_end_exclusive is not None:
        hi_slice = _validate_int(slice_end_exclusive, "slice_end_exclusive")
        if hi_slice <= lo_slice:
            raise RecurrenceRuleError(
                "slice_end_exclusive must be greater than slice_start."
            )
    else:
        hi_slice = rule.last_index + 1

    if end < start:
        return (0, 0)

    lo_date = lower_bound(rule, start)
    if lo_date is None:
        return (0, 0)

    hi_date = upper_bound(rule, end)
    hi_bound = rule.last_index + 1 if hi_date is None else hi_date

    lo = max(lo_date, lo_slice)
    hi = min(hi_bound, hi_slice, rule.last_index + 1)
    if hi <= lo:
        return (0, 0)
    return (lo, hi)


def count_in_range(
    rule: ResolvedRecurrenceRule,
    range_start: date,
    range_end: date,
    *,
    slice_start: int = 0,
    slice_end_exclusive: int | None = None,
) -> int:
    """Count nominal occurrences in `[range_start, range_end]` in O(1) time."""
    lo, hi = _clip_index_range(
        rule,
        range_start,
        range_end,
        slice_start=slice_start,
        slice_end_exclusive=slice_end_exclusive,
    )
    return hi - lo


def generate_dates_in_range(
    rule: ResolvedRecurrenceRule,
    range_start: date,
    range_end: date,
    *,
    slice_start: int = 0,
    slice_end_exclusive: int | None = None,
    limit: int | None = None,
) -> list[tuple[int, date]]:
    """Generate `(index, date)` pairs in `[range_start, range_end]` up to `limit`."""
    if limit is not None:
        resolved_limit = _validate_int(limit, "limit")
        if resolved_limit < 0:
            raise RecurrenceRuleError("limit must be non-negative.")
        if resolved_limit == 0:
            return []
    else:
        resolved_limit = None

    lo, hi = _clip_index_range(
        rule,
        range_start,
        range_end,
        slice_start=slice_start,
        slice_end_exclusive=slice_end_exclusive,
    )
    if resolved_limit is not None:
        hi = min(hi, lo + resolved_limit)

    result: list[tuple[int, date]] = []
    for idx in range(lo, hi):
        occ_date = nominal_date_at(rule, idx)
        if occ_date is not None:
            result.append((idx, occ_date))
    return result


def derive_occurrence_id(
    origin_segment_id: UUID,
    original_slot_date: date,
) -> UUID:
    """Derive canonical immutable UUIDv5 occurrence identity.

    Formula: `uuid5(origin_segment_id, original_slot_date.isoformat())`.
    Never depends on effective schedule, display timezone, or mutable ordinal.
    """
    if not isinstance(origin_segment_id, UUID):
        raise RecurrenceRuleError("origin_segment_id must be a UUID.")
    slot_date = _validate_calendar_date(original_slot_date, "original_slot_date")
    return uuid5(origin_segment_id, slot_date.isoformat())


def resolve_timed_occurrence(
    *,
    nominal_date: date,
    local_start_time: time,
    duration_minutes: int,
    origin_timezone: str,
) -> ResolvedTimedWindow:
    """Resolve a nominal date + local wall time in `origin_timezone` to UTC instants.

    DST semantics (approved V1):
    - Spring-forward nonexistent gap: shifts forward to the first valid local
      instant after the gap (`dst_adjusted=True`).
    - Fall-back ambiguous fold: selects the earlier occurrence (`fold=0`).
    - Elapsed duration is preserved (`due_at = start_at + duration_minutes`).
    """
    day = _validate_calendar_date(nominal_date, "nominal_date")
    if not isinstance(local_start_time, time) or local_start_time.tzinfo is not None:
        raise RecurrenceRuleError("local_start_time must be a naive time.")
    if local_start_time.second != 0 or local_start_time.microsecond != 0:
        raise RecurrenceRuleError("local_start_time must have minute precision.")

    duration = _validate_int(duration_minutes, "duration_minutes")
    if not (1 <= duration <= MAX_TIMED_DURATION_MINUTES):
        raise RecurrenceRuleError("duration_minutes must be between 1 and 1439.")

    if not isinstance(origin_timezone, str) or not origin_timezone.strip():
        raise RecurrenceRuleError("origin_timezone must be a valid IANA timezone name.")
    try:
        tz = ZoneInfo(origin_timezone)
    except ZoneInfoNotFoundError as exc:
        raise RecurrenceRuleError(
            f"Invalid IANA timezone: {origin_timezone!r}."
        ) from exc

    naive = datetime.combine(day, local_start_time)
    dt_fold0 = naive.replace(tzinfo=tz, fold=0)
    roundtrip0 = dt_fold0.astimezone(timezone.utc).astimezone(tz)
    if roundtrip0.replace(tzinfo=None) == naive:
        start_utc = dt_fold0.astimezone(timezone.utc)
        dst_adjusted = False
    else:
        probe = naive
        while True:
            probe += timedelta(minutes=1)
            cand = probe.replace(tzinfo=tz, fold=0)
            rt = cand.astimezone(timezone.utc).astimezone(tz)
            if rt.replace(tzinfo=None) == probe:
                start_utc = cand.astimezone(timezone.utc)
                dst_adjusted = True
                break

    due_utc = start_utc + timedelta(minutes=duration)
    return ResolvedTimedWindow(
        start_at=start_utc,
        due_at=due_utc,
        dst_adjusted=dst_adjusted,
    )
