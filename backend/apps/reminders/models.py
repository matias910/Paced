"""Reminder configuration model (`reminders`).

Implements the frozen Phase 06.1 dual-XOR owner contract:
- Exactly one owner among (`task`, `segment`, `occurrence`).
- Timing XOR: either `offset_minutes` (approved timed presets) OR
  `local_reminder_time` (all-day local wall time, minute precision).
- Same-owner composite FKs to `tasks`, `recurrence_segments`, and
  `occurrence_states` (`ON DELETE CASCADE`).
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

TIMED_REMINDER_OFFSET_MINUTES = (0, 5, 15, 30, 60, 1440)


class Reminder(models.Model):
    """Owner-scoped reminder configuration (`reminders`)."""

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
        null=True,
        blank=True,
        related_name="reminder_config",
        db_index=False,
    )
    segment = models.OneToOneField(
        "tasks.RecurrenceSegment",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="reminder_config",
        db_index=False,
    )
    occurrence = models.OneToOneField(
        "tasks.OccurrenceState",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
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
            models.UniqueConstraint(
                fields=["user", "segment"],
                name="reminders_user_segment_uq",
            ),
            models.UniqueConstraint(
                fields=["user", "occurrence"],
                name="reminders_user_occurrence_uq",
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
        return (
            f"Reminder(id={self.id}, task_id={self.task_id}, "
            f"segment_id={self.segment_id}, occurrence_id={self.occurrence_id})"
        )
