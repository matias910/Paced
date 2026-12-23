from bisect import bisect_left, bisect_right
from datetime import date, datetime, timedelta

import pytest

from verification.recurrence.calendar_oracle import generate_yearly_recurrence
from verification.recurrence.rank_select_oracle import (
    yearly_index_for_exact_date,
    yearly_lower_bound,
    yearly_nominal_date_at,
    yearly_upper_bound,
)

FEB_29_2024 = date(2024, 2, 29)
FEB_28_2025 = date(2025, 2, 28)
FEB_28_2028 = date(2028, 2, 28)
FEB_29_2028 = date(2028, 2, 29)
JUL_15_2027 = date(2027, 7, 15)


def test_yearly_prompt_reference_example() -> None:
    assert yearly_nominal_date_at(FEB_29_2024, 1, 0) == FEB_29_2024
    assert yearly_nominal_date_at(FEB_29_2024, 1, 1) == FEB_28_2025
    assert yearly_nominal_date_at(FEB_29_2024, 1, 2) == date(2026, 2, 28)
    assert yearly_nominal_date_at(FEB_29_2024, 1, 3) == date(2027, 2, 28)
    assert yearly_nominal_date_at(FEB_29_2024, 1, 4) == FEB_29_2028

    assert yearly_index_for_exact_date(FEB_29_2024, 1, FEB_28_2028) is None
    assert yearly_index_for_exact_date(FEB_29_2024, 1, FEB_29_2028) == 4
    assert yearly_lower_bound(FEB_29_2024, 1, FEB_28_2028) == 4
    assert yearly_upper_bound(FEB_29_2024, 1, FEB_28_2028) == 4
    assert yearly_lower_bound(FEB_29_2024, 1, FEB_29_2028) == 4
    assert yearly_upper_bound(FEB_29_2024, 1, FEB_29_2028) == 5


def test_yearly_feb_28_anchor_never_changes_to_feb_29() -> None:
    feb_28_2027 = date(2027, 2, 28)
    assert yearly_nominal_date_at(feb_28_2027, 1, 0) == date(2027, 2, 28)
    assert yearly_nominal_date_at(feb_28_2027, 1, 1) == date(2028, 2, 28)
    assert yearly_nominal_date_at(feb_28_2027, 1, 2) == date(2029, 2, 28)

    assert yearly_index_for_exact_date(feb_28_2027, 1, date(2028, 2, 28)) == 1
    assert yearly_index_for_exact_date(feb_28_2027, 1, date(2028, 2, 29)) is None
    assert yearly_lower_bound(feb_28_2027, 1, date(2028, 2, 28)) == 1
    assert yearly_upper_bound(feb_28_2027, 1, date(2028, 2, 28)) == 2
    assert yearly_lower_bound(feb_28_2027, 1, date(2028, 2, 29)) == 2
    assert yearly_upper_bound(feb_28_2027, 1, date(2028, 2, 29)) == 2


def test_yearly_century_exceptions_1900_2000_2100_2400() -> None:
    # Start 1896-02-29 every 4 years:
    # 0 -> 1896-02-29, 1 -> 1900-02-28 (non-leap), 2 -> 1904-02-29 (restored),
    # 26 -> 2000-02-29 (leap), 51 -> 2100-02-28 (non-leap), 126 -> 2400-02-29 (leap)
    start = date(1896, 2, 29)
    assert yearly_nominal_date_at(start, 4, 0) == date(1896, 2, 29)
    assert yearly_nominal_date_at(start, 4, 1) == date(1900, 2, 28)
    assert yearly_nominal_date_at(start, 4, 2) == date(1904, 2, 29)
    assert yearly_nominal_date_at(start, 4, 26) == date(2000, 2, 29)
    assert yearly_nominal_date_at(start, 4, 51) == date(2100, 2, 28)
    assert yearly_nominal_date_at(start, 4, 52) == date(2104, 2, 29)
    assert yearly_nominal_date_at(start, 4, 126) == date(2400, 2, 29)

    # 1900 (non-leap century)
    assert yearly_index_for_exact_date(start, 4, date(1900, 2, 28)) == 1
    assert yearly_lower_bound(start, 4, date(1900, 2, 28)) == 1
    assert yearly_upper_bound(start, 4, date(1900, 2, 28)) == 2

    # 2000 (leap century)
    assert yearly_index_for_exact_date(start, 4, date(2000, 2, 28)) is None
    assert yearly_index_for_exact_date(start, 4, date(2000, 2, 29)) == 26
    assert yearly_lower_bound(start, 4, date(2000, 2, 28)) == 26
    assert yearly_upper_bound(start, 4, date(2000, 2, 28)) == 26
    assert yearly_upper_bound(start, 4, date(2000, 2, 29)) == 27

    # 2100 (non-leap century)
    assert yearly_index_for_exact_date(start, 4, date(2100, 2, 28)) == 51
    assert yearly_lower_bound(start, 4, date(2100, 2, 28)) == 51
    assert yearly_upper_bound(start, 4, date(2100, 2, 28)) == 52

    # 2400 (leap century)
    assert yearly_index_for_exact_date(start, 4, date(2400, 2, 28)) is None
    assert yearly_index_for_exact_date(start, 4, date(2400, 2, 29)) == 126
    assert yearly_lower_bound(start, 4, date(2400, 2, 28)) == 126
    assert yearly_upper_bound(start, 4, date(2400, 2, 29)) == 127


