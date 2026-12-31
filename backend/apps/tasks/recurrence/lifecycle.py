"""Individual occurrence completion and reopening lifecycle (R04).

Mutates ONLY the selected occurrence via sparse `occurrence_states` under the
owning `recurring_series` row lock (`FOR UPDATE`), capturing protected schedule
snapshots on completion and preserving effective schedule overrides on reopen.
Never materializes future occurrences.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from apps.accounts.sessions import authorized_session
from apps.reminders.models import Reminder
from apps.tasks.models import OccurrenceState, RecurringSeries
from apps.tasks.recurrence.calendar import resolve_timed_occurrence
from apps.tasks.recurrence.locators import (
    OccurrenceLocatorError,
    OccurrenceLocatorExpiredError,
    verify_occurrence_ref,
)
from apps.tasks.recurrence.resolver import (
    OccurrenceNotFoundError,
    OccurrenceRefRequiredError,
    OccurrenceRefStaleError,
    load_series_resolver,
)
from apps.tasks.services import TaskVersionConflictError


def _verify_and_lock_series(
    *,
    user_id: UUID,
    occurrence_id: UUID,
    occurrence_ref: str | None,
    expected_version: int,
    now: datetime,
):
    if not occurrence_ref or not isinstance(occurrence_ref, str):
        raise OccurrenceRefRequiredError("occurrence_ref query parameter is required.")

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

    try:
        series = RecurringSeries.objects.select_for_update().get(
            id=locator.series_id,
            user_id=user_id,
        )
    except RecurringSeries.DoesNotExist as exc:
        raise OccurrenceNotFoundError("Series not found.") from exc

    if int(series.version) != expected_version:
        raise TaskVersionConflictError(current_version=int(series.version))

    return locator, series


def complete_occurrence(
    *,
    session_key: str,
    occurrence_id: UUID,
    occurrence_ref: str | None,
    expected_version: int,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Complete ONLY the selected occurrence and capture its schedule snapshot."""
    now = now_fn()
    with transaction.atomic():
        with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
            locator, series = _verify_and_lock_series(
                user_id=auth_ctx.user_id,
                occurrence_id=occurrence_id,
                occurrence_ref=occurrence_ref,
                expected_version=expected_version,
                now=now,
            )

            resolver = load_series_resolver(
                user_id=auth_ctx.user_id,
                series_id=series.id,
            )
            seg = resolver.segments_by_id.get(locator.segment_id)
            if seg is None or seg.active_order is None:
                raise OccurrenceRefStaleError(
                    "Occurrence reference points to a retired or removed segment."
                )

            resolved = resolver.resolve_live_slot(
                seg, locator.slot_index, now=now, display_tz=display_tz
            )
            if resolved is None or resolved.occurrence_id != occurrence_id:
                raise OccurrenceRefStaleError(
                    "Occurrence is no longer live or has been excluded."
                )

            existing = resolved.state
            status_changed = existing is None or existing.status != "completed"
            snap_all_day: date | None = None
            snap_start: datetime | None = None
            snap_due: datetime | None = None
            if resolved.schedule_kind == "timed":
                snap_start = resolved.effective_start_at
                snap_due = resolved.effective_due_at
            else:
                snap_all_day = resolved.effective_all_day_date

            if existing is None:
                OccurrenceState.objects.create(
                    occurrence_id=resolved.occurrence_id,
                    user_id=auth_ctx.user_id,
                    series=series,
                    origin_segment_id=resolved.origin_segment_id,
                    original_slot_date=resolved.original_slot_date,
                    last_segment=seg,
                    last_slot_index=resolved.slot_index,
                    disposition="active",
                    status="completed",
                    completed_at=now,
                    snapshot_start_at=snap_start,
                    snapshot_due_at=snap_due,
                    snapshot_all_day_date=snap_all_day,
                    override_mask=[],
                    reminder_mode="inherit",
                    version=1,
                )
            else:
                existing.last_segment = seg
                existing.last_slot_index = resolved.slot_index
                existing.status = "completed"
                if existing.completed_at is None:
                    existing.completed_at = now
                existing.snapshot_start_at = snap_start
                existing.snapshot_due_at = snap_due
                existing.snapshot_all_day_date = snap_all_day
                existing.version = int(existing.version) + 1
                existing.updated_at = now
                existing.save(
                    update_fields=[
                        "last_segment",
                        "last_slot_index",
                        "status",
                        "completed_at",
                        "snapshot_start_at",
                        "snapshot_due_at",
                        "snapshot_all_day_date",
                        "version",
                        "updated_at",
                    ]
                )

            series.version = int(series.version) + 1
            if status_changed:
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

            if before_commit_hook is not None:
                before_commit_hook()

            refreshed_resolver = load_series_resolver(
                user_id=auth_ctx.user_id,
                series_id=series.id,
            )
            refreshed = refreshed_resolver.resolve_live_slot(
                refreshed_resolver.segments_by_id[seg.id],
                resolved.slot_index,
                now=now,
                display_tz=display_tz,
            )
            assert refreshed is not None
            return refreshed.to_wire()


