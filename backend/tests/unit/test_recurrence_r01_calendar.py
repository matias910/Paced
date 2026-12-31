"""R01 unit & differential tests for production recurrence algorithms."""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from apps.tasks.recurrence import (
    RecurrenceRuleError,
    count_in_range,
    date_to_iso_weekday,
    derive_occurrence_id,
    generate_dates_in_range,
    index_for_exact_date,
    iso_to_python_weekday,
    iso_to_python_weekdays,
    lower_bound,
    nominal_date_at,
    normalize_iso_weekdays,
    python_to_iso_weekday,
    python_to_iso_weekdays,
    resolve_rule,
    resolve_timed_occurrence,
    upper_bound,
)
from verification.recurrence import (
    calendar_oracle,
    identity_oracle,
    rank_select_oracle,
)


def test_production_recurrence_does_not_import_verification() -> None:
    """Production domain code must never import from `verification`."""
    recurrence_dir = (
        Path(__file__).resolve().parents[2] / "apps" / "tasks" / "recurrence"
    )
    for py_file in recurrence_dir.glob("*.py"):
        source = py_file.read_text(encoding="utf-8")
        assert "from verification" not in source
        assert "import verification" not in source


def test_iso_weekday_adapters() -> None:
    # 2026-01-05 is Monday (ISO 1, Python 0); 2026-01-11 is Sunday (ISO 7, Python 6)
    assert date_to_iso_weekday(date(2026, 1, 5)) == 1
    assert date_to_iso_weekday(date(2026, 1, 11)) == 7

    for iso_day in range(1, 8):
        py_day = iso_to_python_weekday(iso_day)
        assert py_day == iso_day - 1
        assert python_to_iso_weekday(py_day) == iso_day

    assert normalize_iso_weekdays([7, 1, 3, 1]) == (1, 3, 7)
    assert iso_to_python_weekdays([7, 1, 3]) == (0, 2, 6)
    assert python_to_iso_weekdays([6, 0, 2, 2]) == (1, 3, 7)
    assert normalize_iso_weekdays(None, default_date=date(2026, 1, 11)) == (7,)

    for bad in (0, 8, -1, True, False, "1"):
        with pytest.raises(ValueError):
            iso_to_python_weekday(bad)  # type: ignore[arg-type]

    for bad_list in ([], [0], [8], [True], "123"):
        with pytest.raises(ValueError):
            normalize_iso_weekdays(bad_list)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "start_date,interval,end_date,max_occ",
    [
        (date(2026, 1, 1), 1, None, None),
        (date(2026, 1, 1), 3, date(2026, 1, 31), None),
        (date(2026, 1, 1), 7, None, 15),
        (date(2026, 1, 1), 99, None, 5),
        (date(9999, 12, 25), 3, None, None),
    ],
)
def test_differential_daily_vs_verification(
    start_date: date,
    interval: int,
    end_date: date | None,
    max_occ: int | None,
) -> None:
    end_type = "date" if end_date else ("count" if max_occ else "never")
    rule = resolve_rule(
        frequency="daily",
        interval=interval,
        anchor_date=start_date,
        end_type=end_type,
        end_date=end_date,
        end_count=max_occ,
    )
    horizon = min(date(start_date.year, 12, 31), date.max)
    oracle_dates = calendar_oracle.generate_daily_recurrence(
        start_date,
        interval,
        horizon,
        end_date=end_date,
        max_occurrences=max_occ,
    )
    prod_pairs = generate_dates_in_range(rule, start_date, horizon)
    assert [d for _, d in prod_pairs] == oracle_dates
    assert count_in_range(rule, start_date, horizon) == len(oracle_dates)

    for idx, expected_date in enumerate(oracle_dates):
        assert nominal_date_at(rule, idx) == rank_select_oracle.nominal_date_at(
            start_date,
            interval,
            idx,
            end_date=end_date,
            max_occurrences=max_occ,
        )
        assert index_for_exact_date(
            rule, expected_date
        ) == rank_select_oracle.index_for_exact_date(
            start_date,
            interval,
            expected_date,
            end_date=end_date,
            max_occurrences=max_occ,
        )
        assert lower_bound(rule, expected_date) == rank_select_oracle.lower_bound(
            start_date,
            interval,
            expected_date,
            end_date=end_date,
            max_occurrences=max_occ,
        )
        assert upper_bound(rule, expected_date) == rank_select_oracle.upper_bound(
            start_date,
            interval,
            expected_date,
            end_date=end_date,
            max_occurrences=max_occ,
        )


