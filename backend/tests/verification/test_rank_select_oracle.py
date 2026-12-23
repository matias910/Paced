from bisect import bisect_left, bisect_right
from datetime import date, datetime, timedelta

import pytest

from verification.recurrence.calendar_oracle import generate_daily_recurrence
from verification.recurrence.rank_select_oracle import (
    index_for_exact_date,
    lower_bound,
    nominal_date_at,
    upper_bound,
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