def reopen_occurrence(
    *,
    session_key: str,
    occurrence_id: UUID,
    occurrence_ref: str | None,
    expected_version: int,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Reopen ONLY the selected occurrence, preserving effective schedule if needed."""
    now = now_fn()
    with transaction.atomic():
        with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
            locator, series = _verify_and_lock_series(
                user_id=auth_ctx.user_id,
                occurrence_id=occurrence_id,
                occurrence_ref=occurrence_ref,
                expected_version=expected_version,
                now=now,
            )

            resolver = load_series_resolver(
                user_id=auth_ctx.user_id,
                series_id=series.id,
            )
            seg = resolver.segments_by_id.get(locator.segment_id)
            if seg is None or seg.active_order is None:
                raise OccurrenceRefStaleError(
                    "Occurrence reference points to a retired or removed segment."
                )

            resolved = resolver.resolve_live_slot(
                seg, locator.slot_index, now=now, display_tz=display_tz
            )
            if resolved is None or resolved.occurrence_id != occurrence_id:
                raise OccurrenceRefStaleError(
                    "Occurrence is no longer live or has been excluded."
                )

            existing = resolved.state
            status_changed = existing is not None and existing.status == "completed"
            if status_changed:
                # Compute unsnapshotted schedule to see if historical snapshot
                # diverged from current inherited/overridden schedule.
                mask = list(existing.override_mask)
                if "schedule" in mask:
                    unsnap_kind = (
                        "all_day"
                        if existing.override_all_day_date is not None
                        else "timed"
                    )
                    unsnap_all_day = existing.override_all_day_date
                    unsnap_start = existing.override_start_at
                    unsnap_due = existing.override_due_at
                elif seg.local_start_time is not None:
                    assert seg.duration_minutes is not None
                    assert seg.origin_timezone is not None
                    unsnap_kind = "timed"
                    win = resolve_timed_occurrence(
                        nominal_date=resolved.nominal_date,
                        local_start_time=seg.local_start_time,
                        duration_minutes=seg.duration_minutes,
                        origin_timezone=seg.origin_timezone,
                    )
                    unsnap_all_day = None
                    unsnap_start = win.start_at
                    unsnap_due = win.due_at
                else:
                    unsnap_kind = "all_day"
                    unsnap_all_day = resolved.nominal_date
                    unsnap_start = None
                    unsnap_due = None

                snapshot_differs = (
                    resolved.schedule_kind != unsnap_kind
                    or resolved.effective_all_day_date != unsnap_all_day
                    or resolved.effective_start_at != unsnap_start
                    or resolved.effective_due_at != unsnap_due
                )

                if snapshot_differs:
                    if "schedule" not in mask:
                        mask.append("schedule")
                    if resolved.schedule_kind == "timed":
                        existing.override_start_at = resolved.effective_start_at
                        existing.override_due_at = resolved.effective_due_at
                        existing.override_all_day_date = None
                    else:
                        existing.override_all_day_date = resolved.effective_all_day_date
                        existing.override_start_at = None
                        existing.override_due_at = None
                    existing.override_mask = mask

                existing.status = "pending"
                existing.completed_at = None
                existing.snapshot_start_at = None
                existing.snapshot_due_at = None
                existing.snapshot_all_day_date = None

                has_custom_rem = Reminder.objects.filter(
                    user_id=auth_ctx.user_id, occurrence_id=existing.occurrence_id
                ).exists()
                is_redundant = (
                    len(existing.override_mask) == 0
                    and existing.reminder_mode == "inherit"
                    and not has_custom_rem
                )
                if is_redundant:
                    existing.delete()
                else:
                    existing.version = int(existing.version) + 1
                    existing.updated_at = now
                    existing.save(
                        update_fields=[
                            "status",
                            "completed_at",
                            "snapshot_start_at",
                            "snapshot_due_at",
                            "snapshot_all_day_date",
                            "override_mask",
                            "override_start_at",
                            "override_due_at",
                            "override_all_day_date",
                            "version",
                            "updated_at",
                        ]
                    )

            series.version = int(series.version) + 1
            if status_changed:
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

            if before_commit_hook is not None:
                before_commit_hook()

            refreshed_resolver = load_series_resolver(
                user_id=auth_ctx.user_id,
                series_id=series.id,
            )
            refreshed = refreshed_resolver.resolve_live_slot(
                refreshed_resolver.segments_by_id[seg.id],
                resolved.slot_index,
                now=now,
                display_tz=display_tz,
            )
            assert refreshed is not None
            return refreshed.to_wire()