@pytest.mark.parametrize(
    ("target_date", "expected_exact", "expected_lower", "expected_upper"),
    [
        (date.min, None, 0, 0),
        (date(2027, 1, 1), None, 0, 0),
        (date(2027, 7, 14), None, 0, 0),
        (date(2027, 7, 15), 0, 0, 1),
        (date(2027, 7, 16), None, 1, 1),
        (date(2027, 12, 31), None, 1, 1),
        (date(2028, 1, 1), None, 1, 1),
        (date(2028, 7, 14), None, 1, 1),
        (date(2028, 7, 15), 1, 1, 2),
        (date(2028, 7, 16), None, 2, 2),
        (date(2028, 12, 31), None, 2, 2),
    ],
    ids=[
        "date_min",
        "start_year_jan_1",
        "start_year_day_before",
        "start_year_exact",
        "start_year_day_after",
        "start_year_dec_31",
        "next_year_jan_1",
        "next_year_day_before",
        "next_year_exact",
        "next_year_day_after",
        "next_year_dec_31",
    ],
)
def test_yearly_same_year_before_and_after_occurrence(
    target_date: date,
    expected_exact: int | None,
    expected_lower: int | None,
    expected_upper: int | None,
) -> None:
    assert yearly_index_for_exact_date(JUL_15_2027, 1, target_date) == expected_exact
    assert yearly_lower_bound(JUL_15_2027, 1, target_date) == expected_lower
    assert yearly_upper_bound(JUL_15_2027, 1, target_date) == expected_upper


def test_yearly_interval_phase_and_same_year_non_matching_months() -> None:
    # Start 2028-02-29 every 2 years: 2028-02-29 (0), 2030-02-28 (1), 2032-02-29 (2)
    assert yearly_nominal_date_at(FEB_29_2028, 2, 0) == date(2028, 2, 29)
    assert yearly_nominal_date_at(FEB_29_2028, 2, 1) == date(2030, 2, 28)
    assert yearly_nominal_date_at(FEB_29_2028, 2, 2) == date(2032, 2, 29)

    # Off-phase year (2029) returns None for exact and 1 for both bounds
    for off_phase in (date(2029, 1, 1), date(2029, 2, 28), date(2029, 12, 31)):
        assert yearly_index_for_exact_date(FEB_29_2028, 2, off_phase) is None
        assert yearly_lower_bound(FEB_29_2028, 2, off_phase) == 1
        assert yearly_upper_bound(FEB_29_2028, 2, off_phase) == 1

    # Same active year (2030), different months before and after Feb 28
    assert yearly_index_for_exact_date(FEB_29_2028, 2, date(2030, 1, 28)) is None
    assert yearly_lower_bound(FEB_29_2028, 2, date(2030, 1, 28)) == 1
    assert yearly_upper_bound(FEB_29_2028, 2, date(2030, 1, 28)) == 1
    assert yearly_index_for_exact_date(FEB_29_2028, 2, date(2030, 3, 28)) is None
    assert yearly_lower_bound(FEB_29_2028, 2, date(2030, 3, 28)) == 2
    assert yearly_upper_bound(FEB_29_2028, 2, date(2030, 3, 28)) == 2


