"""R07 atomic commit engine for scoped deletion, stop repeating (PD-01), and detach.

Commits ONLY server-validated signed plans:
- `commit_occurrence_delete`:
  - `this`: sparse `excluded` tombstone on original birth slot.
  - `following`: truncate live slice at `slot_index`, persist durable open-ended
    `recurrence_exclusion_ranges` (zero infinite tombstones!), remove active
    states/reminders in deleted suffix.
  - `all`: hard-delete entire lineage in FK-safe order (detached standalone tasks
    survive), returning `version: null`.
- `commit_stop_repeating` (PD-01 Option A):
  - Permanently sets `is_stopped = True`, `stopped_at = now`.
  - Retains earlier + selected occurrence (applying co-edits to selected),
    detaches subsequent completed occurrences as independent `Task` rows, and
    removes subsequent pending overrides/reminders.
- `commit_occurrence_detach` (Move to Inbox):
  - Creates an independent unscheduled `Task` with effective co-edited properties
    and preserved status (no active reminder), suppressing the original slot via
    a `detached` marker.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.utils import timezone as dj_timezone

from apps.accounts.sessions import AuthorizedSession
from apps.categories.models import Category
from apps.categories.services import CategoryRecord
from apps.core.idempotency import (
    IdempotentExecutionOutcome,
    IdempotentMutationResult,
    execute_idempotent_mutation,
)
from apps.reminders.models import Reminder
from apps.tasks.models import (
    OccurrenceState,
    RecurrenceExclusionRange,
    RecurrenceSegment,
    RecurrenceSegmentSource,
    RecurringSeries,
    Task,
)
from apps.tasks.recurrence.edits import (
    _apply_this_scope_edit,
    _detach_protected_occurrence,
    _renumber_live_segments,
    _split_segment_at_index,
)
from apps.tasks.recurrence.plans import (
    _affected_segments_for_scope,
    verify_plan_parity_under_lock,
)
from apps.tasks.recurrence.resolver import load_series_resolver
from apps.tasks.recurrence.services import _lock_owned_category
from apps.tasks.services import serialize_task_activity


def _write_suppression_marker(
    *,
    user_id: UUID,
    series: RecurringSeries,
    occurrence_id: UUID,
    origin_segment_id: UUID,
    original_slot_date,
    last_segment: RecurrenceSegment,
    last_slot_index: int,
    existing_state: OccurrenceState | None,
    disposition: str,
    now: datetime,
) -> None:
    """Persist an `excluded` or `detached` tombstone, clearing active state."""
    Reminder.objects.filter(user_id=user_id, occurrence_id=occurrence_id).delete()
    if existing_state is not None:
        existing_state.disposition = disposition
        existing_state.status = None
        existing_state.completed_at = None
        existing_state.snapshot_start_at = None
        existing_state.snapshot_due_at = None
        existing_state.snapshot_all_day_date = None
        existing_state.override_mask = []
        existing_state.override_title = None
        existing_state.override_description = None
        existing_state.override_category_id = None
        existing_state.override_priority = None
        existing_state.override_effort = None
        existing_state.override_start_at = None
        existing_state.override_due_at = None
        existing_state.override_all_day_date = None
        existing_state.reminder_mode = None
        existing_state.version = int(existing_state.version) + 1
        existing_state.updated_at = now
        existing_state.save()
    else:
        OccurrenceState.objects.create(
            occurrence_id=occurrence_id,
            user_id=user_id,
            series=series,
            origin_segment_id=origin_segment_id,
            original_slot_date=original_slot_date,
            last_segment=last_segment,
            last_slot_index=last_slot_index,
            disposition=disposition,
            status=None,
            completed_at=None,
            override_mask=[],
            reminder_mode=None,
            version=1,
        )


def commit_occurrence_delete(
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
    """Atomically commit a confirmed scoped deletion (`this`, `following`, `all`)."""

    def _mutate(auth_ctx: AuthorizedSession) -> IdempotentMutationResult:
        now = now_fn()
        token, series, resolver, resolved, _ = verify_plan_parity_under_lock(
            user_id=auth_ctx.user_id,
            occurrence_id=occurrence_id,
            occurrence_ref=occurrence_ref,
            expected_version=expected_version,
            operation="delete",
            confirmation_token=confirmation_token,
            display_timezone=display_timezone,
            display_tz=display_tz,
            now=now,
        )

        scope = token.scope
        series_id_str = str(series.id)

        if scope == "this":
            _write_suppression_marker(
                user_id=auth_ctx.user_id,
                series=series,
                occurrence_id=resolved.occurrence_id,
                origin_segment_id=resolved.origin_segment_id,
                original_slot_date=resolved.original_slot_date,
                last_segment=resolved.live_segment,
                last_slot_index=resolved.slot_index,
                existing_state=resolved.state,
                disposition="excluded",
                now=now,
            )
            series.version = int(series.version) + 1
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
            return IdempotentMutationResult(
                status_code=200,
                body={
                    "series_id": series_id_str,
                    "version": str(series.version),
                    "activity": None,
                    "refresh_required": True,
                },
            )

        if scope == "all":
            # Preserve completed occurrences as standalone Tasks before hard delete
            for st in resolver.states_by_id.values():
                if st.disposition != "active" or st.status != "completed":
                    continue
                st_seg = resolver.segments_by_id.get(st.last_segment_id)
                if st_seg is None or st_seg.active_order is None:
                    continue
                occ = resolver.resolve_live_slot(
                    st_seg, st.last_slot_index, now=now, display_tz=display_tz
                )
                if occ is not None and occ.status == "completed":
                    _detach_protected_occurrence(
                        user_id=auth_ctx.user_id,
                        series=series,
                        occ=occ,
                        now=now,
                    )

            # FK-safe hard deletion of entire lineage; detached Tasks survive!
            seg_ids = list(
                RecurrenceSegment.objects.filter(
                    user_id=auth_ctx.user_id, series=series
                ).values_list("id", flat=True)
            )
            occ_ids = list(
                OccurrenceState.objects.filter(
                    user_id=auth_ctx.user_id, series=series
                ).values_list("occurrence_id", flat=True)
            )
            if seg_ids:
                Reminder.objects.filter(
                    user_id=auth_ctx.user_id, segment_id__in=seg_ids
                ).delete()
            if occ_ids:
                Reminder.objects.filter(
                    user_id=auth_ctx.user_id, occurrence_id__in=occ_ids
                ).delete()
            OccurrenceState.objects.filter(
                user_id=auth_ctx.user_id, series=series
            ).delete()
            RecurrenceExclusionRange.objects.filter(
                user_id=auth_ctx.user_id, series=series
            ).delete()
            RecurrenceSegmentSource.objects.filter(
                user_id=auth_ctx.user_id, series=series
            ).delete()
            RecurrenceSegment.objects.filter(
                user_id=auth_ctx.user_id, series=series
            ).delete()
            series.delete()

            return IdempotentMutationResult(
                status_code=200,
                body={
                    "series_id": series_id_str,
                    "version": None,
                    "activity": None,
                    "refresh_required": True,
                },
            )

        # Preserve completed occurrences in the deleted suffix as standalone Tasks
        sel_seg = resolved.live_segment
        sel_order = int(sel_seg.active_order or 0)
        for st in resolver.states_by_id.values():
            if st.disposition != "active" or st.status != "completed":
                continue
            st_seg = resolver.segments_by_id.get(st.last_segment_id)
            if st_seg is None or st_seg.active_order is None:
                continue
            st_order = int(st_seg.active_order)
            if st_order > sel_order or (
                st_order == sel_order and st.last_slot_index >= resolved.slot_index
            ):
                occ = resolver.resolve_live_slot(
                    st_seg, st.last_slot_index, now=now, display_tz=display_tz
                )
                if occ is not None and occ.status == "completed":
                    _detach_protected_occurrence(
                        user_id=auth_ctx.user_id,
                        series=series,
                        occ=occ,
                        now=now,
                    )

        # scope == "following": truncate from selected inclusive + durable open-ended
        # RecurrenceExclusionRange (zero infinite tombstones!).
        live_ids = [s.id for s in resolver.live_segments]
        sel_pos = live_ids.index(sel_seg.id)
        kept_live_ids = list(live_ids[:sel_pos])

        if resolved.slot_index > sel_seg.start_index:
            earlier, later, live_ids = _split_segment_at_index(
                user_id=auth_ctx.user_id,
                series=series,
                seg=sel_seg,
                split_index=resolved.slot_index,
                live_ids_before=live_ids,
            )
            kept_live_ids.append(earlier.id)
            deleted_segs = [later] + [
                RecurrenceSegment.objects.get(id=sid)
                for sid in live_ids[live_ids.index(later.id) + 1 :]
            ]
        else:
            deleted_segs = [
                seg
                for seg, _ in _affected_segments_for_scope(
                    resolver, resolved, "following"
                )
            ]

        deleted_seg_ids = [s.id for s in deleted_segs]

        # Record durable exclusion ranges on the original/truncated source segments
        # so deleted slots NEVER revive even if the lineage is later extended!
        for dseg in deleted_segs:
            RecurrenceExclusionRange.objects.create(
                user_id=auth_ctx.user_id,
                series=series,
                source_segment=dseg,
                start_index=dseg.start_index,
                end_index_exclusive=dseg.end_index_exclusive,
            )
        # Also record on sel_seg itself from slot_index onward so ancestry checks
        # tracing directly through sel_seg immediately see the exclusion!
        if sel_seg.id not in deleted_seg_ids:
            RecurrenceExclusionRange.objects.create(
                user_id=auth_ctx.user_id,
                series=series,
                source_segment=sel_seg,
                start_index=resolved.slot_index,
                end_index_exclusive=sel_seg.end_index_exclusive,
            )

        # Remove active states & custom reminders in the deleted suffix
        suffix_active_ids = list(
            OccurrenceState.objects.filter(
                user_id=auth_ctx.user_id,
                series=series,
                last_segment_id__in=deleted_seg_ids,
                disposition="active",
            ).values_list("occurrence_id", flat=True)
        )
        if suffix_active_ids:
            Reminder.objects.filter(
                user_id=auth_ctx.user_id, occurrence_id__in=suffix_active_ids
            ).delete()
            OccurrenceState.objects.filter(
                user_id=auth_ctx.user_id, occurrence_id__in=suffix_active_ids
            ).delete()

        # Retire deleted segments and remove their segment reminders
        Reminder.objects.filter(
            user_id=auth_ctx.user_id, segment_id__in=deleted_seg_ids
        ).delete()
        RecurrenceSegment.objects.filter(
            user_id=auth_ctx.user_id, id__in=deleted_seg_ids
        ).update(active_order=None, updated_at=now)
        _renumber_live_segments(series.id, kept_live_ids)

        series.version = int(series.version) + 1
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

        return IdempotentMutationResult(
            status_code=200,
            body={
                "series_id": series_id_str,
                "version": str(series.version),
                "activity": None,
                "refresh_required": True,
            },
        )

    return execute_idempotent_mutation(
        session_key=session_key,
        idempotency_key=idempotency_key,
        operation="POST",
        normalized_path=f"/api/v1/occurrences/{occurrence_id}/delete/",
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


def commit_stop_repeating(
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
    """Atomically stop a recurring series after the selected slot (PD-01 Option A)."""

    def _mutate(auth_ctx: AuthorizedSession) -> IdempotentMutationResult:
        now = now_fn()
        token, series, resolver, resolved, _ = verify_plan_parity_under_lock(
            user_id=auth_ctx.user_id,
            occurrence_id=occurrence_id,
            occurrence_ref=occurrence_ref,
            expected_version=expected_version,
            operation="stop_repeating",
            confirmation_token=confirmation_token,
            display_timezone=display_timezone,
            display_tz=display_tz,
            now=now,
        )

        changes: dict[str, Any] = token.normalized_request.get("changes", {})
        if "category_id" in changes and changes["category_id"] is not None:
            _lock_owned_category(
                user_id=auth_ctx.user_id, category_id=UUID(changes["category_id"])
            )

        # 1. Detach subsequent COMPLETED occurrences as standalone Tasks
        sel_seg = resolved.live_segment
        sel_order = int(sel_seg.active_order or 0)
        removed_pending_ids: list[UUID] = []
        for st in resolver.states_by_id.values():
            if st.disposition != "active":
                continue
            st_seg = resolver.segments_by_id.get(st.last_segment_id)
            if st_seg is None or st_seg.active_order is None:
                continue
            st_order = int(st_seg.active_order)
            if not (
                st_order > sel_order
                or (st_order == sel_order and st.last_slot_index > resolved.slot_index)
            ):
                continue
            if st.status == "completed":
                occ = resolver.resolve_live_slot(
                    st_seg, st.last_slot_index, now=now, display_tz=display_tz
                )
                if occ is not None:
                    _detach_protected_occurrence(
                        user_id=auth_ctx.user_id,
                        series=series,
                        occ=occ,
                        now=now,
                    )
            else:
                removed_pending_ids.append(st.occurrence_id)

        if removed_pending_ids:
            Reminder.objects.filter(
                user_id=auth_ctx.user_id, occurrence_id__in=removed_pending_ids
            ).delete()
            OccurrenceState.objects.filter(
                user_id=auth_ctx.user_id, occurrence_id__in=removed_pending_ids
            ).delete()

        # 2. Truncate strictly AFTER resolved.slot_index (keep selected & earlier)
        live_ids = [s.id for s in resolver.live_segments]
        sel_pos = live_ids.index(sel_seg.id)
        kept_live_ids = list(live_ids[:sel_pos])
        cut_index = resolved.slot_index + 1

        rule_sel = resolver.rules_by_segment[sel_seg.id]
        seg_hi = (
            min(sel_seg.end_index_exclusive, rule_sel.last_index + 1)
            if sel_seg.end_index_exclusive is not None
            else rule_sel.last_index + 1
        )
        if cut_index < seg_hi:
            earlier, later, live_ids = _split_segment_at_index(
                user_id=auth_ctx.user_id,
                series=series,
                seg=sel_seg,
                split_index=cut_index,
                live_ids_before=live_ids,
            )
            kept_live_ids.append(earlier.id)
            retired_ids = live_ids[live_ids.index(later.id) :]
            retained_seg_id = earlier.id
        else:
            kept_live_ids.append(sel_seg.id)
            retired_ids = live_ids[sel_pos + 1 :]
            retained_seg_id = sel_seg.id

        if retired_ids:
            Reminder.objects.filter(
                user_id=auth_ctx.user_id, segment_id__in=retired_ids
            ).delete()
            RecurrenceSegment.objects.filter(
                user_id=auth_ctx.user_id, id__in=retired_ids
            ).update(active_order=None, updated_at=now)
        _renumber_live_segments(series.id, kept_live_ids)

        # 3. Apply any co-edited changes to the retained selected occurrence
        if changes:
            mid_resolver = load_series_resolver(
                user_id=auth_ctx.user_id, series_id=series.id
            )
            mid_resolved = mid_resolver.resolve_live_slot(
                mid_resolver.segments_by_id[retained_seg_id],
                resolved.slot_index,
                now=now,
                display_tz=display_tz,
            )
            if mid_resolved is not None:
                _apply_this_scope_edit(
                    user_id=auth_ctx.user_id,
                    series=series,
                    resolved=mid_resolved,
                    changes=changes,
                    now=now,
                )

        # 4. Mark series permanently stopped (PD-01 Option A)
        series.is_stopped = True
        series.stopped_at = now
        series.version = int(series.version) + 1
        series.reminder_semantic_generation = (
            int(series.reminder_semantic_generation) + 1
        )
        series.updated_at = now
        series.save(
            update_fields=[
                "is_stopped",
                "stopped_at",
                "version",
                "reminder_semantic_generation",
                "updated_at",
            ]
        )

        refreshed_resolver = load_series_resolver(
            user_id=auth_ctx.user_id, series_id=series.id
        )
        refreshed = refreshed_resolver.resolve_live_slot(
            refreshed_resolver.segments_by_id[retained_seg_id],
            resolved.slot_index,
            now=now,
            display_tz=display_tz,
        )

        return IdempotentMutationResult(
            status_code=200,
            body={
                "series_id": str(series.id),
                "version": str(series.version),
                "activity": refreshed.to_wire() if refreshed is not None else None,
                "refresh_required": True,
            },
        )

    return execute_idempotent_mutation(
        session_key=session_key,
        idempotency_key=idempotency_key,
        operation="POST",
        normalized_path=f"/api/v1/occurrences/{occurrence_id}/stop-repeating/",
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


def commit_occurrence_detach(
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
    """Atomically detach an occurrence into an independent unscheduled Inbox task."""

    def _mutate(auth_ctx: AuthorizedSession) -> IdempotentMutationResult:
        now = now_fn()
        token, series, _, resolved, _ = verify_plan_parity_under_lock(
            user_id=auth_ctx.user_id,
            occurrence_id=occurrence_id,
            occurrence_ref=occurrence_ref,
            expected_version=expected_version,
            operation="detach",
            confirmation_token=confirmation_token,
            display_timezone=display_timezone,
            display_tz=display_tz,
            now=now,
        )

        changes: dict[str, Any] = token.normalized_request.get("changes", {})
        target_category: Category | None = resolved.category
        if "category_id" in changes:
            raw_cat = changes["category_id"]
            target_category = (
                _lock_owned_category(
                    user_id=auth_ctx.user_id, category_id=UUID(raw_cat)
                )
                if raw_cat is not None
                else None
            )

        # Create independent unscheduled Task in Inbox (no active reminder)
        detached_task = Task.objects.create(
            user_id=auth_ctx.user_id,
            category_id=target_category.id if target_category else None,
            title=changes.get("title", resolved.title),
            description=(
                changes["description"]
                if "description" in changes
                else resolved.description
            ),
            priority=(
                changes["priority"] if "priority" in changes else resolved.priority
            ),
            effort=changes["effort"] if "effort" in changes else resolved.effort,
            status=resolved.status,
            completed_at=resolved.completed_at,
            start_at=None,
            due_at=None,
            all_day_date=None,
            detached_from_occurrence_id=resolved.occurrence_id,
            version=1,
        )

        # Suppress original slot permanently via detached tombstone
        _write_suppression_marker(
            user_id=auth_ctx.user_id,
            series=series,
            occurrence_id=resolved.occurrence_id,
            origin_segment_id=resolved.origin_segment_id,
            original_slot_date=resolved.original_slot_date,
            last_segment=resolved.live_segment,
            last_slot_index=resolved.slot_index,
            existing_state=resolved.state,
            disposition="detached",
            now=now,
        )

        series.version = int(series.version) + 1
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

        cat_record = (
            CategoryRecord(
                id=target_category.id,
                name=target_category.name,
                version=target_category.version,
            )
            if target_category is not None
            else None
        )
        task_wire = serialize_task_activity(
            detached_task,
            category=cat_record,
            reminder=None,
            now=now,
            display_tz=display_tz,
        )

        return IdempotentMutationResult(
            status_code=200,
            body={
                "series_id": str(series.id),
                "version": str(series.version),
                "activity": task_wire,
                "refresh_required": True,
            },
        )

    return execute_idempotent_mutation(
        session_key=session_key,
        idempotency_key=idempotency_key,
        operation="POST",
        normalized_path=f"/api/v1/occurrences/{occurrence_id}/detach/",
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
