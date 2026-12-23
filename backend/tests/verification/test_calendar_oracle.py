from calendar import monthrange
from datetime import date, timedelta
from itertools import pairwise

import pytest

from verification.recurrence.calendar_oracle import (
    generate_daily_recurrence,
    generate_monthly_recurrence,
    generate_weekly_recurrence,
    generate_yearly_recurrence,
)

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


JAN_31 = date(2027, 1, 31)


@pytest.mark.parametrize(
    ("start_date", "interval", "horizon", "kwargs", "expected"),
    [
        # Functional test cases (January 2027, horizon Jan 31)
        (
            JAN_1,
            1,
            JAN_31,
            {},
            [
                date(2027, 1, 1),
                date(2027, 1, 8),
                date(2027, 1, 15),
                date(2027, 1, 22),
                date(2027, 1, 29),
            ],
        ),
        (
            JAN_1,
            1,
            JAN_31,
            {"weekdays": [0, 2]},
            [
                date(2027, 1, 4),
                date(2027, 1, 6),
                date(2027, 1, 11),
                date(2027, 1, 13),
                date(2027, 1, 18),
                date(2027, 1, 20),
                date(2027, 1, 25),
                date(2027, 1, 27),
            ],
        ),
        (
            JAN_1,
            2,
            JAN_31,
            {"weekdays": [0, 2]},
            [
                date(2027, 1, 4),
                date(2027, 1, 6),
                date(2027, 1, 18),
                date(2027, 1, 20),
            ],
        ),
        (
            JAN_5,
            2,
            JAN_31,
            {"weekdays": [0, 2, 4]},
            [
                date(2027, 1, 6),
                date(2027, 1, 8),
                date(2027, 1, 18),
                date(2027, 1, 20),
                date(2027, 1, 22),
            ],
        ),
        (
            JAN_1,
            2,
            JAN_31,
            {"weekdays": [2, 0, 2]},
            [
                date(2027, 1, 4),
                date(2027, 1, 6),
                date(2027, 1, 18),
                date(2027, 1, 20),
            ],
        ),
        # Termination and boundary cases
        (
            JAN_1,
            1,
            JAN_31,
            {"weekdays": [0, 2, 4], "max_occurrences": 3},
            [
                date(2027, 1, 1),
                date(2027, 1, 4),
                date(2027, 1, 6),
            ],
        ),
        (
            JAN_1,
            1,
            JAN_31,
            {"weekdays": [0, 2], "end_date": date(2027, 1, 11)},
            [
                date(2027, 1, 4),
                date(2027, 1, 6),
                date(2027, 1, 11),
            ],
        ),
        (
            JAN_1,
            1,
            JAN_31,
            {"weekdays": [0, 2], "end_date": date(2027, 1, 12)},
            [
                date(2027, 1, 4),
                date(2027, 1, 6),
                date(2027, 1, 11),
            ],
        ),
        (
            JAN_1,
            1,
            date(2027, 1, 10),
            {"weekdays": [0, 2], "max_occurrences": 10},
            [
                date(2027, 1, 4),
                date(2027, 1, 6),
            ],
        ),
        (
            JAN_1,
            1,
            JAN_3,
            {"weekdays": [0, 2]},
            [],
        ),
        # Calendar overflow boundaries
        (
            date.max,
            1,
            date.max,
            {"weekdays": [4]},
            [date.max],
        ),
        (
            date.max,
            1,
            date.max,
            {"weekdays": [0]},
            [],
        ),
    ],
    ids=[
        "default_weekday_every_week",
        "mon_wed_every_week_reanchored",
        "mon_wed_every_2_weeks_reanchored",
        "partial_first_week_mon_wed_fri_every_2_weeks",
        "unsorted_and_duplicated_weekdays",
        "max_occurrences_midweek",
        "end_date_matches_occurrence",
        "end_date_between_occurrences",
        "horizon_before_max_occurrences",
        "horizon_before_first_occurrence",
        "date_max_valid_occurrence",
        "first_occurrence_beyond_date_max_no_end_date",
    ],
)
def test_generate_weekly_recurrence_cases(
    start_date: date,
    interval: int,
    horizon: date,
    kwargs: dict,
    expected: list[date],
) -> None:
    assert (
        generate_weekly_recurrence(start_date, interval, horizon, **kwargs) == expected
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
def test_weekly_valid_interval_and_count_boundaries(
    interval: int,
    max_occurrences: int,
) -> None:
    selected_weekdays = {0, 2}
    result = generate_weekly_recurrence(
        JAN_1,
        interval,
        date.max,
        weekdays=selected_weekdays,
        max_occurrences=max_occurrences,
    )

    assert len(result) == max_occurrences
    assert result[0] == JAN_4
    assert all(a < b for a, b in pairwise(result))
    assert all(d.weekday() in selected_weekdays for d in result)

    anchor_monday = result[0] - timedelta(days=result[0].weekday())
    assert all(((d - anchor_monday).days // 7) % interval == 0 for d in result)


@pytest.mark.parametrize(
    ("start_date", "interval", "horizon", "kwargs"),
    [
        (JAN_1, 0, HORIZON, {}),
        (JAN_1, 100, HORIZON, {}),
        (JAN_1, 1, HORIZON, {"max_occurrences": 0}),
        (JAN_1, 1, HORIZON, {"max_occurrences": 1000}),
        (JAN_1, 1, HORIZON, {"weekdays": []}),
        (JAN_1, 1, HORIZON, {"weekdays": [-1]}),
        (JAN_1, 1, HORIZON, {"weekdays": [7]}),
        (JAN_1, 1, HORIZON, {"weekdays": [True]}),
        (JAN_1, 1, HORIZON, {"weekdays": [1.0]}),
        (JAN_1, 1, HORIZON, {"weekdays": ["1"]}),
        (JAN_1, 1, HORIZON, {"weekdays": [0, 2], "end_date": JAN_3}),
        (JAN_1, 1, HORIZON, {"end_date": JAN_5, "max_occurrences": 3}),
        (date.max, 1, date.max, {"weekdays": [0], "end_date": date.max}),
    ],
    ids=[
        "interval_zero",
        "interval_over_max",
        "count_zero",
        "count_over_max",
        "weekdays_empty",
        "weekdays_negative",
        "weekdays_seven",
        "weekdays_bool",
        "weekdays_float",
        "weekdays_string",
        "end_date_before_first_occurrence",
        "end_date_and_count_together",
        "first_occurrence_beyond_date_max_with_end_date",
    ],
)
def test_weekly_invalid_inputs_raise_value_error(
    start_date: date,
    interval: int,
    horizon: date,
    kwargs: dict,
) -> None:
    with pytest.raises(ValueError):
        generate_weekly_recurrence(start_date, interval, horizon, **kwargs)


@pytest.mark.parametrize(
    ("start_date", "interval", "horizon", "kwargs", "expected"),
    [
        # Minimum acceptance examples
        (
            date(2027, 1, 15),
            1,
            HORIZON,
            {"max_occurrences": 4},
            [
                date(2027, 1, 15),
                date(2027, 2, 15),
                date(2027, 3, 15),
                date(2027, 4, 15),
            ],
        ),
        (
            date(2027, 1, 31),
            1,
            HORIZON,
            {"max_occurrences": 4},
            [
                date(2027, 1, 31),
                date(2027, 2, 28),
                date(2027, 3, 31),
                date(2027, 4, 30),
            ],
        ),
        (
            date(2028, 1, 31),
            1,
            date(2028, 12, 31),
            {"max_occurrences": 4},
            [
                date(2028, 1, 31),
                date(2028, 2, 29),
                date(2028, 3, 31),
                date(2028, 4, 30),
            ],
        ),
        (
            date(2027, 1, 31),
            2,
            HORIZON,
            {"max_occurrences": 4},
            [
                date(2027, 1, 31),
                date(2027, 3, 31),
                date(2027, 5, 31),
                date(2027, 7, 31),
            ],
        ),
        (
            date(2027, 11, 30),
            3,
            date(2028, 12, 31),
            {"max_occurrences": 4},
            [
                date(2027, 11, 30),
                date(2028, 2, 29),
                date(2028, 5, 30),
                date(2028, 8, 30),
            ],
        ),
        (
            date(2027, 2, 28),
            1,
            HORIZON,
            {"max_occurrences": 4},
            [
                date(2027, 2, 28),
                date(2027, 3, 28),
                date(2027, 4, 28),
                date(2027, 5, 28),
            ],
        ),
        (
            date.min,
            1,
            date.max,
            {"max_occurrences": 2},
            [date(1, 1, 1), date(1, 2, 1)],
        ),
        # Termination and boundary cases
        (
            date(2027, 1, 31),
            1,
            HORIZON,
            {"end_date": date(2027, 3, 31)},
            [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31)],
        ),
        (
            date(2027, 1, 31),
            1,
            HORIZON,
            {"end_date": date(2027, 3, 15)},
            [date(2027, 1, 31), date(2027, 2, 28)],
        ),
        (
            date(2027, 1, 31),
            1,
            date(2027, 3, 15),
            {"max_occurrences": 10},
            [date(2027, 1, 31), date(2027, 2, 28)],
        ),
        (
            date(2027, 1, 31),
            1,
            date(2027, 3, 15),
            {"end_date": date(2027, 6, 30)},
            [date(2027, 1, 31), date(2027, 2, 28)],
        ),
        (
            date(2027, 3, 15),
            1,
            date(2027, 1, 15),
            {},
            [],
        ),
        (
            date(2027, 1, 31),
            1,
            date(2027, 1, 31),
            {},
            [date(2027, 1, 31)],
        ),
        # Calendar overflow boundaries near date.max
        (
            date(9999, 12, 31),
            1,
            date.max,
            {},
            [date(9999, 12, 31)],
        ),
        (
            date(9999, 11, 30),
            2,
            date.max,
            {},
            [date(9999, 11, 30)],
        ),
    ],
    ids=[
        "monthly_mid_month_interval_1",
        "monthly_jan_31_non_leap_clamping",
        "monthly_jan_31_leap_year_clamping",
        "monthly_jan_31_interval_2",
        "monthly_nov_30_interval_3_crosses_leap_year",
        "monthly_feb_28_anchor_not_month_end",
        "monthly_date_min",
        "end_date_matches_occurrence",
        "end_date_between_occurrences",
        "horizon_before_max_occurrences",
        "horizon_before_end_date",
        "horizon_before_start_date",
        "start_date_equals_horizon",
        "overflow_at_date_max_interval_1",
        "overflow_near_date_max_interval_2",
    ],
)
def test_generate_monthly_recurrence_cases(
    start_date: date,
    interval: int,
    horizon: date,
    kwargs: dict,
    expected: list[date],
) -> None:
    assert (
        generate_monthly_recurrence(start_date, interval, horizon, **kwargs) == expected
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
def test_monthly_valid_interval_and_count_boundaries(
    interval: int,
    max_occurrences: int,
) -> None:
    # 998 * 99 months = 8,233.5 years, so start early enough to stay below date.max
    start = date(1000, 1, 31)
    horizon = date.max
    result = generate_monthly_recurrence(
        start,
        interval,
        horizon,
        max_occurrences=max_occurrences,
    )

    assert len(result) == max_occurrences
    assert result[0] == start
    assert all(a < b for a, b in pairwise(result))
    assert all(
        (b.year - a.year) * 12 + (b.month - a.month) == interval
        for a, b in pairwise(result)
    )
    assert all(d.day == min(start.day, monthrange(d.year, d.month)[1]) for d in result)
    assert all(d <= horizon for d in result)


def test_monthly_requested_count_exceeds_representable_calendar() -> None:
    result = generate_monthly_recurrence(
        date(2027, 1, 31), 99, date.max, max_occurrences=999
    )

    assert len(result) == 967
    assert result[0] == date(2027, 1, 31)
    assert result[-1] == date(9996, 7, 31)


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
def test_monthly_invalid_inputs_raise_value_error(
    start_date: date,
    interval: int,
    horizon: date,
    kwargs: dict,
) -> None:
    with pytest.raises(ValueError):
        generate_monthly_recurrence(start_date, interval, horizon, **kwargs)


@pytest.mark.parametrize(
    ("start_date", "interval", "horizon", "kwargs", "expected"),
    [
        # Acceptance examples
        (
            date(2027, 7, 15),
            1,
            date(2035, 12, 31),
            {"max_occurrences": 4},
            [
                date(2027, 7, 15),
                date(2028, 7, 15),
                date(2029, 7, 15),
                date(2030, 7, 15),
            ],
        ),
        (
            date(2028, 2, 29),
            1,
            date(2035, 12, 31),
            {"max_occurrences": 5},
            [
                date(2028, 2, 29),
                date(2029, 2, 28),
                date(2030, 2, 28),
                date(2031, 2, 28),
                date(2032, 2, 29),
            ],
        ),
        (
            date(2028, 2, 29),
            2,
            date(2040, 12, 31),
            {"max_occurrences": 4},
            [
                date(2028, 2, 29),
                date(2030, 2, 28),
                date(2032, 2, 29),
                date(2034, 2, 28),
            ],
        ),
        (
            date(2096, 2, 29),
            4,
            date(2120, 12, 31),
            {"max_occurrences": 4},
            [
                date(2096, 2, 29),
                date(2100, 2, 28),
                date(2104, 2, 29),
                date(2108, 2, 29),
            ],
        ),
        (
            date(2396, 2, 29),
            4,
            date(2420, 12, 31),
            {"max_occurrences": 4},
            [
                date(2396, 2, 29),
                date(2400, 2, 29),
                date(2404, 2, 29),
                date(2408, 2, 29),
            ],
        ),
        (
            date(2027, 2, 28),
            1,
            date(2035, 12, 31),
            {"max_occurrences": 3},
            [
                date(2027, 2, 28),
                date(2028, 2, 28),
                date(2029, 2, 28),
            ],
        ),
        # Termination and boundary cases
        (
            date(2028, 2, 29),
            1,
            date(2035, 12, 31),
            {"end_date": date(2030, 2, 28)},
            [date(2028, 2, 29), date(2029, 2, 28), date(2030, 2, 28)],
        ),
        (
            date(2028, 2, 29),
            1,
            date(2035, 12, 31),
            {"end_date": date(2030, 1, 15)},
            [date(2028, 2, 29), date(2029, 2, 28)],
        ),
        (
            date(2028, 2, 29),
            1,
            date(2030, 1, 15),
            {"max_occurrences": 10},
            [date(2028, 2, 29), date(2029, 2, 28)],
        ),
        (
            date(2028, 2, 29),
            1,
            date(2030, 1, 15),
            {"end_date": date(2032, 12, 31)},
            [date(2028, 2, 29), date(2029, 2, 28)],
        ),
        (
            date(2030, 7, 15),
            1,
            date(2027, 7, 15),
            {},
            [],
        ),
        (
            date(2028, 2, 29),
            1,
            date(2028, 2, 29),
            {},
            [date(2028, 2, 29)],
        ),
        # Calendar overflow boundaries near date.max
        (
            date(9999, 12, 31),
            1,
            date.max,
            {},
            [date(9999, 12, 31)],
        ),
        (
            date(9998, 2, 28),
            2,
            date.max,
            {},
            [date(9998, 2, 28)],
        ),
    ],
    ids=[
        "yearly_jul_15_interval_1",
        "yearly_feb_29_interval_1_clamping_and_restoration",
        "yearly_feb_29_interval_2_restores_leap_day",
        "yearly_feb_29_interval_4_skips_century_non_leap_2100",
        "yearly_feb_29_interval_4_keeps_century_leap_2400",
        "yearly_feb_28_anchor_not_leap_day",
        "end_date_matches_occurrence",
        "end_date_between_occurrences",
        "horizon_before_max_occurrences",
        "horizon_before_end_date",
        "horizon_before_start_date",
        "start_date_equals_horizon",
        "overflow_at_date_max_interval_1",
        "overflow_near_date_max_interval_2",
    ],
)
def test_generate_yearly_recurrence_cases(
    start_date: date,
    interval: int,
    horizon: date,
    kwargs: dict,
    expected: list[date],
) -> None:
    assert (
        generate_yearly_recurrence(start_date, interval, horizon, **kwargs) == expected
    )


@pytest.mark.parametrize(
    ("start_date", "interval", "max_occurrences", "expected_len"),
    [
        (date(2028, 2, 29), 1, 1, 1),
        (date(2028, 2, 29), 99, 1, 1),
        (date(2028, 2, 29), 1, 999, 999),
        # 99-year interval in years 1..9999 yields at most 1 + 9998 // 99 = 101
        (date(1, 1, 1), 99, 999, 101),
    ],
    ids=[
        "min_interval_min_count",
        "max_interval_min_count",
        "min_interval_max_count",
        "max_interval_max_count_bounded_by_date_max",
    ],
)
def test_yearly_valid_interval_and_count_boundaries(
    start_date: date,
    interval: int,
    max_occurrences: int,
    expected_len: int,
) -> None:
    horizon = date.max
    result = generate_yearly_recurrence(
        start_date,
        interval,
        horizon,
        max_occurrences=max_occurrences,
    )

    assert len(result) == expected_len
    assert result[0] == start_date
    assert all(a < b for a, b in pairwise(result))
    assert all(b.year - a.year == interval for a, b in pairwise(result))
    assert all(d.month == start_date.month for d in result)
    assert all(
        d.day == min(start_date.day, monthrange(d.year, d.month)[1]) for d in result
    )
    assert all(d <= horizon for d in result)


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
def test_yearly_invalid_inputs_raise_value_error(
    start_date: date,
    interval: int,
    horizon: date,
    kwargs: dict,
) -> None:
    with pytest.raises(ValueError):
        generate_yearly_recurrence(start_date, interval, horizon, **kwargs)
