from bisect import bisect_left
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

MIN_INTERVAL = 1
MAX_INTERVAL = 99
MIN_OCCURRENCES = 1
MAX_OCCURRENCES = 999
MAX_DATE_ORDINAL = date.max.toordinal()


@dataclass(frozen=True, slots=True)
class _ResolvedWeeklyRule:
    interval: int
    weekdays: tuple[int, ...]
    first_ord: int
    anchor_monday_ord: int
    first_week_pos: int
    last_index: int


def _validate_calendar_date(value: object, name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{name} must be a calendar date.")
    return value


def _validate_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    return value


def _validate_index(value: object) -> int:
    resolved_index = _validate_int(value, "index")
    if resolved_index < 0:
        raise ValueError("index must be non-negative.")
    return resolved_index


def _validate_common_rule_params(
    start_date: date,
    interval: int,
    *,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> tuple[date, int, date | None, int | None]:
    start = _validate_calendar_date(start_date, "start_date")
    step = _validate_int(interval, "interval")
    if not (MIN_INTERVAL <= step <= MAX_INTERVAL):
        raise ValueError("interval must be between 1 and 99.")

    if end_date is not None and max_occurrences is not None:
        raise ValueError("Specify either end_date or max_occurrences, not both.")

    resolved_end: date | None = None
    if end_date is not None:
        resolved_end = _validate_calendar_date(end_date, "end_date")

    resolved_count: int | None = None
    if max_occurrences is not None:
        resolved_count = _validate_int(max_occurrences, "max_occurrences")
        if not (MIN_OCCURRENCES <= resolved_count <= MAX_OCCURRENCES):
            raise ValueError("max_occurrences must be between 1 and 999.")

    return start, step, resolved_end, resolved_count


def _normalize_weekdays(
    start_date: date,
    weekdays: Iterable[int] | None,
) -> tuple[int, ...]:
    if weekdays is None:
        return (start_date.weekday(),)

    if isinstance(weekdays, (str, bytes)):
        raise ValueError("weekdays must contain integers between 0 and 6.")

    try:
        iterator = iter(weekdays)
    except TypeError as exc:
        raise ValueError("weekdays must be an iterable of integers 0 to 6.") from exc

    weekday_set: set[int] = set()
    for day in iterator:
        if isinstance(day, bool) or not isinstance(day, int) or not (0 <= day <= 6):
            raise ValueError("weekdays must contain integers between 0 and 6.")
        weekday_set.add(day)

    if not weekday_set:
        raise ValueError("weekdays must not be empty.")

    return tuple(sorted(weekday_set))


def _resolve_daily_rule(
    start_date: date,
    interval: int,
    *,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> tuple[date, int, int]:
    start, step, resolved_end, resolved_count = _validate_common_rule_params(
        start_date,
        interval,
        end_date=end_date,
        max_occurrences=max_occurrences,
    )

    if resolved_end is not None and resolved_end < start:
        raise ValueError("end_date cannot be before start_date.")

    bound_date = resolved_end if resolved_end is not None else date.max
    last_index = (bound_date - start).days // step

    if resolved_count is not None:
        last_index = min(last_index, resolved_count - 1)

    return start, step, last_index


def _weekly_unbounded_lower_bound(
    target_ord: int,
    *,
    first_ord: int,
    anchor_monday_ord: int,
    interval: int,
    weekdays: tuple[int, ...],
    first_week_pos: int,
) -> int:
    if target_ord <= first_ord:
        return 0

    days_since_anchor_monday = target_ord - anchor_monday_ord
    week_offset, target_wd = divmod(days_since_anchor_monday, 7)
    active_week, week_rem = divmod(week_offset, interval)
    per_week = len(weekdays)

    if week_rem == 0:
        pos = bisect_left(weekdays, target_wd)
        if pos < per_week:
            return active_week * per_week + pos - first_week_pos

    return (active_week + 1) * per_week - first_week_pos


def _resolve_weekly_rule(
    start_date: date,
    interval: int,
    *,
    weekdays: Iterable[int] | None = None,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> _ResolvedWeeklyRule | None:
    start, step, resolved_end, resolved_count = _validate_common_rule_params(
        start_date,
        interval,
        end_date=end_date,
        max_occurrences=max_occurrences,
    )
    normalized_weekdays = _normalize_weekdays(start, weekdays)

    start_wd = start.weekday()
    pos = bisect_left(normalized_weekdays, start_wd)
    if pos < len(normalized_weekdays):
        offset = normalized_weekdays[pos] - start_wd
        first_week_pos = pos
    else:
        offset = 7 - start_wd + normalized_weekdays[0]
        first_week_pos = 0

    if (date.max - start).days < offset:
        if resolved_end is not None:
            raise ValueError("end_date cannot be before the first occurrence.")
        return None

    first_occurrence = start + timedelta(days=offset)
    if resolved_end is not None and resolved_end < first_occurrence:
        raise ValueError("end_date cannot be before the first occurrence.")

    first_ord = first_occurrence.toordinal()
    anchor_monday_ord = first_ord - first_occurrence.weekday()
    bound_ord = (
        resolved_end.toordinal() if resolved_end is not None else MAX_DATE_ORDINAL
    )

    last_index = (
        _weekly_unbounded_lower_bound(
            bound_ord + 1,
            first_ord=first_ord,
            anchor_monday_ord=anchor_monday_ord,
            interval=step,
            weekdays=normalized_weekdays,
            first_week_pos=first_week_pos,
        )
        - 1
    )
    if resolved_count is not None:
        last_index = min(last_index, resolved_count - 1)

    return _ResolvedWeeklyRule(
        interval=step,
        weekdays=normalized_weekdays,
        first_ord=first_ord,
        anchor_monday_ord=anchor_monday_ord,
        first_week_pos=first_week_pos,
        last_index=last_index,
    )


def nominal_date_at(
    start_date: date,
    interval: int,
    index: int,
    *,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> date | None:
    start, step, last_index = _resolve_daily_rule(
        start_date,
        interval,
        end_date=end_date,
        max_occurrences=max_occurrences,
    )
    resolved_index = _validate_index(index)

    if resolved_index > last_index:
        return None

    return start + timedelta(days=resolved_index * step)


def index_for_exact_date(
    start_date: date,
    interval: int,
    target_date: date,
    *,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> int | None:
    start, step, last_index = _resolve_daily_rule(
        start_date,
        interval,
        end_date=end_date,
        max_occurrences=max_occurrences,
    )
    target = _validate_calendar_date(target_date, "target_date")

    delta_days = (target - start).days
    if delta_days < 0:
        return None

    index, remainder = divmod(delta_days, step)
    if remainder != 0 or index > last_index:
        return None

    return index


def lower_bound(
    start_date: date,
    interval: int,
    target_date: date,
    *,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> int | None:
    start, step, last_index = _resolve_daily_rule(
        start_date,
        interval,
        end_date=end_date,
        max_occurrences=max_occurrences,
    )
    target = _validate_calendar_date(target_date, "target_date")

    delta_days = (target - start).days
    if delta_days <= 0:
        return 0

    index = (delta_days + step - 1) // step
    if index > last_index:
        return None

    return index


def upper_bound(
    start_date: date,
    interval: int,
    target_date: date,
    *,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> int | None:
    start, step, last_index = _resolve_daily_rule(
        start_date,
        interval,
        end_date=end_date,
        max_occurrences=max_occurrences,
    )
    target = _validate_calendar_date(target_date, "target_date")

    delta_days = (target - start).days
    if delta_days < 0:
        return 0

    index = (delta_days // step) + 1
    if index > last_index:
        return None

    return index


def weekly_nominal_date_at(
    start_date: date,
    interval: int,
    index: int,
    *,
    weekdays: Iterable[int] | None = None,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> date | None:
    rule = _resolve_weekly_rule(
        start_date,
        interval,
        weekdays=weekdays,
        end_date=end_date,
        max_occurrences=max_occurrences,
    )
    resolved_index = _validate_index(index)

    if rule is None or resolved_index > rule.last_index:
        return None

    active_week, weekday_pos = divmod(
        resolved_index + rule.first_week_pos, len(rule.weekdays)
    )
    occ_ord = (
        rule.anchor_monday_ord
        + active_week * (rule.interval * 7)
        + rule.weekdays[weekday_pos]
    )
    return date.fromordinal(occ_ord)


def weekly_index_for_exact_date(
    start_date: date,
    interval: int,
    target_date: date,
    *,
    weekdays: Iterable[int] | None = None,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> int | None:
    rule = _resolve_weekly_rule(
        start_date,
        interval,
        weekdays=weekdays,
        end_date=end_date,
        max_occurrences=max_occurrences,
    )
    target = _validate_calendar_date(target_date, "target_date")

    if rule is None:
        return None

    target_ord = target.toordinal()
    if target_ord < rule.first_ord:
        return None

    days_since_anchor_monday = target_ord - rule.anchor_monday_ord
    week_offset, target_wd = divmod(days_since_anchor_monday, 7)
    active_week, week_rem = divmod(week_offset, rule.interval)
    if week_rem != 0:
        return None

    pos = bisect_left(rule.weekdays, target_wd)
    if pos == len(rule.weekdays) or rule.weekdays[pos] != target_wd:
        return None

    index = active_week * len(rule.weekdays) + pos - rule.first_week_pos
    if index > rule.last_index:
        return None

    return index


def weekly_lower_bound(
    start_date: date,
    interval: int,
    target_date: date,
    *,
    weekdays: Iterable[int] | None = None,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> int | None:
    rule = _resolve_weekly_rule(
        start_date,
        interval,
        weekdays=weekdays,
        end_date=end_date,
        max_occurrences=max_occurrences,
    )
    target = _validate_calendar_date(target_date, "target_date")

    if rule is None:
        return None

    index = _weekly_unbounded_lower_bound(
        target.toordinal(),
        first_ord=rule.first_ord,
        anchor_monday_ord=rule.anchor_monday_ord,
        interval=rule.interval,
        weekdays=rule.weekdays,
        first_week_pos=rule.first_week_pos,
    )
    if index > rule.last_index:
        return None

    return index


def weekly_upper_bound(
    start_date: date,
    interval: int,
    target_date: date,
    *,
    weekdays: Iterable[int] | None = None,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> int | None:
    rule = _resolve_weekly_rule(
        start_date,
        interval,
        weekdays=weekdays,
        end_date=end_date,
        max_occurrences=max_occurrences,
    )
    target = _validate_calendar_date(target_date, "target_date")

    if rule is None:
        return None

    index = _weekly_unbounded_lower_bound(
        target.toordinal() + 1,
        first_ord=rule.first_ord,
        anchor_monday_ord=rule.anchor_monday_ord,
        interval=rule.interval,
        weekdays=rule.weekdays,
        first_week_pos=rule.first_week_pos,
    )
    if index > rule.last_index:
        return None

    return index
