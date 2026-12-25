from dataclasses import dataclass
from datetime import date, datetime
from math import gcd

from verification.recurrence.rank_select_oracle import (
    MAX_MONTH_INDEX,
    _month_index,
    _resolve_monthly_rule,
    _resolve_yearly_rule,
    index_for_exact_date,
    monthly_index_for_exact_date,
    weekly_index_for_exact_date,
    yearly_index_for_exact_date,
)
from verification.recurrence.segment_oracle import Frequency, RecurrenceRule
from verification.recurrence.symbolic_intersection_oracle import (
    ArithmeticProgression,
    IntersectionProofStatus,
    IntersectionWitness,
    ProofMethod,
    RuleSliceSpec,
    SymbolicIntersectionResult,
    decompose_daily_weekly_to_progressions,
    intersect_arithmetic_progressions,
    prove_daily_weekly_intersection,
)

# Gregorian calendar repeats identically (month lengths, leap years, and day of
# week) every 400 years = 4,800 months = 146,097 days = 20,871 exact weeks.
GREGORIAN_CYCLE_YEARS = 400
GREGORIAN_CYCLE_MONTHS = 4800
GREGORIAN_CYCLE_DAYS = 146_097
DEFAULT_MAX_CYCLE_RESIDUES = GREGORIAN_CYCLE_MONTHS

