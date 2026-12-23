from calendar import monthrange
from collections.abc import Iterable
from datetime import date, timedelta


def generate_daily_recurrence(
    start_date: date,
    interval: int,
    horizon: date,
    *,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> list[date]:
    if not (1 <= interval <= 99):
        raise ValueError("interval must be between 1 and 99.")
    if end_date is not None and max_occurrences is not None:
        raise ValueError("Specify either end_date or max_occurrences, not both.")
    if end_date is not None and end_date < start_date:
        raise ValueError("end_date cannot be before start_date.")
    if max_occurrences is not None and not (1 <= max_occurrences <= 999):
        raise ValueError("max_occurrences must be between 1 and 999.")

    stop_date = min(horizon, end_date) if end_date is not None else horizon
    step = timedelta(days=interval)

    dates: list[date] = []
    current = start_date

    while current <= stop_date:
        dates.append(current)
        if max_occurrences is not None and len(dates) == max_occurrences:
            break
        if (stop_date - current) < step:
            break
        current += step

    return dates


def generate_weekly_recurrence(
    start_date: date,
    interval: int,
    horizon: date,
    *,
    weekdays: Iterable[int] | None = None,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> list[date]:
    if not (1 <= interval <= 99):
        raise ValueError("interval must be between 1 and 99.")
    if end_date is not None and max_occurrences is not None:
        raise ValueError("Specify either end_date or max_occurrences, not both.")
    if max_occurrences is not None and not (1 <= max_occurrences <= 999):
        raise ValueError("max_occurrences must be between 1 and 999.")

    if weekdays is None:
        weekday_set = {start_date.weekday()}
    else:
        weekday_set = set()
        for day in weekdays:
            if isinstance(day, bool) or not isinstance(day, int) or not (0 <= day <= 6):
                raise ValueError("weekdays must contain integers between 0 and 6.")
            weekday_set.add(day)
        if not weekday_set:
            raise ValueError("weekdays must not be empty.")

    sorted_weekdays = sorted(weekday_set)

    # Re-anchor to the earliest selected weekday on or after start_date
    start_weekday = start_date.weekday()
    offset = next(
        delta for delta in range(7) if (start_weekday + delta) % 7 in weekday_set
    )

    if (date.max - start_date).days < offset:
        if end_date is not None:
            raise ValueError("end_date cannot be before the first occurrence.")
        return []

    first_occurrence = start_date + timedelta(days=offset)

    if end_date is not None and end_date < first_occurrence:
        raise ValueError("end_date cannot be before the first occurrence.")

    stop_date = min(horizon, end_date) if end_date is not None else horizon
    if first_occurrence > stop_date:
        return []

    week_monday = first_occurrence - timedelta(days=first_occurrence.weekday())
    week_step = timedelta(days=interval * 7)
    dates: list[date] = []

    while True:
        for weekday in sorted_weekdays:
            if (stop_date - week_monday).days < weekday:
                return dates
            candidate = week_monday + timedelta(days=weekday)
            if candidate < first_occurrence:
                continue
            dates.append(candidate)
            if max_occurrences is not None and len(dates) == max_occurrences:
                return dates

        if (stop_date - week_monday) < week_step:
            break
        week_monday += week_step

    return dates


def generate_monthly_recurrence(
    start_date: date,
    interval: int,
    horizon: date,
    *,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> list[date]:
    if not (1 <= interval <= 99):
        raise ValueError("interval must be between 1 and 99.")
    if end_date is not None and max_occurrences is not None:
        raise ValueError("Specify either end_date or max_occurrences, not both.")
    if end_date is not None and end_date < start_date:
        raise ValueError("end_date cannot be before start_date.")
    if max_occurrences is not None and not (1 <= max_occurrences <= 999):
        raise ValueError("max_occurrences must be between 1 and 999.")

    stop_date = min(horizon, end_date) if end_date is not None else horizon
    if start_date > stop_date:
        return []

    anchor_day = start_date.day
    dates: list[date] = []
    step = 0

    while True:
        year_delta, month_zero = divmod((start_date.month - 1) + step * interval, 12)
        target_year = start_date.year + year_delta
        if target_year > date.max.year:
            break

        target_month = month_zero + 1
        last_day = monthrange(target_year, target_month)[1]
        candidate = date(target_year, target_month, min(anchor_day, last_day))

        if candidate > stop_date:
            break

        dates.append(candidate)
        if max_occurrences is not None and len(dates) == max_occurrences:
            break
        step += 1

    return dates


def generate_yearly_recurrence(
    start_date: date,
    interval: int,
    horizon: date,
    *,
    end_date: date | None = None,
    max_occurrences: int | None = None,
) -> list[date]:
    if not (1 <= interval <= 99):
        raise ValueError("interval must be between 1 and 99.")
    if end_date is not None and max_occurrences is not None:
        raise ValueError("Specify either end_date or max_occurrences, not both.")
    if end_date is not None and end_date < start_date:
        raise ValueError("end_date cannot be before start_date.")
    if max_occurrences is not None and not (1 <= max_occurrences <= 999):
        raise ValueError("max_occurrences must be between 1 and 999.")

    stop_date = min(horizon, end_date) if end_date is not None else horizon
    if start_date > stop_date:
        return []

    anchor_month = start_date.month
    anchor_day = start_date.day
    dates: list[date] = []
    step = 0

    while True:
        target_year = start_date.year + step * interval
        if target_year > date.max.year:
            break

        last_day = monthrange(target_year, anchor_month)[1]
        candidate = date(target_year, anchor_month, min(anchor_day, last_day))

        if candidate > stop_date:
            break

        dates.append(candidate)
        if max_occurrences is not None and len(dates) == max_occurrences:
            break
        step += 1

    return dates
