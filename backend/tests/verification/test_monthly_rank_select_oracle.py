from bisect import bisect_left, bisect_right
from calendar import monthrange
from datetime import date, datetime, timedelta

import pytest

from verification.recurrence.calendar_oracle import generate_monthly_recurrence
from verification.recurrence.rank_select_oracle import (
    monthly_index_for_exact_date,
    monthly_lower_bound,
    monthly_nominal_date_at,
    monthly_upper_bound,
)

JAN_31 = date(2027, 1, 31)
FEB_28 = date(2027, 2, 28)
MAR_1 = date(2027, 3, 1)
MAR_28 = date(2027, 3, 28)
MAR_31 = date(2027, 3, 31)
APR_30 = date(2027, 4, 30)


def test_monthly_prompt_reference_example() -> None:
    assert monthly_nominal_date_at(JAN_31, 1, 0) == JAN_31
    assert monthly_nominal_date_at(JAN_31, 1, 1) == FEB_28
    assert monthly_nominal_date_at(JAN_31, 1, 2) == MAR_31
    assert monthly_nominal_date_at(JAN_31, 1, 3) == APR_30
    assert monthly_nominal_date_at(JAN_31, 1, 4) == date(2027, 5, 31)

    assert monthly_index_for_exact_date(JAN_31, 1, MAR_28) is None
    assert monthly_index_for_exact_date(JAN_31, 1, APR_30) == 3
    assert monthly_lower_bound(JAN_31, 1, MAR_1) == 2
    assert monthly_lower_bound(JAN_31, 1, FEB_28) == 1
    assert monthly_upper_bound(JAN_31, 1, FEB_28) == 2


def test_monthly_leap_years_and_century_exceptions() -> None:
    # Regular leap year (2028) clamps Jan 31 to Feb 29, then restores Mar 31
    jan_31_2028 = date(2028, 1, 31)
    assert monthly_nominal_date_at(jan_31_2028, 1, 1) == date(2028, 2, 29)
    assert monthly_nominal_date_at(jan_31_2028, 1, 2) == date(2028, 3, 31)
    assert monthly_index_for_exact_date(jan_31_2028, 1, date(2028, 2, 28)) is None
    assert monthly_index_for_exact_date(jan_31_2028, 1, date(2028, 2, 29)) == 1
    assert monthly_lower_bound(jan_31_2028, 1, date(2028, 2, 28)) == 1
    assert monthly_upper_bound(jan_31_2028, 1, date(2028, 2, 28)) == 1
    assert monthly_lower_bound(jan_31_2028, 1, date(2028, 2, 29)) == 1
    assert monthly_upper_bound(jan_31_2028, 1, date(2028, 2, 29)) == 2

    # Century non-leap year (2100) via direct jump from 2027-01-31 (73*12 + 1 = 877)
    assert monthly_nominal_date_at(JAN_31, 1, 877) == date(2100, 2, 28)
    assert monthly_nominal_date_at(JAN_31, 1, 878) == date(2100, 3, 31)
    assert monthly_index_for_exact_date(JAN_31, 1, date(2100, 2, 28)) == 877
    assert monthly_upper_bound(JAN_31, 1, date(2100, 2, 28)) == 878

    # Century leap year (2400) via direct jump from 2027-01-31 (373*12 + 1 = 4477)
    assert monthly_nominal_date_at(JAN_31, 1, 4477) == date(2400, 2, 29)
    assert monthly_index_for_exact_date(JAN_31, 1, date(2400, 2, 29)) == 4477
    assert monthly_index_for_exact_date(JAN_31, 1, date(2400, 2, 28)) is None

    # Feb 29 anchor across 2100 (non-leap) and 2400 (leap) with 48-month interval
    feb_29_2096 = date(2096, 2, 29)
    assert monthly_nominal_date_at(feb_29_2096, 48, 1) == date(2100, 2, 28)
    assert monthly_nominal_date_at(feb_29_2096, 48, 2) == date(2104, 2, 29)
    assert monthly_index_for_exact_date(feb_29_2096, 48, date(2100, 2, 28)) == 1
    assert monthly_index_for_exact_date(feb_29_2096, 48, date(2104, 2, 29)) == 2

    feb_29_2396 = date(2396, 2, 29)
    assert monthly_nominal_date_at(feb_29_2396, 48, 1) == date(2400, 2, 29)
    assert monthly_index_for_exact_date(feb_29_2396, 48, date(2400, 2, 29)) == 1
    assert monthly_index_for_exact_date(feb_29_2396, 48, date(2400, 2, 28)) is None


