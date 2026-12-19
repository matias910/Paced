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
