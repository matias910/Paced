"""Standalone task domain services (T03 create/read/Inbox + T04 edit/scheduling)."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.db import connection, transaction
from django.utils import timezone

from apps.accounts.sessions import AuthorizedSession, authorized_session
from apps.categories.services import CategoryRecord
from apps.core.idempotency import (
    IdempotentExecutionOutcome,
    IdempotentMutationResult,
    execute_idempotent_mutation,
)
from apps.reminders.models import TIMED_REMINDER_OFFSET_MINUTES, Reminder
from apps.tasks.models import TASK_EFFORT_VALUES, TASK_PRIORITY_VALUES, Task

TASK_TITLE_MAX_LENGTH = 200
TASK_DESCRIPTION_MAX_LENGTH = 2000
MAX_TIMED_DURATION = timedelta(hours=23, minutes=59)

UNSET = object()


class TaskError(Exception):
    """Base domain error for standalone tasks."""


class TaskValidationError(TaskError):
    """Field-level validation error."""

    def __init__(self, field: str, message: str) -> None:
        self.field = field
        self.message = message
        super().__init__(message)


class TaskNotFoundError(TaskError):
    """Raised when a task does not exist or belongs to another owner."""


class TaskVersionConflictError(TaskError):
    """Raised when X-Expected-Version does not match the locked task version."""

    def __init__(self, *, current_version: int) -> None:
        self.current_version = current_version
        super().__init__(f"Task version conflict (current={current_version}).")


class TaskReminderIncompatibleError(TaskError):
    """Raised when reminder configuration is incompatible with schedule."""


@dataclass(frozen=True, slots=True)
class TaskScheduleInput:
    kind: str  # "unscheduled" | "all_day" | "timed"
    all_day_date: date | None = None
    start_at: datetime | None = None
    due_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class TaskReminderInput:
    mode: str  # "off" | "custom"
    timing_kind: str | None = None  # "timed" | "all_day" | None
    offset_minutes: int | None = None
    local_time: time | None = None


def _format_utc_z(dt: datetime) -> str:
    return (
        dt.astimezone(dt_timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _compute_is_overdue(task: Task, *, now: datetime, tz: ZoneInfo) -> bool:
    if task.status != "pending":
        return False
    if task.due_at is not None:
        return task.due_at < now
    if task.all_day_date is not None:
        today_local = now.astimezone(tz).date()
        return task.all_day_date < today_local
    return False


def _schedule_kind_of_task(task: Task) -> str:
    if task.start_at is not None and task.due_at is not None:
        return "timed"
    if task.all_day_date is not None:
        return "all_day"
    return "unscheduled"


def _reminder_input_from_row(reminder: Reminder | None) -> TaskReminderInput:
    if reminder is None:
        return TaskReminderInput(mode="off")
    if reminder.offset_minutes is not None:
        return TaskReminderInput(
            mode="custom",
            timing_kind="timed",
            offset_minutes=int(reminder.offset_minutes),
        )
    return TaskReminderInput(
        mode="custom",
        timing_kind="all_day",
        local_time=reminder.local_reminder_time,
    )


def _serialize_effective_reminder(reminder: Reminder | None) -> dict[str, Any]:
    if reminder is None:
        return {"mode": "off", "effective_timing": None}
    if reminder.offset_minutes is not None:
        return {
            "mode": "custom",
            "effective_timing": {
                "kind": "timed",
                "offset_minutes": int(reminder.offset_minutes),
            },
        }
    assert reminder.local_reminder_time is not None
    return {
        "mode": "custom",
        "effective_timing": {
            "kind": "all_day",
            "local_time": reminder.local_reminder_time.strftime("%H:%M"),
        },
    }


def validate_schedule_reminder_compatibility(
    *,
    schedule_kind: str,
    reminder: TaskReminderInput,
) -> None:
    """Enforce strict schedule <-> reminder timing compatibility."""
    if reminder.mode == "off":
        return
    if schedule_kind == "unscheduled":
        raise TaskReminderIncompatibleError(
            "Reminders cannot be configured on unscheduled tasks."
        )
    if schedule_kind == "timed" and reminder.timing_kind != "timed":
        raise TaskReminderIncompatibleError(
            "Timed tasks require a timed offset reminder."
        )
    if schedule_kind == "all_day" and reminder.timing_kind != "all_day":
        raise TaskReminderIncompatibleError(
            "All-day tasks require an all-day local time reminder."
        )


def serialize_task_activity(
    task: Task,
    *,
    category: CategoryRecord | None,
    reminder: Reminder | None,
    now: datetime,
    display_tz: ZoneInfo,
) -> dict[str, Any]:
    """Serialize a `Task` row into the exact OpenAPI `TaskActivity` wire shape."""
    if task.start_at is not None and task.due_at is not None:
        schedule: dict[str, Any] = {
            "kind": "timed",
            "start_at": _format_utc_z(task.start_at),
            "due_at": _format_utc_z(task.due_at),
        }
    elif task.all_day_date is not None:
        schedule = {
            "kind": "all_day",
            "date": task.all_day_date.isoformat(),
        }
    else:
        schedule = {"kind": "unscheduled"}

    return {
        "id": str(task.id),
        "title": task.title,
        "description": task.description,
        "category": category.to_wire() if category is not None else None,
        "priority": task.priority,
        "effort": task.effort,
        "status": task.status,
        "completed_at": (
            _format_utc_z(task.completed_at) if task.completed_at is not None else None
        ),
        "is_overdue": _compute_is_overdue(task, now=now, tz=display_tz),
        "reminder": _serialize_effective_reminder(reminder),
        "version": str(task.version),
        "type": "task",
        "schedule": schedule,
    }


def _get_reminder_safe(task: Task) -> Reminder | None:
    try:
        return task.reminder_config
    except Reminder.DoesNotExist:
        return None


def create_standalone_task(
    *,
    session_key: str,
    idempotency_key: str,
    display_timezone: str,
    display_tz: ZoneInfo,
    raw_fingerprint_payload: Mapping[str, Any],
    title: str,
    description: str | None,
    category_id: UUID | None,
    priority: str | None,
    effort: str | None,
    schedule: TaskScheduleInput,
    reminder: TaskReminderInput = TaskReminderInput(mode="off"),
    now_fn: Callable[[], datetime] = timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> IdempotentExecutionOutcome:
    """Atomically create an independent task under Rank 1..6 lock order."""
    validate_schedule_reminder_compatibility(
        schedule_kind=schedule.kind,
        reminder=reminder,
    )

    def _mutate(auth_ctx: AuthorizedSession) -> IdempotentMutationResult:
        category_record: CategoryRecord | None = None
        if category_id is not None:
            # Rank 4: lock owned category FOR SHARE to prevent delete races.
            with connection.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, name, version
                    FROM categories
                    WHERE id = %s AND user_id = %s
                    FOR SHARE
                    """,
                    (category_id, auth_ctx.user_id),
                )
                cat_row = cur.fetchone()
                if cat_row is None:
                    raise TaskValidationError(
                        "category_id", "Selected category was not found."
                    )
                category_record = CategoryRecord(
                    id=cat_row[0],
                    name=str(cat_row[1]),
                    version=int(cat_row[2]),
                )

        task = Task.objects.create(
            user_id=auth_ctx.user_id,
            category_id=category_record.id if category_record is not None else None,
            title=title,
            description=description,
            priority=priority,
            effort=effort,
            status="pending",
            completed_at=None,
            start_at=schedule.start_at,
            due_at=schedule.due_at,
            all_day_date=schedule.all_day_date,
            version=1,
            reminder_semantic_generation=1,
        )

        reminder_row: Reminder | None = None
        if reminder.mode == "custom":
            reminder_row = Reminder.objects.create(
                user_id=auth_ctx.user_id,
                task_id=task.id,
                offset_minutes=reminder.offset_minutes,
                local_reminder_time=reminder.local_time,
            )

        now = now_fn()
        body = serialize_task_activity(
            task,
            category=category_record,
            reminder=reminder_row,
            now=now,
            display_tz=display_tz,
        )
        return IdempotentMutationResult(status_code=201, body=body)

    return execute_idempotent_mutation(
        session_key=session_key,
        idempotency_key=idempotency_key,
        operation="POST",
        normalized_path="/api/v1/tasks/",
        payload=raw_fingerprint_payload,
        display_timezone=display_timezone,
        mutate_fn=_mutate,
        now_fn=now_fn,
        before_commit_hook=before_commit_hook,
    )