def test_monthly_feb_28_anchor_never_drifts_to_month_end() -> None:
    assert monthly_nominal_date_at(FEB_28, 1, 0) == date(2027, 2, 28)
    assert monthly_nominal_date_at(FEB_28, 1, 1) == date(2027, 3, 28)
    assert monthly_nominal_date_at(FEB_28, 1, 2) == date(2027, 4, 28)
    assert monthly_nominal_date_at(FEB_28, 1, 12) == date(2028, 2, 28)

    assert monthly_index_for_exact_date(FEB_28, 1, date(2027, 3, 31)) is None
    assert monthly_index_for_exact_date(FEB_28, 1, date(2028, 2, 28)) == 12
    assert monthly_index_for_exact_date(FEB_28, 1, date(2028, 2, 29)) is None
    assert monthly_lower_bound(FEB_28, 1, date(2028, 2, 29)) == 13
    assert monthly_upper_bound(FEB_28, 1, date(2028, 2, 28)) == 13


def test_monthly_year_rollover_and_interval_phase() -> None:
    # Nov 30, 2027 every 3 months: Nov 2027 (0), Feb 29 2028 (1), May 30 2028 (2)
    nov_30 = date(2027, 11, 30)
    assert monthly_nominal_date_at(nov_30, 3, 0) == date(2027, 11, 30)
    assert monthly_nominal_date_at(nov_30, 3, 1) == date(2028, 2, 29)
    assert monthly_nominal_date_at(nov_30, 3, 2) == date(2028, 5, 30)
    assert monthly_nominal_date_at(nov_30, 3, 3) == date(2028, 8, 30)
    assert monthly_nominal_date_at(nov_30, 3, 4) == date(2028, 11, 30)

    # Off-phase months return None for exact lookup and agree on lower/upper bounds
    for off_phase in (date(2027, 12, 30), date(2028, 1, 30), date(2028, 1, 1)):
        assert monthly_index_for_exact_date(nov_30, 3, off_phase) is None
        assert monthly_lower_bound(nov_30, 3, off_phase) == 1
        assert monthly_upper_bound(nov_30, 3, off_phase) == 1

    for off_phase in (date(2028, 3, 30), date(2028, 4, 30)):
        assert monthly_index_for_exact_date(nov_30, 3, off_phase) is None
        assert monthly_lower_bound(nov_30, 3, off_phase) == 2
        assert monthly_upper_bound(nov_30, 3, off_phase) == 2

    # In-phase month boundary checks around Feb 29, 2028
    assert monthly_index_for_exact_date(nov_30, 3, date(2028, 2, 29)) == 1
    assert monthly_lower_bound(nov_30, 3, date(2028, 2, 28)) == 1
    assert monthly_upper_bound(nov_30, 3, date(2028, 2, 28)) == 1
    assert monthly_lower_bound(nov_30, 3, date(2028, 2, 29)) == 1
    assert monthly_upper_bound(nov_30, 3, date(2028, 2, 29)) == 2


