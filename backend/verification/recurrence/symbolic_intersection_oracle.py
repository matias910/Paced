from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from verification.recurrence.rank_select_oracle import (
    MAX_DATE_ORDINAL,
    _resolve_daily_rule,
    _resolve_weekly_rule,
    index_for_exact_date,
    nominal_date_at,
    weekly_index_for_exact_date,
    weekly_nominal_date_at,
)
from verification.recurrence.segment_oracle import (
    Frequency,
    RecurrenceRule,
    RecurrenceSegment,
)


class IntersectionProofStatus(StrEnum):
    INTERSECTS = "intersects"
    DISJOINT = "disjoint"
    UNSUPPORTED = "unsupported"


class ProofMethod(StrEnum):
    CRT_CONGRUENCE = "crt_congruence"
    MODULAR_PHASE_DISJOINT = "modular_phase_disjoint"
    RANGE_DISJOINT = "range_disjoint"
    EMPTY_SLICE = "empty_slice"
    CALENDAR_CYCLE_400Y = "calendar_cycle_400y"
    BEYOND_CALENDAR_HORIZON = "beyond_calendar_horizon"
    UNSUPPORTED_COMBINATION = "unsupported_combination"


class UnprovableIntersectionError(ValueError):
    """Raised when a symbolic intersection proof cannot be established."""

    def __init__(self, result: "SymbolicIntersectionResult") -> None:
        self.result = result
        super().__init__(f"[{result.method.value}] {result.reason}")


def _validate_non_negative_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    if value < 0:
        raise ValueError(f"{name} must be non-negative.")
    return value


def _validate_calendar_date(value: object, name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{name} must be a calendar date.")
    return value


@dataclass(frozen=True, slots=True)
class RuleSliceSpec:
    rule: RecurrenceRule
    start_index: int = 0
    end_index_exclusive: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.rule, RecurrenceRule):
            raise ValueError("rule must be a RecurrenceRule.")
        start = _validate_non_negative_int(self.start_index, "start_index")
        if self.end_index_exclusive is not None:
            end = _validate_non_negative_int(
                self.end_index_exclusive, "end_index_exclusive"
            )
            if end <= start:
                raise ValueError(
                    "end_index_exclusive must be greater than start_index."
                )

    @classmethod
    def from_segment(cls, segment: RecurrenceSegment) -> "RuleSliceSpec":
        if not isinstance(segment, RecurrenceSegment):
            raise ValueError("segment must be a RecurrenceSegment.")
        return cls(
            rule=segment.rule,
            start_index=segment.slice.start_index,
            end_index_exclusive=segment.slice.end_index_exclusive,
        )

    @property
    def is_indefinite(self) -> bool:
        return (
            self.end_index_exclusive is None
            and self.rule.end_date is None
            and self.rule.max_occurrences is None
        )


@dataclass(frozen=True, slots=True)
class ArithmeticProgression:
    """Exact bounded integer arithmetic progression {first + k * step <= last}."""

    first: int
    last: int
    step: int
    is_unbounded_tail: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.step, bool) or not isinstance(self.step, int):
            raise ValueError("step must be a positive integer.")
        if self.step <= 0:
            raise ValueError("step must be positive.")
        if isinstance(self.first, bool) or not isinstance(self.first, int):
            raise ValueError("first must be an integer.")
        if isinstance(self.last, bool) or not isinstance(self.last, int):
            raise ValueError("last must be an integer.")
        if self.last < self.first:
            raise ValueError("last must be >= first.")
        if (self.last - self.first) % self.step != 0:
            raise ValueError("last - first must be a multiple of step.")
        if not isinstance(self.is_unbounded_tail, bool):
            raise ValueError("is_unbounded_tail must be a boolean.")


@dataclass(frozen=True, slots=True)
class APIntersectionResult:
    status: IntersectionProofStatus
    method: ProofMethod
    first_match: int | None = None
    last_match: int | None = None
    lcm_step: int | None = None
    count: int = 0


