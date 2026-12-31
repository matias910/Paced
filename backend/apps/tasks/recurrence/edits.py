"""R06 atomic commit engine for scoped recurrence edits and structural transitions.

Commits ONLY server-validated signed edit plans (`POST /occurrences/{id}/edit/`):
- Scope `this`: sparse single-occurrence override + snapshot/reminder sync.
- Scope `following` / `all` non-structural: segment split (copy edge) +
  approved field propagation + conflicting-override clearing on selected slot.
- Scope `following` / `all` structural: lineage transition with `date` /
  `explicit_anchor` provenance edges, surviving state relocation, protected
  completed/overdue/active detachment to standalone `Task`, and invalidated
  future pending cleanup.
- Enforces Rank 1/2/3 idempotency, Rank 4 category lock, Rank 5 series lock,
  and commit-time impact parity (`409 PLAN_STALE` on UTC boundary drift).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, time, timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.db import connection
from django.utils import timezone as dj_timezone

from apps.accounts.sessions import AuthorizedSession
from apps.core.idempotency import (
    IdempotentExecutionOutcome,
    IdempotentMutationResult,
    execute_idempotent_mutation,
)
from apps.reminders.models import Reminder
from apps.tasks.models import (
    OccurrenceState,
    RecurrenceSegment,
    RecurrenceSegmentSource,
    RecurringSeries,
    Task,
)
from apps.tasks.recurrence.calendar import (
    index_for_exact_date,
    nominal_date_at,
    resolve_rule,
)
from apps.tasks.recurrence.plans import (
    MAX_HISTORICAL_IMPACT_SCAN,
    _affected_segments_for_scope,
    build_candidate_pattern_and_rule,
    verify_plan_parity_under_lock,
)
from apps.tasks.recurrence.resolver import (
    ResolvedOccurrence,
    load_series_resolver,
)
from apps.tasks.recurrence.services import _lock_owned_category
from apps.tasks.services import (
    TaskReminderInput,
    validate_schedule_reminder_compatibility,
)


def _parse_iso_utc(raw: str) -> datetime:
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text).astimezone(timezone.utc)


def _reminder_input_from_dict(raw: dict[str, Any]) -> TaskReminderInput:
    mode = raw.get("mode", "off")
    if mode != "custom":
        return TaskReminderInput(mode="off")
    timing = raw["timing"]
    if timing["kind"] == "timed":
        return TaskReminderInput(
            mode="custom",
            timing_kind="timed",
            offset_minutes=int(timing["offset_minutes"]),
        )
    hh, mm = timing["local_time"].split(":")
    return TaskReminderInput(
        mode="custom",
        timing_kind="all_day",
        local_time=time(int(hh), int(mm)),
    )


def _renumber_live_segments(series_id: UUID, ordered_live_ids: list[UUID]) -> None:
    """Atomically renumber `active_order` 0..N-1 safely."""
    if not ordered_live_ids:
        return
    with connection.cursor() as cur:
        # Phase 1: move live segments to temporary high orders to avoid collision
        for offset, seg_id in enumerate(ordered_live_ids, start=100000):
            cur.execute(
                """
                UPDATE recurrence_segments
                SET active_order = %s
                WHERE id = %s AND series_id = %s
                """,
                (offset, seg_id, series_id),
            )
        # Phase 2: assign canonical 0..N-1
        for final_order, seg_id in enumerate(ordered_live_ids):
            cur.execute(
                """
                UPDATE recurrence_segments
                SET active_order = %s
                WHERE id = %s AND series_id = %s
                """,
                (final_order, seg_id, series_id),
            )


def _clone_segment_reminder(
    *,
    user_id: UUID,
    source_segment_id: UUID,
    target_segment: RecurrenceSegment,
) -> None:
    src_rem = Reminder.objects.filter(
        user_id=user_id, segment_id=source_segment_id
    ).first()
    if src_rem is None:
        return
    Reminder.objects.create(
        user_id=user_id,
        segment=target_segment,
        offset_minutes=src_rem.offset_minutes,
        local_reminder_time=src_rem.local_reminder_time,
    )


def _split_segment_at_index(
    *,
    user_id: UUID,
    series: RecurringSeries,
    seg: RecurrenceSegment,
    split_index: int,
    live_ids_before: list[UUID],
) -> tuple[RecurrenceSegment, RecurrenceSegment, list[UUID]]:
    """Retire `seg` and split at `split_index` into earlier and later slices."""
    old_order_pos = live_ids_before.index(seg.id)

    # Retire old segment first so live_order partial unique is freed
    seg.active_order = None
    seg.save(update_fields=["active_order", "updated_at"])

    common = {
        "user_id": user_id,
        "series": series,
        "title": seg.title,
        "description": seg.description,
        "category_id": seg.category_id,
        "priority": seg.priority,
        "effort": seg.effort,
        "frequency": seg.frequency,
        "interval_step": seg.interval_step,
        "anchor_date": seg.anchor_date,
        "first_occurrence_date": seg.first_occurrence_date,
        "weekdays": list(seg.weekdays) if seg.weekdays is not None else None,
        "end_type": seg.end_type,
        "end_date": seg.end_date,
        "end_count": seg.end_count,
        "local_start_time": seg.local_start_time,
        "duration_minutes": seg.duration_minutes,
        "origin_timezone": seg.origin_timezone,
    }

    earlier = RecurrenceSegment.objects.create(
        active_order=None,
        start_index=seg.start_index,
        end_index_exclusive=split_index,
        **common,
    )
    later = RecurrenceSegment.objects.create(
        active_order=None,
        start_index=split_index,
        end_index_exclusive=seg.end_index_exclusive,
        **common,
    )

    # Immutable copy provenance edges
    RecurrenceSegmentSource.objects.create(
        user_id=user_id,
        series=series,
        target_segment=earlier,
        source_segment=seg,
        source_order=0,
        source_start_index=seg.start_index,
        source_end_index_exclusive=split_index,
        target_start_index=seg.start_index,
        target_end_index_exclusive=split_index,
        match_mode="copy",
    )
    RecurrenceSegmentSource.objects.create(
        user_id=user_id,
        series=series,
        target_segment=later,
        source_segment=seg,
        source_order=0,
        source_start_index=split_index,
        source_end_index_exclusive=seg.end_index_exclusive,
        target_start_index=split_index,
        target_end_index_exclusive=seg.end_index_exclusive,
        match_mode="copy",
    )

    # Clone default reminder to both halves, remove retired segment reminder
    _clone_segment_reminder(
        user_id=user_id, source_segment_id=seg.id, target_segment=earlier
    )
    _clone_segment_reminder(
        user_id=user_id, source_segment_id=seg.id, target_segment=later
    )
    Reminder.objects.filter(user_id=user_id, segment_id=seg.id).delete()

    # Reassign persisted OccurrenceState rows to the new live halves
    OccurrenceState.objects.filter(
        user_id=user_id,
        series=series,
        last_segment_id=seg.id,
        last_slot_index__lt=split_index,
    ).update(last_segment=earlier)
    OccurrenceState.objects.filter(
        user_id=user_id,
        series=series,
        last_segment_id=seg.id,
        last_slot_index__gte=split_index,
    ).update(last_segment=later)

    new_live_ids = (
        live_ids_before[:old_order_pos]
        + [earlier.id, later.id]
        + live_ids_before[old_order_pos + 1 :]
    )
    _renumber_live_segments(series.id, new_live_ids)
    earlier.refresh_from_db()
    later.refresh_from_db()
    return earlier, later, new_live_ids


def _apply_this_scope_edit(
    *,
    user_id: UUID,
    series: RecurringSeries,
    resolved: ResolvedOccurrence,
    changes: dict[str, Any],
    now: datetime,
) -> bool:
    """Apply single-occurrence overrides. Returns True if reminder/schedule changed."""
    seg = resolved.live_segment
    state = resolved.state
    if state is None:
        state = OccurrenceState(
            occurrence_id=resolved.occurrence_id,
            user_id=user_id,
            series=series,
            origin_segment_id=resolved.origin_segment_id,
            original_slot_date=resolved.original_slot_date,
            last_segment=seg,
            last_slot_index=resolved.slot_index,
            disposition="active",
            status="pending",
            completed_at=None,
            override_mask=[],
            reminder_mode="inherit",
            version=1,
        )
        is_new = True
    else:
        is_new = False

    mask = list(state.override_mask)
    semantic_bumped = False

    if "title" in changes:
        if "title" not in mask:
            mask.append("title")
        state.override_title = changes["title"]

    if "description" in changes:
        if "description" not in mask:
            mask.append("description")
        state.override_description = changes["description"]

    if "category_id" in changes:
        if "category" not in mask:
            mask.append("category")
        raw_cat = changes["category_id"]
        state.override_category_id = UUID(raw_cat) if raw_cat is not None else None

    if "priority" in changes:
        if "priority" not in mask:
            mask.append("priority")
        state.override_priority = changes["priority"]

    if "effort" in changes:
        if "effort" not in mask:
            mask.append("effort")
        state.override_effort = changes["effort"]

    effective_sched_kind = resolved.schedule_kind
    if "schedule" in changes:
        sched = changes["schedule"]
        if sched["kind"] == "all_day":
            effective_sched_kind = "all_day"
            d = date.fromisoformat(sched["date"])
            if (
                resolved.schedule_kind != "all_day"
                or resolved.effective_all_day_date != d
            ):
                semantic_bumped = True
            if "schedule" not in mask:
                mask.append("schedule")
            state.override_all_day_date = d
            state.override_start_at = None
            state.override_due_at = None
            if state.status == "completed":
                state.snapshot_all_day_date = d
                state.snapshot_start_at = None
                state.snapshot_due_at = None
        else:
            effective_sched_kind = "timed"
            s_dt = _parse_iso_utc(sched["start_at"])
            e_dt = _parse_iso_utc(sched["due_at"])
            if (
                resolved.schedule_kind != "timed"
                or resolved.effective_start_at != s_dt
                or resolved.effective_due_at != e_dt
            ):
                semantic_bumped = True
            if "schedule" not in mask:
                mask.append("schedule")
            state.override_start_at = s_dt
            state.override_due_at = e_dt
            state.override_all_day_date = None
            if state.status == "completed":
                state.snapshot_start_at = s_dt
                state.snapshot_due_at = e_dt
                state.snapshot_all_day_date = None

    state.override_mask = mask

    if "reminder" in changes:
        rem = changes["reminder"]
        mode = rem["mode"]
        if mode == "custom":
            rem_input = _reminder_input_from_dict(rem)
            validate_schedule_reminder_compatibility(
                schedule_kind=effective_sched_kind, reminder=rem_input
            )
            prev_rem_timing = resolved.effective_reminder_timing
            new_rem_timing = (
                {"kind": "timed", "offset_minutes": rem_input.offset_minutes}
                if rem_input.timing_kind == "timed"
                else {
                    "kind": "all_day",
                    "local_time": rem_input.local_time.strftime("%H:%M"),
                }
            )
            if resolved.reminder_mode != "custom" or prev_rem_timing != new_rem_timing:
                semantic_bumped = True
            state.reminder_mode = "custom"
        else:
            if resolved.reminder_mode != mode:
                semantic_bumped = True
            state.reminder_mode = mode
    elif "schedule" in changes and state.reminder_mode == "custom":
        # Verify existing custom reminder remains compatible with new schedule kind
        existing_occ_rem = Reminder.objects.filter(
            user_id=user_id, occurrence_id=state.occurrence_id
        ).first()
        if existing_occ_rem is not None:
            existing_kind = (
                "timed" if existing_occ_rem.offset_minutes is not None else "all_day"
            )
            if existing_kind != effective_sched_kind:
                validate_schedule_reminder_compatibility(
                    schedule_kind=effective_sched_kind,
                    reminder=TaskReminderInput(
                        mode="custom",
                        timing_kind=existing_kind,
                        offset_minutes=existing_occ_rem.offset_minutes,
                        local_time=existing_occ_rem.local_reminder_time,
                    ),
                )

    if not is_new:
        state.version = int(state.version) + 1
        state.updated_at = now
    state.save()

    if "reminder" in changes:
        rem = changes["reminder"]
        Reminder.objects.filter(
            user_id=user_id, occurrence_id=state.occurrence_id
        ).delete()
        if rem["mode"] == "custom":
            rem_input = _reminder_input_from_dict(rem)
            Reminder.objects.create(
                user_id=user_id,
                occurrence=state,
                offset_minutes=(
                    rem_input.offset_minutes
                    if rem_input.timing_kind == "timed"
                    else None
                ),
                local_reminder_time=(
                    rem_input.local_time if rem_input.timing_kind == "all_day" else None
                ),
            )

    return semantic_bumped


def _apply_defaults_to_segment(
    *,
    user_id: UUID,
    seg: RecurrenceSegment,
    changes: dict[str, Any],
    now: datetime,
) -> bool:
    """Apply explicitly changed non-structural defaults to a live segment."""
    semantic_bumped = False
    update_fields: list[str] = ["updated_at"]

    if "title" in changes:
        seg.title = changes["title"]
        update_fields.append("title")
    if "description" in changes:
        seg.description = changes["description"]
        update_fields.append("description")
    if "category_id" in changes:
        raw_cat = changes["category_id"]
        seg.category_id = UUID(raw_cat) if raw_cat is not None else None
        update_fields.append("category_id")
    if "priority" in changes:
        seg.priority = changes["priority"]
        update_fields.append("priority")
    if "effort" in changes:
        seg.effort = changes["effort"]
        update_fields.append("effort")

    if "pattern_patch" in changes:
        pp = changes["pattern_patch"]
        semantic_bumped = True
        cur_kind = "timed" if seg.local_start_time is not None else "all_day"
        next_kind = pp.get("kind", cur_kind)
        if next_kind == "all_day":
            seg.local_start_time = None
            seg.duration_minutes = None
            seg.origin_timezone = None
        else:
            if "local_start_time" in pp:
                hh, mm = pp["local_start_time"].split(":")
                seg.local_start_time = time(int(hh), int(mm))
            if "duration_minutes" in pp:
                seg.duration_minutes = int(pp["duration_minutes"])
            if "origin_timezone" in pp:
                seg.origin_timezone = pp["origin_timezone"]
        update_fields.extend(
            ["local_start_time", "duration_minutes", "origin_timezone"]
        )

    seg.updated_at = now
    seg.save(update_fields=list(dict.fromkeys(update_fields)))

    if "reminder" in changes:
        rem = changes["reminder"]
        existing_seg_rem = Reminder.objects.filter(
            user_id=user_id, segment_id=seg.id
        ).first()
        if rem["mode"] == "custom":
            sched_kind = "timed" if seg.local_start_time is not None else "all_day"
            rem_input = _reminder_input_from_dict(rem)
            validate_schedule_reminder_compatibility(
                schedule_kind=sched_kind, reminder=rem_input
            )
            new_offset = (
                rem_input.offset_minutes if rem_input.timing_kind == "timed" else None
            )
            new_local = (
                rem_input.local_time if rem_input.timing_kind == "all_day" else None
            )
            if (
                existing_seg_rem is None
                or existing_seg_rem.offset_minutes != new_offset
                or existing_seg_rem.local_reminder_time != new_local
            ):
                semantic_bumped = True
            Reminder.objects.filter(user_id=user_id, segment_id=seg.id).delete()
            Reminder.objects.create(
                user_id=user_id,
                segment=seg,
                offset_minutes=new_offset,
                local_reminder_time=new_local,
            )
        else:
            if existing_seg_rem is not None:
                semantic_bumped = True
                existing_seg_rem.delete()
    elif "pattern_patch" in changes:
        # Reconcile any existing segment reminder if schedule kind switched
        sched_kind = "timed" if seg.local_start_time is not None else "all_day"
        existing_seg_rem = Reminder.objects.filter(
            user_id=user_id, segment_id=seg.id
        ).first()
        if existing_seg_rem is not None:
            rem_kind = (
                "timed" if existing_seg_rem.offset_minutes is not None else "all_day"
            )
            if rem_kind != sched_kind:
                existing_seg_rem.delete()
                semantic_bumped = True
    return semantic_bumped


def _clear_conflicting_overrides_on_selected(
    *,
    user_id: UUID,
    state: OccurrenceState | None,
    changes: dict[str, Any],
    now: datetime,
) -> None:
    """Clear conflicting overrides on selected slot for series-scope edits."""
    if state is None or state.disposition != "active":
        return
    mask = list(state.override_mask)
    changed = False

    if "title" in changes and "title" in mask:
        mask.remove("title")
        state.override_title = None
        changed = True
    if "description" in changes and "description" in mask:
        mask.remove("description")
        state.override_description = None
        changed = True
    if "category_id" in changes and "category" in mask:
        mask.remove("category")
        state.override_category_id = None
        changed = True
    if "priority" in changes and "priority" in mask:
        mask.remove("priority")
        state.override_priority = None
        changed = True
    if "effort" in changes and "effort" in mask:
        mask.remove("effort")
        state.override_effort = None
        changed = True
    if (
        "pattern_patch" in changes
        and "schedule" in mask
        and state.status != "completed"
    ):
        mask.remove("schedule")
        state.override_start_at = None
        state.override_due_at = None
        state.override_all_day_date = None
        changed = True
    if "reminder" in changes and state.reminder_mode != "inherit":
        state.reminder_mode = "inherit"
        Reminder.objects.filter(
            user_id=user_id, occurrence_id=state.occurrence_id
        ).delete()
        changed = True

    if changed:
        state.override_mask = mask
        state.version = int(state.version) + 1
        state.updated_at = now
        state.save()


def _detach_protected_occurrence(
    *,
    user_id: UUID,
    series: RecurringSeries,
    occ: ResolvedOccurrence,
    now: datetime,
) -> Task:
    """Preserve a removed completed/overdue/active occurrence as a standalone Task."""
    detached_task = Task.objects.create(
        user_id=user_id,
        category_id=occ.category.id if occ.category else None,
        title=occ.title,
        description=occ.description,
        priority=occ.priority,
        effort=occ.effort,
        status=occ.status,
        completed_at=occ.completed_at,
        start_at=occ.effective_start_at if occ.schedule_kind == "timed" else None,
        due_at=occ.effective_due_at if occ.schedule_kind == "timed" else None,
        all_day_date=(
            occ.effective_all_day_date if occ.schedule_kind == "all_day" else None
        ),
        detached_from_occurrence_id=occ.occurrence_id,
        version=1,
    )

    # Clear active payload and mark detached suppression marker on original slot
    Reminder.objects.filter(user_id=user_id, occurrence_id=occ.occurrence_id).delete()
    if occ.state is not None:
        st = occ.state
        st.disposition = "detached"
        st.status = None
        st.completed_at = None
        st.snapshot_start_at = None
        st.snapshot_due_at = None
        st.snapshot_all_day_date = None
        st.override_mask = []
        st.override_title = None
        st.override_description = None
        st.override_category_id = None
        st.override_priority = None
        st.override_effort = None
        st.override_start_at = None
        st.override_due_at = None
        st.override_all_day_date = None
        st.reminder_mode = None
        st.version = int(st.version) + 1
        st.updated_at = now
        st.save()
    else:
        OccurrenceState.objects.create(
            occurrence_id=occ.occurrence_id,
            user_id=user_id,
            series=series,
            origin_segment_id=occ.origin_segment_id,
            original_slot_date=occ.original_slot_date,
            last_segment=occ.live_segment,
            last_slot_index=occ.slot_index,
            disposition="detached",
            status=None,
            completed_at=None,
            override_mask=[],
            reminder_mode=None,
            version=1,
        )
    return detached_task


def commit_occurrence_edit(
    *,
    session_key: str,
    occurrence_id: UUID,
    occurrence_ref: str | None,
    expected_version: int,
    idempotency_key: str,
    confirmation_token: str,
    display_timezone: str,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = dj_timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> IdempotentExecutionOutcome:
    """Atomically commit a server-validated edit plan."""

    def _mutate(auth_ctx: AuthorizedSession) -> IdempotentMutationResult:
        now = now_fn()
        token, series, resolver, resolved, _ = verify_plan_parity_under_lock(
            user_id=auth_ctx.user_id,
            occurrence_id=occurrence_id,
            occurrence_ref=occurrence_ref,
            expected_version=expected_version,
            operation="edit",
            confirmation_token=confirmation_token,
            display_timezone=display_timezone,
            display_tz=display_tz,
            now=now,
        )

        scope = token.scope
        changes: dict[str, Any] = token.normalized_request.get("changes", {})

        # Lock target category at Rank 4 if a non-null category_id is being assigned
        if "category_id" in changes and changes["category_id"] is not None:
            _lock_owned_category(
                user_id=auth_ctx.user_id,
                category_id=UUID(changes["category_id"]),
            )

        target_segment_id = resolved.live_segment.id
        target_slot_index = resolved.slot_index
        semantic_bumped = False

        if scope == "this":
            semantic_bumped = _apply_this_scope_edit(
                user_id=auth_ctx.user_id,
                series=series,
                resolved=resolved,
                changes=changes,
                now=now,
            )
        else:
            has_rule_patch = "rule_patch" in changes
            has_pattern_patch = "pattern_patch" in changes
            is_structural = bool(
                has_rule_patch
                or (has_pattern_patch and "anchor_date" in changes["pattern_patch"])
            )
            live_ids = [s.id for s in resolver.live_segments]

            if not is_structural:
                # Non-structural series-level edit
                if (
                    scope == "following"
                    and resolved.slot_index > resolved.live_segment.start_index
                ):
                    _, later_seg, live_ids = _split_segment_at_index(
                        user_id=auth_ctx.user_id,
                        series=series,
                        seg=resolved.live_segment,
                        split_index=resolved.slot_index,
                        live_ids_before=live_ids,
                    )
                    target_segment_id = later_seg.id
                    affected_ids = live_ids[live_ids.index(later_seg.id) :]
                elif scope == "following":
                    affected_ids = live_ids[live_ids.index(resolved.live_segment.id) :]
                else:
                    affected_ids = live_ids

                for seg_id in affected_ids:
                    seg_obj = RecurrenceSegment.objects.get(
                        id=seg_id, user_id=auth_ctx.user_id
                    )
                    if _apply_defaults_to_segment(
                        user_id=auth_ctx.user_id,
                        seg=seg_obj,
                        changes=changes,
                        now=now,
                    ):
                        semantic_bumped = True

                refreshed_state = OccurrenceState.objects.filter(
                    user_id=auth_ctx.user_id,
                    occurrence_id=resolved.occurrence_id,
                ).first()
                _clear_conflicting_overrides_on_selected(
                    user_id=auth_ctx.user_id,
                    state=refreshed_state,
                    changes=changes,
                    now=now,
                )
            else:
                # Structural replacement (following or all)
                semantic_bumped = True
                today_local = now.astimezone(display_tz).date()
                seg_starts = _affected_segments_for_scope(resolver, resolved, scope)

                new_pattern, new_rule_input = build_candidate_pattern_and_rule(
                    segment=resolved.live_segment,
                    resolved=resolved,
                    scope=scope,
                    pattern_patch=changes.get("pattern_patch"),
                    rule_patch=changes.get("rule_patch"),
                )
                new_resolved_rule = resolve_rule(
                    frequency=new_rule_input.frequency,
                    interval=new_rule_input.interval,
                    anchor_date=new_pattern.anchor_date,
                    weekdays=new_rule_input.weekdays,
                    end_type=new_rule_input.end_type,
                    end_date=new_rule_input.end_date,
                    end_count=new_rule_input.end_count,
                )

                # Step 1: Find removed protected slots & surviving relocations
                surviving_relocations: list[tuple[OccurrenceState, int]] = []
                invalidated_pending_ids: list[UUID] = []
                anchor_shifted = new_pattern.anchor_date != resolved.nominal_date

                for seg, start_idx in seg_starts:
                    old_rule = resolver.rules_by_segment[seg.id]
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
                        if (
                            anchor_shifted
                            and seg.id == resolved.live_segment.id
                            and idx == resolved.slot_index
                        ):
                            new_idx: int | None = 0
                        else:
                            new_idx = index_for_exact_date(new_resolved_rule, nom_d)

                        trace = resolver.resolve_provenance(seg.id, idx)
                        st = resolver.states_by_id.get(trace.occurrence_id)

                        if new_idx is not None:
                            if st is not None:
                                surviving_relocations.append((st, new_idx))
                            continue

                        # Removed slot!
                        occ = resolver.resolve_live_slot(
                            seg, idx, now=now, display_tz=display_tz
                        )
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
                        if (
                            occ.status == "completed"
                            or occ.is_overdue
                            or is_active_today
                        ):
                            _detach_protected_occurrence(
                                user_id=auth_ctx.user_id,
                                series=series,
                                occ=occ,
                                now=now,
                            )
                        elif st is not None and st.disposition == "active":
                            invalidated_pending_ids.append(st.occurrence_id)

                if invalidated_pending_ids:
                    Reminder.objects.filter(
                        user_id=auth_ctx.user_id,
                        occurrence_id__in=invalidated_pending_ids,
                    ).delete()
                    OccurrenceState.objects.filter(
                        user_id=auth_ctx.user_id,
                        occurrence_id__in=invalidated_pending_ids,
                    ).delete()

                # Step 2: Keep prefix slice if scope == 'following' mid-segment
                kept_prefix_ids: list[UUID] = []
                if scope == "following":
                    sel_pos = live_ids.index(resolved.live_segment.id)
                    kept_prefix_ids = list(live_ids[:sel_pos])
                    if resolved.slot_index > resolved.live_segment.start_index:
                        earlier, later, live_ids = _split_segment_at_index(
                            user_id=auth_ctx.user_id,
                            series=series,
                            seg=resolved.live_segment,
                            split_index=resolved.slot_index,
                            live_ids_before=live_ids,
                        )
                        kept_prefix_ids.append(earlier.id)
                        replaced_sources: list[
                            tuple[RecurrenceSegment, int, int | None]
                        ] = [(later, later.start_index, later.end_index_exclusive)]
                        for later_id in live_ids[live_ids.index(later.id) + 1 :]:
                            s_obj = RecurrenceSegment.objects.get(id=later_id)
                            replaced_sources.append(
                                (s_obj, s_obj.start_index, s_obj.end_index_exclusive)
                            )
                    else:
                        replaced_sources = [
                            (seg, start_idx, seg.end_index_exclusive)
                            for seg, start_idx in seg_starts
                        ]
                else:
                    replaced_sources = [
                        (seg, seg.start_index, seg.end_index_exclusive)
                        for seg, _ in seg_starts
                    ]

                # Retire all replaced live segments & remove their segment reminders
                replaced_ids = [s.id for s, _, _ in replaced_sources]
                RecurrenceSegment.objects.filter(
                    user_id=auth_ctx.user_id, id__in=replaced_ids
                ).update(active_order=None, updated_at=now)
                old_seg_rem = Reminder.objects.filter(
                    user_id=auth_ctx.user_id, segment_id=replaced_sources[0][0].id
                ).first()
                preserved_rem_offset = (
                    old_seg_rem.offset_minutes if old_seg_rem else None
                )
                preserved_rem_time = (
                    old_seg_rem.local_reminder_time if old_seg_rem else None
                )
                Reminder.objects.filter(
                    user_id=auth_ctx.user_id, segment_id__in=replaced_ids
                ).delete()

                # Create successor live segment
                base_seg = resolved.live_segment
                successor = RecurrenceSegment.objects.create(
                    user_id=auth_ctx.user_id,
                    series=series,
                    active_order=None,
                    title=changes.get("title", base_seg.title),
                    description=(
                        changes["description"]
                        if "description" in changes
                        else base_seg.description
                    ),
                    category_id=(
                        (
                            UUID(changes["category_id"])
                            if changes["category_id"] is not None
                            else None
                        )
                        if "category_id" in changes
                        else base_seg.category_id
                    ),
                    priority=(
                        changes["priority"]
                        if "priority" in changes
                        else base_seg.priority
                    ),
                    effort=(
                        changes["effort"] if "effort" in changes else base_seg.effort
                    ),
                    frequency=new_resolved_rule.frequency,
                    interval_step=new_resolved_rule.interval,
                    anchor_date=new_resolved_rule.anchor_date,
                    first_occurrence_date=new_resolved_rule.first_occurrence_date,
                    weekdays=(
                        list(new_resolved_rule.weekdays)
                        if new_resolved_rule.weekdays is not None
                        else None
                    ),
                    end_type=new_resolved_rule.end_type,
                    end_date=new_resolved_rule.end_date,
                    end_count=new_resolved_rule.end_count,
                    start_index=0,
                    end_index_exclusive=None,
                    local_start_time=(
                        new_pattern.local_start_time
                        if new_pattern.kind == "timed"
                        else None
                    ),
                    duration_minutes=(
                        new_pattern.duration_minutes
                        if new_pattern.kind == "timed"
                        else None
                    ),
                    origin_timezone=(
                        new_pattern.origin_timezone
                        if new_pattern.kind == "timed"
                        else None
                    ),
                )

                # Create provenance edges on successor
                edge_order = 0
                if anchor_shifted:
                    RecurrenceSegmentSource.objects.create(
                        user_id=auth_ctx.user_id,
                        series=series,
                        target_segment=successor,
                        source_segment=replaced_sources[0][0],
                        source_order=edge_order,
                        source_start_index=replaced_sources[0][1],
                        source_end_index_exclusive=replaced_sources[0][1] + 1,
                        target_start_index=0,
                        target_end_index_exclusive=1,
                        match_mode="explicit_anchor",
                    )
                    edge_order += 1

                for src_seg, src_start, src_end in replaced_sources:
                    RecurrenceSegmentSource.objects.create(
                        user_id=auth_ctx.user_id,
                        series=series,
                        target_segment=successor,
                        source_segment=src_seg,
                        source_order=edge_order,
                        source_start_index=src_start,
                        source_end_index_exclusive=src_end,
                        target_start_index=0,
                        target_end_index_exclusive=None,
                        match_mode="date",
                    )
                    edge_order += 1

                # Configure successor reminder
                if "reminder" in changes:
                    rem = changes["reminder"]
                    if rem["mode"] == "custom":
                        rem_input = _reminder_input_from_dict(rem)
                        validate_schedule_reminder_compatibility(
                            schedule_kind=new_pattern.kind, reminder=rem_input
                        )
                        Reminder.objects.create(
                            user_id=auth_ctx.user_id,
                            segment=successor,
                            offset_minutes=(
                                rem_input.offset_minutes
                                if rem_input.timing_kind == "timed"
                                else None
                            ),
                            local_reminder_time=(
                                rem_input.local_time
                                if rem_input.timing_kind == "all_day"
                                else None
                            ),
                        )
                elif (
                    new_pattern.kind == "timed" and preserved_rem_offset is not None
                ) or (new_pattern.kind == "all_day" and preserved_rem_time is not None):
                    Reminder.objects.create(
                        user_id=auth_ctx.user_id,
                        segment=successor,
                        offset_minutes=(
                            preserved_rem_offset
                            if new_pattern.kind == "timed"
                            else None
                        ),
                        local_reminder_time=(
                            preserved_rem_time
                            if new_pattern.kind == "all_day"
                            else None
                        ),
                    )

                # Relocate surviving states onto successor
                for st, new_idx in surviving_relocations:
                    OccurrenceState.objects.filter(
                        user_id=auth_ctx.user_id, occurrence_id=st.occurrence_id
                    ).update(
                        last_segment=successor,
                        last_slot_index=new_idx,
                        updated_at=now,
                    )

                _renumber_live_segments(series.id, kept_prefix_ids + [successor.id])
                target_segment_id = successor.id
                if anchor_shifted:
                    target_slot_index = 0
                else:
                    matched_idx = index_for_exact_date(
                        new_resolved_rule, resolved.nominal_date
                    )
                    target_slot_index = matched_idx if matched_idx is not None else 0

        # Bump series aggregate version (and reminder semantic generation if applicable)
        series.version = int(series.version) + 1
        if semantic_bumped:
            series.reminder_semantic_generation = (
                int(series.reminder_semantic_generation) + 1
            )
        series.updated_at = now
        series.save(
            update_fields=[
                "version",
                "reminder_semantic_generation",
                "updated_at",
            ]
        )

        refreshed_resolver = load_series_resolver(
            user_id=auth_ctx.user_id, series_id=series.id
        )
        target_seg = refreshed_resolver.segments_by_id.get(target_segment_id)
        activity_wire: dict[str, Any] | None = None
        if target_seg is not None and target_seg.active_order is not None:
            refreshed = refreshed_resolver.resolve_live_slot(
                target_seg, target_slot_index, now=now, display_tz=display_tz
            )
            if refreshed is not None:
                activity_wire = refreshed.to_wire()

        return IdempotentMutationResult(
            status_code=200,
            body={
                "series_id": str(series.id),
                "version": str(series.version),
                "activity": activity_wire,
                "refresh_required": True,
            },
        )

    return execute_idempotent_mutation(
        session_key=session_key,
        idempotency_key=idempotency_key,
        operation="POST",
        normalized_path=f"/api/v1/occurrences/{occurrence_id}/edit/",
        target_id=occurrence_id,
        expected_version=expected_version,
        payload={
            "timezone": display_timezone,
            "confirmation_token": confirmation_token,
        },
        mutate_fn=_mutate,
        now_fn=now_fn,
        before_commit_hook=before_commit_hook,
    )