_DAYS_BEFORE_MONTH = (0, 0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)
_MONTH_LENGTHS = (0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
_MONTHS_AT_MOST_30 = (2, 4, 6, 9, 11)


def _is_gregorian_leap_year(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _gregorian_month_length(year: int, month: int) -> int:
    if month == 2 and _is_gregorian_leap_year(year):
        return 29
    return _MONTH_LENGTHS[month]


def _gregorian_ordinal(year: int, month: int, day: int) -> int:
    """Exact proleptic Gregorian ordinal matching date.toordinal() for any year >= 1."""
    y = year - 1
    days_before_year = y * 365 + y // 4 - y // 100 + y // 400
    leap_adj = 1 if month > 2 and _is_gregorian_leap_year(year) else 0
    return days_before_year + _DAYS_BEFORE_MONTH[month] + leap_adj + day


def _month_index_to_ym(month_idx: int) -> tuple[int, int]:
    year_zero, month_zero = divmod(month_idx, 12)
    return year_zero + 1, month_zero + 1


def _clamped_date_for_month(month_idx: int, anchor_day: int) -> date:
    year, month = _month_index_to_ym(month_idx)
    return date(year, month, min(anchor_day, _gregorian_month_length(year, month)))


def _validate_calendar_date(value: object, name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{name} must be a calendar date.")
    return value


@dataclass(frozen=True, slots=True)
class _MonthProgression:
    first_month: int
    last_month: int
    month_step: int
    anchor_day: int
    is_unbounded_tail: bool

    def to_ap(self) -> ArithmeticProgression:
        return ArithmeticProgression(
            first=self.first_month,
            last=self.last_month,
            step=self.month_step,
            is_unbounded_tail=self.is_unbounded_tail,
        )


def _resolve_calendar_month_progression(
    spec: RuleSliceSpec,
) -> _MonthProgression | None:
    rule = spec.rule
    if rule.frequency == Frequency.MONTHLY:
        resolved = _resolve_monthly_rule(
            rule.start_date,
            rule.interval,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
        eff_lo = spec.start_index
        eff_hi = (
            resolved.last_index
            if spec.end_index_exclusive is None
            else min(resolved.last_index, spec.end_index_exclusive - 1)
        )
        if eff_lo > eff_hi:
            return None
        return _MonthProgression(
            first_month=resolved.start_month_index + eff_lo * resolved.interval,
            last_month=resolved.start_month_index + eff_hi * resolved.interval,
            month_step=resolved.interval,
            anchor_day=resolved.anchor_day,
            is_unbounded_tail=spec.is_indefinite,
        )

    if rule.frequency == Frequency.YEARLY:
        resolved_y = _resolve_yearly_rule(
            rule.start_date,
            rule.interval,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
        eff_lo = spec.start_index
        eff_hi = (
            resolved_y.last_index
            if spec.end_index_exclusive is None
            else min(resolved_y.last_index, spec.end_index_exclusive - 1)
        )
        if eff_lo > eff_hi:
            return None
        start_month_idx = _month_index(resolved_y.start_date)
        month_step = 12 * resolved_y.interval
        return _MonthProgression(
            first_month=start_month_idx + eff_lo * month_step,
            last_month=start_month_idx + eff_hi * month_step,
            month_step=month_step,
            anchor_day=resolved_y.anchor_day,
            is_unbounded_tail=spec.is_indefinite,
        )

    raise ValueError("Expected a monthly or yearly recurrence rule.")


def _exact_index_in_any_rule(rule: RecurrenceRule, target: date) -> int:
    if rule.frequency == Frequency.DAILY:
        idx = index_for_exact_date(
            rule.start_date,
            rule.interval,
            target,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    elif rule.frequency == Frequency.WEEKLY:
        idx = weekly_index_for_exact_date(
            rule.start_date,
            rule.interval,
            target,
            weekdays=rule.weekdays,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    elif rule.frequency == Frequency.MONTHLY:
        idx = monthly_index_for_exact_date(
            rule.start_date,
            rule.interval,
            target,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    else:
        idx = yearly_index_for_exact_date(
            rule.start_date,
            rule.interval,
            target,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    assert idx is not None
    return idx


def _window_month_bounds(
    anchor_day: int,
    window_start: date | None,
    window_end: date | None,
) -> tuple[int | None, int | None]:
    win_min_m: int | None = None
    win_max_m: int | None = None
    if window_start is not None:
        m_start = _month_index(window_start)
        occ_day = min(
            anchor_day, _gregorian_month_length(window_start.year, window_start.month)
        )
        win_min_m = m_start if occ_day >= window_start.day else m_start + 1
    if window_end is not None:
        m_end = _month_index(window_end)
        occ_day = min(
            anchor_day, _gregorian_month_length(window_end.year, window_end.month)
        )
        win_max_m = m_end if occ_day <= window_end.day else m_end - 1
    return win_min_m, win_max_m


def _prove_calendar_x_calendar(
    left: RuleSliceSpec,
    right: RuleSliceSpec,
    *,
    window_start: date | None,
    window_end: date | None,
) -> SymbolicIntersectionResult:
    mp1 = _resolve_calendar_month_progression(left)
    mp2 = _resolve_calendar_month_progression(right)
    if mp1 is None or mp2 is None:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.DISJOINT,
            method=ProofMethod.EMPTY_SLICE,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=0,
            reason="At least one recurrence slice contains zero occurrences.",
        )

    d1, d2 = mp1.anchor_day, mp2.anchor_day
    d_min = min(d1, d2)

    # Different anchor days <= 27 can never clamp to the same calendar day in any month.
    if d1 != d2 and d_min <= 27:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.DISJOINT,
            method=ProofMethod.MODULAR_PHASE_DISJOINT,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=0,
            reason=(
                f"Distinct anchor days ({d1} vs {d2}) with min <= 27 can never "
                "clamp to the same Gregorian calendar date."
            ),
        )

    # Effective common day on any matching month is always min(d_min, month_length).
    win_min_m, win_max_m = _window_month_bounds(d_min, window_start, window_end)
    if win_min_m is not None and win_max_m is not None and win_min_m > win_max_m:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.DISJOINT,
            method=ProofMethod.RANGE_DISJOINT,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=0,
            reason="Proven disjoint within the requested date window.",
        )

    common = intersect_arithmetic_progressions(
        mp1.to_ap(),
        mp2.to_ap(),
        window_min=win_min_m,
        window_max=win_max_m,
        calendar_cap=MAX_MONTH_INDEX,
    )
    if common.status == IntersectionProofStatus.DISJOINT:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.DISJOINT,
            method=common.method,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=0,
            reason="Proven disjoint over month-index arithmetic progressions.",
        )
    if common.status == IntersectionProofStatus.UNSUPPORTED:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.UNSUPPORTED,
            method=ProofMethod.BEYOND_CALENDAR_HORIZON,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=None,
            reason=(
                "Common month progression intersects only beyond the representable "
                f"Gregorian horizon ({date.max.isoformat()})."
            ),
        )

    assert (
        common.first_match is not None
        and common.last_match is not None
        and common.lcm_step is not None
    )
    both_unbounded = mp1.is_unbounded_tail and mp2.is_unbounded_tail
    common_ap = ArithmeticProgression(
        first=common.first_match,
        last=common.last_match,
        step=common.lcm_step,
        is_unbounded_tail=both_unbounded,
    )

    # Case 1: Identical anchor days -> every common month matches identically.
    if d1 == d2:
        first_date = _clamped_date_for_month(common.first_match, d1)
        last_date = _clamped_date_for_month(common.last_match, d1)
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.INTERSECTS,
            method=ProofMethod.CRT_CONGRUENCE,
            earliest_witness=IntersectionWitness(
                nominal_date=first_date,
                left_index=_exact_index_in_any_rule(left.rule, first_date),
                right_index=_exact_index_in_any_rule(right.rule, first_date),
            ),
            latest_witness=IntersectionWitness(
                nominal_date=last_date,
                left_index=_exact_index_in_any_rule(left.rule, last_date),
                right_index=_exact_index_in_any_rule(right.rule, last_date),
            ),
            intersection_count=common.count,
            reason=(
                f"Proven intersection on matching anchor day {d1} across "
                f"{common.count} common month(s)."
            ),
        )

    # Case 2: d1 != d2 and d_min in {29, 30} -> matches iff month length <= d_min.
    if d_min in {29, 30}:
        allowed_months = (2,) if d_min == 29 else _MONTHS_AT_MOST_30
        earliest_m: int | None = None
        latest_m: int | None = None
        total_count = 0
        saw_beyond = False
        all_phase_disjoint = True

        for cal_month in allowed_months:
            month_filter_ap = ArithmeticProgression(
                first=cal_month - 1,
                last=((MAX_MONTH_INDEX - (cal_month - 1)) // 12) * 12 + (cal_month - 1),
                step=12,
                is_unbounded_tail=True,
            )
            sub = intersect_arithmetic_progressions(
                common_ap,
                month_filter_ap,
                window_min=win_min_m,
                window_max=win_max_m,
                calendar_cap=MAX_MONTH_INDEX,
            )
            if sub.status == IntersectionProofStatus.INTERSECTS:
                assert sub.first_match is not None and sub.last_match is not None
                all_phase_disjoint = False
                total_count += sub.count
                if earliest_m is None or sub.first_match < earliest_m:
                    earliest_m = sub.first_match
                if latest_m is None or sub.last_match > latest_m:
                    latest_m = sub.last_match
            elif sub.status == IntersectionProofStatus.UNSUPPORTED:
                all_phase_disjoint = False
                saw_beyond = True
            elif sub.method != ProofMethod.MODULAR_PHASE_DISJOINT:
                all_phase_disjoint = False

        if earliest_m is not None and latest_m is not None:
            first_date = _clamped_date_for_month(earliest_m, d_min)
            last_date = _clamped_date_for_month(latest_m, d_min)
            return SymbolicIntersectionResult(
                status=IntersectionProofStatus.INTERSECTS,
                method=ProofMethod.CALENDAR_CYCLE_400Y,
                earliest_witness=IntersectionWitness(
                    nominal_date=first_date,
                    left_index=_exact_index_in_any_rule(left.rule, first_date),
                    right_index=_exact_index_in_any_rule(right.rule, first_date),
                ),
                latest_witness=IntersectionWitness(
                    nominal_date=last_date,
                    left_index=_exact_index_in_any_rule(left.rule, last_date),
                    right_index=_exact_index_in_any_rule(right.rule, last_date),
                ),
                intersection_count=total_count,
                reason=(
                    f"Proven clamping intersection for anchor days {d1} and {d2} "
                    f"across {total_count} clamped month(s)."
                ),
            )
        if saw_beyond:
            return SymbolicIntersectionResult(
                status=IntersectionProofStatus.UNSUPPORTED,
                method=ProofMethod.BEYOND_CALENDAR_HORIZON,
                earliest_witness=None,
                latest_witness=None,
                intersection_count=None,
                reason=(
                    "Clamping intersection occurs beyond the representable "
                    f"Gregorian horizon ({date.max.isoformat()})."
                ),
            )
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.DISJOINT,
            method=(
                ProofMethod.MODULAR_PHASE_DISJOINT
                if all_phase_disjoint
                else ProofMethod.RANGE_DISJOINT
            ),
            earliest_witness=None,
            latest_witness=None,
            intersection_count=0,
            reason=(
                f"Proven disjoint: no common month clamps anchor days {d1} and {d2} "
                "to the same calendar date."
            ),
        )

    # Case 3: d1 != d2 and d_min == 28 -> matches iff February of a NON-LEAP year!
    feb_filter_ap = ArithmeticProgression(
        first=1,
        last=((MAX_MONTH_INDEX - 1) // 12) * 12 + 1,
        step=12,
        is_unbounded_tail=True,
    )
    feb_common = intersect_arithmetic_progressions(
        common_ap,
        feb_filter_ap,
        window_min=win_min_m,
        window_max=win_max_m,
        calendar_cap=MAX_MONTH_INDEX,
    )
    if feb_common.status == IntersectionProofStatus.DISJOINT:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.DISJOINT,
            method=feb_common.method,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=0,
            reason="Proven disjoint: no common February exists between the two rules.",
        )
    if feb_common.status == IntersectionProofStatus.UNSUPPORTED:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.UNSUPPORTED,
            method=ProofMethod.BEYOND_CALENDAR_HORIZON,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=None,
            reason=(
                "Common February occurs only beyond the representable Gregorian "
                f"horizon ({date.max.isoformat()})."
            ),
        )

    assert (
        feb_common.first_match is not None
        and feb_common.last_match is not None
        and feb_common.lcm_step is not None
    )
    y_first, _ = _month_index_to_ym(feb_common.first_match)
    y_last, _ = _month_index_to_ym(feb_common.last_match)
    y_step = feb_common.lcm_step // 12

    # Inspect leap/non-leap residues across the exact 400-year Gregorian cycle!
    y_cycle_count = GREGORIAN_CYCLE_YEARS // gcd(y_step, GREGORIAN_CYCLE_YEARS)
    super_y_step = y_cycle_count * y_step

    earliest_year: int | None = None
    latest_year: int | None = None
    total_non_leap = 0
    any_non_leap_in_cycle = False

    for r in range(y_cycle_count):
        y_base = y_first + r * y_step
        if _is_gregorian_leap_year(y_base):
            continue
        any_non_leap_in_cycle = True
        if y_base <= y_last:
            k_max = (y_last - y_base) // super_y_step
            y_end = y_base + k_max * super_y_step
            total_non_leap += k_max + 1
            if earliest_year is None or y_base < earliest_year:
                earliest_year = y_base
            if latest_year is None or y_end > latest_year:
                latest_year = y_end

    if earliest_year is not None and latest_year is not None:
        first_date = date(earliest_year, 2, 28)
        last_date = date(latest_year, 2, 28)
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.INTERSECTS,
            method=ProofMethod.CALENDAR_CYCLE_400Y,
            earliest_witness=IntersectionWitness(
                nominal_date=first_date,
                left_index=_exact_index_in_any_rule(left.rule, first_date),
                right_index=_exact_index_in_any_rule(right.rule, first_date),
            ),
            latest_witness=IntersectionWitness(
                nominal_date=last_date,
                left_index=_exact_index_in_any_rule(left.rule, last_date),
                right_index=_exact_index_in_any_rule(right.rule, last_date),
            ),
            intersection_count=total_non_leap,
            reason=(
                f"Proven non-leap February 28 clamping intersection across "
                f"{total_non_leap} year(s) via 400-year Gregorian cycle."
            ),
        )

    if not any_non_leap_in_cycle:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.DISJOINT,
            method=ProofMethod.CALENDAR_CYCLE_400Y,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=0,
            reason=(
                "Proven eternally disjoint via 400-year Gregorian cycle: every "
                "common February falls on a leap year (Feb 29 != Feb 28)."
            ),
        )

    if both_unbounded and window_end is None:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.UNSUPPORTED,
            method=ProofMethod.BEYOND_CALENDAR_HORIZON,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=None,
            reason=(
                "Non-leap February intersection exists mathematically only beyond "
                f"the representable Gregorian horizon ({date.max.isoformat()})."
            ),
        )

    return SymbolicIntersectionResult(
        status=IntersectionProofStatus.DISJOINT,
        method=ProofMethod.RANGE_DISJOINT,
        earliest_witness=None,
        latest_witness=None,
        intersection_count=0,
        reason="Proven disjoint: every common February within bounds is a leap year.",
    )