@dataclass(frozen=True, slots=True)
class IntersectionWitness:
    nominal_date: date
    left_index: int
    right_index: int

    def __post_init__(self) -> None:
        _validate_calendar_date(self.nominal_date, "nominal_date")
        _validate_non_negative_int(self.left_index, "left_index")
        _validate_non_negative_int(self.right_index, "right_index")


@dataclass(frozen=True, slots=True)
class SymbolicIntersectionResult:
    status: IntersectionProofStatus
    method: ProofMethod
    earliest_witness: IntersectionWitness | None
    latest_witness: IntersectionWitness | None
    intersection_count: int | None
    reason: str

    @property
    def is_proven(self) -> bool:
        return self.status != IntersectionProofStatus.UNSUPPORTED

    @property
    def intersects(self) -> bool:
        return self.status == IntersectionProofStatus.INTERSECTS

    @property
    def is_disjoint(self) -> bool:
        return self.status == IntersectionProofStatus.DISJOINT

    @property
    def is_unsupported(self) -> bool:
        return self.status == IntersectionProofStatus.UNSUPPORTED


def extended_gcd(a: int, b: int) -> tuple[int, int, int]:
    """Iterative Extended Euclidean Algorithm returning (g, u, v): u*a + v*b = g."""
    old_r, r = a, b
    old_s, s = 1, 0
    old_t, t = 0, 1
    while r != 0:
        q = old_r // r
        old_r, r = r, old_r - q * r
        old_s, s = s, old_s - q * s
        old_t, t = t, old_t - q * t
    if old_r < 0:
        return -old_r, -old_s, -old_t
    return old_r, old_s, old_t


