import random
from datetime import date, timedelta

import pytest

from verification.recurrence.calendar_oracle import (
    generate_daily_recurrence,
    generate_monthly_recurrence,
    generate_weekly_recurrence,
    generate_yearly_recurrence,
)
from verification.recurrence.segment_oracle import Frequency, RecurrenceRule
from verification.recurrence.symbolic_calendar_intersection_oracle import (
    prove_recurrence_intersection,
)
from verification.recurrence.symbolic_intersection_oracle import (
    IntersectionProofStatus,
    ProofMethod,
    RuleSliceSpec,
    UnprovableIntersectionError,
    require_proven_intersection,
)


def _brute_force_any(spec: RuleSliceSpec, horizon: date) -> list[date]:
    rule = spec.rule
    if rule.frequency == Frequency.DAILY:
        all_dates = generate_daily_recurrence(
            rule.start_date,
            rule.interval,
            horizon,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    elif rule.frequency == Frequency.WEEKLY:
        all_dates = generate_weekly_recurrence(
            rule.start_date,
            rule.interval,
            horizon,
            weekdays=rule.weekdays,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    elif rule.frequency == Frequency.MONTHLY:
        all_dates = generate_monthly_recurrence(
            rule.start_date,
            rule.interval,
            horizon,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    else:
        all_dates = generate_yearly_recurrence(
            rule.start_date,
            rule.interval,
            horizon,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    if spec.end_index_exclusive is None:
        return all_dates[spec.start_index :]
    return all_dates[spec.start_index : spec.end_index_exclusive]


def test_monthly_x_monthly_clamping_and_disjoint_anchors() -> None:
    # Monthly on 30th vs Monthly on 31st:
    # Intersect ONLY on months with <= 30 days (Feb, Apr, Jun, Sep, Nov)!
    m30 = RuleSliceSpec(
        RecurrenceRule(
            Frequency.MONTHLY, date(2027, 1, 30), 1, end_date=date(2027, 12, 31)
        )
    )
    m31 = RuleSliceSpec(
        RecurrenceRule(
            Frequency.MONTHLY, date(2027, 1, 31), 1, end_date=date(2027, 12, 31)
        )
    )
    res = prove_recurrence_intersection(m30, m31)
    assert res.intersects is True
    assert res.earliest_witness is not None
    assert res.latest_witness is not None
    assert res.earliest_witness.nominal_date == date(2027, 2, 28)
    assert res.latest_witness.nominal_date == date(2027, 11, 30)
    assert res.intersection_count == 5

    # Monthly on 30th every 2 months starting Jan 30 (Jan, Mar, May, Jul, Sep, Nov)
    # vs Monthly on 31st every 2 months starting Jan 31 -> hits Sep 30 and Nov 30!
    m30_odd = RuleSliceSpec(
        RecurrenceRule(
            Frequency.MONTHLY, date(2027, 1, 30), 2, end_date=date(2027, 12, 31)
        )
    )
    m31_odd = RuleSliceSpec(
        RecurrenceRule(
            Frequency.MONTHLY, date(2027, 1, 31), 2, end_date=date(2027, 12, 31)
        )
    )
    res_odd = prove_recurrence_intersection(m30_odd, m31_odd)
    assert res_odd.intersects is True
    assert res_odd.earliest_witness is not None
    assert res_odd.earliest_witness.nominal_date == date(2027, 9, 30)
    assert res_odd.intersection_count == 2

    # Anchor 15 vs Anchor 16 -> NEVER clamp to the same day -> eternally disjoint!
    m15 = RuleSliceSpec(RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 15), 1))
    m16 = RuleSliceSpec(RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 16), 1))
    res_disj = prove_recurrence_intersection(m15, m16)
    assert res_disj.is_disjoint is True
    assert res_disj.method == ProofMethod.MODULAR_PHASE_DISJOINT

    # Monthly on 29th vs Monthly on 31st every 2 months starting Jan (odd months only)
    # -> never hits February -> PROVEN DISJOINT!
    m29_odd = RuleSliceSpec(RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 29), 2))
    m31_odd_inf = RuleSliceSpec(RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 2))
    res_no_feb = prove_recurrence_intersection(m29_odd, m31_odd_inf)
    assert res_no_feb.is_disjoint is True
    assert res_no_feb.method == ProofMethod.MODULAR_PHASE_DISJOINT