@pytest.mark.parametrize(
    ("start_date", "interval", "kwargs", "indices"),
    [
        (JAN_31, 1, {}, [0, 1, 2, 3, 12, 13, 1200, 10_000]),
        (JAN_31, 2, {}, [0, 1, 5, 50, 500]),
        (date(1000, 1, 31), 99, {}, [0, 1, 10, 500, 998]),
        (JAN_31, 1, {"max_occurrences": 12}, list(range(12))),
        (JAN_31, 1, {"end_date": date(2027, 6, 30)}, list(range(6))),
    ],
    ids=[
        "monthly_interval_1_high_index",
        "monthly_interval_2",
        "monthly_max_interval_99",
        "count_limited",
        "end_date_limited",
    ],
)
def test_monthly_inverse_consistency(
    start_date: date,
    interval: int,
    kwargs: dict,
    indices: list[int],
) -> None:
    for idx in indices:
        occ_date = monthly_nominal_date_at(start_date, interval, idx, **kwargs)
        assert occ_date is not None
        assert (
            monthly_index_for_exact_date(start_date, interval, occ_date, **kwargs)
            == idx
        )
        assert monthly_lower_bound(start_date, interval, occ_date, **kwargs) == idx


@pytest.mark.parametrize(
    ("target_date", "expected_exact", "expected_lower", "expected_upper"),
    [
        (date.min, None, 0, 0),
        (date(2027, 1, 30), None, 0, 0),
        (date(2027, 1, 31), 0, 0, 1),
        (date(2027, 2, 1), None, 1, 1),
        (date(2027, 2, 27), None, 1, 1),
        (date(2027, 2, 28), 1, 1, 2),
        (date(2027, 3, 1), None, 2, 2),
        (date(2027, 3, 30), None, 2, 2),
        (date(2027, 3, 31), 2, 2, 3),
        (date(2027, 4, 1), None, 3, 3),
        (date(2027, 4, 29), None, 3, 3),
        (date(2027, 4, 30), 3, 3, 4),
    ],
    ids=[
        "date_min_before_start",
        "day_before_start",
        "exact_start_jan_31",
        "feb_1_before_clamped",
        "feb_27_before_clamped",
        "feb_28_exact_clamped",
        "mar_1_after_clamped",
        "mar_30_before_restored",
        "mar_31_exact_restored",
        "apr_1_after_restored",
        "apr_29_before_clamped_30",
        "apr_30_exact_clamped_30",
    ],
)
def test_monthly_inclusive_and_strict_bounds(
    target_date: date,
    expected_exact: int | None,
    expected_lower: int | None,
    expected_upper: int | None,
) -> None:
    assert monthly_index_for_exact_date(JAN_31, 1, target_date) == expected_exact
    assert monthly_lower_bound(JAN_31, 1, target_date) == expected_lower
    assert monthly_upper_bound(JAN_31, 1, target_date) == expected_upper