@pytest.mark.parametrize(
    ("start_date", "interval", "kwargs", "indices"),
    [
        (FEB_29_2024, 1, {}, [0, 1, 4, 76, 376, 5000]),
        (JUL_15_2027, 3, {}, [0, 1, 10, 250, 1000]),
        (date(1, 1, 1), 99, {}, [0, 1, 50, 100]),
        (FEB_29_2024, 1, {"max_occurrences": 10}, list(range(10))),
        (FEB_29_2024, 1, {"end_date": date(2030, 2, 28)}, list(range(7))),
    ],
    ids=[
        "feb_29_interval_1_high_index",
        "jul_15_interval_3",
        "max_interval_99_from_year_1",
        "count_limited",
        "end_date_limited",
    ],
)
def test_yearly_inverse_consistency(
    start_date: date,
    interval: int,
    kwargs: dict,
    indices: list[int],
) -> None:
    for idx in indices:
        occ_date = yearly_nominal_date_at(start_date, interval, idx, **kwargs)
        assert occ_date is not None
        assert (
            yearly_index_for_exact_date(start_date, interval, occ_date, **kwargs) == idx
        )
        assert yearly_lower_bound(start_date, interval, occ_date, **kwargs) == idx


def test_yearly_count_and_end_date_termination() -> None:
    # Single-occurrence rules
    for kwargs in ({"max_occurrences": 1}, {"end_date": FEB_29_2024}):
        assert yearly_nominal_date_at(FEB_29_2024, 1, 0, **kwargs) == FEB_29_2024
        assert yearly_nominal_date_at(FEB_29_2024, 1, 1, **kwargs) is None
        assert yearly_index_for_exact_date(FEB_29_2024, 1, FEB_29_2024, **kwargs) == 0
        assert yearly_index_for_exact_date(FEB_29_2024, 1, FEB_28_2025, **kwargs) is (
            None
        )
        assert yearly_lower_bound(FEB_29_2024, 1, FEB_29_2024, **kwargs) == 0
        assert yearly_upper_bound(FEB_29_2024, 1, FEB_29_2024, **kwargs) is None
        assert yearly_lower_bound(FEB_29_2024, 1, date(2024, 3, 1), **kwargs) is None

    # Count-limited (5 occurrences: 2024-02-29 .. 2028-02-29)
    assert yearly_nominal_date_at(FEB_29_2024, 1, 4, max_occurrences=5) == FEB_29_2028
    assert yearly_nominal_date_at(FEB_29_2024, 1, 5, max_occurrences=5) is None
    assert (
        yearly_index_for_exact_date(FEB_29_2024, 1, FEB_29_2028, max_occurrences=5) == 4
    )
    assert (
        yearly_index_for_exact_date(
            FEB_29_2024, 1, date(2029, 2, 28), max_occurrences=5
        )
        is None
    )
    assert yearly_lower_bound(FEB_29_2024, 1, FEB_29_2028, max_occurrences=5) == 4
    assert yearly_upper_bound(FEB_29_2024, 1, FEB_29_2028, max_occurrences=5) is None

    # Inclusive end_date matching clamped occurrence (2025-02-28)
    assert yearly_nominal_date_at(FEB_29_2024, 1, 1, end_date=FEB_28_2025) == (
        FEB_28_2025
    )
    assert yearly_nominal_date_at(FEB_29_2024, 1, 2, end_date=FEB_28_2025) is None
    assert (
        yearly_index_for_exact_date(FEB_29_2024, 1, FEB_28_2025, end_date=FEB_28_2025)
        == 1
    )
    assert yearly_lower_bound(FEB_29_2024, 1, FEB_28_2025, end_date=FEB_28_2025) == 1
    assert yearly_upper_bound(FEB_29_2024, 1, FEB_28_2025, end_date=FEB_28_2025) is None

    # End date on Feb 28 in a leap year (2028-02-28) excludes 2028-02-29
    assert yearly_nominal_date_at(FEB_29_2024, 1, 3, end_date=FEB_28_2028) == date(
        2027, 2, 28
    )
    assert yearly_nominal_date_at(FEB_29_2024, 1, 4, end_date=FEB_28_2028) is None
    assert yearly_lower_bound(FEB_29_2024, 1, FEB_28_2028, end_date=FEB_28_2028) is None
    assert (
        yearly_upper_bound(FEB_29_2024, 1, date(2027, 2, 28), end_date=FEB_28_2028)
        is None
    )

    # End date in a skipped year (interval=2, start=2028-02-29, end=2029-12-31)
    end_skipped = date(2029, 12, 31)
    assert yearly_nominal_date_at(FEB_29_2028, 2, 0, end_date=end_skipped) == (
        FEB_29_2028
    )
    assert yearly_nominal_date_at(FEB_29_2028, 2, 1, end_date=end_skipped) is None
    assert (
        yearly_lower_bound(FEB_29_2028, 2, date(2029, 2, 28), end_date=end_skipped)
        is None
    )
    assert yearly_upper_bound(FEB_29_2028, 2, FEB_29_2028, end_date=end_skipped) is None