def test_yearly_x_yearly_feb_29_leap_and_non_leap_centuries() -> None:
    # 1. Yearly Feb 28 every 4 years from 2000 vs Yearly Feb 29 every 25 years from 2000
    # Common years: 2000, 2100, 2200, 2300, 2400, ... (y == 2000 mod 100).
    # 2000 is a LEAP century (Feb 28 != Feb 29), 2100 is a NON-LEAP century
    # so Feb 29 clamps to 2100-02-28 -> EXACT earliest witness 2100-02-28!
    y28_4 = RuleSliceSpec(RecurrenceRule(Frequency.YEARLY, date(2000, 2, 28), 4))
    y29_25 = RuleSliceSpec(RecurrenceRule(Frequency.YEARLY, date(2000, 2, 29), 25))
    res_century = prove_recurrence_intersection(y28_4, y29_25)
    assert res_century.intersects is True
    assert res_century.method == ProofMethod.CALENDAR_CYCLE_400Y
    assert res_century.earliest_witness is not None
    assert res_century.earliest_witness.nominal_date == date(2100, 2, 28)
    assert res_century.earliest_witness.left_index == 25
    assert res_century.earliest_witness.right_index == 4

    # 2. Yearly Feb 28 (interval 16) vs Yearly Feb 29 (interval 25) from 2000:
    # lcm(16, 25) = 400 -> common years are 2000, 2400, 2800, 3200, ...
    # EVERY common year is a leap century (y % 400 == 0), so Feb 29 NEVER clamps to 28!
    # PROVEN ETERNALLY DISJOINT via 400-year Gregorian cycle!
    y28_16 = RuleSliceSpec(RecurrenceRule(Frequency.YEARLY, date(2000, 2, 28), 16))
    res_eternal_disj = prove_recurrence_intersection(y28_16, y29_25)
    assert res_eternal_disj.is_disjoint is True
    assert res_eternal_disj.method == ProofMethod.CALENDAR_CYCLE_400Y
    assert res_eternal_disj.earliest_witness is None
    assert res_eternal_disj.intersection_count == 0

    # 3. Finite window [2000-01-01, 2099-12-31]: y28_4 x y29_25 only shares year 2000
    # (a leap century) -> disjoint in the 21st century!
    res_21st = prove_recurrence_intersection(
        y28_4,
        y29_25,
        window_start=date(2000, 1, 1),
        window_end=date(2099, 12, 31),
    )
    assert res_21st.is_disjoint is True
    assert res_21st.method == ProofMethod.RANGE_DISJOINT


def test_monthly_x_yearly_clamping_and_distant_dates() -> None:
    # Monthly on 31st every 3 months starting Feb 28? Better: starting Jan 31 every
    # 13 months vs Yearly on Feb 29 every 4 years starting 2028-02-29.
    # Month progression for m31_13 hits Feb every 13 years; verify exact witness!
    m31_13 = RuleSliceSpec(RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 13))
    y29_4 = RuleSliceSpec(RecurrenceRule(Frequency.YEARLY, date(2028, 2, 29), 4))
    res = prove_recurrence_intersection(m31_13, y29_4)
    assert res.intersects is True
    assert res.earliest_witness is not None
    w = res.earliest_witness.nominal_date
    assert w.month == 2
    assert m31_13.rule.nominal_date_at(res.earliest_witness.left_index) == w
    assert y29_4.rule.nominal_date_at(res.earliest_witness.right_index) == w

    # Distant query window [7000-01-01, 7500-12-31] runs symbolically (no enumeration)
    res_distant = prove_recurrence_intersection(
        m31_13,
        y29_4,
        window_start=date(7000, 1, 1),
        window_end=date(7500, 12, 31),
    )
    assert res_distant.intersects is True
    assert res_distant.earliest_witness is not None
    dw = res_distant.earliest_witness.nominal_date
    assert date(7000, 1, 1) <= dw <= date(7500, 12, 31)
    assert m31_13.rule.nominal_date_at(res_distant.earliest_witness.left_index) == dw
    assert y29_4.rule.nominal_date_at(res_distant.earliest_witness.right_index) == dw


def test_mixed_daily_weekly_x_monthly_yearly_via_400_year_cycle() -> None:
    # 1. Yearly Feb 29 (every 4 years from 2000) x Weekly Mondays:
    # 2000-02-29 is Tuesday; 2016-02-29 is Monday!
    y29_4 = RuleSliceSpec(
        RecurrenceRule(
            Frequency.YEARLY, date(2000, 2, 29), 4, end_date=date(2040, 12, 31)
        )
    )
    weekly_mon = RuleSliceSpec(
        RecurrenceRule(
            Frequency.WEEKLY,
            date(2000, 1, 3),
            1,
            weekdays=(0,),
            end_date=date(2040, 12, 31),
        )
    )
    res_mw = prove_recurrence_intersection(y29_4, weekly_mon)
    assert res_mw.intersects is True
    assert res_mw.method == ProofMethod.CALENDAR_CYCLE_400Y
    assert res_mw.earliest_witness is not None
    assert res_mw.earliest_witness.nominal_date == date(2016, 2, 29)
    assert res_mw.earliest_witness.nominal_date.weekday() == 0

    # 2. Yearly on 2000-02-29 every 80 years (5 residues per 400-year cycle):
    # 2000-02-29 (Tue), 2080-02-29 (Thu), 2160-02-29 (Fri, skipped leap 2100!),
    # 2240-02-29 (Sat, skipped leap 2200!), 2320-02-29 (Sun, skipped leap 2300!).
    # Because 146,097 % 7 == 0, those 5 weekdays repeat forever ->
    # Monday (0) and Wednesday (2) NEVER occur!
    y29_80 = RuleSliceSpec(RecurrenceRule(Frequency.YEARLY, date(2000, 2, 29), 80))
    weekly_mon_wed = RuleSliceSpec(
        RecurrenceRule(Frequency.WEEKLY, date(2000, 1, 3), 1, weekdays=(0, 2))
    )
    res_never_mw = prove_recurrence_intersection(y29_80, weekly_mon_wed)
    assert res_never_mw.is_disjoint is True
    assert res_never_mw.method == ProofMethod.CALENDAR_CYCLE_400Y
    assert res_never_mw.intersection_count == 0

    # Meanwhile Friday DOES occur first on 2160-02-29!
    weekly_fri = RuleSliceSpec(
        RecurrenceRule(Frequency.WEEKLY, date(2000, 1, 7), 1, weekdays=(4,))
    )
    res_fri = prove_recurrence_intersection(y29_80, weekly_fri)
    assert res_fri.intersects is True
    assert res_fri.earliest_witness is not None
    assert res_fri.earliest_witness.nominal_date == date(2160, 2, 29)
    assert res_fri.earliest_witness.nominal_date.weekday() == 4

    # 3. Daily x Monthly (distant year 6000 window)
    d37 = RuleSliceSpec(RecurrenceRule(Frequency.DAILY, date(2027, 1, 1), 37))
    m31 = RuleSliceSpec(RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 1))
    res_dm = prove_recurrence_intersection(
        d37,
        m31,
        window_start=date(6000, 1, 1),
        window_end=date(6010, 12, 31),
    )
    assert res_dm.intersects is True
    assert res_dm.earliest_witness is not None
    dm_date = res_dm.earliest_witness.nominal_date
    assert date(6000, 1, 1) <= dm_date <= date(6010, 12, 31)
    assert d37.rule.nominal_date_at(res_dm.earliest_witness.left_index) == dm_date
    assert m31.rule.nominal_date_at(res_dm.earliest_witness.right_index) == dm_date