def test_monthly_count_and_end_date_termination() -> None:
    # Single-occurrence rules
    for kwargs in ({"max_occurrences": 1}, {"end_date": JAN_31}):
        assert monthly_nominal_date_at(JAN_31, 1, 0, **kwargs) == JAN_31
        assert monthly_nominal_date_at(JAN_31, 1, 1, **kwargs) is None
        assert monthly_index_for_exact_date(JAN_31, 1, JAN_31, **kwargs) == 0
        assert monthly_index_for_exact_date(JAN_31, 1, FEB_28, **kwargs) is None
        assert monthly_lower_bound(JAN_31, 1, JAN_31, **kwargs) == 0
        assert monthly_upper_bound(JAN_31, 1, JAN_31, **kwargs) is None
        assert monthly_lower_bound(JAN_31, 1, date(2027, 2, 1), **kwargs) is None

    # Count-limited (3 occurrences: Jan 31, Feb 28, Mar 31)
    assert monthly_nominal_date_at(JAN_31, 1, 2, max_occurrences=3) == MAR_31
    assert monthly_nominal_date_at(JAN_31, 1, 3, max_occurrences=3) is None
    assert monthly_index_for_exact_date(JAN_31, 1, MAR_31, max_occurrences=3) == 2
    assert monthly_index_for_exact_date(JAN_31, 1, APR_30, max_occurrences=3) is None
    assert monthly_lower_bound(JAN_31, 1, MAR_31, max_occurrences=3) == 2
    assert monthly_upper_bound(JAN_31, 1, MAR_31, max_occurrences=3) is None
    assert monthly_lower_bound(JAN_31, 1, date(2027, 4, 1), max_occurrences=3) is None

    # Inclusive end_date matching clamped occurrence (Feb 28)
    assert monthly_nominal_date_at(JAN_31, 1, 1, end_date=FEB_28) == FEB_28
    assert monthly_nominal_date_at(JAN_31, 1, 2, end_date=FEB_28) is None
    assert monthly_index_for_exact_date(JAN_31, 1, FEB_28, end_date=FEB_28) == 1
    assert monthly_lower_bound(JAN_31, 1, FEB_28, end_date=FEB_28) == 1
    assert monthly_upper_bound(JAN_31, 1, FEB_28, end_date=FEB_28) is None

    # End date one day before clamped occurrence (Feb 27) excludes Feb 28
    feb_27 = date(2027, 2, 27)
    assert monthly_nominal_date_at(JAN_31, 1, 0, end_date=feb_27) == JAN_31
    assert monthly_nominal_date_at(JAN_31, 1, 1, end_date=feb_27) is None
    assert monthly_index_for_exact_date(JAN_31, 1, FEB_28, end_date=feb_27) is None
    assert monthly_lower_bound(JAN_31, 1, date(2027, 2, 1), end_date=feb_27) is None
    assert monthly_upper_bound(JAN_31, 1, JAN_31, end_date=feb_27) is None

    # End date between occurrences (Mar 15): includes Jan 31 (0) and Feb 28 (1)
    mar_15 = date(2027, 3, 15)
    assert monthly_nominal_date_at(JAN_31, 1, 1, end_date=mar_15) == FEB_28
    assert monthly_nominal_date_at(JAN_31, 1, 2, end_date=mar_15) is None
    assert monthly_lower_bound(JAN_31, 1, MAR_1, end_date=mar_15) is None
    assert monthly_upper_bound(JAN_31, 1, FEB_28, end_date=mar_15) is None

    # End date inside a skipped month (interval=2, end_date=Feb 28) -> only Jan 31
    assert monthly_nominal_date_at(JAN_31, 2, 0, end_date=FEB_28) == JAN_31
    assert monthly_nominal_date_at(JAN_31, 2, 1, end_date=FEB_28) is None
    assert monthly_lower_bound(JAN_31, 2, FEB_28, end_date=FEB_28) is None
    assert monthly_upper_bound(JAN_31, 2, JAN_31, end_date=FEB_28) is None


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
def test_monthly_min_and_max_interval_and_count_boundaries(
    interval: int,
    max_occurrences: int,
) -> None:
    start = date(1000, 1, 31)
    last_idx = max_occurrences - 1

    year_delta, month_zero = divmod((start.month - 1) + last_idx * interval, 12)
    last_year = start.year + year_delta
    last_month = month_zero + 1
    expected_last = date(
        last_year, last_month, min(start.day, monthrange(last_year, last_month)[1])
    )

    assert (
        monthly_nominal_date_at(start, interval, 0, max_occurrences=max_occurrences)
        == start
    )
    assert (
        monthly_nominal_date_at(
            start, interval, last_idx, max_occurrences=max_occurrences
        )
        == expected_last
    )
    assert (
        monthly_nominal_date_at(
            start, interval, max_occurrences, max_occurrences=max_occurrences
        )
        is None
    )
    assert (
        monthly_index_for_exact_date(
            start, interval, expected_last, max_occurrences=max_occurrences
        )
        == last_idx
    )
    assert (
        monthly_lower_bound(
            start, interval, expected_last, max_occurrences=max_occurrences
        )
        == last_idx
    )
    assert (
        monthly_upper_bound(
            start, interval, expected_last, max_occurrences=max_occurrences
        )
        is None
    )


