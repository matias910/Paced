"""Standalone task reminder configuration model (`reminders`).

Phase 06.3 T04 scope:
  Persists standalone task reminder configuration only (`task` owner).
  Recurrence segment/occurrence owner FKs arrive in Phase 06.4, and
  browser delivery/claims arrive in Phase 06.5.
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

TIMED_REMINDER_OFFSET_MINUTES = (0, 5, 15, 30, 60, 1440)


class Reminder(models.Model):
    """Owner-scoped reminder configuration (`reminders`).

    Database-enforced invariants:
    - `UNIQUE (user_id, task_id)` (at most one configured reminder per task).
    - Composite same-owner FK `(user_id, task_id) -> tasks(user_id, id)
      ON DELETE CASCADE` (added in migration `RunSQL`).
    - Timing XOR: either `offset_minutes` (in approved timed presets) OR
      `local_reminder_time` (all-day local wall time, minute precision).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reminders",
        db_index=False,
    )
    task = models.OneToOneField(
        "tasks.Task",
        on_delete=models.CASCADE,
        related_name="reminder_config",
        db_index=False,
    )
    offset_minutes = models.IntegerField(null=True, blank=True)
    local_reminder_time = models.TimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "reminders"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "task"],
                name="reminders_user_task_uq",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        Q(offset_minutes__in=TIMED_REMINDER_OFFSET_MINUTES)
                        & Q(local_reminder_time__isnull=True)
                    )
                    | (
                        Q(offset_minutes__isnull=True)
                        & Q(local_reminder_time__isnull=False)
                    )
                ),
                name="reminders_timing_xor_chk",
            ),
        ]

    def __str__(self) -> str:
        return f"Reminder(id={self.id}, task_id={self.task_id})"
