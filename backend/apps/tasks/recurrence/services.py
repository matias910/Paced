"""Recurrence domain services for R02 (preview, creation, summary, conversion)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import connection
from django.utils import timezone

from apps.accounts.sessions import AuthorizedSession, authorized_session
from apps.categories.models import Category
from apps.categories.services import CategoryRecord
from apps.core.idempotency import (
    IdempotentExecutionOutcome,
    IdempotentMutationResult,
    execute_idempotent_mutation,
)
from apps.reminders.models import Reminder
from apps.tasks.models import RecurrenceSegment, RecurringSeries, Task
from apps.tasks.recurrence.calendar import (
    MAX_TIMED_DURATION_MINUTES,
    RecurrenceRuleError,
    derive_occurrence_id,
    nominal_date_at,
    resolve_rule,
    resolve_timed_occurrence,
)
from apps.tasks.recurrence.locators import mint_occurrence_ref
from apps.tasks.services import (
    UNSET,
    TaskNotFoundError,
    TaskReminderInput,
    TaskValidationError,
    TaskVersionConflictError,
    _format_utc_z,
    validate_schedule_reminder_compatibility,
)

MAX_PREVIEW_SLOTS = 5


class SeriesNotFoundError(Exception):
    """Raised when a recurring series does not exist or belongs to another owner."""


@dataclass(frozen=True, slots=True)
class PatternInput:
    kind: str  # "all_day" | "timed"
    anchor_date: date
    local_start_time: time | None = None
    duration_minutes: int | None = None
    origin_timezone: str | None = None


@dataclass(frozen=True, slots=True)
class RuleInput:
    frequency: str  # "daily" | "weekly" | "monthly" | "yearly"
    interval: int
    weekdays: tuple[int, ...] | None = None  # ISO 1..7 for weekly
    end_type: str = "never"  # "never" | "date" | "count"
    end_date: date | None = None
    end_count: int | None = None


def validate_pattern_and_rule(
    pattern: PatternInput,
    rule: RuleInput,
):
    """Validate pattern timezone/timing and resolve the recurrence rule."""
    if pattern.kind == "timed":
        if pattern.local_start_time is None:
            raise TaskValidationError(
                "pattern.local_start_time", "Local start time is required for timed."
            )
        if (
            pattern.local_start_time.second != 0
            or pattern.local_start_time.microsecond != 0
        ):
            raise TaskValidationError(
                "pattern.local_start_time",
                "Local start time must use minute precision (HH:MM).",
            )
        if pattern.duration_minutes is None or not (
            1 <= pattern.duration_minutes <= MAX_TIMED_DURATION_MINUTES
        ):
            raise TaskValidationError(
                "pattern.duration_minutes",
                "Duration must be between 1 and 1439 minutes.",
            )
        if not pattern.origin_timezone or not pattern.origin_timezone.strip():
            raise TaskValidationError(
                "pattern.origin_timezone", "Origin timezone is required."
            )
        try:
            ZoneInfo(pattern.origin_timezone)
        except ZoneInfoNotFoundError as exc:
            raise TaskValidationError(
                "pattern.origin_timezone", "Enter a valid IANA timezone."
            ) from exc
    elif pattern.kind != "all_day":
        raise TaskValidationError(
            "pattern.kind", "Pattern kind must be 'timed' or 'all_day'."
        )

    try:
        resolved = resolve_rule(
            frequency=rule.frequency,
            interval=rule.interval,
            anchor_date=pattern.anchor_date,
            weekdays=rule.weekdays,
            end_type=rule.end_type,
            end_date=rule.end_date,
            end_count=rule.end_count,
        )
    except RecurrenceRuleError as exc:
        raise TaskValidationError("rule", str(exc)) from exc

    return resolved


def _serialize_pattern_wire(segment: RecurrenceSegment) -> dict[str, Any]:
    if segment.local_start_time is not None:
        return {
            "kind": "timed",
            "anchor_date": segment.anchor_date.isoformat(),
            "local_start_time": segment.local_start_time.strftime("%H:%M"),
            "duration_minutes": int(segment.duration_minutes or 0),
            "origin_timezone": segment.origin_timezone,
        }
    return {
        "kind": "all_day",
        "anchor_date": segment.anchor_date.isoformat(),
    }


def _serialize_rule_wire(segment: RecurrenceSegment) -> dict[str, Any]:
    if segment.end_type == "date" and segment.end_date is not None:
        end_wire: dict[str, Any] = {
            "kind": "date",
            "date": segment.end_date.isoformat(),
        }
    elif segment.end_type == "count" and segment.end_count is not None:
        end_wire = {"kind": "count", "count": int(segment.end_count)}
    else:
        end_wire = {"kind": "never"}

    rule_wire: dict[str, Any] = {
        "frequency": segment.frequency,
        "interval": int(segment.interval_step),
        "end": end_wire,
    }
    if segment.frequency == "weekly" and segment.weekdays:
        rule_wire["weekdays"] = [int(d) for d in segment.weekdays]
    return rule_wire


def _serialize_segment_reminder_timing(
    reminder: Reminder | None,
) -> dict[str, Any] | None:
    if reminder is None:
        return None
    if reminder.offset_minutes is not None:
        return {
            "kind": "timed",
            "offset_minutes": int(reminder.offset_minutes),
        }
    if reminder.local_reminder_time is not None:
        return {
            "kind": "all_day",
            "local_time": reminder.local_reminder_time.strftime("%H:%M"),
        }
    return None


def serialize_virtual_occurrence(
    *,
    series: RecurringSeries,
    segment: RecurrenceSegment,
    slot_index: int,
    nominal_date: date,
    category: Category | None,
    segment_reminder: Reminder | None,
    now: datetime,
    display_tz: ZoneInfo,
    is_first_original_slot: bool,
) -> dict[str, Any]:
    """Serialize a virtual (unmaterialized) occurrence to OpenAPI OccurrenceActivity."""
    occ_id = derive_occurrence_id(segment.id, nominal_date)
    occ_ref = mint_occurrence_ref(
        user_id=series.user_id,
        series_id=series.id,
        occurrence_id=occ_id,
        segment_id=segment.id,
        slot_index=slot_index,
        original_slot_date=nominal_date,
        now=now,
    )

    if segment.local_start_time is not None:
        assert segment.duration_minutes is not None
        assert segment.origin_timezone is not None
        window = resolve_timed_occurrence(
            nominal_date=nominal_date,
            local_start_time=segment.local_start_time,
            duration_minutes=segment.duration_minutes,
            origin_timezone=segment.origin_timezone,
        )
        schedule_wire: dict[str, Any] = {
            "kind": "timed",
            "start_at": _format_utc_z(window.start_at),
            "due_at": _format_utc_z(window.due_at),
        }
        is_overdue = window.due_at < now
    else:
        schedule_wire = {
            "kind": "all_day",
            "date": nominal_date.isoformat(),
        }
        today_local = now.astimezone(display_tz).date()
        is_overdue = nominal_date < today_local

    category_wire = (
        CategoryRecord(
            id=category.id,
            name=category.name,
            version=category.version,
        ).to_wire()
        if category is not None
        else None
    )

    return {
        "id": str(occ_id),
        "type": "recurring_occurrence",
        "title": segment.title,
        "description": segment.description,
        "category": category_wire,
        "priority": segment.priority,
        "effort": segment.effort,
        "status": "pending",
        "completed_at": None,
        "is_overdue": is_overdue,
        "reminder": {
            "mode": "inherit",
            "effective_timing": _serialize_segment_reminder_timing(segment_reminder),
        },
        "version": str(series.version),
        "series_id": str(series.id),
        "occurrence_ref": occ_ref,
        "recurrence": {
            "pattern": _serialize_pattern_wire(segment),
            "rule": _serialize_rule_wire(segment),
            "is_first_original_slot": is_first_original_slot,
        },
        "schedule": schedule_wire,
    }


def preview_recurring_series(
    *,
    session_key: str,
    pattern: PatternInput,
    rule: RuleInput,
    now_fn: Callable[[], datetime] = timezone.now,
) -> dict[str, Any]:
    """Read-only preview of up to 5 actual nominal slots. Zero database writes."""
    with authorized_session(session_key=session_key, now_fn=now_fn):
        resolved = validate_pattern_and_rule(pattern, rule)

        count = min(MAX_PREVIEW_SLOTS, resolved.total_count)
        results: list[dict[str, Any]] = []
        for idx in range(count):
            nom_date = nominal_date_at(resolved, idx)
            if nom_date is None:
                break

            if pattern.kind == "timed":
                assert pattern.local_start_time is not None
                assert pattern.duration_minutes is not None
                assert pattern.origin_timezone is not None
                window = resolve_timed_occurrence(
                    nominal_date=nom_date,
                    local_start_time=pattern.local_start_time,
                    duration_minutes=pattern.duration_minutes,
                    origin_timezone=pattern.origin_timezone,
                )
                eff_schedule: dict[str, Any] = {
                    "kind": "timed",
                    "start_at": _format_utc_z(window.start_at),
                    "due_at": _format_utc_z(window.due_at),
                }
            else:
                eff_schedule = {
                    "kind": "all_day",
                    "date": nom_date.isoformat(),
                }

            clamped = (
                resolved.frequency in ("monthly", "yearly")
                and nom_date.day != resolved.anchor_date.day
            )
            reanchored = (
                idx == 0
                and resolved.frequency == "weekly"
                and resolved.first_occurrence_date > resolved.anchor_date
            )
            results.append(
                {
                    "nominal_date": nom_date.isoformat(),
                    "effective_schedule": eff_schedule,
                    "clamped": clamped,
                    "reanchored": reanchored,
                }
            )

        return {
            "actual_first_date": resolved.first_occurrence_date.isoformat(),
            "results": results,
        }


def _lock_owned_category(*, user_id: UUID, category_id: UUID | None) -> Category | None:
    if category_id is None:
        return None
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT id, name, version
            FROM categories
            WHERE id = %s AND user_id = %s
            FOR SHARE
            """,
            (category_id, user_id),
        )
        row = cur.fetchone()
        if row is None:
            raise TaskValidationError(
                "category_id", "Selected category does not exist."
            )
        cat_id, cat_name, cat_ver = row
        return Category(id=cat_id, user_id=user_id, name=cat_name, version=cat_ver)