@pytest.mark.parametrize(
    ("start_date", "interval", "max_occurrences", "expected_last_idx", "expected_last"),
    [
        (FEB_29_2028, 1, 1, 0, FEB_29_2028),
        (FEB_29_2028, 99, 1, 0, FEB_29_2028),
        (FEB_29_2028, 1, 999, 998, date(3026, 2, 28)),
        # 99-year interval in years 1..9999 yields 101 occurrences (indices 0..100)
        (date.min, 99, 999, 100, date(9901, 1, 1)),
    ],
    ids=[
        "min_interval_min_count",
        "max_interval_min_count",
        "min_interval_max_count",
        "max_interval_max_count_exhausts_calendar",
    ],
)
def test_yearly_min_and_max_interval_and_count_boundaries(
    start_date: date,
    interval: int,
    max_occurrences: int,
    expected_last_idx: int,
    expected_last: date,
) -> None:
    assert (
        yearly_nominal_date_at(start_date, interval, 0, max_occurrences=max_occurrences)
        == start_date
    )
    assert (
        yearly_nominal_date_at(
            start_date, interval, expected_last_idx, max_occurrences=max_occurrences
        )
        == expected_last
    )
    assert (
        yearly_nominal_date_at(
            start_date, interval, expected_last_idx + 1, max_occurrences=max_occurrences
        )
        is None
    )
    assert (
        yearly_index_for_exact_date(
            start_date, interval, expected_last, max_occurrences=max_occurrences
        )
        == expected_last_idx
    )
    assert (
        yearly_lower_bound(
            start_date, interval, expected_last, max_occurrences=max_occurrences
        )
        == expected_last_idx
    )
    assert (
        yearly_upper_bound(
            start_date, interval, expected_last, max_occurrences=max_occurrences
        )
        is None
    )


def test_yearly_calendar_boundaries_and_huge_indexes() -> None:
    # date.min with interval 1 -> 9,999 occurrences (indices 0..9,998)
    assert yearly_nominal_date_at(date.min, 1, 0) == date.min
    assert yearly_nominal_date_at(date.min, 1, 9998) == date(9999, 1, 1)
    assert yearly_nominal_date_at(date.min, 1, 9999) is None
    assert yearly_nominal_date_at(date.min, 1, 10**18) is None
    assert yearly_index_for_exact_date(date.min, 1, date(9999, 1, 1)) == 9998
    assert yearly_index_for_exact_date(date.min, 1, date.max) is None
    assert yearly_lower_bound(date.min, 1, date(9999, 1, 1)) == 9998
    assert yearly_lower_bound(date.min, 1, date(9999, 1, 2)) is None
    assert yearly_upper_bound(date.min, 1, date(9999, 1, 1)) is None
    assert yearly_upper_bound(date.min, 1, date(9998, 12, 31)) == 9998

    # Dec 31 anchor starting year 1 hits date.max exactly at index 9998
    dec_31_y1 = date(1, 12, 31)
    assert yearly_nominal_date_at(dec_31_y1, 1, 9998) == date.max
    assert yearly_index_for_exact_date(dec_31_y1, 1, date.max) == 9998
    assert yearly_lower_bound(dec_31_y1, 1, date.max) == 9998
    assert yearly_upper_bound(dec_31_y1, 1, date.max) is None

    # Starting at date.max
    assert yearly_nominal_date_at(date.max, 1, 0) == date.max
    assert yearly_nominal_date_at(date.max, 1, 1) is None
    assert yearly_nominal_date_at(date.max, 1, 10**18) is None
    assert yearly_index_for_exact_date(date.max, 1, date.max) == 0
    assert yearly_index_for_exact_date(date.max, 1, date.min) is None
    assert yearly_lower_bound(date.max, 1, date.min) == 0
    assert yearly_lower_bound(date.max, 1, date.max) == 0
    assert yearly_upper_bound(date.max, 1, date(9999, 12, 30)) == 0
    assert yearly_upper_bound(date.max, 1, date.max) is None

    # Starting near date.max where next year overflows 9999
    feb_28_9998 = date(9998, 2, 28)
    assert yearly_nominal_date_at(feb_28_9998, 2, 0) == feb_28_9998
    assert yearly_nominal_date_at(feb_28_9998, 2, 1) is None
    assert yearly_lower_bound(feb_28_9998, 2, date(9999, 2, 28)) is None
    assert yearly_upper_bound(feb_28_9998, 2, feb_28_9998) is None

    jun_15_9999 = date(9999, 6, 15)
    assert yearly_nominal_date_at(jun_15_9999, 1, 0) == jun_15_9999
    assert yearly_nominal_date_at(jun_15_9999, 1, 1) is None
    assert yearly_lower_bound(jun_15_9999, 1, date(9999, 6, 16)) is None
    assert yearly_upper_bound(jun_15_9999, 1, jun_15_9999) is None