def test_explicit_unsupported_case_handling_and_horizon_boundaries() -> None:
    # 1. Exceeding explicit max_cycle_residues budget fails closed as UNSUPPORTED
    m1 = RuleSliceSpec(RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 1))
    d7 = RuleSliceSpec(RecurrenceRule(Frequency.DAILY, date(2027, 1, 1), 7))
    res_capped = prove_recurrence_intersection(m1, d7, max_cycle_residues=100)
    assert res_capped.status == IntersectionProofStatus.UNSUPPORTED
    assert res_capped.method == ProofMethod.UNSUPPORTED_COMBINATION
    with pytest.raises(UnprovableIntersectionError):
        require_proven_intersection(res_capped)

    # 2. Unbounded monthly rules near date.max whose next match lies past 9999-12-31
    near_max_m1 = RuleSliceSpec(
        RecurrenceRule(Frequency.MONTHLY, date(9999, 1, 15), 97)
    )
    near_max_m2 = RuleSliceSpec(
        RecurrenceRule(Frequency.MONTHLY, date(9999, 2, 15), 99)
    )
    res_beyond = prove_recurrence_intersection(near_max_m1, near_max_m2)
    assert res_beyond.status == IntersectionProofStatus.UNSUPPORTED
    assert res_beyond.method == ProofMethod.BEYOND_CALENDAR_HORIZON
    with pytest.raises(UnprovableIntersectionError):
        require_proven_intersection(res_beyond)


def test_randomized_differential_comparison_all_frequencies() -> None:
    rng = random.Random(20271130)
    horizon = date(2034, 12, 31)
    base_start = date(2024, 1, 1)
    interesting_starts = (
        date(2024, 1, 31),
        date(2024, 2, 28),
        date(2024, 2, 29),
        date(2024, 3, 30),
        date(2025, 1, 31),
        date(2025, 2, 28),
        date(2026, 4, 30),
        date(2027, 1, 15),
    )

    def _random_any_spec() -> RuleSliceSpec:
        freq = rng.choice(
            (Frequency.DAILY, Frequency.WEEKLY, Frequency.MONTHLY, Frequency.YEARLY)
        )
        start = rng.choice(interesting_starts) + timedelta(days=rng.choice((0, 0, 1)))
        interval = rng.randint(1, 6)
        end_mode = rng.choice(("end_date", "count", "indefinite"))
        end_date = None
        max_occ = None
        if end_mode == "end_date":
            end_date = start + timedelta(days=rng.randint(120, 2000))
        elif end_mode == "count":
            max_occ = rng.randint(1, 25)

        if freq == Frequency.WEEKLY:
            weekdays = tuple(sorted(rng.sample(range(7), rng.randint(1, 3))))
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
                freq,
                start,
                interval,
                end_date=end_date,
                max_occurrences=max_occ,
            )
        slice_lo = rng.choice((0, 0, 1, 2))
        slice_hi = rng.choice((None, None, slice_lo + rng.randint(1, 10)))
        return RuleSliceSpec(rule, start_index=slice_lo, end_index_exclusive=slice_hi)

    for _ in range(120):
        left = _random_any_spec()
        right = _random_any_spec()
        sym = prove_recurrence_intersection(
            left, right, window_start=base_start, window_end=horizon
        )
        assert sym.is_proven is True

        bf_left = _brute_force_any(left, horizon)
        bf_right = _brute_force_any(right, horizon)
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
