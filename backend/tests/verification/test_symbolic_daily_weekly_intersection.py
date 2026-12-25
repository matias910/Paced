import random
from datetime import date, timedelta

import pytest

from verification.recurrence.calendar_oracle import (
    generate_daily_recurrence,
    generate_weekly_recurrence,
)
from verification.recurrence.segment_oracle import Frequency, RecurrenceRule
from verification.recurrence.symbolic_intersection_oracle import (
    IntersectionProofStatus,
    ProofMethod,
    RuleSliceSpec,
    UnprovableIntersectionError,
    prove_daily_weekly_intersection,
    require_proven_intersection,
)

MON_JAN_4 = date(2027, 1, 4)


def _brute_force_dates(spec: RuleSliceSpec, horizon: date) -> list[date]:
    rule = spec.rule
    if rule.frequency == Frequency.DAILY:
        all_dates = generate_daily_recurrence(
            rule.start_date,
            rule.interval,
            horizon,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    else:
        all_dates = generate_weekly_recurrence(
            rule.start_date,
            rule.interval,
            horizon,
            weekdays=rule.weekdays,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    if spec.end_index_exclusive is None:
        return all_dates[spec.start_index :]
    return all_dates[spec.start_index : spec.end_index_exclusive]


def test_daily_x_daily_crt_witnesses_and_modular_disjointness() -> None:
    # Even days vs odd days (interval 2, offset by 1) -> modular phase disjoint!
    even_daily = RuleSliceSpec(RecurrenceRule(Frequency.DAILY, date(2027, 1, 1), 2))
    odd_daily = RuleSliceSpec(RecurrenceRule(Frequency.DAILY, date(2027, 1, 2), 2))
    disjoint = prove_daily_weekly_intersection(even_daily, odd_daily)
    assert disjoint.is_disjoint is True
    assert disjoint.method == ProofMethod.MODULAR_PHASE_DISJOINT
    assert disjoint.earliest_witness is None
    assert disjoint.intersection_count == 0

    # Coprime intervals: every 3 days from Jan 1 vs every 5 days from Jan 3
    # Jan 1 + 3*k == Jan 3 + 5*m -> k=4 (Jan 13), m=2 (Jan 13), repeating every 15 days
    d3 = RuleSliceSpec(
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 1), 3, max_occurrences=20)
    )
    d5 = RuleSliceSpec(
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 3), 5, max_occurrences=20)
    )
    res = prove_daily_weekly_intersection(d3, d5)
    assert res.intersects is True
    assert res.method == ProofMethod.CRT_CONGRUENCE
    assert res.earliest_witness is not None
    assert res.earliest_witness.nominal_date == date(2027, 1, 13)
    assert res.earliest_witness.left_index == 4
    assert res.earliest_witness.right_index == 2
    assert res.latest_witness is not None
    assert res.latest_witness.nominal_date == date(2027, 2, 27)
    assert res.intersection_count == 4


def test_daily_x_weekly_interval_and_weekday_phases() -> None:
    # Daily every 7 days starting Monday Jan 4 ONLY hits Mondays.
    # Weekly every 1 week on Tue/Thu starting Jan 4 ONLY hits Tue/Thu -> disjoint!
    mon_every_7 = RuleSliceSpec(RecurrenceRule(Frequency.DAILY, MON_JAN_4, 7))
    tue_thu = RuleSliceSpec(
        RecurrenceRule(Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(1, 3))
    )
    res_disjoint = prove_daily_weekly_intersection(mon_every_7, tue_thu)
    assert res_disjoint.is_disjoint is True
    assert res_disjoint.method == ProofMethod.MODULAR_PHASE_DISJOINT

    # Daily every 10 days starting Mon Jan 4 vs Weekly every 2 weeks on Wed/Fri
    # Verify exact match against finite calendar oracle!
    d10 = RuleSliceSpec(
        RecurrenceRule(Frequency.DAILY, MON_JAN_4, 10, end_date=date(2028, 12, 31))
    )
    w2_wf = RuleSliceSpec(
        RecurrenceRule(
            Frequency.WEEKLY,
            MON_JAN_4,
            2,
            weekdays=(2, 4),
            end_date=date(2028, 12, 31),
        )
    )
    res = prove_daily_weekly_intersection(d10, w2_wf)
    bf_left = _brute_force_dates(d10, date(2028, 12, 31))
    bf_right = _brute_force_dates(w2_wf, date(2028, 12, 31))
    shared = sorted(set(bf_left) & set(bf_right))
    assert shared
    assert res.intersects is True
    assert res.earliest_witness is not None
    assert res.latest_witness is not None
    assert res.earliest_witness.nominal_date == shared[0]
    assert res.latest_witness.nominal_date == shared[-1]
    assert res.intersection_count == len(shared)
    assert d10.rule.nominal_date_at(res.earliest_witness.left_index) == shared[0]
    assert w2_wf.rule.nominal_date_at(res.earliest_witness.right_index) == shared[0]