def edit_standalone_task(
    *,
    session_key: str,
    task_id: UUID,
    expected_version: int,
    display_tz: ZoneInfo,
    title: Any = UNSET,
    description: Any = UNSET,
    category_id: Any = UNSET,
    priority: Any = UNSET,
    effort: Any = UNSET,
    schedule: Any = UNSET,
    reminder: Any = UNSET,
    now_fn: Callable[[], datetime] = timezone.now,
) -> dict[str, Any]:
    """Atomically edit an owned standalone task under canonical Rank 1->2->4->5->6.

    - Acquires Rank 4 `categories FOR SHARE` BEFORE Rank 5 `tasks FOR UPDATE`
      whenever assigning a non-null `category_id`.
    - Rejects stale `expected_version` with `TaskVersionConflictError` (0 writes).
    - Bumps `reminder_semantic_generation` ONLY when `schedule` or `reminder`
      actually changes (never for unrelated title/category/priority/effort edits).
    """
    with transaction.atomic():
        with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
            # Rank 4: Lock target category FOR SHARE BEFORE Rank 5 task lock!
            assigned_category: CategoryRecord | None = None
            if category_id is not UNSET and category_id is not None:
                with connection.cursor() as cur:
                    cur.execute(
                        """
                        SELECT id, name, version
                        FROM categories
                        WHERE id = %s AND user_id = %s
                        FOR SHARE
                        """,
                        (category_id, auth_ctx.user_id),
                    )
                    cat_row = cur.fetchone()
                    if cat_row is None:
                        raise TaskValidationError(
                            "category_id", "Selected category was not found."
                        )
                    assigned_category = CategoryRecord(
                        id=cat_row[0],
                        name=str(cat_row[1]),
                        version=int(cat_row[2]),
                    )

            # Rank 5: Lock owned task row FOR UPDATE.
            task = (
                Task.objects.select_for_update()
                .filter(id=task_id, user_id=auth_ctx.user_id)
                .first()
            )
            if task is None:
                raise TaskNotFoundError("Task not found.")

            if int(task.version) != expected_version:
                raise TaskVersionConflictError(current_version=int(task.version))

            # Rank 6: Lock any existing reminder row for this task.
            existing_reminder = (
                Reminder.objects.select_for_update()
                .filter(task_id=task.id, user_id=auth_ctx.user_id)
                .first()
            )

            # Determine effective schedule & reminder after applying patch.
            old_schedule = TaskScheduleInput(
                kind=_schedule_kind_of_task(task),
                all_day_date=task.all_day_date,
                start_at=task.start_at,
                due_at=task.due_at,
            )
            new_schedule: TaskScheduleInput = (
                schedule if schedule is not UNSET else old_schedule
            )

            old_reminder_input = _reminder_input_from_row(existing_reminder)
            new_reminder_input: TaskReminderInput = (
                reminder if reminder is not UNSET else old_reminder_input
            )

            validate_schedule_reminder_compatibility(
                schedule_kind=new_schedule.kind,
                reminder=new_reminder_input,
            )

            schedule_changed = new_schedule != old_schedule
            reminder_changed = new_reminder_input != old_reminder_input

            if title is not UNSET:
                task.title = title
            if description is not UNSET:
                task.description = description
            if category_id is not UNSET:
                task.category_id = (
                    assigned_category.id if assigned_category is not None else None
                )
            if priority is not UNSET:
                task.priority = priority
            if effort is not UNSET:
                task.effort = effort
            if schedule is not UNSET:
                task.start_at = new_schedule.start_at
                task.due_at = new_schedule.due_at
                task.all_day_date = new_schedule.all_day_date

            now = now_fn()
            task.version = int(task.version) + 1
            if schedule_changed or reminder_changed:
                task.reminder_semantic_generation = (
                    int(task.reminder_semantic_generation) + 1
                )
            task.updated_at = now
            task.save(
                update_fields=[
                    "title",
                    "description",
                    "category",
                    "priority",
                    "effort",
                    "start_at",
                    "due_at",
                    "all_day_date",
                    "version",
                    "reminder_semantic_generation",
                    "updated_at",
                ]
            )

            # Persist Rank 6 reminder changes.
            final_reminder = existing_reminder
            if reminder is not UNSET:
                if new_reminder_input.mode == "off":
                    if existing_reminder is not None:
                        existing_reminder.delete()
                    final_reminder = None
                else:
                    if existing_reminder is None:
                        final_reminder = Reminder.objects.create(
                            user_id=auth_ctx.user_id,
                            task_id=task.id,
                            offset_minutes=new_reminder_input.offset_minutes,
                            local_reminder_time=new_reminder_input.local_time,
                        )
                    else:
                        existing_reminder.offset_minutes = (
                            new_reminder_input.offset_minutes
                        )
                        existing_reminder.local_reminder_time = (
                            new_reminder_input.local_time
                        )
                        existing_reminder.updated_at = now
                        existing_reminder.save(
                            update_fields=[
                                "offset_minutes",
                                "local_reminder_time",
                                "updated_at",
                            ]
                        )
                        final_reminder = existing_reminder

            # Resolve final category representation for response.
            final_category: CategoryRecord | None = assigned_category
            if category_id is UNSET and task.category_id is not None:
                with connection.cursor() as cur:
                    cur.execute(
                        """
                        SELECT id, name, version
                        FROM categories
                        WHERE id = %s AND user_id = %s
                        """,
                        (task.category_id, auth_ctx.user_id),
                    )
                    row = cur.fetchone()
                    if row is not None:
                        final_category = CategoryRecord(
                            id=row[0], name=str(row[1]), version=int(row[2])
                        )

            return serialize_task_activity(
                task,
                category=final_category,
                reminder=final_reminder,
                now=now,
                display_tz=display_tz,
            )