def test_monthly_calendar_boundaries_overflow_and_huge_indexes() -> None:
    # date.min with interval 1 -> 119,988 representable months (indices 0..119,987)
    max_month_idx = (date.max.year - 1) * 12 + (date.max.month - 1)
    assert monthly_nominal_date_at(date.min, 1, 0) == date.min
    assert monthly_nominal_date_at(date.min, 1, max_month_idx) == date(9999, 12, 1)
    assert monthly_nominal_date_at(date.min, 1, max_month_idx + 1) is None
    assert monthly_nominal_date_at(date.min, 1, 10**18) is None
    assert monthly_index_for_exact_date(date.min, 1, date(9999, 12, 1)) == max_month_idx
    assert monthly_index_for_exact_date(date.min, 1, date.max) is None
    assert monthly_lower_bound(date.min, 1, date(9999, 12, 1)) == max_month_idx
    assert monthly_lower_bound(date.min, 1, date(9999, 12, 2)) is None
    assert monthly_upper_bound(date.min, 1, date(9999, 12, 1)) is None
    assert monthly_upper_bound(date.min, 1, date(9999, 11, 30)) == max_month_idx

    # Day-31 anchor starting year 1 hits date.max exactly at max_month_idx
    jan_31_y1 = date(1, 1, 31)
    assert monthly_nominal_date_at(jan_31_y1, 1, max_month_idx) == date.max
    assert monthly_index_for_exact_date(jan_31_y1, 1, date.max) == max_month_idx
    assert monthly_lower_bound(jan_31_y1, 1, date.max) == max_month_idx
    assert monthly_upper_bound(jan_31_y1, 1, date.max) is None

    # Requested count (999) exceeds representable calendar: stops at index 966
    assert monthly_nominal_date_at(JAN_31, 99, 966, max_occurrences=999) == date(
        9996, 7, 31
    )
    assert monthly_nominal_date_at(JAN_31, 99, 967, max_occurrences=999) is None
    assert (
        monthly_index_for_exact_date(JAN_31, 99, date(9996, 7, 31), max_occurrences=999)
        == 966
    )
    assert (
        monthly_lower_bound(JAN_31, 99, date(9996, 8, 1), max_occurrences=999) is None
    )
    assert (
        monthly_upper_bound(JAN_31, 99, date(9996, 7, 31), max_occurrences=999) is None
    )

    # Starting at date.max
    assert monthly_nominal_date_at(date.max, 1, 0) == date.max
    assert monthly_nominal_date_at(date.max, 1, 1) is None
    assert monthly_nominal_date_at(date.max, 1, 10**18) is None
    assert monthly_index_for_exact_date(date.max, 1, date.max) == 0
    assert monthly_index_for_exact_date(date.max, 1, date.min) is None
    assert monthly_lower_bound(date.max, 1, date.min) == 0
    assert monthly_lower_bound(date.max, 1, date.max) == 0
    assert monthly_upper_bound(date.max, 1, date(9999, 12, 30)) == 0
    assert monthly_upper_bound(date.max, 1, date.max) is None

    # Starting near date.max where next month overflows year 9999
    nov_30_9999 = date(9999, 11, 30)
    assert monthly_nominal_date_at(nov_30_9999, 2, 0) == nov_30_9999
    assert monthly_nominal_date_at(nov_30_9999, 2, 1) is None
    assert monthly_lower_bound(nov_30_9999, 2, date.max) is None
    assert monthly_upper_bound(nov_30_9999, 2, nov_30_9999) is None

    dec_15_9999 = date(9999, 12, 15)
    assert monthly_nominal_date_at(dec_15_9999, 1, 0) == dec_15_9999
    assert monthly_nominal_date_at(dec_15_9999, 1, 1) is None
    assert monthly_lower_bound(dec_15_9999, 1, date(9999, 12, 20)) is None
    assert monthly_upper_bound(dec_15_9999, 1, dec_15_9999) is None


