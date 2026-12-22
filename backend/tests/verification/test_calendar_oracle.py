from datetime import date, timedelta
from itertools import pairwise

import pytest

from verification.recurrence.calendar_oracle import generate_daily_recurrence

JAN_1 = date(2027, 1, 1)
JAN_2 = date(2027, 1, 2)
JAN_3 = date(2027, 1, 3)
JAN_4 = date(2027, 1, 4)
JAN_5 = date(2027, 1, 5)
HORIZON = date(2027, 12, 31)


@pytest.mark.parametrize(
    ("start_date", "interval", "horizon", "kwargs", "expected"),
    [
        # Original acceptance criteria
        (JAN_1, 1, HORIZON, {"max_occurrences": 3}, [JAN_1, JAN_2, JAN_3]),
        (JAN_1, 2, HORIZON, {"max_occurrences": 3}, [JAN_1, JAN_3, JAN_5]),
        (JAN_1, 1, HORIZON, {"end_date": JAN_3}, [JAN_1, JAN_2, JAN_3]),
        (JAN_1, 1, JAN_4, {}, [JAN_1, JAN_2, JAN_3, JAN_4]),
        (JAN_1, 2, HORIZON, {"end_date": JAN_4}, [JAN_1, JAN_3]),
        (JAN_5, 1, JAN_1, {}, []),
        # Horizon reached before max_occurrences / end_date
        (JAN_1, 1, JAN_3, {"max_occurrences": 10}, [JAN_1, JAN_2, JAN_3]),
        (JAN_1, 1, JAN_3, {"end_date": JAN_5}, [JAN_1, JAN_2, JAN_3]),
        # Start date equal to horizon
        (JAN_1, 1, JAN_1, {}, [JAN_1]),
        # Date overflow scenarios near date.max
        (date(9999, 12, 31), 1, date(9999, 12, 31), {}, [date(9999, 12, 31)]),
        (date(9999, 12, 30), 2, date(9999, 12, 31), {}, [date(9999, 12, 30)]),
    ],
    ids=[
        "daily_3_occurrences",
        "every_2_days_3_occurrences",
        "daily_until_end_date",
        "never_ends_bounded_by_horizon",
        "every_2_days_until_end_date",
        "horizon_before_start_date",
        "horizon_before_max_occurrences",
        "horizon_before_end_date",
        "start_date_equals_horizon",
        "overflow_at_date_max_interval_1",
        "overflow_near_date_max_interval_2",
    ],
)
def test_generate_daily_recurrence_cases(
    start_date: date,
    interval: int,
    horizon: date,
    kwargs: dict,
    expected: list[date],
) -> None:
    assert (
        generate_daily_recurrence(start_date, interval, horizon, **kwargs) == expected
    )


@pytest.mark.parametrize(
    ("interval", "max_occurrences"),
    [
        (1, 1),
        (99, 1),
        (1, 999),
        (99, 999),
    ],
    ids=[
        "min_interval_min_count",
        "max_interval_min_count",
        "min_interval_max_count",
        "max_interval_max_count",
    ],
)
def test_valid_interval_and_count_boundaries(
    interval: int,
    max_occurrences: int,
) -> None:
    far_horizon = date(2300, 12, 31)
    result = generate_daily_recurrence(
        JAN_1,
        interval,
        far_horizon,
        max_occurrences=max_occurrences,
    )

    assert len(result) == max_occurrences
    assert result[0] == JAN_1
    assert result[-1] == JAN_1 + timedelta(days=interval * (max_occurrences - 1))
    assert all(b - a == timedelta(days=interval) for a, b in pairwise(result))


@pytest.mark.parametrize(
    ("start_date", "interval", "horizon", "kwargs"),
    [
        (JAN_1, 0, HORIZON, {}),
        (JAN_1, 100, HORIZON, {}),
        (JAN_1, 1, HORIZON, {"max_occurrences": 0}),
        (JAN_1, 1, HORIZON, {"max_occurrences": 1000}),
        (JAN_3, 1, HORIZON, {"end_date": JAN_1}),
        (JAN_1, 1, HORIZON, {"end_date": JAN_5, "max_occurrences": 3}),
    ],
    ids=[
        "interval_zero",
        "interval_over_max",
        "count_zero",
        "count_over_max",
        "end_date_before_start_date",
        "end_date_and_count_together",
    ],
)
def test_invalid_inputs_raise_value_error(
    start_date: date,
    interval: int,
    horizon: date,
    kwargs: dict,
) -> None:
    with pytest.raises(ValueError):
        generate_daily_recurrence(start_date, interval, horizon, **kwargs)
