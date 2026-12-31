"""Standalone task domain services (T03: create, get, and minimal Inbox read)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import timezone as dt_timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.db import connection
from django.utils import timezone

from apps.accounts.sessions import AuthorizedSession, authorized_session
from apps.categories.services import CategoryRecord
from apps.core.idempotency import (
    IdempotentExecutionOutcome,
    IdempotentMutationResult,
    execute_idempotent_mutation,
)
from apps.tasks.models import TASK_EFFORT_VALUES, TASK_PRIORITY_VALUES, Task

TASK_TITLE_MAX_LENGTH = 200
TASK_DESCRIPTION_MAX_LENGTH = 2000
MAX_TIMED_DURATION = timedelta(hours=23, minutes=59)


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


class TaskReminderIncompatibleError(TaskError):
    """Raised when reminder configuration is incompatible with schedule."""


@dataclass(frozen=True, slots=True)
class TaskScheduleInput:
    kind: str  # "unscheduled" | "all_day" | "timed"
    all_day_date: date | None = None
    start_at: datetime | None = None
    due_at: datetime | None = None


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


def serialize_task_activity(
    task: Task,
    *,
    category: CategoryRecord | None,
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
        "reminder": {
            "mode": "off",
            "effective_timing": None,
        },
        "version": str(task.version),
        "type": "task",
        "schedule": schedule,
    }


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
    now_fn: Callable[[], datetime] = timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> IdempotentExecutionOutcome:
    """Atomically create an independent task under Rank 1..5 lock order.

    Lock order:
      Rank 1: `account_security` (`FOR SHARE`)
      Rank 2: `django_session` + `authenticated_sessions` (`FOR SHARE`)
      Rank 3: `idempotency_ledger` (atomic unique reservation)
      Rank 4: `categories` (`FOR SHARE` when `category_id` is provided)
      Rank 5: `tasks` (`INSERT`)
    """

    def _mutate(auth_ctx: AuthorizedSession) -> IdempotentMutationResult:
        category_record: CategoryRecord | None = None
        if category_id is not None:
            # Rank 4: lock owned category FOR SHARE to prevent concurrent delete race
            # and enforce strict same-owner category isolation.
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

        now = now_fn()
        body = serialize_task_activity(
            task,
            category=category_record,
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
            Task.objects.select_related("category")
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
            Task.objects.select_related("category")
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
                    now=now,
                    display_tz=display_tz,
                )
            )

        return {
            "as_of": _format_utc_z(now),
            "display_timezone": display_timezone,
            "results": results,
        }


__all__ = [
    "MAX_TIMED_DURATION",
    "TASK_DESCRIPTION_MAX_LENGTH",
    "TASK_EFFORT_VALUES",
    "TASK_PRIORITY_VALUES",
    "TASK_TITLE_MAX_LENGTH",
    "TaskError",
    "TaskNotFoundError",
    "TaskReminderIncompatibleError",
    "TaskScheduleInput",
    "TaskValidationError",
    "create_standalone_task",
    "get_owned_task",
    "list_inbox_tasks",
]
