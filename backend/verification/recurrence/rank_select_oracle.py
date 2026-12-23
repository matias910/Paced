from datetime import date, datetime, timedelta

MIN_INTERVAL = 1
MAX_INTERVAL = 99
MIN_OCCURRENCES = 1
MAX_OCCURRENCES = 999


def _validate_calendar_date(value: object, name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{name} must be a calendar date.")
    return value


def _validate_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    return value


def _resolve_daily_rule(
    start_date: date,
    interval: int,
    *,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> tuple[date, int, int]:
    start = _validate_calendar_date(start_date, "start_date")
    step = _validate_int(interval, "interval")
    if not (MIN_INTERVAL <= step <= MAX_INTERVAL):
        raise ValueError("interval must be between 1 and 99.")

    if end_date is not None and max_occurrences is not None:
        raise ValueError("Specify either end_date or max_occurrences, not both.")

    resolved_end: date | None = None
    if end_date is not None:
        resolved_end = _validate_calendar_date(end_date, "end_date")
        if resolved_end < start:
            raise ValueError("end_date cannot be before start_date.")

    resolved_count: int | None = None
    if max_occurrences is not None:
        resolved_count = _validate_int(max_occurrences, "max_occurrences")
        if not (MIN_OCCURRENCES <= resolved_count <= MAX_OCCURRENCES):
            raise ValueError("max_occurrences must be between 1 and 999.")

    bound_date = resolved_end if resolved_end is not None else date.max
    last_index = (bound_date - start).days // step

    if resolved_count is not None:
        last_index = min(last_index, resolved_count - 1)

    return start, step, last_index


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
    resolved_index = _validate_int(index, "index")
    if resolved_index < 0:
        raise ValueError("index must be non-negative.")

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