def get_owned_task(
    *,
    session_key: str,
    task_id: UUID,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = timezone.now,
) -> dict[str, Any]:
    """Read an owner-scoped independent task under Rank 1/2 shared fence."""
    with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
        task = (
            Task.objects.select_related("category", "reminder_config")
            .filter(id=task_id, user_id=auth_ctx.user_id)
            .first()
        )
        if task is None:
            raise TaskNotFoundError("Task not found.")

        cat_record = (
            CategoryRecord(
                id=task.category.id,
                name=task.category.name,
                version=task.category.version,
            )
            if task.category is not None
            else None
        )
        return serialize_task_activity(
            task,
            category=cat_record,
            reminder=_get_reminder_safe(task),
            now=now_fn(),
            display_tz=display_tz,
        )


def list_inbox_tasks(
    *,
    session_key: str,
    display_timezone: str,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = timezone.now,
) -> dict[str, Any]:
    """Return owner's unscheduled independent pending tasks (`GET /api/v1/inbox/`)."""
    with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
        now = now_fn()
        tasks = (
            Task.objects.select_related("category", "reminder_config")
            .filter(
                user_id=auth_ctx.user_id,
                status="pending",
                start_at__isnull=True,
                due_at__isnull=True,
                all_day_date__isnull=True,
            )
            .order_by("-created_at", "id")
        )
        results: list[dict[str, Any]] = []
        for task in tasks:
            cat_record = (
                CategoryRecord(
                    id=task.category.id,
                    name=task.category.name,
                    version=task.category.version,
                )
                if task.category is not None
                else None
            )
            results.append(
                serialize_task_activity(
                    task,
                    category=cat_record,
                    reminder=_get_reminder_safe(task),
                    now=now,
                    display_tz=display_tz,
                )
            )

        return {
            "as_of": _format_utc_z(now),
            "display_timezone": display_timezone,
            "results": results,
        }