def create_recurring_series(
    *,
    session_key: str,
    idempotency_key: str,
    display_timezone: str,
    display_tz: ZoneInfo,
    raw_fingerprint_payload: dict[str, Any],
    title: str,
    description: str | None,
    category_id: UUID | None,
    priority: str | None,
    effort: str | None,
    pattern: PatternInput,
    rule: RuleInput,
    reminder: TaskReminderInput,
    now_fn: Callable[[], datetime] = timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> IdempotentExecutionOutcome:
    """Atomically create a recurring series + initial segment (zero occurrence rows)."""
    resolved_rule = validate_pattern_and_rule(pattern, rule)
    validate_schedule_reminder_compatibility(
        schedule_kind=pattern.kind,
        reminder=reminder,
    )

    def _mutate(auth_ctx: AuthorizedSession) -> IdempotentMutationResult:
        now = now_fn()
        category = _lock_owned_category(
            user_id=auth_ctx.user_id,
            category_id=category_id,
        )

        series = RecurringSeries.objects.create(
            user_id=auth_ctx.user_id,
            version=1,
            reminder_semantic_generation=1,
            is_stopped=False,
            stopped_at=None,
        )

        segment = RecurrenceSegment.objects.create(
            user_id=auth_ctx.user_id,
            series=series,
            active_order=0,
            title=title,
            description=description,
            category_id=category.id if category is not None else None,
            priority=priority,
            effort=effort,
            frequency=resolved_rule.frequency,
            interval_step=resolved_rule.interval,
            anchor_date=resolved_rule.anchor_date,
            first_occurrence_date=resolved_rule.first_occurrence_date,
            weekdays=(
                list(resolved_rule.weekdays)
                if resolved_rule.weekdays is not None
                else None
            ),
            end_type=resolved_rule.end_type,
            end_date=resolved_rule.end_date,
            end_count=resolved_rule.end_count,
            start_index=0,
            end_index_exclusive=None,
            local_start_time=(
                pattern.local_start_time if pattern.kind == "timed" else None
            ),
            duration_minutes=(
                pattern.duration_minutes if pattern.kind == "timed" else None
            ),
            origin_timezone=(
                pattern.origin_timezone if pattern.kind == "timed" else None
            ),
        )

        segment_reminder: Reminder | None = None
        if reminder.mode == "custom":
            segment_reminder = Reminder.objects.create(
                user_id=auth_ctx.user_id,
                segment=segment,
                offset_minutes=(
                    reminder.offset_minutes if reminder.timing_kind == "timed" else None
                ),
                local_reminder_time=(
                    reminder.local_time if reminder.timing_kind == "all_day" else None
                ),
            )

        body = serialize_virtual_occurrence(
            series=series,
            segment=segment,
            slot_index=0,
            nominal_date=resolved_rule.first_occurrence_date,
            category=category,
            segment_reminder=segment_reminder,
            now=now,
            display_tz=display_tz,
            is_first_original_slot=True,
        )
        return IdempotentMutationResult(status_code=201, body=body)

    return execute_idempotent_mutation(
        session_key=session_key,
        idempotency_key=idempotency_key,
        operation="POST",
        normalized_path="/api/v1/series/",
        payload={
            "timezone": display_timezone,
            "body": raw_fingerprint_payload,
        },
        mutate_fn=_mutate,
        now_fn=now_fn,
        before_commit_hook=before_commit_hook,
    )


def get_owned_series_summary(
    *,
    session_key: str,
    series_id: UUID,
    now_fn: Callable[[], datetime] = timezone.now,
) -> dict[str, Any]:
    """Read lineage identity and aggregate version (`GET /api/v1/series/{id}/`)."""
    with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
        try:
            series = RecurringSeries.objects.only("id", "version").get(
                id=series_id,
                user_id=auth_ctx.user_id,
            )
        except RecurringSeries.DoesNotExist as exc:
            raise SeriesNotFoundError("Series not found.") from exc
        return {
            "id": str(series.id),
            "version": str(series.version),
        }


def list_series_initial_occurrences(
    *,
    user_id: UUID,
    now: datetime,
    display_tz: ZoneInfo,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return initial representative OccurrenceActivity items for owned live series.

    Single batched query with `select_related` (zero N+1, zero materialization).
    """
    live_segments = (
        RecurrenceSegment.objects.select_related(
            "series", "category", "reminder_config"
        )
        .filter(user_id=user_id, active_order__isnull=False)
        .order_by("-series__created_at", "series_id", "active_order")
    )
    seen_series: set[UUID] = set()
    items: list[dict[str, Any]] = []
    snapshot_parts: list[str] = []
    for seg in live_segments:
        if seg.series_id in seen_series:
            continue
        seen_series.add(seg.series_id)
        try:
            seg_reminder: Reminder | None = seg.reminder_config
        except Reminder.DoesNotExist:
            seg_reminder = None

        resolved = resolve_rule(
            frequency=seg.frequency,
            interval=seg.interval_step,
            anchor_date=seg.anchor_date,
            weekdays=seg.weekdays,
            end_type=seg.end_type,
            end_date=seg.end_date,
            end_count=seg.end_count,
        )
        first_date = nominal_date_at(resolved, seg.start_index)
        if first_date is None:
            continue
        items.append(
            serialize_virtual_occurrence(
                series=seg.series,
                segment=seg,
                slot_index=seg.start_index,
                nominal_date=first_date,
                category=seg.category,
                segment_reminder=seg_reminder,
                now=now,
                display_tz=display_tz,
                is_first_original_slot=(seg.start_index == 0),
            )
        )
        snapshot_parts.append(f"s:{seg.series_id}:{seg.series.version}")
    return items, snapshot_parts


def convert_task_to_series(
    *,
    session_key: str,
    task_id: UUID,
    expected_version: int,
    idempotency_key: str,
    display_timezone: str,
    display_tz: ZoneInfo,
    raw_fingerprint_payload: dict[str, Any],
    pattern: PatternInput,
    rule: RuleInput,
    changes: dict[str, Any],
    now_fn: Callable[[], datetime] = timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> IdempotentExecutionOutcome:
    """Atomically convert a pending standalone task into a recurring series.

    Lock order: Rank 1/2 (session) -> Rank 3 (idempotency) -> Rank 4 (category
    FOR SHARE if target category) -> Rank 5 (tasks FOR UPDATE).
    FR02: Rejects completed standalone tasks with 400 VALIDATION_ERROR until
    explicitly reopened.
    """
    resolved_rule = validate_pattern_and_rule(pattern, rule)

    def _mutate(auth_ctx: AuthorizedSession) -> IdempotentMutationResult:
        now = now_fn()

        # If changes specifies a new category_id, lock it at Rank 4 before locking task.
        requested_cat = changes.get("category_id", UNSET)
        prelocked_category: Category | None = None
        if requested_cat is not UNSET and requested_cat is not None:
            prelocked_category = _lock_owned_category(
                user_id=auth_ctx.user_id,
                category_id=requested_cat,
            )

        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT id, version, status, title, description, category_id,
                       priority, effort
                FROM tasks
                WHERE id = %s AND user_id = %s
                FOR UPDATE
                """,
                (task_id, auth_ctx.user_id),
            )
            row = cur.fetchone()
            if row is None:
                raise TaskNotFoundError("Task not found.")

        (
            _,
            current_version,
            task_status,
            existing_title,
            existing_description,
            existing_category_id,
            existing_priority,
            existing_effort,
        ) = row

        if int(current_version) != expected_version:
            raise TaskVersionConflictError(current_version=int(current_version))

        # FR02: Completed standalone tasks must be explicitly reopened first.
        if task_status == "completed":
            raise TaskValidationError(
                "status",
                "Completed standalone tasks must be explicitly reopened before "
                "converting to a recurring series.",
            )

        effective_title = changes["title"] if "title" in changes else existing_title
        effective_description = (
            changes["description"] if "description" in changes else existing_description
        )
        effective_priority = (
            changes["priority"] if "priority" in changes else existing_priority
        )
        effective_effort = changes["effort"] if "effort" in changes else existing_effort

        if requested_cat is UNSET:
            effective_category = (
                Category.objects.filter(
                    id=existing_category_id, user_id=auth_ctx.user_id
                ).first()
                if existing_category_id is not None
                else None
            )
        else:
            effective_category = prelocked_category

        if "reminder" in changes:
            effective_reminder: TaskReminderInput = changes["reminder"]
        else:
            existing_rem = Reminder.objects.filter(
                user_id=auth_ctx.user_id, task_id=task_id
            ).first()
            if existing_rem is None:
                effective_reminder = TaskReminderInput(mode="off")
            elif existing_rem.offset_minutes is not None:
                effective_reminder = TaskReminderInput(
                    mode="custom",
                    timing_kind="timed",
                    offset_minutes=int(existing_rem.offset_minutes),
                )
            else:
                effective_reminder = TaskReminderInput(
                    mode="custom",
                    timing_kind="all_day",
                    local_time=existing_rem.local_reminder_time,
                )
            # If inherited reminder doesn't match the new pattern kind, drop to off
            # unless caller explicitly supplied an incompatible reminder.
            if (
                effective_reminder.mode == "custom"
                and effective_reminder.timing_kind != pattern.kind
            ):
                effective_reminder = TaskReminderInput(mode="off")

        validate_schedule_reminder_compatibility(
            schedule_kind=pattern.kind,
            reminder=effective_reminder,
        )

        series = RecurringSeries.objects.create(
            user_id=auth_ctx.user_id,
            version=1,
            reminder_semantic_generation=1,
            is_stopped=False,
            stopped_at=None,
        )

        segment = RecurrenceSegment.objects.create(
            user_id=auth_ctx.user_id,
            series=series,
            active_order=0,
            title=effective_title,
            description=effective_description,
            category_id=(
                effective_category.id if effective_category is not None else None
            ),
            priority=effective_priority,
            effort=effective_effort,
            frequency=resolved_rule.frequency,
            interval_step=resolved_rule.interval,
            anchor_date=resolved_rule.anchor_date,
            first_occurrence_date=resolved_rule.first_occurrence_date,
            weekdays=(
                list(resolved_rule.weekdays)
                if resolved_rule.weekdays is not None
                else None
            ),
            end_type=resolved_rule.end_type,
            end_date=resolved_rule.end_date,
            end_count=resolved_rule.end_count,
            start_index=0,
            end_index_exclusive=None,
            local_start_time=(
                pattern.local_start_time if pattern.kind == "timed" else None
            ),
            duration_minutes=(
                pattern.duration_minutes if pattern.kind == "timed" else None
            ),
            origin_timezone=(
                pattern.origin_timezone if pattern.kind == "timed" else None
            ),
        )

        segment_reminder: Reminder | None = None
        if effective_reminder.mode == "custom":
            segment_reminder = Reminder.objects.create(
                user_id=auth_ctx.user_id,
                segment=segment,
                offset_minutes=(
                    effective_reminder.offset_minutes
                    if effective_reminder.timing_kind == "timed"
                    else None
                ),
                local_reminder_time=(
                    effective_reminder.local_time
                    if effective_reminder.timing_kind == "all_day"
                    else None
                ),
            )

        # Atomically hard-delete the standalone task (cascades its task reminder)
        Task.objects.filter(id=task_id, user_id=auth_ctx.user_id).delete()

        body = serialize_virtual_occurrence(
            series=series,
            segment=segment,
            slot_index=0,
            nominal_date=resolved_rule.first_occurrence_date,
            category=effective_category,
            segment_reminder=segment_reminder,
            now=now,
            display_tz=display_tz,
            is_first_original_slot=True,
        )
        return IdempotentMutationResult(status_code=200, body=body)

    return execute_idempotent_mutation(
        session_key=session_key,
        idempotency_key=idempotency_key,
        operation="POST",
        normalized_path=f"/api/v1/tasks/{task_id}/convert-to-series/",
        target_id=task_id,
        expected_version=expected_version,
        payload={
            "timezone": display_timezone,
            "body": raw_fingerprint_payload,
        },
        mutate_fn=_mutate,
        now_fn=now_fn,
        before_commit_hook=before_commit_hook,
    )