@pytest.mark.parametrize(
    "start_date,interval,iso_weekdays,end_date,max_occ",
    [
        # Re-anchor: 2026-01-07 is Wed (ISO 3), Mon/Fri (1, 5) -> Fri Jan 9
        (date(2026, 1, 7), 1, [1, 5], None, 10),
        (date(2026, 1, 7), 2, [1, 3, 7], date(2026, 3, 31), None),
        # Sunday wrap: 2026-01-11 is Sun (ISO 7), weekday Mon (1) -> first is Mon Jan 12
        (date(2026, 1, 11), 3, [1], None, 8),
        # Unsorted duplicates normalized
        (date(2026, 2, 1), 1, [7, 2, 5, 2], None, 12),
    ],
)
def test_differential_weekly_vs_verification(
    start_date: date,
    interval: int,
    iso_weekdays: list[int],
    end_date: date | None,
    max_occ: int | None,
) -> None:
    end_type = "date" if end_date else ("count" if max_occ else "never")
    rule = resolve_rule(
        frequency="weekly",
        interval=interval,
        anchor_date=start_date,
        weekdays=iso_weekdays,
        end_type=end_type,
        end_date=end_date,
        end_count=max_occ,
    )
    py_weekdays = iso_to_python_weekdays(iso_weekdays)
    horizon = date(2026, 6, 30)
    oracle_dates = calendar_oracle.generate_weekly_recurrence(
        start_date,
        interval,
        horizon,
        weekdays=py_weekdays,
        end_date=end_date,
        max_occurrences=max_occ,
    )
    prod_pairs = generate_dates_in_range(rule, start_date, horizon)
    assert [d for _, d in prod_pairs] == oracle_dates
    assert rule.first_occurrence_date == oracle_dates[0]

    for idx, expected_date in enumerate(oracle_dates):
        assert nominal_date_at(rule, idx) == rank_select_oracle.weekly_nominal_date_at(
            start_date,
            interval,
            idx,
            weekdays=py_weekdays,
            end_date=end_date,
            max_occurrences=max_occ,
        )
        assert index_for_exact_date(
            rule, expected_date
        ) == rank_select_oracle.weekly_index_for_exact_date(
            start_date,
            interval,
            expected_date,
            weekdays=py_weekdays,
            end_date=end_date,
            max_occurrences=max_occ,
        )
        assert lower_bound(
            rule, expected_date
        ) == rank_select_oracle.weekly_lower_bound(
            start_date,
            interval,
            expected_date,
            weekdays=py_weekdays,
            end_date=end_date,
            max_occurrences=max_occ,
        )
        assert upper_bound(
            rule, expected_date
        ) == rank_select_oracle.weekly_upper_bound(
            start_date,
            interval,
            expected_date,
            weekdays=py_weekdays,
            end_date=end_date,
            max_occurrences=max_occ,
        )


@pytest.mark.parametrize(
    "start_date,interval,end_date,max_occ",
    [
        # Month-end clamping across non-leap & leap February
        (date(2024, 1, 31), 1, None, 15),
        (date(2025, 1, 31), 1, date(2025, 6, 30), None),
        (date(2024, 1, 31), 2, None, 10),
        (date(9999, 10, 31), 1, None, None),
    ],
)
def test_differential_monthly_vs_verification(
    start_date: date,
    interval: int,
    end_date: date | None,
    max_occ: int | None,
) -> None:
    end_type = "date" if end_date else ("count" if max_occ else "never")
    rule = resolve_rule(
        frequency="monthly",
        interval=interval,
        anchor_date=start_date,
        end_type=end_type,
        end_date=end_date,
        end_count=max_occ,
    )
    horizon = min(date(min(start_date.year + 2, 9999), 12, 31), date.max)
    oracle_dates = calendar_oracle.generate_monthly_recurrence(
        start_date,
        interval,
        horizon,
        end_date=end_date,
        max_occurrences=max_occ,
    )
    prod_pairs = generate_dates_in_range(rule, start_date, horizon)
    assert [d for _, d in prod_pairs] == oracle_dates

    for idx, expected_date in enumerate(oracle_dates):
        assert nominal_date_at(rule, idx) == rank_select_oracle.monthly_nominal_date_at(
            start_date,
            interval,
            idx,
            end_date=end_date,
            max_occurrences=max_occ,
        )
        assert index_for_exact_date(
            rule, expected_date
        ) == rank_select_oracle.monthly_index_for_exact_date(
            start_date,
            interval,
            expected_date,
            end_date=end_date,
            max_occurrences=max_occ,
        )


