from bisect import bisect_left, bisect_right
from datetime import date, datetime, timedelta

import pytest

from verification.recurrence.calendar_oracle import (
    generate_daily_recurrence,
    generate_weekly_recurrence,
)
from verification.recurrence.rank_select_oracle import (
    index_for_exact_date,
    lower_bound,
    nominal_date_at,
    upper_bound,
    weekly_index_for_exact_date,
    weekly_lower_bound,
    weekly_nominal_date_at,
    weekly_upper_bound,
)

JAN_1 = date(2027, 1, 1)
JAN_4 = date(2027, 1, 4)
JAN_5 = date(2027, 1, 5)
JAN_7 = date(2027, 1, 7)
JAN_10 = date(2027, 1, 10)


def test_prompt_reference_example() -> None:
    assert nominal_date_at(JAN_1, 3, 2) == JAN_7
    assert index_for_exact_date(JAN_1, 3, JAN_7) == 2
    assert index_for_exact_date(JAN_1, 3, JAN_5) is None
    assert lower_bound(JAN_1, 3, JAN_5) == 2
    assert lower_bound(JAN_1, 3, JAN_7) == 2
    assert upper_bound(JAN_1, 3, JAN_7) == 3


def test_high_index_direct_arithmetic_without_enumeration() -> None:
    # 10,000th occurrence (zero-based index 9,999) starting 2027-01-01
    expected_date = JAN_1 + timedelta(days=9999)
    assert nominal_date_at(JAN_1, 1, 9999) == expected_date
    assert index_for_exact_date(JAN_1, 1, expected_date) == 9999
    assert lower_bound(JAN_1, 1, expected_date) == 9999
    assert upper_bound(JAN_1, 1, expected_date) == 10000

    # Large interval and index
    expected_step_date = JAN_1 + timedelta(days=10_000 * 99)
    assert nominal_date_at(JAN_1, 99, 10_000) == expected_step_date
    assert index_for_exact_date(JAN_1, 99, expected_step_date) == 10_000


@pytest.mark.parametrize(
    ("start_date", "interval", "kwargs", "indices"),
    [
        (JAN_1, 1, {}, [0, 1, 2, 50, 9999]),
        (JAN_1, 3, {}, [0, 1, 2, 17, 1000]),
        (JAN_1, 99, {}, [0, 1, 10, 500]),
        (JAN_1, 3, {"max_occurrences": 10}, list(range(10))),
        (JAN_1, 3, {"end_date": date(2027, 2, 1)}, list(range(11))),
    ],
    ids=[
        "daily_never_ending",
        "every_3_days_never_ending",
        "max_interval_never_ending",
        "count_limited",
        "end_date_limited",
    ],
)
def test_index_and_date_inverse_consistency(
    start_date: date,
    interval: int,
    kwargs: dict,
    indices: list[int],
) -> None:
    for idx in indices:
        occ_date = nominal_date_at(start_date, interval, idx, **kwargs)
        assert occ_date is not None
        assert index_for_exact_date(start_date, interval, occ_date, **kwargs) == idx
        assert lower_bound(start_date, interval, occ_date, **kwargs) == idx


@pytest.mark.parametrize(
    ("target_date", "expected_exact", "expected_lower", "expected_upper"),
    [
        (date(2026, 12, 31), None, 0, 0),
        (date(2027, 1, 1), 0, 0, 1),
        (date(2027, 1, 2), None, 1, 1),
        (date(2027, 1, 3), None, 1, 1),
        (date(2027, 1, 4), 1, 1, 2),
        (date(2027, 1, 5), None, 2, 2),
        (date(2027, 1, 6), None, 2, 2),
        (date(2027, 1, 7), 2, 2, 3),
    ],
    ids=[
        "before_start",
        "exact_start",
        "between_0_and_1_first_gap",
        "between_0_and_1_second_gap",
        "exact_index_1",
        "between_1_and_2_first_gap",
        "between_1_and_2_second_gap",
        "exact_index_2",
    ],
)
def test_exact_nonmatching_and_bound_differences(
    target_date: date,
    expected_exact: int | None,
    expected_lower: int | None,
    expected_upper: int | None,
) -> None:
    assert index_for_exact_date(JAN_1, 3, target_date) == expected_exact
    assert lower_bound(JAN_1, 3, target_date) == expected_lower
    assert upper_bound(JAN_1, 3, target_date) == expected_upper


@pytest.mark.parametrize(
    "probe_date",
    [date.min, date(2000, 6, 15), date(2026, 12, 31)],
    ids=["date_min", "years_before", "day_before_start"],
)
def test_dates_before_recurrence_starts(probe_date: date) -> None:
    for kwargs in ({}, {"max_occurrences": 1}, {"end_date": JAN_1}):
        assert index_for_exact_date(JAN_1, 5, probe_date, **kwargs) is None
        assert lower_bound(JAN_1, 5, probe_date, **kwargs) == 0
        assert upper_bound(JAN_1, 5, probe_date, **kwargs) == 0