def _prove_mixed_calendar_x_daily_weekly(
    cal_spec: RuleSliceSpec,
    dw_spec: RuleSliceSpec,
    *,
    cal_is_left: bool,
    window_start: date | None,
    window_end: date | None,
    max_cycle_residues: int,
) -> SymbolicIntersectionResult:
    mp = _resolve_calendar_month_progression(cal_spec)
    dw_aps = decompose_daily_weekly_to_progressions(dw_spec)
    if mp is None or not dw_aps:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.DISJOINT,
            method=ProofMethod.EMPTY_SLICE,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=0,
            reason="At least one recurrence slice contains zero occurrences.",
        )

    g = gcd(mp.month_step, GREGORIAN_CYCLE_MONTHS)
    num_residues = GREGORIAN_CYCLE_MONTHS // g
    if num_residues > max_cycle_residues:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.UNSUPPORTED,
            method=ProofMethod.UNSUPPORTED_COMBINATION,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=None,
            reason=(
                f"400-year cycle decomposition requires {num_residues} residue "
                f"classes, exceeding max_cycle_residues={max_cycle_residues}."
            ),
        )

    cycle_months = num_residues * mp.month_step
    cycle_days = (cycle_months // GREGORIAN_CYCLE_MONTHS) * GREGORIAN_CYCLE_DAYS

    win_min = window_start.toordinal() if window_start is not None else None
    win_max = window_end.toordinal() if window_end is not None else None

    earliest_ord: int | None = None
    latest_ord: int | None = None
    total_count = 0
    saw_beyond_horizon = False
    all_modular_disjoint = True

    for r in range(num_residues):
        m_base = mp.first_month + r * mp.month_step
        year_r, month_r = _month_index_to_ym(m_base)
        day_r = min(mp.anchor_day, _gregorian_month_length(year_r, month_r))
        base_ord = _gregorian_ordinal(year_r, month_r, day_r)

        if m_base > mp.last_month:
            # Residue starts after last_month (possible near date.max when unbounded).
            if mp.is_unbounded_tail and window_end is None:
                for dw_ap in dw_aps:
                    if not dw_ap.is_unbounded_tail:
                        all_modular_disjoint = False
                        continue
                    if (base_ord - dw_ap.first) % gcd(cycle_days, dw_ap.step) == 0:
                        all_modular_disjoint = False
                        saw_beyond_horizon = True
            else:
                all_modular_disjoint = False
            continue

        k_max = (mp.last_month - m_base) // cycle_months
        cal_ap = ArithmeticProgression(
            first=base_ord,
            last=base_ord + k_max * cycle_days,
            step=cycle_days,
            is_unbounded_tail=mp.is_unbounded_tail,
        )

        for dw_ap in dw_aps:
            # Fast weekday invariant: cycle_days is a multiple of 7 (146,097 % 7 == 0)
            if dw_ap.step % 7 == 0 and (base_ord - dw_ap.first) % 7 != 0:
                continue

            sub = intersect_arithmetic_progressions(
                cal_ap,
                dw_ap,
                window_min=win_min,
                window_max=win_max,
            )
            if sub.status == IntersectionProofStatus.INTERSECTS:
                assert sub.first_match is not None and sub.last_match is not None
                all_modular_disjoint = False
                total_count += sub.count
                if earliest_ord is None or sub.first_match < earliest_ord:
                    earliest_ord = sub.first_match
                if latest_ord is None or sub.last_match > latest_ord:
                    latest_ord = sub.last_match
            elif sub.status == IntersectionProofStatus.UNSUPPORTED:
                all_modular_disjoint = False
                saw_beyond_horizon = True
            elif sub.method != ProofMethod.MODULAR_PHASE_DISJOINT:
                all_modular_disjoint = False

    if earliest_ord is not None and latest_ord is not None:
        left_rule = cal_spec.rule if cal_is_left else dw_spec.rule
        right_rule = dw_spec.rule if cal_is_left else cal_spec.rule
        first_date = date.fromordinal(earliest_ord)
        last_date = date.fromordinal(latest_ord)
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.INTERSECTS,
            method=ProofMethod.CALENDAR_CYCLE_400Y,
            earliest_witness=IntersectionWitness(
                nominal_date=first_date,
                left_index=_exact_index_in_any_rule(left_rule, first_date),
                right_index=_exact_index_in_any_rule(right_rule, first_date),
            ),
            latest_witness=IntersectionWitness(
                nominal_date=last_date,
                left_index=_exact_index_in_any_rule(left_rule, last_date),
                right_index=_exact_index_in_any_rule(right_rule, last_date),
            ),
            intersection_count=total_count,
            reason=(
                f"Proven mixed calendar intersection via 400-year Gregorian cycle "
                f"({num_residues} residue classes) with {total_count} shared date(s)."
            ),
        )

    if saw_beyond_horizon:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.UNSUPPORTED,
            method=ProofMethod.BEYOND_CALENDAR_HORIZON,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=None,
            reason=(
                "Mixed calendar rules are congruent modulo the 400-year cycle, "
                "but their earliest mathematical match lies beyond "
                f"{date.max.isoformat()}."
            ),
        )

    return SymbolicIntersectionResult(
        status=IntersectionProofStatus.DISJOINT,
        method=(
            ProofMethod.CALENDAR_CYCLE_400Y
            if all_modular_disjoint
            else ProofMethod.RANGE_DISJOINT
        ),
        earliest_witness=None,
        latest_witness=None,
        intersection_count=0,
        reason=(
            "Proven disjoint across the 400-year Gregorian cycle."
            if all_modular_disjoint
            else "Proven disjoint within the finite slice, rule, or window bounds."
        ),
    )


