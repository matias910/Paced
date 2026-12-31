"""R05 recurring edit-options, impact plans, signed tokens, and commit parity.

Read-only planning and commit-time lock-held parity verification:
- `evaluate_edit_options`: combined scope intersection (this / following / all).
- `compute_plan`: deterministic impact calculation (affected_slots,
  detached_protected_count, removed_overdue_count, invalidated_future_pending,
  warnings, requires_explicit_confirmation) + fail-closed ambiguity checks.
- Signed opaque HMAC-SHA256 `confirmation_token` binding owner, intent,
  occurrence, normalized request, series version, display timezone, impact
  fingerprint, and 5-minute expiry.
- `verify_plan_parity_under_lock`: recomputes the plan under `recurring_series
  FOR UPDATE` using fresh server UTC and rejects with `PlanStaleError` if any
  material impact drifted.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone as dj_timezone

from apps.accounts.sessions import authorized_session
from apps.tasks.models import RecurrenceSegment, RecurringSeries
from apps.tasks.recurrence.calendar import (
    RecurrenceRuleError,
    index_for_exact_date,
    nominal_date_at,
    resolve_rule,
)
from apps.tasks.recurrence.locators import (
    OccurrenceLocatorError,
    OccurrenceLocatorExpiredError,
    verify_occurrence_ref,
)
from apps.tasks.recurrence.resolver import (
    AmbiguousProvenanceError,
    OccurrenceNotFoundError,
    OccurrenceRefRequiredError,
    OccurrenceRefStaleError,
    ResolvedOccurrence,
    SeriesResolver,
    load_series_resolver,
)
from apps.tasks.recurrence.services import (
    PatternInput,
    RuleInput,
    validate_pattern_and_rule,
)
from apps.tasks.services import (
    TaskValidationError,
    TaskVersionConflictError,
)

DEFAULT_PLAN_TTL = timedelta(minutes=5)
MAX_PLAN_TOKEN_LENGTH = 8192
MAX_HISTORICAL_IMPACT_SCAN = 2000

ALL_SCOPES = ("this", "following", "all")


class PlanError(Exception):
    """Base error for recurrence planning."""


class PlanStaleError(PlanError):
    """Raised when a signed plan token is expired or material impact drifted."""


class SeriesStoppedError(PlanError):
    """Raised under PD-01 Option A when attempting to extend a stopped series."""


@dataclass(frozen=True, slots=True)
class ImpactSummary:
    affected_slots: dict[str, Any]
    detached_protected_count: int
    removed_overdue_count: int
    invalidated_future_pending: dict[str, Any]
    requires_explicit_confirmation: bool
    warnings: tuple[dict[str, str], ...]

    def parity_key(self) -> dict[str, Any]:
        return {
            "affected_slots": self.affected_slots,
            "detached_protected_count": self.detached_protected_count,
            "removed_overdue_count": self.removed_overdue_count,
            "invalidated_future_pending": self.invalidated_future_pending,
            "requires_explicit_confirmation": self.requires_explicit_confirmation,
        }


@dataclass(frozen=True, slots=True)
class VerifiedPlanToken:
    user_id: UUID
    series_id: UUID
    occurrence_id: UUID
    segment_id: UUID
    slot_index: int
    operation: str
    scope: str
    expected_version: int
    display_timezone: str
    normalized_request: dict[str, Any]
    impact_parity: dict[str, Any]
    expires_at: datetime


def _get_plan_key() -> bytes:
    raw = getattr(settings, "PACED_OCCURRENCE_LOCATOR_KEY", "") or ""
    if not raw or len(raw.encode("utf-8")) < 32:
        fallback = getattr(settings, "PACED_IDEMPOTENCY_KEY", "") or ""
        if not fallback or len(fallback.encode("utf-8")) < 32:
            raise PlanStaleError("Plan signing key is not configured.")
        raw = fallback
    return f"paced-plan-v1:{raw}".encode("utf-8")


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(token: str) -> bytes:
    padding = "=" * (-len(token) % 4)
    return base64.urlsafe_b64decode(token + padding)


def mint_plan_token(
    *,
    user_id: UUID,
    series_id: UUID,
    occurrence_id: UUID,
    segment_id: UUID,
    slot_index: int,
    operation: str,
    scope: str,
    expected_version: int,
    display_timezone: str,
    normalized_request: dict[str, Any],
    impact: ImpactSummary,
    now: datetime,
    ttl: timedelta = DEFAULT_PLAN_TTL,
) -> str:
    """Mint an HMAC-SHA256 plan token binding owner, intent, version, and impact."""
    expires_at = now.astimezone(timezone.utc) + ttl
    payload = {
        "v": 1,
        "u": str(user_id),
        "s": str(series_id),
        "o": str(occurrence_id),
        "g": str(segment_id),
        "i": int(slot_index),
        "op": operation,
        "sc": scope,
        "ver": int(expected_version),
        "tz": display_timezone,
        "req": normalized_request,
        "imp": impact.parity_key(),
        "exp": int(expires_at.timestamp()),
    }
    raw_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )
    encoded = _b64u_encode(raw_bytes)
    sig = hmac.new(_get_plan_key(), encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64u_encode(sig)}"


def verify_plan_token(
    token: str,
    *,
    expected_user_id: UUID,
    expected_occurrence_id: UUID,
    expected_operation: str,
    now: datetime,
) -> VerifiedPlanToken:
    """Verify signature, owner, occurrence, operation, and expiry of a plan token."""
    if (
        not isinstance(token, str)
        or not token
        or len(token) > MAX_PLAN_TOKEN_LENGTH
        or "." not in token
    ):
        raise PlanStaleError("Invalid plan confirmation token.")

    parts = token.split(".")
    if len(parts) != 2:
        raise PlanStaleError("Invalid plan confirmation token.")
    encoded_payload, encoded_sig = parts

    try:
        provided_sig = _b64u_decode(encoded_sig)
    except Exception as exc:
        raise PlanStaleError("Invalid plan confirmation token.") from exc

    expected_sig = hmac.new(
        _get_plan_key(), encoded_payload.encode("ascii"), hashlib.sha256
    ).digest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise PlanStaleError("Tampered or invalid plan confirmation token.")

    try:
        data = json.loads(_b64u_decode(encoded_payload).decode("utf-8"))
        if not isinstance(data, dict) or data.get("v") != 1:
            raise PlanStaleError("Unsupported plan token version.")
        user_id = UUID(data["u"])
        series_id = UUID(data["s"])
        occurrence_id = UUID(data["o"])
        segment_id = UUID(data["g"])
        slot_index = int(data["i"])
        operation = str(data["op"])
        scope = str(data["sc"])
        expected_version = int(data["ver"])
        display_timezone = str(data["tz"])
        normalized_request = data["req"]
        impact_parity = data["imp"]
        expires_at = datetime.fromtimestamp(int(data["exp"]), tz=timezone.utc)
        if not isinstance(normalized_request, dict) or not isinstance(
            impact_parity, dict
        ):
            raise PlanStaleError("Malformed plan token payload.")
    except PlanStaleError:
        raise
    except Exception as exc:
        raise PlanStaleError("Malformed plan confirmation token.") from exc

    if user_id != expected_user_id:
        raise OccurrenceNotFoundError("Plan token owner mismatch.")
    if occurrence_id != expected_occurrence_id:
        raise PlanStaleError("Plan token does not match target occurrence.")
    if operation != expected_operation:
        raise PlanStaleError("Plan token does not match target operation.")
    if now.astimezone(timezone.utc) > expires_at:
        raise PlanStaleError("Plan confirmation token has expired.")

    return VerifiedPlanToken(
        user_id=user_id,
        series_id=series_id,
        occurrence_id=occurrence_id,
        segment_id=segment_id,
        slot_index=slot_index,
        operation=operation,
        scope=scope,
        expected_version=expected_version,
        display_timezone=display_timezone,
        normalized_request=normalized_request,
        impact_parity=impact_parity,
        expires_at=expires_at,
    )


def _finite(count: int) -> dict[str, Any]:
    return {"kind": "finite", "count": max(0, int(count))}


def _unbounded() -> dict[str, Any]:
    return {"kind": "unbounded"}


def _segment_slot_count_from(
    resolver: SeriesResolver, seg: RecurrenceSegment, from_index: int
) -> int | None:
    """Return finite slot count from `from_index` to segment end, or None."""
    rule = resolver.rules_by_segment[seg.id]
    if seg.end_index_exclusive is not None:
        hi = min(seg.end_index_exclusive, rule.last_index + 1)
        return max(0, hi - max(from_index, seg.start_index))
    if seg.end_type == "never":
        return None
    hi = rule.last_index + 1
    return max(0, hi - max(from_index, seg.start_index))


def _affected_segments_for_scope(
    resolver: SeriesResolver,
    resolved: ResolvedOccurrence,
    scope: str,
) -> list[tuple[RecurrenceSegment, int]]:
    """Return `(segment, start_idx_inclusive)` pairs affected by `scope`."""
    if scope == "this":
        return [(resolved.live_segment, resolved.slot_index)]
    if scope == "all":
        return [(seg, seg.start_index) for seg in resolver.live_segments]
    # following: selected segment from slot_index + all later live segments
    sel_order = int(resolved.live_segment.active_order or 0)
    out: list[tuple[RecurrenceSegment, int]] = []
    for seg in resolver.live_segments:
        order = int(seg.active_order or 0)
        if order == sel_order:
            out.append((seg, resolved.slot_index))
        elif order > sel_order:
            out.append((seg, seg.start_index))
    return out


def _sum_affected_slots(
    resolver: SeriesResolver,
    seg_starts: list[tuple[RecurrenceSegment, int]],
) -> dict[str, Any]:
    total = 0
    for seg, start_idx in seg_starts:
        cnt = _segment_slot_count_from(resolver, seg, start_idx)
        if cnt is None:
            return _unbounded()
        total += cnt
    return _finite(total)


def compute_edit_options(
    *,
    resolved: ResolvedOccurrence,
    changes: dict[str, Any],
) -> dict[str, Any]:
    """Compute allowed scopes and disabled reasons per V1 intersection rules."""
    disabled: dict[str, str] = {}

    has_rule_patch = "rule_patch" in changes
    has_pattern_patch = "pattern_patch" in changes
    has_schedule = "schedule" in changes

    if has_rule_patch:
        disabled["this"] = (
            "Changing the recurrence rule cannot be applied to a single occurrence."
        )
    elif has_pattern_patch:
        disabled["this"] = (
            "Changing the recurrence pattern cannot be applied to a single occurrence."
        )

    # Calendar date change on a non-first original slot disables 'all'
    date_changed = False
    if has_pattern_patch and "anchor_date" in changes["pattern_patch"]:
        if changes["pattern_patch"]["anchor_date"] != resolved.nominal_date.isoformat():
            date_changed = True
    if has_schedule:
        sched = changes["schedule"]
        if sched.get("kind") == "all_day":
            if (
                resolved.schedule_kind != "all_day"
                or resolved.effective_all_day_date is None
                or sched.get("date") != resolved.effective_all_day_date.isoformat()
            ):
                date_changed = True
        elif sched.get("kind") == "timed":
            if resolved.schedule_kind != "timed":
                date_changed = True

    if date_changed and not resolved.is_first_original_slot:
        disabled["all"] = (
            "Changing the date on a non-first occurrence cannot apply to all tasks."
        )

    # Reminder 'inherit' only makes sense for 'this'
    rem = changes.get("reminder")
    if isinstance(rem, dict) and rem.get("mode") == "inherit":
        disabled["following"] = (
            "Inherit reminder mode applies only to an individual occurrence."
        )
        disabled["all"] = (
            "Inherit reminder mode applies only to an individual occurrence."
        )

    allowed = [sc for sc in ALL_SCOPES if sc not in disabled]
    return {
        "allowed_scopes": allowed,
        "disabled_reasons": disabled,
    }


def build_candidate_pattern_and_rule(
    *,
    segment: RecurrenceSegment,
    resolved: ResolvedOccurrence,
    scope: str,
    pattern_patch: dict[str, Any] | None,
    rule_patch: dict[str, Any] | None,
) -> tuple[PatternInput, RuleInput]:
    """Merge existing segment pattern/rule with optional patches and validate."""
    cur_kind = "timed" if segment.local_start_time is not None else "all_day"
    new_kind = pattern_patch.get("kind", cur_kind) if pattern_patch else cur_kind
    default_anchor = (
        resolved.nominal_date if scope == "following" else segment.anchor_date
    )
    new_anchor = (
        date.fromisoformat(pattern_patch["anchor_date"])
        if (pattern_patch and "anchor_date" in pattern_patch)
        else default_anchor
    )

    if new_kind == "timed":
        if pattern_patch and "local_start_time" in pattern_patch:
            hh, mm = pattern_patch["local_start_time"].split(":")
            new_local_time: time | None = time(int(hh), int(mm))
        else:
            new_local_time = segment.local_start_time
        new_duration = (
            int(pattern_patch["duration_minutes"])
            if (pattern_patch and "duration_minutes" in pattern_patch)
            else segment.duration_minutes
        )
        new_tz = (
            str(pattern_patch["origin_timezone"])
            if (pattern_patch and "origin_timezone" in pattern_patch)
            else segment.origin_timezone
        )
        pattern = PatternInput(
            kind="timed",
            anchor_date=new_anchor,
            local_start_time=new_local_time,
            duration_minutes=new_duration,
            origin_timezone=new_tz,
        )
    else:
        pattern = PatternInput(kind="all_day", anchor_date=new_anchor)

    new_freq = (
        rule_patch.get("frequency", segment.frequency)
        if rule_patch
        else segment.frequency
    )
    new_interval = (
        int(rule_patch.get("interval", segment.interval_step))
        if rule_patch
        else int(segment.interval_step)
    )
    if new_freq == "weekly":
        if rule_patch and "weekdays" in rule_patch:
            new_weekdays: tuple[int, ...] | None = tuple(
                int(d) for d in rule_patch["weekdays"]
            )
        elif segment.weekdays:
            new_weekdays = tuple(int(d) for d in segment.weekdays)
        else:
            new_weekdays = (new_anchor.isoweekday(),)
    else:
        new_weekdays = None

    if rule_patch and "end" in rule_patch:
        end_obj = rule_patch["end"]
        new_end_type = end_obj["kind"]
        new_end_date = (
            date.fromisoformat(end_obj["date"]) if new_end_type == "date" else None
        )
        new_end_count = int(end_obj["count"]) if new_end_type == "count" else None
    else:
        new_end_type = segment.end_type
        new_end_date = segment.end_date
        new_end_count = segment.end_count

    rule = RuleInput(
        frequency=new_freq,
        interval=new_interval,
        weekdays=new_weekdays,
        end_type=new_end_type,
        end_date=new_end_date,
        end_count=new_end_count,
    )
    validate_pattern_and_rule(pattern, rule)
    return pattern, rule


def compute_impact_for_plan(
    *,
    resolver: SeriesResolver,
    resolved: ResolvedOccurrence,
    operation: str,
    scope: str,
    changes: dict[str, Any],
    now: datetime,
    display_tz: ZoneInfo,
) -> ImpactSummary:
    """Deterministic, zero-write impact computation used by BOTH preview & commit."""
    warnings: list[dict[str, str]] = []
    today_local = now.astimezone(display_tz).date()

    if operation == "detach":
        if resolved.effective_reminder_timing is not None:
            warnings.append(
                {
                    "code": "REMINDER_CLEARED_ON_DETACH",
                    "message": (
                        "Moving to Inbox removes the schedule and clears reminders."
                    ),
                }
            )
        return ImpactSummary(
            affected_slots=_finite(1),
            detached_protected_count=0,
            removed_overdue_count=0,
            invalidated_future_pending=_finite(0),
            requires_explicit_confirmation=False,
            warnings=tuple(warnings),
        )

    if operation == "stop_repeating":
        if resolver.series.is_stopped:
            raise SeriesStoppedError("This recurring series has already been stopped.")
        # Subsequent slots strictly AFTER the selected slot
        sel_order = int(resolved.live_segment.active_order or 0)
        subsequent_segs: list[tuple[RecurrenceSegment, int]] = []
        for seg in resolver.live_segments:
            order = int(seg.active_order or 0)
            if order == sel_order:
                subsequent_segs.append((seg, resolved.slot_index + 1))
            elif order > sel_order:
                subsequent_segs.append((seg, seg.start_index))

        affected = _sum_affected_slots(resolver, subsequent_segs)
        detached_completed = 0
        for st in resolver.states_by_id.values():
            if st.disposition != "active" or st.status != "completed":
                continue
            st_seg = resolver.segments_by_id.get(st.last_segment_id)
            if st_seg is None or st_seg.active_order is None:
                continue
            st_order = int(st_seg.active_order)
            if st_order > sel_order or (
                st_order == sel_order and st.last_slot_index > resolved.slot_index
            ):
                detached_completed += 1
        removed_overdue = 0

        for seg, start_idx in subsequent_segs:
            rule = resolver.rules_by_segment[seg.id]
            hi = (
                min(seg.end_index_exclusive, rule.last_index + 1)
                if seg.end_index_exclusive is not None
                else rule.last_index + 1
            )
            scan_limit = min(hi, start_idx + MAX_HISTORICAL_IMPACT_SCAN)
            for idx in range(start_idx, scan_limit):
                occ = resolver.resolve_live_slot(
                    seg, idx, now=now, display_tz=display_tz
                )
                if occ is None:
                    continue
                if occ.status == "completed":
                    continue
                if occ.is_overdue:
                    removed_overdue += 1
                elif (
                    occ.schedule_kind == "all_day"
                    and occ.effective_all_day_date is not None
                    and occ.effective_all_day_date > today_local
                ) or (
                    occ.schedule_kind == "timed"
                    and occ.effective_start_at is not None
                    and occ.effective_start_at > now
                ):
                    break

        warnings.append(
            {
                "code": "STOP_REPEATING_PERMANENT",
                "message": (
                    "Stopping recurrence is permanent (PD-01); this series cannot "
                    "be resumed later."
                ),
            }
        )
        if detached_completed > 0:
            warnings.append(
                {
                    "code": "COMPLETED_OCCURRENCES_DETACHED",
                    "message": (
                        f"{detached_completed} subsequent completed occurrence(s) "
                        "will be preserved as standalone tasks."
                    ),
                }
            )
        if removed_overdue > 0:
            warnings.append(
                {
                    "code": "OVERDUE_OCCURRENCES_REMOVED",
                    "message": (
                        f"{removed_overdue} subsequent overdue occurrence(s) "
                        "will be removed."
                    ),
                }
            )

        return ImpactSummary(
            affected_slots=affected,
            detached_protected_count=detached_completed,
            removed_overdue_count=removed_overdue,
            invalidated_future_pending=affected,
            requires_explicit_confirmation=True,
            warnings=tuple(warnings),
        )

    if operation == "delete":
        seg_starts = _affected_segments_for_scope(resolver, resolved, scope)
        affected = _sum_affected_slots(resolver, seg_starts)
        removed_overdue = 0
        detached_completed = 0
        if scope == "this":
            if resolved.is_overdue:
                removed_overdue = 1
            warnings.append(
                {
                    "code": "DELETE_THIS_OCCURRENCE",
                    "message": "This occurrence will be permanently deleted.",
                }
            )
        else:
            sel_order = int(resolved.live_segment.active_order or 0)
            for st in resolver.states_by_id.values():
                if st.disposition != "active" or st.status != "completed":
                    continue
                st_seg = resolver.segments_by_id.get(st.last_segment_id)
                if st_seg is None or st_seg.active_order is None:
                    continue
                st_order = int(st_seg.active_order)
                if (
                    scope == "all"
                    or st_order > sel_order
                    or (
                        st_order == sel_order
                        and st.last_slot_index >= resolved.slot_index
                    )
                ):
                    detached_completed += 1
            for seg, start_idx in seg_starts:
                rule = resolver.rules_by_segment[seg.id]
                hi = (
                    min(seg.end_index_exclusive, rule.last_index + 1)
                    if seg.end_index_exclusive is not None
                    else rule.last_index + 1
                )
                scan_limit = min(hi, start_idx + MAX_HISTORICAL_IMPACT_SCAN)
                for idx in range(start_idx, scan_limit):
                    occ = resolver.resolve_live_slot(
                        seg, idx, now=now, display_tz=display_tz
                    )
                    if occ is None:
                        continue
                    if occ.is_overdue:
                        removed_overdue += 1
                    elif (
                        occ.schedule_kind == "all_day"
                        and occ.effective_all_day_date is not None
                        and occ.effective_all_day_date > today_local
                    ) or (
                        occ.schedule_kind == "timed"
                        and occ.effective_start_at is not None
                        and occ.effective_start_at > now
                    ):
                        break
            warnings.append(
                {
                    "code": (
                        "DELETE_ALL_SERIES"
                        if scope == "all"
                        else "DELETE_FOLLOWING_OCCURRENCES"
                    ),
                    "message": (
                        "All occurrences in this series will be permanently deleted."
                        if scope == "all"
                        else "This and following occurrences will be deleted."
                    ),
                }
            )
            if detached_completed > 0:
                warnings.append(
                    {
                        "code": "COMPLETED_OCCURRENCES_DETACHED",
                        "message": (
                            f"{detached_completed} completed occurrence(s) will be "
                            "preserved as standalone tasks."
                        ),
                    }
                )

        return ImpactSummary(
            affected_slots=affected,
            detached_protected_count=detached_completed,
            removed_overdue_count=removed_overdue,
            invalidated_future_pending=affected,
            requires_explicit_confirmation=True,
            warnings=tuple(warnings),
        )

    # operation == "edit"
    options = compute_edit_options(resolved=resolved, changes=changes)
    if scope not in options["allowed_scopes"]:
        reason = options["disabled_reasons"].get(
            scope, f"Scope '{scope}' is not allowed for the requested changes."
        )
        raise TaskValidationError("scope", reason)

    if scope == "this":
        return ImpactSummary(
            affected_slots=_finite(1),
            detached_protected_count=0,
            removed_overdue_count=0,
            invalidated_future_pending=_finite(0),
            requires_explicit_confirmation=False,
            warnings=(),
        )

    # Series-level edit (following or all)
    has_rule_patch = "rule_patch" in changes
    has_pattern_patch = "pattern_patch" in changes
    is_structural = bool(
        has_rule_patch
        or (has_pattern_patch and "anchor_date" in changes["pattern_patch"])
    )

    if is_structural and resolver.series.is_stopped:
        raise SeriesStoppedError(
            "A stopped recurring series cannot be extended or structurally changed."
        )

    seg_starts = _affected_segments_for_scope(resolver, resolved, scope)
    affected = _sum_affected_slots(resolver, seg_starts)

    if not is_structural:
        # Non-structural edit (title/description/category/priority/effort/reminder/time)
        if has_pattern_patch:
            build_candidate_pattern_and_rule(
                segment=resolved.live_segment,
                resolved=resolved,
                scope=scope,
                pattern_patch=changes.get("pattern_patch"),
                rule_patch=None,
            )
            has_completed = any(
                st.disposition == "active" and st.status == "completed"
                for st in resolver.states_by_id.values()
            )
            if has_completed:
                warnings.append(
                    {
                        "code": "COMPLETED_SCHEDULE_PROTECTED",
                        "message": (
                            "Completed occurrences keep their historical date and time."
                        ),
                    }
                )
        return ImpactSummary(
            affected_slots=affected,
            detached_protected_count=0,
            removed_overdue_count=0,
            invalidated_future_pending=_finite(0),
            requires_explicit_confirmation=False,
            warnings=tuple(warnings),
        )

    # Structural replacement (following or all): validate rule & fail closed
    new_pattern, new_rule_input = build_candidate_pattern_and_rule(
        segment=resolved.live_segment,
        resolved=resolved,
        scope=scope,
        pattern_patch=changes.get("pattern_patch"),
        rule_patch=changes.get("rule_patch"),
    )
    try:
        new_resolved_rule = resolve_rule(
            frequency=new_rule_input.frequency,
            interval=new_rule_input.interval,
            anchor_date=new_pattern.anchor_date,
            weekdays=new_rule_input.weekdays,
            end_type=new_rule_input.end_type,
            end_date=new_rule_input.end_date,
            end_count=new_rule_input.end_count,
        )
    except RecurrenceRuleError as exc:
        raise TaskValidationError("rule_patch", str(exc)) from exc

    # Fail-closed ambiguity check:
    # 1. If anchor_date shifts onto another existing occurrence in scope,
    #    reject as ambiguous (FR01).
    if new_pattern.anchor_date != resolved.nominal_date:
        anchor_first = new_resolved_rule.first_occurrence_date
        for seg, start_idx in seg_starts:
            old_rule = resolver.rules_by_segment[seg.id]
            colliding_idx = index_for_exact_date(old_rule, anchor_first)
            if (
                colliding_idx is not None
                and colliding_idx >= start_idx
                and (
                    seg.end_index_exclusive is None
                    or colliding_idx < seg.end_index_exclusive
                )
                and not (
                    seg.id == resolved.live_segment.id
                    and colliding_idx == resolved.slot_index
                )
            ):
                raise AmbiguousProvenanceError(
                    "Shifting the anchor onto another surviving occurrence's date "
                    "is ambiguous; narrow scope or choose a different date."
                )

    # 2. If multiple live segments in scope overlap on the same nominal date in the
    #    new rule, fail closed as ambiguous.
    seen_new_dates: set[date] = set()
    detached_protected = 0
    invalidated_finite_pending = 0
    has_unbounded_old = False

    for seg, start_idx in seg_starts:
        old_rule = resolver.rules_by_segment[seg.id]
        if seg.end_index_exclusive is None and seg.end_type == "never":
            has_unbounded_old = True
        hi = (
            min(seg.end_index_exclusive, old_rule.last_index + 1)
            if seg.end_index_exclusive is not None
            else old_rule.last_index + 1
        )
        scan_limit = min(hi, start_idx + MAX_HISTORICAL_IMPACT_SCAN)
        for idx in range(start_idx, scan_limit):
            nom_d = nominal_date_at(old_rule, idx)
            if nom_d is None:
                break
            survives = index_for_exact_date(new_resolved_rule, nom_d) is not None
            if survives:
                if nom_d in seen_new_dates:
                    raise AmbiguousProvenanceError(
                        "Multiple source slices map to the same nominal date in "
                        "the replacement rule."
                    )
                seen_new_dates.add(nom_d)
                continue

            # Slot is removed by structural replacement!
            occ = resolver.resolve_live_slot(seg, idx, now=now, display_tz=display_tz)
            if occ is None:
                continue
            is_active_today = (
                occ.schedule_kind == "all_day"
                and occ.effective_all_day_date == today_local
            ) or (
                occ.schedule_kind == "timed"
                and occ.effective_start_at is not None
                and occ.effective_due_at is not None
                and occ.effective_start_at <= now <= occ.effective_due_at
            )
            if occ.status == "completed" or occ.is_overdue or is_active_today:
                detached_protected += 1
            else:
                invalidated_finite_pending += 1

    invalidated_impact = (
        _unbounded() if has_unbounded_old else _finite(invalidated_finite_pending)
    )
    warnings.append(
        {
            "code": "STRUCTURAL_REPLACEMENT",
            "message": (
                "Changing the recurrence pattern replaces future occurrences in "
                "the selected scope."
            ),
        }
    )
    if detached_protected > 0:
        warnings.append(
            {
                "code": "PROTECTED_OCCURRENCES_DETACHED",
                "message": (
                    f"{detached_protected} completed, overdue, or active occurrence(s) "
                    "will be preserved as standalone tasks."
                ),
            }
        )

    return ImpactSummary(
        affected_slots=affected,
        detached_protected_count=detached_protected,
        removed_overdue_count=0,
        invalidated_future_pending=invalidated_impact,
        requires_explicit_confirmation=True,
        warnings=tuple(warnings),
    )


def get_occurrence_edit_options(
    *,
    session_key: str,
    occurrence_id: UUID,
    occurrence_ref: str | None,
    expected_version: int,
    changes: dict[str, Any],
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = dj_timezone.now,
) -> dict[str, Any]:
    """Read-only `POST /api/v1/occurrences/{id}/edit-options/` (zero writes)."""
    with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
        now = now_fn()
        if not occurrence_ref:
            raise OccurrenceRefRequiredError("occurrence_ref is required.")
        try:
            locator = verify_occurrence_ref(
                occurrence_ref,
                expected_user_id=auth_ctx.user_id,
                expected_occurrence_id=occurrence_id,
                now=now,
            )
        except OccurrenceLocatorExpiredError as exc:
            raise OccurrenceRefStaleError("Occurrence reference has expired.") from exc
        except OccurrenceLocatorError as exc:
            raise OccurrenceNotFoundError("Occurrence not found.") from exc

        resolver = load_series_resolver(
            user_id=auth_ctx.user_id,
            series_id=locator.series_id,
        )
        if int(resolver.series.version) != expected_version:
            raise TaskVersionConflictError(current_version=int(resolver.series.version))
        seg = resolver.segments_by_id.get(locator.segment_id)
        if seg is None or seg.active_order is None:
            raise OccurrenceRefStaleError("Occurrence reference is stale.")
        resolved = resolver.resolve_live_slot(
            seg, locator.slot_index, now=now, display_tz=display_tz
        )
        if resolved is None or resolved.occurrence_id != occurrence_id:
            raise OccurrenceRefStaleError("Occurrence is no longer live.")

        return compute_edit_options(resolved=resolved, changes=changes)


def plan_occurrence_mutation(
    *,
    session_key: str,
    occurrence_id: UUID,
    occurrence_ref: str | None,
    expected_version: int,
    operation: str,
    scope: str,
    changes: dict[str, Any],
    normalized_request: dict[str, Any],
    display_timezone: str,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = dj_timezone.now,
    ttl: timedelta = DEFAULT_PLAN_TTL,
) -> dict[str, Any]:
    """Read-only `POST /api/v1/occurrences/{id}/plan/` (zero writes)."""
    with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
        now = now_fn()
        if not occurrence_ref:
            raise OccurrenceRefRequiredError("occurrence_ref is required.")
        try:
            locator = verify_occurrence_ref(
                occurrence_ref,
                expected_user_id=auth_ctx.user_id,
                expected_occurrence_id=occurrence_id,
                now=now,
            )
        except OccurrenceLocatorExpiredError as exc:
            raise OccurrenceRefStaleError("Occurrence reference has expired.") from exc
        except OccurrenceLocatorError as exc:
            raise OccurrenceNotFoundError("Occurrence not found.") from exc

        resolver = load_series_resolver(
            user_id=auth_ctx.user_id,
            series_id=locator.series_id,
        )
        if int(resolver.series.version) != expected_version:
            raise TaskVersionConflictError(current_version=int(resolver.series.version))
        seg = resolver.segments_by_id.get(locator.segment_id)
        if seg is None or seg.active_order is None:
            raise OccurrenceRefStaleError("Occurrence reference is stale.")
        resolved = resolver.resolve_live_slot(
            seg, locator.slot_index, now=now, display_tz=display_tz
        )
        if resolved is None or resolved.occurrence_id != occurrence_id:
            raise OccurrenceRefStaleError("Occurrence is no longer live.")

        impact = compute_impact_for_plan(
            resolver=resolver,
            resolved=resolved,
            operation=operation,
            scope=scope,
            changes=changes,
            now=now,
            display_tz=display_tz,
        )

        token = mint_plan_token(
            user_id=auth_ctx.user_id,
            series_id=resolver.series.id,
            occurrence_id=resolved.occurrence_id,
            segment_id=resolved.live_segment.id,
            slot_index=resolved.slot_index,
            operation=operation,
            scope=scope,
            expected_version=int(resolver.series.version),
            display_timezone=display_timezone,
            normalized_request=normalized_request,
            impact=impact,
            now=now,
            ttl=ttl,
        )

        return {
            "confirmation_token": token,
            "expected_version": str(resolver.series.version),
            "operation": operation,
            "scope": scope,
            "requires_explicit_confirmation": impact.requires_explicit_confirmation,
            "warnings": list(impact.warnings),
            "affected_slots": impact.affected_slots,
            "detached_protected_count": impact.detached_protected_count,
            "removed_overdue_count": impact.removed_overdue_count,
            "invalidated_future_pending": impact.invalidated_future_pending,
        }


def verify_plan_parity_under_lock(
    *,
    user_id: UUID,
    occurrence_id: UUID,
    occurrence_ref: str | None,
    expected_version: int,
    operation: str,
    confirmation_token: str,
    display_timezone: str,
    display_tz: ZoneInfo,
    now: datetime,
) -> tuple[
    VerifiedPlanToken,
    RecurringSeries,
    SeriesResolver,
    ResolvedOccurrence,
    ImpactSummary,
]:
    """Recompute plan under `recurring_series FOR UPDATE` lock with fresh UTC `now`.

    Enforces:
    1. Valid, unexpired, owner-bound `occurrence_ref` and `confirmation_token`.
    2. `series.version == expected_version == token.expected_version`.
    3. Exact material impact parity between preview time and commit time;
       raises `PlanStaleError` (`409 PLAN_STALE`) on any boundary drift!
    """
    if not occurrence_ref:
        raise OccurrenceRefRequiredError("occurrence_ref is required.")

    token = verify_plan_token(
        confirmation_token,
        expected_user_id=user_id,
        expected_occurrence_id=occurrence_id,
        expected_operation=operation,
        now=now,
    )
    if token.display_timezone != display_timezone:
        raise PlanStaleError(
            "Display timezone changed since plan was generated; generate a fresh plan."
        )

    try:
        locator = verify_occurrence_ref(
            occurrence_ref,
            expected_user_id=user_id,
            expected_occurrence_id=occurrence_id,
            now=now,
        )
    except OccurrenceLocatorExpiredError as exc:
        raise OccurrenceRefStaleError("Occurrence reference has expired.") from exc
    except OccurrenceLocatorError as exc:
        raise OccurrenceNotFoundError("Occurrence not found.") from exc

    if locator.series_id != token.series_id:
        raise PlanStaleError("Occurrence reference does not match plan series.")

    try:
        series = RecurringSeries.objects.select_for_update().get(
            id=locator.series_id,
            user_id=user_id,
        )
    except RecurringSeries.DoesNotExist as exc:
        raise OccurrenceNotFoundError("Series not found.") from exc

    if int(series.version) != expected_version:
        raise TaskVersionConflictError(current_version=int(series.version))
    if int(series.version) != token.expected_version:
        raise PlanStaleError(
            "Series version changed since plan was previewed; generate a fresh plan."
        )

    resolver = load_series_resolver(user_id=user_id, series_id=series.id)
    seg = resolver.segments_by_id.get(locator.segment_id)
    if seg is None or seg.active_order is None:
        raise OccurrenceRefStaleError("Occurrence reference is stale.")
    resolved = resolver.resolve_live_slot(
        seg, locator.slot_index, now=now, display_tz=display_tz
    )
    if resolved is None or resolved.occurrence_id != occurrence_id:
        raise OccurrenceRefStaleError("Occurrence is no longer live.")

    changes = token.normalized_request.get("changes", {})
    recomputed = compute_impact_for_plan(
        resolver=resolver,
        resolved=resolved,
        operation=token.operation,
        scope=token.scope,
        changes=changes,
        now=now,
        display_tz=display_tz,
    )

    if recomputed.parity_key() != token.impact_parity:
        raise PlanStaleError(
            "Previewed impact changed before commit; generate a fresh plan."
        )

    return token, series, resolver, resolved, recomputed