def test_lower_and_upper_bound_on_single_occurrence_rule() -> None:
    for kwargs in ({"max_occurrences": 1}, {"end_date": JAN_1}):
        assert nominal_date_at(JAN_1, 3, 0, **kwargs) == JAN_1
        assert nominal_date_at(JAN_1, 3, 1, **kwargs) is None
        assert index_for_exact_date(JAN_1, 3, JAN_1, **kwargs) == 0
        assert lower_bound(JAN_1, 3, JAN_1, **kwargs) == 0
        assert upper_bound(JAN_1, 3, JAN_1, **kwargs) is None
        assert lower_bound(JAN_1, 3, date(2027, 1, 2), **kwargs) is None
        assert upper_bound(JAN_1, 3, date(2027, 1, 2), **kwargs) is None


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
def test_min_and_max_interval_and_count_boundaries(
    interval: int,
    max_occurrences: int,
) -> None:
    last_idx = max_occurrences - 1
    last_date = JAN_1 + timedelta(days=interval * last_idx)

    assert nominal_date_at(JAN_1, interval, 0, max_occurrences=max_occurrences) == JAN_1
    assert (
        nominal_date_at(JAN_1, interval, last_idx, max_occurrences=max_occurrences)
        == last_date
    )
    assert (
        nominal_date_at(
            JAN_1, interval, max_occurrences, max_occurrences=max_occurrences
        )
        is None
    )

    assert (
        index_for_exact_date(
            JAN_1, interval, last_date, max_occurrences=max_occurrences
        )
        == last_idx
    )
    assert (
        index_for_exact_date(
            JAN_1,
            interval,
            last_date + timedelta(days=interval),
            max_occurrences=max_occurrences,
        )
        is None
    )

    assert (
        lower_bound(JAN_1, interval, last_date, max_occurrences=max_occurrences)
        == last_idx
    )
    assert (
        upper_bound(JAN_1, interval, last_date, max_occurrences=max_occurrences) is None
    )
    assert (
        lower_bound(
            JAN_1,
            interval,
            last_date + timedelta(days=1),
            max_occurrences=max_occurrences,
        )
        is None
    )


def test_end_date_inclusive_and_between_occurrences() -> None:
    # Start Jan 1, every 3 days: occurrences are Jan 1 (0), Jan 4 (1), Jan 7 (2)
    # Case 1: end_date matches an occurrence exactly (Jan 7)
    assert nominal_date_at(JAN_1, 3, 2, end_date=JAN_7) == JAN_7
    assert nominal_date_at(JAN_1, 3, 3, end_date=JAN_7) is None
    assert index_for_exact_date(JAN_1, 3, JAN_7, end_date=JAN_7) == 2
    assert index_for_exact_date(JAN_1, 3, JAN_10, end_date=JAN_7) is None
    assert lower_bound(JAN_1, 3, JAN_7, end_date=JAN_7) == 2
    assert upper_bound(JAN_1, 3, JAN_7, end_date=JAN_7) is None
    assert upper_bound(JAN_1, 3, date(2027, 1, 6), end_date=JAN_7) == 2

    # Case 2: end_date falls between Jan 4 and Jan 7 (Jan 6)
    end_between = date(2027, 1, 6)
    assert nominal_date_at(JAN_1, 3, 1, end_date=end_between) == JAN_4
    assert nominal_date_at(JAN_1, 3, 2, end_date=end_between) is None
    assert index_for_exact_date(JAN_1, 3, JAN_4, end_date=end_between) == 1
    assert index_for_exact_date(JAN_1, 3, JAN_7, end_date=end_between) is None
    assert lower_bound(JAN_1, 3, JAN_4, end_date=end_between) == 1
    assert upper_bound(JAN_1, 3, JAN_4, end_date=end_between) is None
    assert lower_bound(JAN_1, 3, JAN_5, end_date=end_between) is None
    assert upper_bound(JAN_1, 3, JAN_5, end_date=end_between) is None


def test_calendar_overflow_and_date_min_max_boundaries() -> None:
    # Starting at date.min
    max_days = (date.max - date.min).days
    assert nominal_date_at(date.min, 1, 0) == date.min
    assert nominal_date_at(date.min, 1, max_days) == date.max
    assert nominal_date_at(date.min, 1, max_days + 1) is None
    assert nominal_date_at(date.min, 1, 10**18) is None
    assert index_for_exact_date(date.min, 1, date.min) == 0
    assert index_for_exact_date(date.min, 1, date.max) == max_days
    assert lower_bound(date.min, 1, date.max) == max_days
    assert upper_bound(date.min, 1, date.max) is None

    # Starting at date.min with maximum interval 99
    last_idx_99 = max_days // 99
    last_date_99 = date.min + timedelta(days=last_idx_99 * 99)
    assert nominal_date_at(date.min, 99, last_idx_99) == last_date_99
    assert nominal_date_at(date.min, 99, last_idx_99 + 1) is None
    assert index_for_exact_date(date.min, 99, last_date_99) == last_idx_99
    assert lower_bound(date.min, 99, date.max) is (
        last_idx_99 if last_date_99 == date.max else None
    )
    assert upper_bound(date.min, 99, date.max) is None

    # Starting at date.max
    assert nominal_date_at(date.max, 1, 0) == date.max
    assert nominal_date_at(date.max, 1, 1) is None
    assert nominal_date_at(date.max, 99, 0, max_occurrences=10) == date.max
    assert nominal_date_at(date.max, 99, 1, max_occurrences=10) is None
    assert index_for_exact_date(date.max, 1, date.max) == 0
    assert index_for_exact_date(date.max, 1, date.min) is None
    assert lower_bound(date.max, 1, date.min) == 0
    assert lower_bound(date.max, 1, date.max) == 0
    assert upper_bound(date.max, 1, date(9999, 12, 30)) == 0
    assert upper_bound(date.max, 1, date.max) is None

    # Starting near date.max where next step overflows
    near_max = date(9999, 12, 30)
    assert nominal_date_at(near_max, 2, 0, max_occurrences=5) == near_max
    assert nominal_date_at(near_max, 2, 1, max_occurrences=5) is None
    assert index_for_exact_date(near_max, 2, near_max, max_occurrences=5) == 0
    assert index_for_exact_date(near_max, 2, date.max, max_occurrences=5) is None
    assert lower_bound(near_max, 2, date.max, max_occurrences=5) is None
    assert upper_bound(near_max, 2, near_max, max_occurrences=5) is None
    assert upper_bound(near_max, 2, date.max, max_occurrences=5) is None

    # Starting near date.max where index 1 lands exactly on date.max
    two_before_max = date(9999, 12, 29)
    assert nominal_date_at(two_before_max, 2, 1, max_occurrences=5) == date.max
    assert nominal_date_at(two_before_max, 2, 2, max_occurrences=5) is None
    assert index_for_exact_date(two_before_max, 2, date.max, max_occurrences=5) == 1
    assert lower_bound(two_before_max, 2, date.max, max_occurrences=5) == 1
    assert upper_bound(two_before_max, 2, date.max, max_occurrences=5) is None