def list_standalone_activities(
    *,
    session_key: str,
    display_timezone: str,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = timezone.now,
) -> dict[str, Any]:
    """Return owner's standalone tasks (`GET /api/v1/activities/`)."""
    with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
        now = now_fn()
        tasks = (
            Task.objects.select_related("category", "reminder_config")
            .filter(user_id=auth_ctx.user_id)
            .order_by("-created_at", "id")
        )
        results: list[dict[str, Any]] = []
        snapshot_parts: list[str] = []
        for task in tasks:
            cat_record = (
                CategoryRecord(
                    id=task.category.id,
                    name=task.category.name,
                    version=task.category.version,
                )
                if task.category is not None
                else None
            )
            results.append(
                serialize_task_activity(
                    task,
                    category=cat_record,
                    reminder=_get_reminder_safe(task),
                    now=now,
                    display_tz=display_tz,
                )
            )
            snapshot_parts.append(f"{task.id}:{task.version}")

        from apps.tasks.recurrence.resolver import list_resolved_series_activities

        occ_items, occ_snap = list_resolved_series_activities(
            user_id=auth_ctx.user_id,
            now=now,
            display_tz=display_tz,
        )
        results.extend(occ_items)
        snapshot_parts.extend(occ_snap)

        snapshot = hashlib.sha256("|".join(snapshot_parts).encode("utf-8")).hexdigest()[
            :16
        ]
        return {
            "as_of": _format_utc_z(now),
            "display_timezone": display_timezone,
            "snapshot": snapshot,
            "next_cursor": None,
            "results": results,
        }


