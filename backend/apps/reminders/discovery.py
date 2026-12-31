"""Bounded authoritative upcoming reminder discovery (Phase 06.5 M03).

Implements `GET /api/v1/reminder-delivery/upcoming/` using:
- Server UTC clock as sole authority (`server_now < trigger_at <= window_end`).
- 5-minute server-controlled discovery horizon (`UPCOMING_HORIZON_SECONDS = 300`).
- Offset-expanded timed candidate search (up to max preset 1440 min = 24h) so
  starts outside the 5-minute window whose reminder offset pulls `trigger_at`
  inside the window are always discovered.
- All-day floating-date candidate search with explicit IANA timezone & approved
  DST semantics (gap -> first valid instant, fold -> earlier fold=0).
- Canonical O(1) rank-select recurrence occurrence resolver (moved-in overrides,
  segment splits, exclusions, inheritance) with ZERO infinite materialization.
- Account-wide consumed claim exclusion (`reminder_delivery_claims`).
- Bounded batch cap (`limit <= 100`) with honest `complete` boolean (never
  silently drops triggers while reporting `complete=True`).
- Read-only: never creates observations, never claims, never returns past/missed
  reminders.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.db import DatabaseError, transaction
from django.utils import timezone as dj_timezone

from apps.accounts.sessions import authorized_session
from apps.categories.models import Category
from apps.reminders.models import (
    TIMED_REMINDER_OFFSET_MINUTES,
    Reminder,
    ReminderDeliveryClaim,
)
from apps.reminders.services import (
    resolve_all_day_trigger_utc,
    resolve_timed_trigger_utc,
)
from apps.reminders.tokens import (
    UPCOMING_HORIZON_SECONDS,
    UPCOMING_MAX_BATCH,
    compute_logical_trigger_digest,
    mint_trigger_ref,
)
from apps.tasks.models import (
    OccurrenceState,
    RecurrenceExclusionRange,
    RecurrenceSegment,
    RecurrenceSegmentSource,
    RecurringSeries,
    Task,
)
from apps.tasks.recurrence.calendar import lower_bound, upper_bound
from apps.tasks.recurrence.resolver import SeriesResolver

MAX_TIMED_OFFSET_DELTA = timedelta(minutes=max(TIMED_REMINDER_OFFSET_MINUTES))
MAX_SLOTS_PER_SEGMENT_DISCOVERY = 32


class DiscoveryUnavailableError(Exception):
    """Raised when authoritative discovery data cannot be read (fail closed)."""


@dataclass(frozen=True, slots=True)
class _DiscoveredCandidate:
    activity_kind: str  # "task" | "occurrence"
    activity_id: UUID
    series_id: UUID | None
    segment_id: UUID | None
    slot_index: int | None
    timing_kind: str  # "timed" | "all_day"
    effective_start_utc: datetime | None
    offset_minutes: int | None
    all_day_date: date | None
    local_reminder_time: time | None
    trigger_at: datetime
    trigger_digest: bytes
    title: str


def _format_utc_z(dt: datetime) -> str:
    return (
        dt.astimezone(dt_timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def _discover_standalone_candidates(
    *,
    user_id: UUID,
    server_now: datetime,
    window_end: datetime,
    timezone_name: str,
    display_tz: ZoneInfo,
) -> list[_DiscoveredCandidate]:
    """Query standalone pending tasks with offset-expanded timed & all-day bounds."""
    candidates: list[_DiscoveredCandidate] = []

    # 1. Timed tasks whose start_at could trigger in (server_now, window_end]
    #    Because offset <= 1440m, start_at must be in (server_now, window_end + 1440m].
    timed_tasks = (
        Task.objects.select_related("reminder_config")
        .filter(
            user_id=user_id,
            status="pending",
            start_at__gt=server_now,
            start_at__lte=window_end + MAX_TIMED_OFFSET_DELTA,
            reminder_config__offset_minutes__isnull=False,
        )
        .order_by("start_at", "id")
    )
    for t in timed_tasks:
        rem = getattr(t, "reminder_config", None)
        if rem is None or rem.offset_minutes is None or t.start_at is None:
            continue
        offset = int(rem.offset_minutes)
        trig_at = resolve_timed_trigger_utc(start_at=t.start_at, offset_minutes=offset)
        if not (server_now < trig_at <= window_end):
            continue
        td = compute_logical_trigger_digest(
            owner_id=user_id,
            activity_kind="task",
            activity_id=t.id,
            timing_kind="timed",
            effective_start_utc=t.start_at,
            offset_minutes=offset,
        )
        candidates.append(
            _DiscoveredCandidate(
                activity_kind="task",
                activity_id=t.id,
                series_id=None,
                segment_id=None,
                slot_index=None,
                timing_kind="timed",
                effective_start_utc=t.start_at,
                offset_minutes=offset,
                all_day_date=None,
                local_reminder_time=None,
                trigger_at=trig_at,
                trigger_digest=td,
                title=t.title,
            )
        )

    # 2. All-day standalone tasks in local date span covering [server_now, window_end]
    local_start_d = server_now.astimezone(display_tz).date() - timedelta(days=1)
    local_end_d = window_end.astimezone(display_tz).date() + timedelta(days=1)
    all_day_tasks = (
        Task.objects.select_related("reminder_config")
        .filter(
            user_id=user_id,
            status="pending",
            all_day_date__gte=local_start_d,
            all_day_date__lte=local_end_d,
            reminder_config__local_reminder_time__isnull=False,
        )
        .order_by("all_day_date", "id")
    )
    for t in all_day_tasks:
        rem = getattr(t, "reminder_config", None)
        if rem is None or rem.local_reminder_time is None or t.all_day_date is None:
            continue
        trig_at = resolve_all_day_trigger_utc(
            floating_date=t.all_day_date,
            local_time=rem.local_reminder_time,
            tz_name=timezone_name,
        )
        if not (server_now < trig_at <= window_end):
            continue
        td = compute_logical_trigger_digest(
            owner_id=user_id,
            activity_kind="task",
            activity_id=t.id,
            timing_kind="all_day",
            all_day_date=t.all_day_date,
            local_reminder_time=rem.local_reminder_time,
        )
        candidates.append(
            _DiscoveredCandidate(
                activity_kind="task",
                activity_id=t.id,
                series_id=None,
                segment_id=None,
                slot_index=None,
                timing_kind="all_day",
                effective_start_utc=None,
                offset_minutes=None,
                all_day_date=t.all_day_date,
                local_reminder_time=rem.local_reminder_time,
                trigger_at=trig_at,
                trigger_digest=td,
                title=t.title,
            )
        )

    return candidates


def _discover_recurring_candidates(
    *,
    user_id: UUID,
    server_now: datetime,
    window_end: datetime,
    timezone_name: str,
    display_tz: ZoneInfo,
) -> list[_DiscoveredCandidate]:
    """Discover upcoming recurring occurrence reminders via canonical O(1) resolver.

    Never materializes occurrence rows and never scans unbounded slots.
    """
    series_list = list(RecurringSeries.objects.filter(user_id=user_id).order_by("id"))
    if not series_list:
        return []

    series_ids = [s.id for s in series_list]
    all_segments = list(
        RecurrenceSegment.objects.filter(user_id=user_id, series_id__in=series_ids)
    )
    if not all_segments:
        return []

    all_sources = list(
        RecurrenceSegmentSource.objects.filter(
            user_id=user_id, series_id__in=series_ids
        )
    )
    all_exclusions = list(
        RecurrenceExclusionRange.objects.filter(
            user_id=user_id, series_id__in=series_ids
        )
    )
    all_states = list(
        OccurrenceState.objects.filter(user_id=user_id, series_id__in=series_ids)
    )

    seg_ids = [s.id for s in all_segments]
    occ_ids = [st.occurrence_id for st in all_states]
    cat_ids = {s.category_id for s in all_segments if s.category_id is not None} | {
        st.override_category_id
        for st in all_states
        if st.override_category_id is not None
    }

    seg_reminders: dict[UUID, Reminder] = {}
    if seg_ids:
        for rem in Reminder.objects.filter(user_id=user_id, segment_id__in=seg_ids):
            if rem.segment_id is not None:
                seg_reminders[rem.segment_id] = rem

    occ_reminders: dict[UUID, Reminder] = {}
    if occ_ids:
        for rem in Reminder.objects.filter(user_id=user_id, occurrence_id__in=occ_ids):
            if rem.occurrence_id is not None:
                occ_reminders[rem.occurrence_id] = rem

    # Fast skip if user has neither segment nor occurrence reminders
    if not seg_reminders and not occ_reminders:
        return []

    categories_by_id: dict[UUID, Category] = {}
    if cat_ids:
        for cat in Category.objects.filter(user_id=user_id, id__in=cat_ids):
            categories_by_id[cat.id] = cat

    segs_by_series: dict[UUID, list[RecurrenceSegment]] = defaultdict(list)
    for seg in all_segments:
        segs_by_series[seg.series_id].append(seg)
    srcs_by_series: dict[UUID, list[RecurrenceSegmentSource]] = defaultdict(list)
    for src in all_sources:
        srcs_by_series[src.series_id].append(src)
    ex_by_series: dict[UUID, list[RecurrenceExclusionRange]] = defaultdict(list)
    for ex in all_exclusions:
        ex_by_series[ex.series_id].append(ex)
    states_by_series: dict[UUID, list[OccurrenceState]] = defaultdict(list)
    for st in all_states:
        states_by_series[st.series_id].append(st)

    # Nominal date bounds safely covering offset expansion (up to 1440m = 1 day)
    # plus ±2 days for extreme timezone offsets (-12..+14) and DST shifts.
    pad_start = max(
        date.min, server_now.astimezone(display_tz).date() - timedelta(days=2)
    )
    pad_end = min(
        date.max,
        (window_end + MAX_TIMED_OFFSET_DELTA).astimezone(display_tz).date()
        + timedelta(days=2),
    )

    candidates: list[_DiscoveredCandidate] = []
    seen_occ_ids: set[UUID] = set()

    def _consider_occ(occ: Any) -> None:
        if occ is None or occ.occurrence_id in seen_occ_ids:
            return
        seen_occ_ids.add(occ.occurrence_id)
        if occ.status != "pending" or occ.effective_reminder_timing is None:
            return
        timing = occ.effective_reminder_timing
        if timing["kind"] == "timed":
            if occ.effective_start_at is None:
                return
            offset = int(timing["offset_minutes"])
            trig_at = resolve_timed_trigger_utc(
                start_at=occ.effective_start_at, offset_minutes=offset
            )
            if not (server_now < trig_at <= window_end):
                return
            td = compute_logical_trigger_digest(
                owner_id=user_id,
                activity_kind="occurrence",
                activity_id=occ.occurrence_id,
                timing_kind="timed",
                effective_start_utc=occ.effective_start_at,
                offset_minutes=offset,
            )
            candidates.append(
                _DiscoveredCandidate(
                    activity_kind="occurrence",
                    activity_id=occ.occurrence_id,
                    series_id=occ.series.id,
                    segment_id=occ.live_segment.id,
                    slot_index=occ.slot_index,
                    timing_kind="timed",
                    effective_start_utc=occ.effective_start_at,
                    offset_minutes=offset,
                    all_day_date=None,
                    local_reminder_time=None,
                    trigger_at=trig_at,
                    trigger_digest=td,
                    title=occ.title,
                )
            )
        elif timing["kind"] == "all_day":
            if occ.effective_all_day_date is None:
                return
            hh, mm = timing["local_time"].split(":")
            lt = time(int(hh), int(mm))
            trig_at = resolve_all_day_trigger_utc(
                floating_date=occ.effective_all_day_date,
                local_time=lt,
                tz_name=timezone_name,
            )
            if not (server_now < trig_at <= window_end):
                return
            td = compute_logical_trigger_digest(
                owner_id=user_id,
                activity_kind="occurrence",
                activity_id=occ.occurrence_id,
                timing_kind="all_day",
                all_day_date=occ.effective_all_day_date,
                local_reminder_time=lt,
            )
            candidates.append(
                _DiscoveredCandidate(
                    activity_kind="occurrence",
                    activity_id=occ.occurrence_id,
                    series_id=occ.series.id,
                    segment_id=occ.live_segment.id,
                    slot_index=occ.slot_index,
                    timing_kind="all_day",
                    effective_start_utc=None,
                    offset_minutes=None,
                    all_day_date=occ.effective_all_day_date,
                    local_reminder_time=lt,
                    trigger_at=trig_at,
                    trigger_digest=td,
                    title=occ.title,
                )
            )

    for series in series_list:
        resolver = SeriesResolver(
            series=series,
            segments=segs_by_series.get(series.id, []),
            sources=srcs_by_series.get(series.id, []),
            exclusions=ex_by_series.get(series.id, []),
            states=states_by_series.get(series.id, []),
            segment_reminders=seg_reminders,
            occurrence_reminders=occ_reminders,
            categories_by_id=categories_by_id,
        )
        # 1. Active persisted overrides (catches moved-in occurrences from any date)
        for st in resolver.states_by_id.values():
            if st.disposition != "active" or st.status != "pending":
                continue
            seg = resolver.segments_by_id.get(st.last_segment_id)
            if seg is None or seg.active_order is None:
                continue
            occ = resolver.resolve_live_slot(
                seg, st.last_slot_index, now=server_now, display_tz=display_tz
            )
            _consider_occ(occ)

        # 2. Bounded nominal slot range via O(1) lower_bound / upper_bound
        for seg in resolver.live_segments:
            rule = resolver.rules_by_segment[seg.id]
            lo_idx = lower_bound(rule, pad_start)
            if lo_idx is None:
                continue
            hi_excl_raw = upper_bound(rule, pad_end)
            hi_excl = rule.last_index + 1 if hi_excl_raw is None else hi_excl_raw
            seg_lo = max(seg.start_index, lo_idx)
            seg_hi_excl = (
                min(seg.end_index_exclusive, hi_excl, rule.last_index + 1)
                if seg.end_index_exclusive is not None
                else min(hi_excl, rule.last_index + 1)
            )
            # Safety cap to prevent pathological per-segment loops
            capped_hi = min(seg_hi_excl, seg_lo + MAX_SLOTS_PER_SEGMENT_DISCOVERY)
            for idx in range(seg_lo, capped_hi):
                occ = resolver.resolve_live_slot(
                    seg, idx, now=server_now, display_tz=display_tz
                )
                _consider_occ(occ)

    return candidates


def discover_upcoming_reminders(
    *,
    session_key: str,
    timezone_name: str,
    display_tz: ZoneInfo,
    limit: int = UPCOMING_MAX_BATCH,
    now_fn: Callable[[], datetime] = dj_timezone.now,
) -> dict[str, Any]:
    """Read-only bounded discovery of strictly future eligible pending reminders."""
    effective_limit = max(1, min(int(limit), UPCOMING_MAX_BATCH))

    try:
        with transaction.atomic():
            with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
                server_now = now_fn().astimezone(dt_timezone.utc)
                window_end = server_now + timedelta(seconds=UPCOMING_HORIZON_SECONDS)

                standalone = _discover_standalone_candidates(
                    user_id=auth_ctx.user_id,
                    server_now=server_now,
                    window_end=window_end,
                    timezone_name=timezone_name,
                    display_tz=display_tz,
                )
                recurring = _discover_recurring_candidates(
                    user_id=auth_ctx.user_id,
                    server_now=server_now,
                    window_end=window_end,
                    timezone_name=timezone_name,
                    display_tz=display_tz,
                )
                all_candidates = standalone + recurring

                # Exclude already-claimed logical entitlements in one batched query
                if all_candidates:
                    digests = [c.trigger_digest for c in all_candidates]
                    claimed_set = set(
                        bytes(d)
                        for d in ReminderDeliveryClaim.objects.filter(
                            owner_id=auth_ctx.user_id,
                            trigger_digest__in=digests,
                        ).values_list("trigger_digest", flat=True)
                    )
                    unclaimed = [
                        c for c in all_candidates if c.trigger_digest not in claimed_set
                    ]
                else:
                    unclaimed = []

                unclaimed.sort(
                    key=lambda c: (c.trigger_at, c.activity_kind, str(c.activity_id))
                )
                complete = len(unclaimed) <= effective_limit
                batch = unclaimed[:effective_limit]

                items: list[dict[str, Any]] = []
                for c in batch:
                    t_ref = mint_trigger_ref(
                        owner_id=auth_ctx.user_id,
                        session_id=auth_ctx.session_id,
                        auth_epoch=auth_ctx.auth_epoch,
                        activity_kind=c.activity_kind,
                        activity_id=c.activity_id,
                        timing_kind=c.timing_kind,
                        trigger_at=c.trigger_at,
                        timezone_name=timezone_name,
                        now=server_now,
                        series_id=c.series_id,
                        segment_id=c.segment_id,
                        slot_index=c.slot_index,
                        effective_start_utc=c.effective_start_utc,
                        offset_minutes=c.offset_minutes,
                        all_day_date=c.all_day_date,
                        local_reminder_time=c.local_reminder_time,
                    )
                    timing_wire = (
                        {"kind": "timed", "offset_minutes": c.offset_minutes}
                        if c.timing_kind == "timed"
                        else {
                            "kind": "all_day",
                            "local_time": c.local_reminder_time.strftime("%H:%M")
                            if c.local_reminder_time
                            else "09:00",
                        }
                    )
                    items.append(
                        {
                            "activity_kind": c.activity_kind,
                            "activity_id": str(c.activity_id),
                            "trigger_at": _format_utc_z(c.trigger_at),
                            "trigger_ref": t_ref,
                            "timing": timing_wire,
                            "title": c.title,
                            "series_id": str(c.series_id) if c.series_id else None,
                        }
                    )

                return {
                    "server_now": _format_utc_z(server_now),
                    "window_end": _format_utc_z(window_end),
                    "timezone": timezone_name,
                    "complete": complete,
                    "items": items,
                }
    except DatabaseError as exc:
        raise DiscoveryUnavailableError(
            "Authoritative reminder discovery is temporarily unavailable."
        ) from exc