@pytest.mark.parametrize(
    ("start_date", "interval", "kwargs"),
    [
        # Invalid start_date
        (datetime(2027, 1, 1, 0, 0), 1, {}),
        ("2027-01-01", 1, {}),
        (None, 1, {}),
        (20270101, 1, {}),
        (True, 1, {}),
        # Invalid interval (including booleans)
        (JAN_1, 0, {}),
        (JAN_1, -1, {}),
        (JAN_1, 100, {}),
        (JAN_1, True, {}),
        (JAN_1, False, {}),
        (JAN_1, 1.0, {}),
        (JAN_1, "1", {}),
        (JAN_1, None, {}),
        # Invalid end_date
        (JAN_1, 1, {"end_date": datetime(2027, 1, 5, 12, 0)}),
        (JAN_1, 1, {"end_date": "2027-01-05"}),
        (JAN_1, 1, {"end_date": 12345}),
        (JAN_1, 1, {"end_date": True}),
        (JAN_5, 1, {"end_date": JAN_1}),
        # Invalid max_occurrences (including booleans)
        (JAN_1, 1, {"max_occurrences": 0}),
        (JAN_1, 1, {"max_occurrences": -5}),
        (JAN_1, 1, {"max_occurrences": 1000}),
        (JAN_1, 1, {"max_occurrences": True}),
        (JAN_1, 1, {"max_occurrences": False}),
        (JAN_1, 1, {"max_occurrences": 3.0}),
        (JAN_1, 1, {"max_occurrences": "3"}),
        # Mutually exclusive termination rules
        (JAN_1, 1, {"end_date": JAN_5, "max_occurrences": 3}),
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
def test_invalid_rule_inputs_raise_value_error_across_all_helpers(
    start_date: object,
    interval: object,
    kwargs: dict,
) -> None:
    with pytest.raises(ValueError):
        nominal_date_at(start_date, interval, 0, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        index_for_exact_date(start_date, interval, JAN_1, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        lower_bound(start_date, interval, JAN_1, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        upper_bound(start_date, interval, JAN_1, **kwargs)  # type: ignore[arg-type]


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
def test_nominal_date_at_invalid_index_raises_value_error(bad_index: object) -> None:
    with pytest.raises(ValueError):
        nominal_date_at(JAN_1, 3, bad_index)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad_target_date",
    [datetime(2027, 1, 1, 9, 30), "2027-01-01", 123, True, False, None],
    ids=["datetime", "string", "int", "bool_true", "bool_false", "none"],
)
def test_date_lookup_helpers_invalid_target_date_raises_value_error(
    bad_target_date: object,
) -> None:
    with pytest.raises(ValueError):
        index_for_exact_date(JAN_1, 3, bad_target_date)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        lower_bound(JAN_1, 3, bad_target_date)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        upper_bound(JAN_1, 3, bad_target_date)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("start_date", "interval", "horizon", "kwargs", "rule_ends_by_horizon"),
    [
        (JAN_1, 1, date(2027, 1, 20), {}, False),
        (JAN_1, 3, date(2027, 2, 15), {}, False),
        (JAN_1, 7, date(2027, 4, 1), {}, False),
        (JAN_1, 99, date(2028, 6, 1), {}, False),
        (JAN_1, 1, date(2027, 2, 1), {"max_occurrences": 1}, True),
        (JAN_1, 3, date(2027, 3, 1), {"max_occurrences": 12}, True),
        (JAN_1, 99, date(2032, 1, 1), {"max_occurrences": 10}, True),
        (JAN_1, 3, date(2027, 3, 1), {"end_date": JAN_1}, True),
        (JAN_1, 3, date(2027, 3, 1), {"end_date": date(2027, 1, 22)}, True),
        (JAN_1, 3, date(2027, 3, 1), {"end_date": date(2027, 1, 24)}, True),
        (date.min, 5, date(1, 2, 15), {"max_occurrences": 8}, True),
        (date(9999, 12, 20), 4, date.max, {}, True),
        (date(9999, 12, 20), 4, date.max, {"max_occurrences": 10}, True),
        (date(9999, 12, 30), 2, date.max, {}, True),
    ],
    ids=[
        "never_ending_interval_1",
        "never_ending_interval_3",
        "never_ending_interval_7",
        "never_ending_interval_99",
        "count_1",
        "count_12_interval_3",
        "count_10_interval_99",
        "end_date_equals_start",
        "end_date_exact_match",
        "end_date_between_occurrences",
        "near_date_min",
        "near_date_max_never_ending",
        "near_date_max_count_exceeds_calendar",
        "near_date_max_single_occurrence",
    ],
)
def test_agrees_with_daily_calendar_oracle(
    start_date: date,
    interval: int,
    horizon: date,
    kwargs: dict,
    rule_ends_by_horizon: bool,
) -> None:
    expected = generate_daily_recurrence(start_date, interval, horizon, **kwargs)
    expected_index_by_date = {d: i for i, d in enumerate(expected)}

    # Check every generated occurrence in both directions
    for i, occ_date in enumerate(expected):
        assert nominal_date_at(start_date, interval, i, **kwargs) == occ_date
        assert index_for_exact_date(start_date, interval, occ_date, **kwargs) == i

    if rule_ends_by_horizon:
        assert nominal_date_at(start_date, interval, len(expected), **kwargs) is None

    # Probe dates before start, throughout the span, and after the last generated date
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

    total_probe_days = (probe_end - probe_start).days
    step = 1 if total_probe_days <= 120 else max(1, total_probe_days // 120)
    probe_dates = [
        probe_start + timedelta(days=offset)
        for offset in range(0, total_probe_days + 1, step)
    ]
    if probe_dates[-1] != probe_end:
        probe_dates.append(probe_end)
    probe_dates.extend(expected)

    for probe in probe_dates:
        exact = index_for_exact_date(start_date, interval, probe, **kwargs)
        lb = lower_bound(start_date, interval, probe, **kwargs)
        ub = upper_bound(start_date, interval, probe, **kwargs)

        if probe <= horizon or rule_ends_by_horizon:
            assert exact == expected_index_by_date.get(probe)

        if rule_ends_by_horizon:
            expected_lb = bisect_left(expected, probe)
            expected_ub = bisect_right(expected, probe)
            assert lb == (expected_lb if expected_lb < len(expected) else None)
            assert ub == (expected_ub if expected_ub < len(expected) else None)
        else:
            # For never-ending rules, if bisect lands inside the generated prefix
            # it must match exactly; if it points past the prefix, it must equal
            # len(expected) (the first occurrence beyond horizon).
            expected_lb = bisect_left(expected, probe)
            expected_ub = bisect_right(expected, probe)
            assert lb == expected_lb
            assert ub == expected_ub


# ---------------------------------------------------------------------------
# Weekly rank/select tests
# ---------------------------------------------------------------------------

JAN_6 = date(2027, 1, 6)  # Wednesday
JAN_8 = date(2027, 1, 8)  # Friday
JAN_9 = date(2027, 1, 9)  # Saturday
JAN_11 = date(2027, 1, 11)  # Monday (skipped week)
JAN_18 = date(2027, 1, 18)  # Monday (second active week)
JAN_20 = date(2027, 1, 20)  # Wednesday (second active week)
JAN_22 = date(2027, 1, 22)  # Friday (second active week)


def test_weekly_prompt_reference_example() -> None:
    weekdays = [0, 2, 4]
    assert weekly_nominal_date_at(JAN_6, 2, 0, weekdays=weekdays) == JAN_6
    assert weekly_nominal_date_at(JAN_6, 2, 1, weekdays=weekdays) == JAN_8
    assert weekly_nominal_date_at(JAN_6, 2, 2, weekdays=weekdays) == JAN_18
    assert weekly_nominal_date_at(JAN_6, 2, 3, weekdays=weekdays) == JAN_20
    assert weekly_nominal_date_at(JAN_6, 2, 4, weekdays=weekdays) == JAN_22
    assert weekly_index_for_exact_date(JAN_6, 2, JAN_20, weekdays=weekdays) == 3
    assert weekly_index_for_exact_date(JAN_6, 2, JAN_11, weekdays=weekdays) is None
    assert weekly_lower_bound(JAN_6, 2, JAN_9, weekdays=weekdays) == 2
    assert weekly_upper_bound(JAN_6, 2, JAN_8, weekdays=weekdays) == 2
    assert weekly_upper_bound(JAN_6, 2, JAN_18, weekdays=weekdays) == 3


def test_weekly_monday_sunday_boundaries() -> None:
    # Start Sunday 2027-01-10 (weekday=6), weekdays Mon (0) & Sun (6), interval=2.
    # Anchor week Monday is 2027-01-04: only Sun Jan 10 falls in week 0 (#0).
    # Week starting Mon Jan 11 is skipped!
    # Next active week starts Mon Jan 18: Mon Jan 18 (#1), Sun Jan 24 (#2).
    sun_jan_10 = date(2027, 1, 10)
    sun_jan_24 = date(2027, 1, 24)
    weekdays = [0, 6]

    assert weekly_nominal_date_at(sun_jan_10, 2, 0, weekdays=weekdays) == sun_jan_10
    assert weekly_nominal_date_at(sun_jan_10, 2, 1, weekdays=weekdays) == JAN_18
    assert weekly_nominal_date_at(sun_jan_10, 2, 2, weekdays=weekdays) == sun_jan_24

    # Monday Jan 11 is the day right after Sunday Jan 10, but in the skipped week
    assert weekly_index_for_exact_date(sun_jan_10, 2, JAN_11, weekdays=weekdays) is None
    assert weekly_lower_bound(sun_jan_10, 2, JAN_11, weekdays=weekdays) == 1
    assert weekly_upper_bound(sun_jan_10, 2, sun_jan_10, weekdays=weekdays) == 1
    assert weekly_index_for_exact_date(sun_jan_10, 2, JAN_18, weekdays=weekdays) == 1
    assert (
        weekly_index_for_exact_date(sun_jan_10, 2, sun_jan_24, weekdays=weekdays) == 2
    )
    assert weekly_upper_bound(sun_jan_10, 2, sun_jan_24, weekdays=weekdays) == 3


def test_weekly_default_weekday_from_start_date() -> None:
    # JAN_1 (2027-01-01) is a Friday (weekday 4)
    assert weekly_nominal_date_at(JAN_1, 1, 0) == date(2027, 1, 1)
    assert weekly_nominal_date_at(JAN_1, 1, 1) == date(2027, 1, 8)
    assert weekly_nominal_date_at(JAN_1, 2, 3) == date(2027, 2, 12)
    assert weekly_index_for_exact_date(JAN_1, 2, date(2027, 2, 12)) == 3
    assert weekly_index_for_exact_date(JAN_1, 2, date(2027, 1, 8)) is None
    assert weekly_lower_bound(JAN_1, 2, date(2027, 1, 8)) == 1
    assert weekly_upper_bound(JAN_1, 2, date(2027, 1, 15)) == 2


def test_weekly_normalizes_duplicate_unsorted_and_generator_weekdays() -> None:
    for raw_weekdays in ([4, 0, 2, 0, 4], {4, 2, 0}, (d for d in [2, 4, 0, 2])):
        assert weekly_nominal_date_at(JAN_6, 2, 2, weekdays=raw_weekdays) == JAN_18
    for raw_weekdays in ([4, 0, 2, 0, 4], {4, 2, 0}, (d for d in [2, 4, 0, 2])):
        assert weekly_index_for_exact_date(JAN_6, 2, JAN_20, weekdays=raw_weekdays) == 3
    for raw_weekdays in ([4, 0, 2, 0, 4], {4, 2, 0}, (d for d in [2, 4, 0, 2])):
        assert weekly_lower_bound(JAN_6, 2, JAN_9, weekdays=raw_weekdays) == 2
    for raw_weekdays in ([4, 0, 2, 0, 4], {4, 2, 0}, (d for d in [2, 4, 0, 2])):
        assert weekly_upper_bound(JAN_6, 2, JAN_8, weekdays=raw_weekdays) == 2


def test_weekly_reanchor_when_start_excluded() -> None:
    # Start Fri Jan 1, weekdays Mon/Wed [0, 2], interval 2 ->
    # Re-anchors to Mon Jan 4 (#0), Wed Jan 6 (#1), Mon Jan 18 (#2), Wed Jan 20 (#3)
    weekdays = [0, 2]
    assert weekly_nominal_date_at(JAN_1, 2, 0, weekdays=weekdays) == JAN_4
    assert weekly_nominal_date_at(JAN_1, 2, 1, weekdays=weekdays) == JAN_6
    assert weekly_nominal_date_at(JAN_1, 2, 2, weekdays=weekdays) == JAN_18
    assert weekly_nominal_date_at(JAN_1, 2, 3, weekdays=weekdays) == JAN_20

    # Dates before or equal to start_date and before first_occurrence (Jan 4)
    for probe in (date(2026, 12, 31), JAN_1, date(2027, 1, 2), date(2027, 1, 3)):
        assert weekly_index_for_exact_date(JAN_1, 2, probe, weekdays=weekdays) is None
        assert weekly_lower_bound(JAN_1, 2, probe, weekdays=weekdays) == 0
        assert weekly_upper_bound(JAN_1, 2, probe, weekdays=weekdays) == 0

    assert weekly_index_for_exact_date(JAN_1, 2, JAN_4, weekdays=weekdays) == 0
    assert weekly_lower_bound(JAN_1, 2, JAN_4, weekdays=weekdays) == 0
    assert weekly_upper_bound(JAN_1, 2, JAN_4, weekdays=weekdays) == 1

    # Re-anchor mid-week: start Tue Jan 5, weekdays Mon/Wed/Fri [0, 2, 4], interval 2 ->
    # Re-anchors to Wed Jan 6 (#0), Fri Jan 8 (#1), Mon Jan 18 (#2)
    assert weekly_nominal_date_at(JAN_5, 2, 0, weekdays=[0, 2, 4]) == JAN_6
    assert weekly_nominal_date_at(JAN_5, 2, 1, weekdays=[0, 2, 4]) == JAN_8
    assert weekly_nominal_date_at(JAN_5, 2, 2, weekdays=[0, 2, 4]) == JAN_18
    assert weekly_index_for_exact_date(JAN_5, 2, JAN_5, weekdays=[0, 2, 4]) is None
    assert weekly_lower_bound(JAN_5, 2, JAN_5, weekdays=[0, 2, 4]) == 0
    assert weekly_upper_bound(JAN_5, 2, JAN_5, weekdays=[0, 2, 4]) == 0


def test_weekly_count_ending_midweek_and_end_date_termination() -> None:
    weekdays = [0, 2, 4]

    # Count stops midway through week 1 (on Wed Jan 20, index 3; Fri Jan 22 excluded)
    assert weekly_nominal_date_at(
        JAN_6, 2, 3, weekdays=weekdays, max_occurrences=4
    ) == (JAN_20)
    assert (
        weekly_nominal_date_at(JAN_6, 2, 4, weekdays=weekdays, max_occurrences=4)
        is None
    )
    assert (
        weekly_index_for_exact_date(
            JAN_6, 2, JAN_20, weekdays=weekdays, max_occurrences=4
        )
        == 3
    )
    assert (
        weekly_index_for_exact_date(
            JAN_6, 2, JAN_22, weekdays=weekdays, max_occurrences=4
        )
        is None
    )
    assert (
        weekly_lower_bound(JAN_6, 2, JAN_20, weekdays=weekdays, max_occurrences=4) == 3
    )
    assert (
        weekly_upper_bound(JAN_6, 2, JAN_20, weekdays=weekdays, max_occurrences=4)
        is None
    )
    assert (
        weekly_lower_bound(
            JAN_6, 2, date(2027, 1, 21), weekdays=weekdays, max_occurrences=4
        )
        is None
    )

    # End date exact match on occurrence (Wed Jan 20)
    assert weekly_nominal_date_at(JAN_6, 2, 3, weekdays=weekdays, end_date=JAN_20) == (
        JAN_20
    )
    assert (
        weekly_nominal_date_at(JAN_6, 2, 4, weekdays=weekdays, end_date=JAN_20) is None
    )
    assert (
        weekly_index_for_exact_date(
            JAN_6, 2, JAN_20, weekdays=weekdays, end_date=JAN_20
        )
        == 3
    )
    assert weekly_lower_bound(JAN_6, 2, JAN_20, weekdays=weekdays, end_date=JAN_20) == 3
    assert (
        weekly_upper_bound(JAN_6, 2, JAN_20, weekdays=weekdays, end_date=JAN_20) is None
    )

    # End date in a skipped week (Mon Jan 11): only Jan 6 (#0) and Jan 8 (#1)
    assert weekly_nominal_date_at(JAN_6, 2, 1, weekdays=weekdays, end_date=JAN_11) == (
        JAN_8
    )
    assert (
        weekly_nominal_date_at(JAN_6, 2, 2, weekdays=weekdays, end_date=JAN_11) is None
    )
    assert (
        weekly_lower_bound(JAN_6, 2, JAN_9, weekdays=weekdays, end_date=JAN_11) is None
    )
    assert (
        weekly_upper_bound(JAN_6, 2, JAN_8, weekdays=weekdays, end_date=JAN_11) is None
    )

    # End date equal to re-anchored first occurrence (Mon Jan 4 when start is Fri Jan 1)
    assert weekly_nominal_date_at(JAN_1, 2, 0, weekdays=[0, 2], end_date=JAN_4) == JAN_4
    assert weekly_nominal_date_at(JAN_1, 2, 1, weekdays=[0, 2], end_date=JAN_4) is None
    assert weekly_lower_bound(JAN_1, 2, JAN_4, weekdays=[0, 2], end_date=JAN_4) == 0
    assert weekly_upper_bound(JAN_1, 2, JAN_4, weekdays=[0, 2], end_date=JAN_4) is None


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
def test_weekly_min_and_max_interval_and_count_boundaries(
    interval: int,
    max_occurrences: int,
) -> None:
    weekdays = [0, 2, 4]
    last_idx = max_occurrences - 1

    first_date = weekly_nominal_date_at(
        JAN_6, interval, 0, weekdays=weekdays, max_occurrences=max_occurrences
    )
    last_date = weekly_nominal_date_at(
        JAN_6, interval, last_idx, weekdays=weekdays, max_occurrences=max_occurrences
    )
    assert first_date == JAN_6
    assert last_date is not None
    assert last_date.weekday() in weekdays
    assert (
        weekly_nominal_date_at(
            JAN_6,
            interval,
            max_occurrences,
            weekdays=weekdays,
            max_occurrences=max_occurrences,
        )
        is None
    )
    assert (
        weekly_index_for_exact_date(
            JAN_6,
            interval,
            last_date,
            weekdays=weekdays,
            max_occurrences=max_occurrences,
        )
        == last_idx
    )
    assert (
        weekly_lower_bound(
            JAN_6,
            interval,
            last_date,
            weekdays=weekdays,
            max_occurrences=max_occurrences,
        )
        == last_idx
    )
    assert (
        weekly_upper_bound(
            JAN_6,
            interval,
            last_date,
            weekdays=weekdays,
            max_occurrences=max_occurrences,
        )
        is None
    )


def test_weekly_high_index_and_calendar_boundaries() -> None:
    # High index without iterating weeks (never-ending)
    # Start Wed Jan 6, [0, 2, 4], interval 2:
    # index 10_000 -> u = 10_001 -> divmod(10_001, 3) = (3333, 2) -> Fri of week 3333
    expected_10k = JAN_4 + timedelta(days=3333 * 14 + 4)
    assert weekly_nominal_date_at(JAN_6, 2, 10_000, weekdays=[0, 2, 4]) == expected_10k
    assert (
        weekly_index_for_exact_date(JAN_6, 2, expected_10k, weekdays=[0, 2, 4])
        == 10_000
    )
    assert weekly_lower_bound(JAN_6, 2, expected_10k, weekdays=[0, 2, 4]) == 10_000
    assert weekly_upper_bound(JAN_6, 2, expected_10k, weekdays=[0, 2, 4]) == 10_001

    # Huge index safely returns None without OverflowError
    assert weekly_nominal_date_at(JAN_6, 2, 10**18, weekdays=[0, 2, 4]) is None
    assert weekly_nominal_date_at(date.min, 1, 10**18, weekdays=[0, 2, 4]) is None

    # Starting at date.min (Mon 0001-01-01) and partial week at Wed 0001-01-03
    assert weekly_nominal_date_at(date.min, 1, 0, weekdays=[0, 6]) == date.min
    assert weekly_nominal_date_at(date.min, 1, 1, weekdays=[0, 6]) == date(1, 1, 7)
    assert weekly_nominal_date_at(date.min, 99, 0, weekdays=[6]) == date(1, 1, 7)
    assert weekly_lower_bound(date.min, 99, date.min, weekdays=[6]) == 0
    assert weekly_upper_bound(date.min, 99, date.min, weekdays=[6]) == 0
    assert weekly_index_for_exact_date(date.min, 99, date.min, weekdays=[6]) is None

    wed_min_week = date(1, 1, 3)
    assert (
        weekly_nominal_date_at(wed_min_week, 2, 0, weekdays=[0, 2, 4]) == wed_min_week
    )
    assert weekly_nominal_date_at(wed_min_week, 2, 1, weekdays=[0, 2, 4]) == date(
        1, 1, 5
    )
    assert weekly_nominal_date_at(wed_min_week, 2, 2, weekdays=[0, 2, 4]) == date(
        1, 1, 15
    )
    assert weekly_index_for_exact_date(
        wed_min_week, 2, date.min, weekdays=[0, 2, 4]
    ) is (None)
    assert weekly_lower_bound(wed_min_week, 2, date.min, weekdays=[0, 2, 4]) == 0
    assert weekly_upper_bound(wed_min_week, 2, date.min, weekdays=[0, 2, 4]) == 0

    # Starting at date.max (Friday 9999-12-31, weekday=4)
    assert weekly_nominal_date_at(date.max, 1, 0, weekdays=[4]) == date.max
    assert weekly_nominal_date_at(date.max, 1, 1, weekdays=[4]) is None
    assert weekly_index_for_exact_date(date.max, 1, date.max, weekdays=[4]) == 0
    assert weekly_lower_bound(date.max, 1, date.max, weekdays=[4]) == 0
    assert weekly_upper_bound(date.max, 1, date.max, weekdays=[4]) is None
    assert weekly_upper_bound(date.max, 1, date(9999, 12, 30), weekdays=[4]) == 0

    # First occurrence overflows date.max (Fri 9999-12-31, Mon [0]) -> 0 slots
    for kwargs in ({}, {"max_occurrences": 5}):
        assert weekly_nominal_date_at(date.max, 1, 0, weekdays=[0], **kwargs) is None
        assert (
            weekly_index_for_exact_date(date.max, 1, date.max, weekdays=[0], **kwargs)
            is None
        )
        assert weekly_lower_bound(date.max, 1, date.min, weekdays=[0], **kwargs) is None
        assert weekly_upper_bound(date.max, 1, date.min, weekdays=[0], **kwargs) is None

    # Partial final week near date.max: Tue 9999-12-28 with Mon/Wed/Fri/Sun [0, 2, 4, 6]
    # Occurrences: Wed 9999-12-29 (#0), Fri 9999-12-31 (#1); Sun 10000-01-02 overflows!
    tue_near_max = date(9999, 12, 28)
    assert weekly_nominal_date_at(tue_near_max, 1, 0, weekdays=[0, 2, 4, 6]) == date(
        9999, 12, 29
    )
    assert weekly_nominal_date_at(tue_near_max, 1, 1, weekdays=[0, 2, 4, 6]) == date.max
    assert weekly_nominal_date_at(tue_near_max, 1, 2, weekdays=[0, 2, 4, 6]) is None
    assert (
        weekly_index_for_exact_date(tue_near_max, 1, date.max, weekdays=[0, 2, 4, 6])
        == 1
    )
    assert weekly_lower_bound(tue_near_max, 1, date.max, weekdays=[0, 2, 4, 6]) == 1
    assert weekly_upper_bound(tue_near_max, 1, date.max, weekdays=[0, 2, 4, 6]) is None


@pytest.mark.parametrize(
    ("start_date", "interval", "kwargs"),
    [
        # Invalid start_date
        (datetime(2027, 1, 6, 8, 0), 1, {}),
        ("2027-01-06", 1, {}),
        (None, 1, {}),
        (True, 1, {}),
        # Invalid interval (including booleans)
        (JAN_6, 0, {}),
        (JAN_6, -2, {}),
        (JAN_6, 100, {}),
        (JAN_6, True, {}),
        (JAN_6, False, {}),
        (JAN_6, 2.0, {}),
        (JAN_6, "2", {}),
        # Invalid weekdays (including booleans and non-iterables)
        (JAN_6, 1, {"weekdays": []}),
        (JAN_6, 1, {"weekdays": [-1]}),
        (JAN_6, 1, {"weekdays": [7]}),
        (JAN_6, 1, {"weekdays": [True]}),
        (JAN_6, 1, {"weekdays": [False]}),
        (JAN_6, 1, {"weekdays": [1.0]}),
        (JAN_6, 1, {"weekdays": ["1"]}),
        (JAN_6, 1, {"weekdays": [None]}),
        (JAN_6, 1, {"weekdays": "02"}),
        (JAN_6, 1, {"weekdays": b"0"}),
        (JAN_6, 1, {"weekdays": 2}),
        (JAN_6, 1, {"weekdays": True}),
        # Invalid end_date
        (JAN_6, 1, {"end_date": datetime(2027, 1, 20, 0, 0)}),
        (JAN_6, 1, {"end_date": "2027-01-20"}),
        (JAN_6, 1, {"end_date": True}),
        (JAN_6, 1, {"end_date": JAN_5}),
        (JAN_1, 1, {"weekdays": [0, 2], "end_date": date(2027, 1, 3)}),
        (date.max, 1, {"weekdays": [0], "end_date": date.max}),
        # Invalid max_occurrences (including booleans)
        (JAN_6, 1, {"max_occurrences": 0}),
        (JAN_6, 1, {"max_occurrences": -1}),
        (JAN_6, 1, {"max_occurrences": 1000}),
        (JAN_6, 1, {"max_occurrences": True}),
        (JAN_6, 1, {"max_occurrences": False}),
        (JAN_6, 1, {"max_occurrences": 4.0}),
        (JAN_6, 1, {"max_occurrences": "4"}),
        # Mutually exclusive termination rules
        (JAN_6, 1, {"end_date": JAN_20, "max_occurrences": 3}),
    ],
    ids=[
        "start_datetime",
        "start_string",
        "start_none",
        "start_bool",
        "interval_zero",
        "interval_negative",
        "interval_over_max",
        "interval_bool_true",
        "interval_bool_false",
        "interval_float",
        "interval_string",
        "weekdays_empty",
        "weekdays_negative",
        "weekdays_seven",
        "weekdays_bool_true",
        "weekdays_bool_false",
        "weekdays_float",
        "weekdays_string_elem",
        "weekdays_none_elem",
        "weekdays_str",
        "weekdays_bytes",
        "weekdays_int",
        "weekdays_bool",
        "end_date_datetime",
        "end_date_string",
        "end_date_bool",
        "end_date_before_start",
        "end_date_before_reanchored_first",
        "end_date_with_first_beyond_date_max",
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
def test_weekly_invalid_rule_inputs_raise_value_error_across_all_helpers(
    start_date: object,
    interval: object,
    kwargs: dict,
) -> None:
    with pytest.raises(ValueError):
        weekly_nominal_date_at(start_date, interval, 0, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        weekly_index_for_exact_date(start_date, interval, JAN_6, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        weekly_lower_bound(start_date, interval, JAN_6, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        weekly_upper_bound(start_date, interval, JAN_6, **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad_index",
    [-1, -50, True, False, 0.0, "0", None],
    ids=[
        "negative_one",
        "negative_large",
        "bool_true",
        "bool_false",
        "float",
        "string",
        "none",
    ],
)
def test_weekly_nominal_date_at_invalid_index_raises_value_error(
    bad_index: object,
) -> None:
    with pytest.raises(ValueError):
        weekly_nominal_date_at(JAN_6, 2, bad_index, weekdays=[0, 2, 4])  # type: ignore[arg-type]
    # Still raises ValueError even when first_occurrence overflows date.max
    with pytest.raises(ValueError):
        weekly_nominal_date_at(date.max, 1, bad_index, weekdays=[0])  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad_target_date",
    [datetime(2027, 1, 6, 9, 30), "2027-01-06", 123, True, False, None],
    ids=["datetime", "string", "int", "bool_true", "bool_false", "none"],
)
def test_weekly_date_lookup_helpers_invalid_target_date_raises_value_error(
    bad_target_date: object,
) -> None:
    for start, weekdays in ((JAN_6, [0, 2, 4]), (date.max, [0])):
        with pytest.raises(ValueError):
            weekly_index_for_exact_date(start, 2, bad_target_date, weekdays=weekdays)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            weekly_lower_bound(start, 2, bad_target_date, weekdays=weekdays)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            weekly_upper_bound(start, 2, bad_target_date, weekdays=weekdays)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("start_date", "interval", "horizon", "kwargs", "rule_ends_by_horizon"),
    [
        (JAN_1, 1, date(2027, 2, 15), {}, False),
        (JAN_1, 1, date(2027, 2, 15), {"weekdays": [0, 2]}, False),
        (JAN_1, 2, date(2027, 3, 1), {"weekdays": [0, 2]}, False),
        (JAN_5, 2, date(2027, 3, 1), {"weekdays": [0, 2, 4]}, False),
        (JAN_6, 2, date(2027, 3, 1), {"weekdays": [4, 0, 2, 0]}, False),
        (date(2027, 1, 10), 2, date(2027, 3, 1), {"weekdays": [0, 6]}, False),
        (JAN_1, 1, date(2027, 2, 1), {"weekdays": [0, 1, 2, 3, 4, 5, 6]}, False),
        (JAN_1, 99, date(2031, 1, 1), {"weekdays": [0, 2, 4]}, False),
        (
            JAN_6,
            2,
            date(2027, 3, 1),
            {"weekdays": [0, 2, 4], "max_occurrences": 4},
            True,
        ),
        (
            JAN_1,
            1,
            date(2027, 3, 1),
            {"weekdays": [0, 2, 4], "max_occurrences": 3},
            True,
        ),
        (
            JAN_1,
            2,
            date(2027, 3, 1),
            {"weekdays": [0, 2], "end_date": JAN_4},
            True,
        ),
        (
            JAN_6,
            2,
            date(2027, 3, 1),
            {"weekdays": [0, 2, 4], "end_date": JAN_11},
            True,
        ),
        (
            JAN_6,
            2,
            date(2027, 3, 1),
            {"weekdays": [0, 2, 4], "end_date": JAN_20},
            True,
        ),
        (
            date(1, 1, 3),
            2,
            date(1, 2, 20),
            {"weekdays": [0, 2, 4], "max_occurrences": 7},
            True,
        ),
        (date(9999, 12, 15), 2, date.max, {"weekdays": [0, 2, 4, 6]}, True),
        (
            date(9999, 12, 20),
            1,
            date.max,
            {"weekdays": [0, 4, 6], "max_occurrences": 10},
            True,
        ),
        (date.max, 1, date.max, {"weekdays": [4]}, True),
        (date.max, 1, date.max, {"weekdays": [0]}, True),
    ],
    ids=[
        "default_weekday_every_week",
        "reanchored_mon_wed_every_week",
        "reanchored_mon_wed_every_2_weeks",
        "partial_first_week_reanchored",
        "prompt_example_unsorted_dups",
        "sunday_start_monday_sunday_boundary",
        "all_seven_weekdays",
        "max_interval_99",
        "count_ends_midweek_interval_2",
        "count_ends_midweek_interval_1",
        "end_date_equals_reanchored_first",
        "end_date_in_skipped_week",
        "end_date_exact_occurrence",
        "near_date_min_partial_week",
        "near_date_max_never_ending",
        "near_date_max_count_exceeds_calendar",
        "date_max_exact_occurrence",
        "date_max_first_occurrence_overflows",
    ],
)
def test_weekly_agrees_with_calendar_oracle(
    start_date: date,
    interval: int,
    horizon: date,
    kwargs: dict,
    rule_ends_by_horizon: bool,
) -> None:
    expected = generate_weekly_recurrence(start_date, interval, horizon, **kwargs)
    expected_index_by_date = {d: i for i, d in enumerate(expected)}

    for i, occ_date in enumerate(expected):
        assert weekly_nominal_date_at(start_date, interval, i, **kwargs) == occ_date
        assert (
            weekly_index_for_exact_date(start_date, interval, occ_date, **kwargs) == i
        )

    if rule_ends_by_horizon:
        assert (
            weekly_nominal_date_at(start_date, interval, len(expected), **kwargs)
            is None
        )

    probe_start = (
        start_date - timedelta(days=7)
        if (start_date - date.min).days >= 7
        else date.min
    )
    probe_end = (
        horizon + timedelta(days=7)
        if rule_ends_by_horizon and (date.max - horizon).days >= 7
        else horizon
    )

    total_probe_days = (probe_end - probe_start).days
    step = 1 if total_probe_days <= 120 else max(1, total_probe_days // 120)
    probe_dates = [
        probe_start + timedelta(days=offset)
        for offset in range(0, total_probe_days + 1, step)
    ]
    if probe_dates[-1] != probe_end:
        probe_dates.append(probe_end)
    probe_dates.extend(expected)

    for probe in probe_dates:
        exact = weekly_index_for_exact_date(start_date, interval, probe, **kwargs)
        lb = weekly_lower_bound(start_date, interval, probe, **kwargs)
        ub = weekly_upper_bound(start_date, interval, probe, **kwargs)

        if probe <= horizon or rule_ends_by_horizon:
            assert exact == expected_index_by_date.get(probe)

        expected_lb = bisect_left(expected, probe)
        expected_ub = bisect_right(expected, probe)

        if rule_ends_by_horizon:
            assert lb == (expected_lb if expected_lb < len(expected) else None)
            assert ub == (expected_ub if expected_ub < len(expected) else None)
        else:
            assert lb == expected_lb
            assert ub == expected_ub
