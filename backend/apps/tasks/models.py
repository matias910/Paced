"""Frozen standalone Task persistence model (`tasks`).

Strictly implements the Phase 06.1 frozen `tasks` schema without any
speculative recurrence columns (recurrence arrives in Phase 06.4).
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

TASK_PRIORITY_VALUES = ("low", "medium", "high")
TASK_EFFORT_VALUES = ("low", "medium", "high")
TASK_STATUS_VALUES = ("pending", "completed")


class Task(models.Model):
    """Owner-scoped independent task (`tasks`).

    Database-enforced invariants:
    - `UNIQUE (user_id, id)` for same-owner composite FKs (`reminders`).
    - Composite same-owner FK `(user_id, category_id) -> categories(user_id, id)
      ON DELETE RESTRICT` (added via PostgreSQL migration `RunSQL`).
    - Trimmed nonblank title `1..200` chars; optional description `<= 2000`.
    - `priority` and `effort` NULL or in `('low', 'medium', 'high')`.
    - `status` in `('pending', 'completed')` with strict `completed_at` pairing.
    - Schedule 3-way invariant: unscheduled, all-day, or timed (`due_at > start_at`
      and `due_at - start_at <= 23h59m`).
    - `version >= 1` and `reminder_semantic_generation >= 1`.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tasks",
        db_index=False,
    )
    category = models.ForeignKey(
        "categories.Category",
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="tasks",
        db_index=False,
    )
    title = models.CharField(max_length=200)
    description = models.TextField(null=True, blank=True)
    priority = models.CharField(max_length=16, null=True, blank=True)
    effort = models.CharField(max_length=16, null=True, blank=True)
    status = models.CharField(max_length=16, default="pending")
    completed_at = models.DateTimeField(null=True, blank=True)
    start_at = models.DateTimeField(null=True, blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    all_day_date = models.DateField(null=True, blank=True)
    version = models.BigIntegerField(default=1)
    reminder_semantic_generation = models.BigIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "tasks"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "id"],
                name="tasks_user_id_uq",
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name="tasks_version_positive_chk",
            ),
            models.CheckConstraint(
                condition=Q(reminder_semantic_generation__gte=1),
                name="tasks_reminder_sem_gen_positive_chk",
            ),
            models.CheckConstraint(
                condition=Q(priority__isnull=True)
                | Q(priority__in=TASK_PRIORITY_VALUES),
                name="tasks_priority_enum_chk",
            ),
            models.CheckConstraint(
                condition=Q(effort__isnull=True) | Q(effort__in=TASK_EFFORT_VALUES),
                name="tasks_effort_enum_chk",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(status="pending") & Q(completed_at__isnull=True))
                    | (Q(status="completed") & Q(completed_at__isnull=False))
                ),
                name="tasks_status_completed_at_chk",
            ),
        ]
        indexes = [
            models.Index(
                fields=["user", "status", "created_at"],
                name="tasks_user_status_created_idx",
            ),
            models.Index(
                fields=["user", "category"],
                name="tasks_user_category_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"Task(id={self.id}, title={self.title!r}, version={self.version})"