@pytest.mark.parametrize(
    ("start_date", "interval", "kwargs"),
    [
        # Invalid start_date
        (datetime(2024, 2, 29, 9, 0), 1, {}),
        ("2024-02-29", 1, {}),
        (None, 1, {}),
        (20240229, 1, {}),
        (True, 1, {}),
        # Invalid interval (including booleans)
        (FEB_29_2024, 0, {}),
        (FEB_29_2024, -1, {}),
        (FEB_29_2024, 100, {}),
        (FEB_29_2024, True, {}),
        (FEB_29_2024, False, {}),
        (FEB_29_2024, 1.0, {}),
        (FEB_29_2024, "1", {}),
        (FEB_29_2024, None, {}),
        # Invalid end_date
        (FEB_29_2024, 1, {"end_date": datetime(2028, 2, 29, 0, 0)}),
        (FEB_29_2024, 1, {"end_date": "2028-02-29"}),
        (FEB_29_2024, 1, {"end_date": 12345}),
        (FEB_29_2024, 1, {"end_date": True}),
        (FEB_29_2028, 1, {"end_date": FEB_29_2024}),
        # Invalid max_occurrences (including booleans)
        (FEB_29_2024, 1, {"max_occurrences": 0}),
        (FEB_29_2024, 1, {"max_occurrences": -3}),
        (FEB_29_2024, 1, {"max_occurrences": 1000}),
        (FEB_29_2024, 1, {"max_occurrences": True}),
        (FEB_29_2024, 1, {"max_occurrences": False}),
        (FEB_29_2024, 1, {"max_occurrences": 3.0}),
        (FEB_29_2024, 1, {"max_occurrences": "3"}),
        # Mutually exclusive termination rules
        (FEB_29_2024, 1, {"end_date": FEB_29_2028, "max_occurrences": 3}),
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
def test_yearly_invalid_rule_inputs_raise_value_error_across_all_helpers(
    start_date: object,
    interval: object,
    kwargs: dict,
) -> None:
    with pytest.raises(ValueError):
        yearly_nominal_date_at(start_date, interval, 0, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        yearly_index_for_exact_date(start_date, interval, FEB_29_2024, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        yearly_lower_bound(start_date, interval, FEB_29_2024, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        yearly_upper_bound(start_date, interval, FEB_29_2024, **kwargs)  # type: ignore[arg-type]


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
def test_yearly_nominal_date_at_invalid_index_raises_value_error(
    bad_index: object,
) -> None:
    with pytest.raises(ValueError):
        yearly_nominal_date_at(FEB_29_2024, 1, bad_index)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad_target_date",
    [datetime(2024, 2, 29, 9, 30), "2024-02-29", 123, True, False, None],
    ids=["datetime", "string", "int", "bool_true", "bool_false", "none"],
)
def test_yearly_date_lookup_helpers_invalid_target_date_raises_value_error(
    bad_target_date: object,
) -> None:
    with pytest.raises(ValueError):
        yearly_index_for_exact_date(FEB_29_2024, 1, bad_target_date)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        yearly_lower_bound(FEB_29_2024, 1, bad_target_date)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        yearly_upper_bound(FEB_29_2024, 1, bad_target_date)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("start_date", "interval", "horizon", "kwargs", "rule_ends_by_horizon"),
    [
        (JUL_15_2027, 1, date(2035, 12, 31), {}, False),
        (FEB_29_2024, 1, date(2033, 12, 31), {}, False),
        (FEB_29_2028, 2, date(2040, 12, 31), {}, False),
        (date(2027, 2, 28), 1, date(2035, 12, 31), {}, False),
        (date(1896, 2, 29), 4, date(1912, 12, 31), {}, False),
        (date(1996, 2, 29), 4, date(2008, 12, 31), {}, False),
        (date(2096, 2, 29), 4, date(2112, 12, 31), {}, False),
        (date(2396, 2, 29), 4, date(2412, 12, 31), {}, False),
        (JUL_15_2027, 99, date(2600, 12, 31), {}, False),
        (FEB_29_2024, 1, date(2035, 12, 31), {"max_occurrences": 1}, True),
        (FEB_29_2024, 1, date(2035, 12, 31), {"max_occurrences": 5}, True),
        (FEB_29_2024, 1, date(2035, 12, 31), {"end_date": FEB_29_2024}, True),
        (FEB_29_2024, 1, date(2035, 12, 31), {"end_date": FEB_28_2028}, True),
        (FEB_29_2024, 1, date(2035, 12, 31), {"end_date": FEB_29_2028}, True),
        (FEB_29_2028, 1, date(2035, 12, 31), {"end_date": date(2030, 1, 15)}, True),
        (FEB_29_2028, 2, date(2035, 12, 31), {"end_date": date(2029, 12, 31)}, True),
        (date.min, 1, date(10, 12, 31), {"max_occurrences": 5}, True),
        (date.min, 99, date.max, {"max_occurrences": 999}, True),
        (date(9995, 2, 28), 1, date.max, {}, True),
        (date(9996, 2, 29), 2, date.max, {"max_occurrences": 10}, True),
        (date(9998, 2, 28), 2, date.max, {}, True),
        (date.max, 1, date.max, {}, True),
    ],
    ids=[
        "jul_15_interval_1",
        "feb_29_2024_interval_1",
        "feb_29_2028_interval_2",
        "feb_28_anchor_interval_1",
        "century_non_leap_1900",
        "century_leap_2000",
        "century_non_leap_2100",
        "century_leap_2400",
        "max_interval_99",
        "count_1",
        "count_5",
        "end_date_equals_start",
        "end_date_feb_28_in_leap_year",
        "end_date_exact_leap_day",
        "end_date_between_occurrences",
        "end_date_in_skipped_year",
        "near_date_min",
        "max_interval_exhausts_calendar",
        "near_date_max_interval_1",
        "near_date_max_count_exceeds_calendar",
        "near_date_max_interval_2",
        "date_max_single_occurrence",
    ],
)
def test_yearly_agrees_with_calendar_oracle(
    start_date: date,
    interval: int,
    horizon: date,
    kwargs: dict,
    rule_ends_by_horizon: bool,
) -> None:
    expected = generate_yearly_recurrence(start_date, interval, horizon, **kwargs)
    expected_index_by_date = {d: i for i, d in enumerate(expected)}

    for i, occ_date in enumerate(expected):
        assert yearly_nominal_date_at(start_date, interval, i, **kwargs) == occ_date
        assert (
            yearly_index_for_exact_date(start_date, interval, occ_date, **kwargs) == i
        )

    if rule_ends_by_horizon:
        assert (
            yearly_nominal_date_at(start_date, interval, len(expected), **kwargs)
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
        probe_set.add(date(occ_date.year, 1, 1))
        probe_set.add(date(occ_date.year, 12, 31))
        if occ_date.year < date.max.year:
            probe_set.add(date(occ_date.year + 1, 2, 28))

    for probe in sorted(probe_set):
        if not rule_ends_by_horizon and probe > horizon:
            continue

        exact = yearly_index_for_exact_date(start_date, interval, probe, **kwargs)
        lb = yearly_lower_bound(start_date, interval, probe, **kwargs)
        ub = yearly_upper_bound(start_date, interval, probe, **kwargs)

        assert exact == expected_index_by_date.get(probe)

        expected_lb = bisect_left(expected, probe)
        expected_ub = bisect_right(expected, probe)

        if rule_ends_by_horizon:
            assert lb == (expected_lb if expected_lb < len(expected) else None)
            assert ub == (expected_ub if expected_ub < len(expected) else None)
        else:
            assert lb == expected_lb
            assert ub == expected_ub