def test_weekly_x_weekly_partial_starting_weeks_and_reanchoring() -> None:
    # REC-03 style re-anchoring & partial starting weeks:
    # Left: starts Thu Jan 7, interval 2, weekdays Mon/Wed -> re-anchors to Mon Jan 11!
    # Right: starts Mon Jan 4, interval 2, weekdays Mon/Fri -> week phase is Jan 4 week
    #        (opposite parity of 2-week cycle from Jan 11!) -> PROVEN DISJOINT!
    left_reanchored = RuleSliceSpec(
        RecurrenceRule(Frequency.WEEKLY, date(2027, 1, 7), 2, weekdays=(0, 2))
    )
    right_opposite_phase = RuleSliceSpec(
        RecurrenceRule(Frequency.WEEKLY, date(2027, 1, 4), 2, weekdays=(0, 4))
    )
    res_phase = prove_daily_weekly_intersection(left_reanchored, right_opposite_phase)
    assert res_phase.is_disjoint is True
    assert res_phase.method == ProofMethod.MODULAR_PHASE_DISJOINT

    # Partial first week: starts Wed Jan 6, interval 3, weekdays Mon/Wed/Fri.
    # Slot 0 = Wed Jan 6, Slot 1 = Fri Jan 8 (Mon Jan 4 skipped), Slot 2 = Mon Jan 25.
    # Compare with Weekly starting Mon Jan 4, interval 2, weekdays Mon/Fri.
    # Mon Jan 4 is NOT in partial_left; first shared date is Fri Jan 8 (or later)!
    partial_left = RuleSliceSpec(
        RecurrenceRule(
            Frequency.WEEKLY,
            date(2027, 1, 6),
            3,
            weekdays=(0, 2, 4),
            end_date=date(2027, 12, 31),
        )
    )
    right_biweekly = RuleSliceSpec(
        RecurrenceRule(
            Frequency.WEEKLY,
            date(2027, 1, 4),
            2,
            weekdays=(0, 4),
            end_date=date(2027, 12, 31),
        )
    )
    res_partial = prove_daily_weekly_intersection(partial_left, right_biweekly)
    shared = sorted(
        set(_brute_force_dates(partial_left, date(2027, 12, 31)))
        & set(_brute_force_dates(right_biweekly, date(2027, 12, 31)))
    )
    assert shared[0] == date(2027, 1, 8)
    assert res_partial.intersects is True
    assert res_partial.earliest_witness is not None
    assert res_partial.earliest_witness.nominal_date == date(2027, 1, 8)
    assert res_partial.earliest_witness.left_index == 1
    assert res_partial.earliest_witness.right_index == 1
    assert res_partial.intersection_count == len(shared)


def test_nonzero_slices_and_range_disjointness() -> None:
    # Both rules match on indices 0..4, but slicing left to [5, 10) and right to [0, 5)
    # makes them range-disjoint!
    rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=10)
    early_slice = RuleSliceSpec(rule, start_index=0, end_index_exclusive=5)
    late_slice = RuleSliceSpec(rule, start_index=5, end_index_exclusive=10)

    res_disjoint = prove_daily_weekly_intersection(early_slice, late_slice)
    assert res_disjoint.is_disjoint is True
    assert res_disjoint.method == ProofMethod.RANGE_DISJOINT

    # Overlapping nonzero slices [3, 8) and [6, None) intersect at indices 6..7
    mid_slice = RuleSliceSpec(rule, start_index=3, end_index_exclusive=8)
    tail_slice = RuleSliceSpec(rule, start_index=6, end_index_exclusive=None)
    res_overlap = prove_daily_weekly_intersection(mid_slice, tail_slice)
    assert res_overlap.intersects is True
    assert res_overlap.earliest_witness is not None
    assert res_overlap.latest_witness is not None
    assert res_overlap.earliest_witness.left_index == 6
    assert res_overlap.earliest_witness.right_index == 6
    assert res_overlap.latest_witness.left_index == 7
    assert res_overlap.intersection_count == 2

    # Slice starting past max_occurrences is an empty slice -> EMPTY_SLICE disjoint
    empty_slice = RuleSliceSpec(rule, start_index=15, end_index_exclusive=20)
    res_empty = prove_daily_weekly_intersection(empty_slice, early_slice)
    assert res_empty.is_disjoint is True
    assert res_empty.method == ProofMethod.EMPTY_SLICE