def delete_standalone_task(
    *,
    session_key: str,
    task_id: UUID,
    expected_version: int,
    idempotency_key: str,
    now_fn: Callable[[], datetime] = timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> IdempotentExecutionOutcome:
    """Hard-delete an owned standalone task under Rank 3 idempotency & Rank 5 lock.

    Associated `reminders` rows are removed atomically via the database
    composite FK `(user_id, task_id) ON DELETE CASCADE`.
    """

    def _mutate(auth_ctx: AuthorizedSession) -> IdempotentMutationResult:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT id, version
                FROM tasks
                WHERE id = %s AND user_id = %s
                FOR UPDATE
                """,
                (task_id, auth_ctx.user_id),
            )
            row = cur.fetchone()
            if row is None:
                raise TaskNotFoundError("Task not found.")

            _, current_version = row
            if int(current_version) != expected_version:
                raise TaskVersionConflictError(current_version=int(current_version))

            cur.execute(
                "DELETE FROM tasks WHERE id = %s AND user_id = %s",
                (task_id, auth_ctx.user_id),
            )

        return IdempotentMutationResult(status_code=204, body=None)

    return execute_idempotent_mutation(
        session_key=session_key,
        idempotency_key=idempotency_key,
        operation="DELETE",
        normalized_path=f"/api/v1/tasks/{task_id}/",
        target_id=task_id,
        expected_version=expected_version,
        payload={},
        mutate_fn=_mutate,
        now_fn=now_fn,
        before_commit_hook=before_commit_hook,
    )


def complete_standalone_task(
    *,
    session_key: str,
    task_id: UUID,
    expected_version: int,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = timezone.now,
) -> dict[str, Any]:
    """Mark an owned standalone task completed under Rank 5 lock with version check.

    Preserves schedule, category, priority, effort, and reminder configuration.
    """
    now = now_fn()
    with transaction.atomic():
        with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
            try:
                task = (
                    Task.objects.select_for_update(of=("self",))
                    .select_related("category", "reminder_config")
                    .get(id=task_id, user_id=auth_ctx.user_id)
                )
            except Task.DoesNotExist as exc:
                raise TaskNotFoundError("Task not found.") from exc

            if int(task.version) != expected_version:
                raise TaskVersionConflictError(current_version=int(task.version))

            status_changed = task.status != "completed"
            task.status = "completed"
            if task.completed_at is None:
                task.completed_at = now
            task.version = int(task.version) + 1
            if status_changed:
                task.reminder_semantic_generation = (
                    int(task.reminder_semantic_generation) + 1
                )
            task.updated_at = now
            task.save(
                update_fields=[
                    "status",
                    "completed_at",
                    "version",
                    "reminder_semantic_generation",
                    "updated_at",
                ]
            )

            cat_record = (
                CategoryRecord(
                    id=task.category.id,
                    name=task.category.name,
                    version=task.category.version,
                )
                if task.category is not None
                else None
            )
            return serialize_task_activity(
                task,
                category=cat_record,
                reminder=_get_reminder_safe(task),
                now=now,
                display_tz=display_tz,
            )


def reopen_standalone_task(
    *,
    session_key: str,
    task_id: UUID,
    expected_version: int,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = timezone.now,
) -> dict[str, Any]:
    """Reopen an owned standalone task to pending under Rank 5 lock with version check.

    Clears `completed_at` while preserving schedule, category, priority, effort,
    and reminder configuration.
    """
    now = now_fn()
    with transaction.atomic():
        with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
            try:
                task = (
                    Task.objects.select_for_update(of=("self",))
                    .select_related("category", "reminder_config")
                    .get(id=task_id, user_id=auth_ctx.user_id)
                )
            except Task.DoesNotExist as exc:
                raise TaskNotFoundError("Task not found.") from exc

            if int(task.version) != expected_version:
                raise TaskVersionConflictError(current_version=int(task.version))

            status_changed = task.status != "pending"
            task.status = "pending"
            task.completed_at = None
            task.version = int(task.version) + 1
            if status_changed:
                task.reminder_semantic_generation = (
                    int(task.reminder_semantic_generation) + 1
                )
            task.updated_at = now
            task.save(
                update_fields=[
                    "status",
                    "completed_at",
                    "version",
                    "reminder_semantic_generation",
                    "updated_at",
                ]
            )

            cat_record = (
                CategoryRecord(
                    id=task.category.id,
                    name=task.category.name,
                    version=task.category.version,
                )
                if task.category is not None
                else None
            )
            return serialize_task_activity(
                task,
                category=cat_record,
                reminder=_get_reminder_safe(task),
                now=now,
                display_tz=display_tz,
            )


def duplicate_task_draft(
    *,
    session_key: str,
    task_id: UUID,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = timezone.now,
) -> dict[str, Any]:
    """Read-only projection of an unsaved independent duplicate draft.

    Performs ZERO database writes. Copies approved fields (title, description,
    category_id, priority, effort, schedule, compatible reminder) with no ID,
    no saved status/completed_at, and no recurrence.
    """
    del display_tz  # Wire schedule uses canonical UTC Z / floating YYYY-MM-DD
    with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
        try:
            task = Task.objects.select_related("reminder_config").get(
                id=task_id, user_id=auth_ctx.user_id
            )
        except Task.DoesNotExist as exc:
            raise TaskNotFoundError("Task not found.") from exc

        sched_kind = _schedule_kind_of_task(task)
        if sched_kind == "timed":
            schedule_wire: dict[str, Any] = {
                "kind": "timed",
                "start_at": _format_utc_z(task.start_at),
                "due_at": _format_utc_z(task.due_at),
            }
        elif sched_kind == "all_day":
            schedule_wire = {
                "kind": "all_day",
                "date": task.all_day_date.isoformat(),
            }
        else:
            schedule_wire = {"kind": "unscheduled"}

        reminder_row = _get_reminder_safe(task)
        if reminder_row is None or sched_kind == "unscheduled":
            reminder_wire: dict[str, Any] = {"mode": "off"}
        elif sched_kind == "timed" and reminder_row.offset_minutes is not None:
            reminder_wire = {
                "mode": "custom",
                "timing": {
                    "kind": "timed",
                    "offset_minutes": int(reminder_row.offset_minutes),
                },
            }
        elif sched_kind == "all_day" and reminder_row.local_reminder_time is not None:
            reminder_wire = {
                "mode": "custom",
                "timing": {
                    "kind": "all_day",
                    "local_time": reminder_row.local_reminder_time.strftime("%H:%M"),
                },
            }
        else:
            reminder_wire = {"mode": "off"}

        draft_task: dict[str, Any] = {
            "title": task.title,
            "description": task.description,
            "category_id": str(task.category_id) if task.category_id else None,
            "priority": task.priority,
            "effort": task.effort,
            "schedule": schedule_wire,
            "reminder": reminder_wire,
        }
        return {"task": draft_task}


__all__ = [
    "MAX_TIMED_DURATION",
    "TASK_DESCRIPTION_MAX_LENGTH",
    "TASK_EFFORT_VALUES",
    "TASK_PRIORITY_VALUES",
    "TASK_TITLE_MAX_LENGTH",
    "TIMED_REMINDER_OFFSET_MINUTES",
    "UNSET",
    "TaskError",
    "TaskNotFoundError",
    "TaskReminderIncompatibleError",
    "TaskReminderInput",
    "TaskScheduleInput",
    "TaskValidationError",
    "TaskVersionConflictError",
    "complete_standalone_task",
    "create_standalone_task",
    "delete_standalone_task",
    "duplicate_task_draft",
    "edit_standalone_task",
    "get_owned_task",
    "list_inbox_tasks",
    "list_standalone_activities",
    "reopen_standalone_task",
]