@pytest.mark.parametrize(
    ("start_date", "interval", "kwargs"),
    [
        # Invalid start_date
        (datetime(2027, 1, 31, 9, 0), 1, {}),
        ("2027-01-31", 1, {}),
        (None, 1, {}),
        (20270131, 1, {}),
        (True, 1, {}),
        # Invalid interval (including booleans)
        (JAN_31, 0, {}),
        (JAN_31, -1, {}),
        (JAN_31, 100, {}),
        (JAN_31, True, {}),
        (JAN_31, False, {}),
        (JAN_31, 1.0, {}),
        (JAN_31, "1", {}),
        (JAN_31, None, {}),
        # Invalid end_date
        (JAN_31, 1, {"end_date": datetime(2027, 4, 30, 0, 0)}),
        (JAN_31, 1, {"end_date": "2027-04-30"}),
        (JAN_31, 1, {"end_date": 12345}),
        (JAN_31, 1, {"end_date": True}),
        (MAR_31, 1, {"end_date": JAN_31}),
        # Invalid max_occurrences (including booleans)
        (JAN_31, 1, {"max_occurrences": 0}),
        (JAN_31, 1, {"max_occurrences": -3}),
        (JAN_31, 1, {"max_occurrences": 1000}),
        (JAN_31, 1, {"max_occurrences": True}),
        (JAN_31, 1, {"max_occurrences": False}),
        (JAN_31, 1, {"max_occurrences": 3.0}),
        (JAN_31, 1, {"max_occurrences": "3"}),
        # Mutually exclusive termination rules
        (JAN_31, 1, {"end_date": APR_30, "max_occurrences": 3}),
    ],
    ids=[
        "start_datetime",
        "start_string",
        "start_none",
        "start_int",
        "start_bool",
        "interval_zero",
        "interval_negative",
        "interval_over_max",
        "interval_bool_true",
        "interval_bool_false",
        "interval_float",
        "interval_string",
        "interval_none",
        "end_date_datetime",
        "end_date_string",
        "end_date_int",
        "end_date_bool",
        "end_date_before_start",
        "count_zero",
        "count_negative",
        "count_over_max",
        "count_bool_true",
        "count_bool_false",
        "count_float",
        "count_string",
        "end_date_and_count_together",
    ],
)
def test_monthly_invalid_rule_inputs_raise_value_error_across_all_helpers(
    start_date: object,
    interval: object,
    kwargs: dict,
) -> None:
    with pytest.raises(ValueError):
        monthly_nominal_date_at(start_date, interval, 0, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        monthly_index_for_exact_date(start_date, interval, JAN_31, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        monthly_lower_bound(start_date, interval, JAN_31, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        monthly_upper_bound(start_date, interval, JAN_31, **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad_index",
    [-1, -100, True, False, 0.0, 1.5, "0", None],
    ids=[
        "negative_one",
        "negative_large",
        "bool_true",
        "bool_false",
        "float_zero",
        "float_nonzero",
        "string",
        "none",
    ],
)
def test_monthly_nominal_date_at_invalid_index_raises_value_error(
    bad_index: object,
) -> None:
    with pytest.raises(ValueError):
        monthly_nominal_date_at(JAN_31, 1, bad_index)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad_target_date",
    [datetime(2027, 1, 31, 9, 30), "2027-01-31", 123, True, False, None],
    ids=["datetime", "string", "int", "bool_true", "bool_false", "none"],
)
def test_monthly_date_lookup_helpers_invalid_target_date_raises_value_error(
    bad_target_date: object,
) -> None:
    with pytest.raises(ValueError):
        monthly_index_for_exact_date(JAN_31, 1, bad_target_date)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        monthly_lower_bound(JAN_31, 1, bad_target_date)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        monthly_upper_bound(JAN_31, 1, bad_target_date)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("start_date", "interval", "horizon", "kwargs", "rule_ends_by_horizon"),
    [
        (date(2027, 1, 15), 1, date(2027, 12, 31), {}, False),
        (JAN_31, 1, date(2028, 6, 30), {}, False),
        (date(2028, 1, 31), 1, date(2028, 12, 31), {}, False),
        (JAN_31, 2, date(2028, 12, 31), {}, False),
        (date(2027, 11, 30), 3, date(2029, 6, 30), {}, False),
        (FEB_28, 1, date(2028, 6, 30), {}, False),
        (date(2099, 11, 30), 1, date(2100, 6, 30), {}, False),
        (date(2399, 11, 30), 1, date(2400, 6, 30), {}, False),
        (JAN_31, 99, date(2060, 12, 31), {}, False),
        (JAN_31, 1, date(2028, 12, 31), {"max_occurrences": 1}, True),
        (JAN_31, 1, date(2028, 12, 31), {"max_occurrences": 6}, True),
        (JAN_31, 1, date(2028, 12, 31), {"end_date": JAN_31}, True),
        (JAN_31, 1, date(2028, 12, 31), {"end_date": date(2027, 2, 27)}, True),
        (JAN_31, 1, date(2028, 12, 31), {"end_date": FEB_28}, True),
        (JAN_31, 1, date(2028, 12, 31), {"end_date": date(2027, 3, 15)}, True),
        (JAN_31, 2, date(2028, 12, 31), {"end_date": FEB_28}, True),
        (date.min, 1, date(1, 6, 30), {"max_occurrences": 4}, True),
        (date(9999, 8, 31), 1, date.max, {}, True),
        (date(9999, 8, 31), 2, date.max, {"max_occurrences": 10}, True),
        (date(9999, 11, 30), 2, date.max, {}, True),
        (date.max, 1, date.max, {}, True),
    ],
    ids=[
        "mid_month_never_ending",
        "jan_31_non_leap_and_leap_never_ending",
        "jan_31_leap_year_never_ending",
        "jan_31_interval_2_never_ending",
        "nov_30_interval_3_year_rollover",
        "feb_28_anchor_never_ending",
        "century_non_leap_2100",
        "century_leap_2400",
        "max_interval_99_never_ending",
        "count_1",
        "count_6",
        "end_date_equals_start",
        "end_date_day_before_clamped",
        "end_date_exact_clamped",
        "end_date_between_occurrences",
        "end_date_in_skipped_month",
        "near_date_min",
        "near_date_max_interval_1",
        "near_date_max_count_exceeds_calendar",
        "near_date_max_interval_2",
        "date_max_single_occurrence",
    ],
)
def test_monthly_agrees_with_calendar_oracle(
    start_date: date,
    interval: int,
    horizon: date,
    kwargs: dict,
    rule_ends_by_horizon: bool,
) -> None:
    expected = generate_monthly_recurrence(start_date, interval, horizon, **kwargs)
    expected_index_by_date = {d: i for i, d in enumerate(expected)}

    for i, occ_date in enumerate(expected):
        assert monthly_nominal_date_at(start_date, interval, i, **kwargs) == occ_date
        assert (
            monthly_index_for_exact_date(start_date, interval, occ_date, **kwargs) == i
        )

    if rule_ends_by_horizon:
        assert (
            monthly_nominal_date_at(start_date, interval, len(expected), **kwargs)
            is None
        )

    probe_start = (
        start_date - timedelta(days=5)
        if (start_date - date.min).days >= 5
        else date.min
    )
    probe_end = (
        horizon + timedelta(days=5)
        if rule_ends_by_horizon and (date.max - horizon).days >= 5
        else horizon
    )

    probe_set: set[date] = {probe_start, probe_end, start_date, horizon}
    for occ_date in expected:
        probe_set.add(occ_date)
        if occ_date > date.min:
            probe_set.add(occ_date - timedelta(days=1))
        if occ_date < date.max:
            probe_set.add(occ_date + timedelta(days=1))

    # Also sample evenly across the full probe span to cover off-phase months
    total_probe_days = (probe_end - probe_start).days
    step = 1 if total_probe_days <= 180 else max(1, total_probe_days // 180)
    for offset in range(0, total_probe_days + 1, step):
        probe_set.add(probe_start + timedelta(days=offset))

    for probe in sorted(probe_set):
        if not rule_ends_by_horizon and probe > horizon:
            continue

        exact = monthly_index_for_exact_date(start_date, interval, probe, **kwargs)
        lb = monthly_lower_bound(start_date, interval, probe, **kwargs)
        ub = monthly_upper_bound(start_date, interval, probe, **kwargs)

        assert exact == expected_index_by_date.get(probe)

        expected_lb = bisect_left(expected, probe)
        expected_ub = bisect_right(expected, probe)

        if rule_ends_by_horizon:
            assert lb == (expected_lb if expected_lb < len(expected) else None)
            assert ub == (expected_ub if expected_ub < len(expected) else None)
        else:
            assert lb == expected_lb
            assert ub == expected_ub