@pytest.mark.parametrize(
    "start_date,interval,end_date,max_occ",
    [
        # Leap day clamping: Feb 29 -> Feb 28 in 2025/2026/2027 -> Feb 29 in 2028
        (date(2024, 2, 29), 1, None, 6),
        (date(2024, 2, 29), 4, date(2036, 2, 29), None),
        (date(9996, 2, 29), 1, None, None),
    ],
)
def test_differential_yearly_vs_verification(
    start_date: date,
    interval: int,
    end_date: date | None,
    max_occ: int | None,
) -> None:
    end_type = "date" if end_date else ("count" if max_occ else "never")
    rule = resolve_rule(
        frequency="yearly",
        interval=interval,
        anchor_date=start_date,
        end_type=end_type,
        end_date=end_date,
        end_count=max_occ,
    )
    horizon = min(date(min(start_date.year + 15, 9999), 12, 31), date.max)
    oracle_dates = calendar_oracle.generate_yearly_recurrence(
        start_date,
        interval,
        horizon,
        end_date=end_date,
        max_occurrences=max_occ,
    )
    prod_pairs = generate_dates_in_range(rule, start_date, horizon)
    assert [d for _, d in prod_pairs] == oracle_dates

    for idx, expected_date in enumerate(oracle_dates):
        assert nominal_date_at(rule, idx) == rank_select_oracle.yearly_nominal_date_at(
            start_date,
            interval,
            idx,
            end_date=end_date,
            max_occurrences=max_occ,
        )
        assert index_for_exact_date(
            rule, expected_date
        ) == rank_select_oracle.yearly_index_for_exact_date(
            start_date,
            interval,
            expected_date,
            end_date=end_date,
            max_occurrences=max_occ,
        )


def test_differential_identity_uuidv5() -> None:
    seg_id = uuid4()
    for slot_date in (date(2024, 2, 29), date(2026, 1, 31), date(9999, 12, 31)):
        assert derive_occurrence_id(
            seg_id, slot_date
        ) == identity_oracle.derive_occurrence_identity(seg_id, slot_date)


def test_year_bounds_and_validation_errors() -> None:
    # Weekly re-anchor past 9999-12-31 (Fri = ISO 5; ask for Mon = ISO 1)
    with pytest.raises(RecurrenceRuleError):
        resolve_rule(
            frequency="weekly",
            interval=1,
            anchor_date=date(9999, 12, 31),
            weekdays=[1],
        )

    # Zero-slot end_date before re-anchored first occurrence
    with pytest.raises(RecurrenceRuleError):
        resolve_rule(
            frequency="weekly",
            interval=1,
            anchor_date=date(2026, 1, 7),  # Wed
            weekdays=[5],  # Fri = Jan 9
            end_type="date",
            end_date=date(2026, 1, 8),
        )

    # Count bounds
    with pytest.raises(RecurrenceRuleError):
        resolve_rule(
            frequency="daily",
            interval=1,
            anchor_date=date(2026, 1, 1),
            end_type="count",
            end_count=0,
        )
    with pytest.raises(RecurrenceRuleError):
        resolve_rule(
            frequency="daily",
            interval=1,
            anchor_date=date(2026, 1, 1),
            end_type="count",
            end_count=1000,
        )

    # Weekdays rejected for non-weekly
    with pytest.raises(RecurrenceRuleError):
        resolve_rule(
            frequency="daily",
            interval=1,
            anchor_date=date(2026, 1, 1),
            weekdays=[1],
        )


def test_dst_spring_forward_gap_and_fall_back_fold() -> None:
    # America/New_York spring forward: 2026-03-08 02:00 -> 03:00 EDT (UTC-4)
    gap_window = resolve_timed_occurrence(
        nominal_date=date(2026, 3, 8),
        local_start_time=time(2, 30),
        duration_minutes=60,
        origin_timezone="America/New_York",
    )
    assert gap_window.dst_adjusted is True
    assert gap_window.start_at == datetime(2026, 3, 8, 7, 0, tzinfo=timezone.utc)
    assert gap_window.due_at == datetime(2026, 3, 8, 8, 0, tzinfo=timezone.utc)

    # Fall back: 2026-11-01 01:30 occurs twice; earlier is EDT (UTC-4 -> 05:30 UTC)
    fold_window = resolve_timed_occurrence(
        nominal_date=date(2026, 11, 1),
        local_start_time=time(1, 30),
        duration_minutes=90,
        origin_timezone="America/New_York",
    )
    assert fold_window.dst_adjusted is False
    assert fold_window.start_at == datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc)
    assert fold_window.due_at == datetime(2026, 11, 1, 7, 0, tzinfo=timezone.utc)