def test_distant_date_queries_and_large_intervals_without_enumeration() -> None:
    # Indefinite rules with coprime large intervals 97 days and 99 weeks (= 693 days):
    # lcm(97, 693) = 67,221 days (~184 years)!
    # Querying a distant 1,000-year window starting in year 8000 runs in O(1)!
    d97 = RuleSliceSpec(RecurrenceRule(Frequency.DAILY, date(2027, 1, 1), 97))
    w99 = RuleSliceSpec(
        RecurrenceRule(Frequency.WEEKLY, date(2027, 1, 4), 99, weekdays=(0, 3))
    )

    res_full = prove_daily_weekly_intersection(d97, w99)
    assert res_full.intersects is True
    assert res_full.earliest_witness is not None
    w_date = res_full.earliest_witness.nominal_date
    assert d97.rule.nominal_date_at(res_full.earliest_witness.left_index) == w_date
    assert w99.rule.nominal_date_at(res_full.earliest_witness.right_index) == w_date

    # Distant query window [8000-01-01, 8999-12-31]
    res_distant = prove_daily_weekly_intersection(
        d97,
        w99,
        window_start=date(8000, 1, 1),
        window_end=date(8999, 12, 31),
    )
    assert res_distant.intersects is True
    assert res_distant.earliest_witness is not None
    assert (
        date(8000, 1, 1)
        <= res_distant.earliest_witness.nominal_date
        <= date(8999, 12, 31)
    )
    assert (
        d97.rule.nominal_date_at(res_distant.earliest_witness.left_index)
        == res_distant.earliest_witness.nominal_date
    )
    assert (
        w99.rule.nominal_date_at(res_distant.earliest_witness.right_index)
        == res_distant.earliest_witness.nominal_date
    )


def test_explicit_rejection_for_unsupported_combinations_and_beyond_horizon() -> None:
    daily = RuleSliceSpec(RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1))
    monthly = RuleSliceSpec(RecurrenceRule(Frequency.MONTHLY, MON_JAN_4, 1))
    yearly = RuleSliceSpec(RecurrenceRule(Frequency.YEARLY, MON_JAN_4, 1))

    for unsupported_right in (monthly, yearly):
        res = prove_daily_weekly_intersection(daily, unsupported_right)
        assert res.status == IntersectionProofStatus.UNSUPPORTED
        assert res.is_unsupported is True
        assert res.method == ProofMethod.UNSUPPORTED_COMBINATION
        assert res.earliest_witness is None
        with pytest.raises(UnprovableIntersectionError):
            require_proven_intersection(res)

    # Two indefinite rules starting near date.max whose first CRT congruence lands
    # beyond 9999-12-31 MUST report UNSUPPORTED (BEYOND_CALENDAR_HORIZON), never
    # falsely claiming eternal disjointness!
    near_max_a = RuleSliceSpec(RecurrenceRule(Frequency.DAILY, date(9999, 12, 1), 97))
    near_max_b = RuleSliceSpec(RecurrenceRule(Frequency.DAILY, date(9999, 12, 2), 99))
    res_horizon = prove_daily_weekly_intersection(near_max_a, near_max_b)
    assert res_horizon.status == IntersectionProofStatus.UNSUPPORTED
    assert res_horizon.method == ProofMethod.BEYOND_CALENDAR_HORIZON
    with pytest.raises(UnprovableIntersectionError):
        require_proven_intersection(res_horizon)


def test_randomized_differential_comparison_against_finite_calendar_oracle() -> None:
    rng = random.Random(20270104)
    horizon = date(2029, 12, 31)
    base_start = date(2027, 1, 1)

    def _random_spec() -> RuleSliceSpec:
        freq = rng.choice((Frequency.DAILY, Frequency.WEEKLY))
        start = base_start + timedelta(days=rng.randint(0, 60))
        interval = rng.randint(1, 12)
        end_mode = rng.choice(("end_date", "count", "indefinite"))
        end_date = None
        max_occ = None
        if end_mode == "end_date":
            end_date = start + timedelta(days=rng.randint(30, 500))
        elif end_mode == "count":
            max_occ = rng.randint(1, 40)

        if freq == Frequency.WEEKLY:
            k_days = rng.randint(1, 4)
            weekdays = tuple(sorted(rng.sample(range(7), k_days)))
            rule = RecurrenceRule(
                Frequency.WEEKLY,
                start,
                interval,
                weekdays=weekdays,
                end_date=end_date,
                max_occurrences=max_occ,
            )
        else:
            rule = RecurrenceRule(
                Frequency.DAILY,
                start,
                interval,
                end_date=end_date,
                max_occurrences=max_occ,
            )

        slice_lo = rng.choice((0, 0, 1, 3, 7))
        slice_hi = rng.choice((None, None, slice_lo + rng.randint(1, 15)))
        return RuleSliceSpec(rule, start_index=slice_lo, end_index_exclusive=slice_hi)

    for _ in range(150):
        left = _random_spec()
        right = _random_spec()
        sym = prove_daily_weekly_intersection(
            left, right, window_start=base_start, window_end=horizon
        )
        assert sym.is_proven is True

        bf_left = _brute_force_dates(left, horizon)
        bf_right = _brute_force_dates(right, horizon)
        shared = sorted(set(bf_left) & set(bf_right))

        if shared:
            assert sym.intersects is True
            assert sym.earliest_witness is not None
            assert sym.latest_witness is not None
            assert sym.earliest_witness.nominal_date == shared[0]
            assert sym.latest_witness.nominal_date == shared[-1]
            assert sym.intersection_count == len(shared)
            assert (
                left.rule.nominal_date_at(sym.earliest_witness.left_index) == shared[0]
            )
            assert (
                right.rule.nominal_date_at(sym.earliest_witness.right_index)
                == shared[0]
            )
        else:
            assert sym.is_disjoint is True
            assert sym.earliest_witness is None
            assert sym.intersection_count == 0