def prove_recurrence_intersection(
    left: RuleSliceSpec,
    right: RuleSliceSpec,
    *,
    window_start: date | None = None,
    window_end: date | None = None,
    max_cycle_residues: int = DEFAULT_MAX_CYCLE_RESIDUES,
) -> SymbolicIntersectionResult:
    """Symbolically prove intersection or disjointness across all V1 recurrence
    frequencies (daily, weekly, monthly, yearly) using modular arithmetic, CRT,
    and the 400-year Gregorian calendar cycle.
    """
    if not isinstance(left, RuleSliceSpec) or not isinstance(right, RuleSliceSpec):
        raise ValueError("left and right must be RuleSliceSpec instances.")
    if (
        isinstance(max_cycle_residues, bool)
        or not isinstance(max_cycle_residues, int)
        or max_cycle_residues < 1
    ):
        raise ValueError("max_cycle_residues must be a positive integer.")

    if window_start is not None:
        _validate_calendar_date(window_start, "window_start")
    if window_end is not None:
        _validate_calendar_date(window_end, "window_end")
    if (
        window_start is not None
        and window_end is not None
        and window_start > window_end
    ):
        raise ValueError("window_start cannot be after window_end.")

    dw_freqs = {Frequency.DAILY, Frequency.WEEKLY}
    cal_freqs = {Frequency.MONTHLY, Frequency.YEARLY}

    left_f = left.rule.frequency
    right_f = right.rule.frequency

    if left_f in dw_freqs and right_f in dw_freqs:
        return prove_daily_weekly_intersection(
            left, right, window_start=window_start, window_end=window_end
        )

    if left_f in cal_freqs and right_f in cal_freqs:
        return _prove_calendar_x_calendar(
            left, right, window_start=window_start, window_end=window_end
        )

    if left_f in cal_freqs and right_f in dw_freqs:
        return _prove_mixed_calendar_x_daily_weekly(
            left,
            right,
            cal_is_left=True,
            window_start=window_start,
            window_end=window_end,
            max_cycle_residues=max_cycle_residues,
        )

    if left_f in dw_freqs and right_f in cal_freqs:
        return _prove_mixed_calendar_x_daily_weekly(
            right,
            left,
            cal_is_left=False,
            window_start=window_start,
            window_end=window_end,
            max_cycle_residues=max_cycle_residues,
        )

    return SymbolicIntersectionResult(
        status=IntersectionProofStatus.UNSUPPORTED,
        method=ProofMethod.UNSUPPORTED_COMBINATION,
        earliest_witness=None,
        latest_witness=None,
        intersection_count=None,
        reason=f"Unsupported frequency combination: {left_f} x {right_f}.",
    )