def intersect_arithmetic_progressions(
    ap1: ArithmeticProgression,
    ap2: ArithmeticProgression,
    *,
    window_min: int | None = None,
    window_max: int | None = None,
    calendar_cap: int | None = MAX_DATE_ORDINAL,
) -> APIntersectionResult:
    """Solve x == a1 (mod m1) and x == a2 (mod m2) in O(1) via Extended GCD / CRT."""
    g, u, _ = extended_gcd(ap1.step, ap2.step)
    if (ap2.first - ap1.first) % g != 0:
        return APIntersectionResult(
            status=IntersectionProofStatus.DISJOINT,
            method=ProofMethod.MODULAR_PHASE_DISJOINT,
        )

    lo = max(ap1.first, ap2.first)
    if window_min is not None:
        lo = max(lo, window_min)
    hi = min(ap1.last, ap2.last)
    if window_max is not None:
        hi = min(hi, window_max)

    if lo > hi:
        if (
            calendar_cap is not None
            and window_max is None
            and ap1.is_unbounded_tail
            and ap2.is_unbounded_tail
        ):
            return APIntersectionResult(
                status=IntersectionProofStatus.UNSUPPORTED,
                method=ProofMethod.BEYOND_CALENDAR_HORIZON,
            )
        return APIntersectionResult(
            status=IntersectionProofStatus.DISJOINT,
            method=ProofMethod.RANGE_DISJOINT,
        )

    step2_reduced = ap2.step // g
    lcm_step = (ap1.step // g) * ap2.step
    diff = (ap2.first - ap1.first) // g
    k = (diff * u) % step2_reduced
    x0 = ap1.first + ap1.step * k

    # Smallest congruent solution >= lo
    first_match = lo + ((x0 - lo) % lcm_step)
    if first_match > hi:
        # If both sides are truly indefinite and only capped by calendar_cap
        # (with no explicit finite window_max), a mathematical congruence exists
        # beyond date.max — surface explicitly rather than claiming eternal
        # disjointness!
        if (
            calendar_cap is not None
            and window_max is None
            and ap1.is_unbounded_tail
            and ap2.is_unbounded_tail
        ):
            return APIntersectionResult(
                status=IntersectionProofStatus.UNSUPPORTED,
                method=ProofMethod.BEYOND_CALENDAR_HORIZON,
            )
        return APIntersectionResult(
            status=IntersectionProofStatus.DISJOINT,
            method=ProofMethod.RANGE_DISJOINT,
        )

    last_match = first_match + ((hi - first_match) // lcm_step) * lcm_step
    count = ((last_match - first_match) // lcm_step) + 1
    return APIntersectionResult(
        status=IntersectionProofStatus.INTERSECTS,
        method=ProofMethod.CRT_CONGRUENCE,
        first_match=first_match,
        last_match=last_match,
        lcm_step=lcm_step,
        count=count,
    )


def decompose_daily_weekly_to_progressions(
    spec: RuleSliceSpec,
) -> tuple[ArithmeticProgression, ...]:
    """Decompose a daily or weekly RuleSliceSpec into pairwise-disjoint exact
    ordinal arithmetic progressions in O(1) without enumerating occurrences.
    """
    rule = spec.rule
    if rule.frequency == Frequency.DAILY:
        start, step, last_rule_idx = _resolve_daily_rule(
            rule.start_date,
            rule.interval,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
        eff_lo = spec.start_index
        eff_hi = (
            last_rule_idx
            if spec.end_index_exclusive is None
            else min(last_rule_idx, spec.end_index_exclusive - 1)
        )
        if eff_lo > eff_hi:
            return ()
        first_date = nominal_date_at(
            start,
            step,
            eff_lo,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
        last_date = nominal_date_at(
            start,
            step,
            eff_hi,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
        assert first_date is not None and last_date is not None
        return (
            ArithmeticProgression(
                first=first_date.toordinal(),
                last=last_date.toordinal(),
                step=step,
                is_unbounded_tail=spec.is_indefinite,
            ),
        )

    if rule.frequency == Frequency.WEEKLY:
        resolved = _resolve_weekly_rule(
            rule.start_date,
            rule.interval,
            weekdays=rule.weekdays,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
        if resolved is None:
            return ()
        eff_lo = spec.start_index
        eff_hi = (
            resolved.last_index
            if spec.end_index_exclusive is None
            else min(resolved.last_index, spec.end_index_exclusive - 1)
        )
        if eff_lo > eff_hi:
            return ()

        min_date = weekly_nominal_date_at(
            rule.start_date,
            rule.interval,
            eff_lo,
            weekdays=rule.weekdays,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
        max_date = weekly_nominal_date_at(
            rule.start_date,
            rule.interval,
            eff_hi,
            weekdays=rule.weekdays,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
        assert min_date is not None and max_date is not None
        min_ord = min_date.toordinal()
        max_ord = max_date.toordinal()
        period = 7 * resolved.interval

        progressions: list[ArithmeticProgression] = []
        for wd in resolved.weekdays:
            base = resolved.anchor_monday_ord + wd
            if base >= min_ord:
                ap_first = base
            else:
                k = (min_ord - base + period - 1) // period
                ap_first = base + k * period
            if ap_first <= max_ord:
                ap_last = ap_first + ((max_ord - ap_first) // period) * period
                progressions.append(
                    ArithmeticProgression(
                        first=ap_first,
                        last=ap_last,
                        step=period,
                        is_unbounded_tail=spec.is_indefinite,
                    )
                )
        return tuple(progressions)

    raise ValueError("Only daily and weekly rules can be decomposed by V09.")


def _exact_index_in_daily_weekly_rule(rule: RecurrenceRule, target: date) -> int:
    if rule.frequency == Frequency.DAILY:
        idx = index_for_exact_date(
            rule.start_date,
            rule.interval,
            target,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    else:
        idx = weekly_index_for_exact_date(
            rule.start_date,
            rule.interval,
            target,
            weekdays=rule.weekdays,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    assert idx is not None
    return idx


def prove_daily_weekly_intersection(
    left: RuleSliceSpec,
    right: RuleSliceSpec,
    *,
    window_start: date | None = None,
    window_end: date | None = None,
) -> SymbolicIntersectionResult:
    """Symbolically prove whether two daily/weekly recurrence slices share any
    nominal date using modular arithmetic, GCD, and CRT without enumeration.
    """
    if not isinstance(left, RuleSliceSpec) or not isinstance(right, RuleSliceSpec):
        raise ValueError("left and right must be RuleSliceSpec instances.")

    win_min: int | None = None
    win_max: int | None = None
    if window_start is not None:
        win_min = _validate_calendar_date(window_start, "window_start").toordinal()
    if window_end is not None:
        win_max = _validate_calendar_date(window_end, "window_end").toordinal()
    if win_min is not None and win_max is not None and win_min > win_max:
        raise ValueError("window_start cannot be after window_end.")

    supported = {Frequency.DAILY, Frequency.WEEKLY}
    if left.rule.frequency not in supported or right.rule.frequency not in supported:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.UNSUPPORTED,
            method=ProofMethod.UNSUPPORTED_COMBINATION,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=None,
            reason=(
                "V09 supports only daily/weekly intersections; got "
                f"{left.rule.frequency.value} x {right.rule.frequency.value}."
            ),
        )

    left_aps = decompose_daily_weekly_to_progressions(left)
    right_aps = decompose_daily_weekly_to_progressions(right)
    if not left_aps or not right_aps:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.DISJOINT,
            method=ProofMethod.EMPTY_SLICE,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=0,
            reason="At least one recurrence slice contains zero occurrences.",
        )

    earliest_ord: int | None = None
    latest_ord: int | None = None
    total_count = 0
    saw_beyond_horizon = False
    all_modular_disjoint = True

    for ap1 in left_aps:
        for ap2 in right_aps:
            res = intersect_arithmetic_progressions(
                ap1,
                ap2,
                window_min=win_min,
                window_max=win_max,
            )
            if res.status == IntersectionProofStatus.INTERSECTS:
                assert res.first_match is not None and res.last_match is not None
                all_modular_disjoint = False
                total_count += res.count
                if earliest_ord is None or res.first_match < earliest_ord:
                    earliest_ord = res.first_match
                if latest_ord is None or res.last_match > latest_ord:
                    latest_ord = res.last_match
            elif res.status == IntersectionProofStatus.UNSUPPORTED:
                all_modular_disjoint = False
                saw_beyond_horizon = True
            elif res.method != ProofMethod.MODULAR_PHASE_DISJOINT:
                all_modular_disjoint = False

    if earliest_ord is not None and latest_ord is not None:
        earliest_date = date.fromordinal(earliest_ord)
        latest_date = date.fromordinal(latest_ord)
        earliest_witness = IntersectionWitness(
            nominal_date=earliest_date,
            left_index=_exact_index_in_daily_weekly_rule(left.rule, earliest_date),
            right_index=_exact_index_in_daily_weekly_rule(right.rule, earliest_date),
        )
        latest_witness = IntersectionWitness(
            nominal_date=latest_date,
            left_index=_exact_index_in_daily_weekly_rule(left.rule, latest_date),
            right_index=_exact_index_in_daily_weekly_rule(right.rule, latest_date),
        )
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.INTERSECTS,
            method=ProofMethod.CRT_CONGRUENCE,
            earliest_witness=earliest_witness,
            latest_witness=latest_witness,
            intersection_count=total_count,
            reason=(
                f"Proven intersection via CRT with {total_count} shared date(s); "
                f"earliest witness {earliest_date.isoformat()}."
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
                "Congruent unbounded rules have their earliest mathematical "
                "intersection beyond the representable Gregorian horizon "
                f"({date.max.isoformat()})."
            ),
        )

    if all_modular_disjoint:
        return SymbolicIntersectionResult(
            status=IntersectionProofStatus.DISJOINT,
            method=ProofMethod.MODULAR_PHASE_DISJOINT,
            earliest_witness=None,
            latest_witness=None,
            intersection_count=0,
            reason="Proven disjoint by modular phase incompatibility (GCD check).",
        )

    return SymbolicIntersectionResult(
        status=IntersectionProofStatus.DISJOINT,
        method=ProofMethod.RANGE_DISJOINT,
        earliest_witness=None,
        latest_witness=None,
        intersection_count=0,
        reason="Proven disjoint within the finite slice, rule, or query window bounds.",
    )


def require_proven_intersection(
    result: SymbolicIntersectionResult,
) -> SymbolicIntersectionResult:
    if not isinstance(result, SymbolicIntersectionResult):
        raise ValueError("result must be a SymbolicIntersectionResult.")
    if result.is_unsupported:
        raise UnprovableIntersectionError(result)
    return result
