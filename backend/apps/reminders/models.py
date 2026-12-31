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


REMINDER_ACTIVITY_KIND_VALUES = ("task", "occurrence")


class ReminderObservation(models.Model):
    """Short-lived pre-trigger observation continuity record (`reminder_observations`).

    Binds an ephemeral document observer to an owned authenticated session,
    active `auth_epoch`, canonical activity identity (including virtual
    occurrences with no row in `occurrence_states`), logical entitlement
    `trigger_digest`, and semantic `context_digest`.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        db_column="owner_id",
        related_name="reminder_observations",
        db_index=False,
    )
    authenticated_session = models.ForeignKey(
        "accounts.AuthenticatedSession",
        on_delete=models.CASCADE,
        db_column="authenticated_session_id",
        related_name="reminder_observations",
        db_index=False,
    )
    auth_epoch = models.BigIntegerField()
    observer_id = models.UUIDField()
    activity_kind = models.CharField(max_length=16)
    activity_id = models.UUIDField()
    trigger_digest = models.BinaryField()
    context_digest = models.BinaryField()
    trigger_at = models.DateTimeField()
    first_observed_at = models.DateTimeField()
    last_observed_at = models.DateTimeField()
    expires_at = models.DateTimeField()

    class Meta:
        db_table = "reminder_observations"
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "owner",
                    "authenticated_session",
                    "observer_id",
                    "trigger_digest",
                    "context_digest",
                ],
                name="rem_obs_owner_sess_obs_digests_uq",
            ),
            models.CheckConstraint(
                condition=Q(auth_epoch__gt=0),
                name="rem_obs_auth_epoch_pos_chk",
            ),
            models.CheckConstraint(
                condition=Q(activity_kind__in=REMINDER_ACTIVITY_KIND_VALUES),
                name="rem_obs_activity_kind_chk",
            ),
            models.CheckConstraint(
                condition=Q(first_observed_at__lt=models.F("trigger_at")),
                name="rem_obs_first_before_trigger_chk",
            ),
            models.CheckConstraint(
                condition=Q(last_observed_at__gte=models.F("first_observed_at")),
                name="rem_obs_last_gte_first_chk",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__gt=models.F("last_observed_at")),
                name="rem_obs_expires_gt_last_chk",
            ),
        ]
        indexes = [
            models.Index(
                fields=["owner", "authenticated_session", "expires_at"],
                name="rem_obs_owner_sess_exp_idx",
            ),
            models.Index(
                fields=["expires_at"],
                name="rem_obs_expires_idx",
            ),
            models.Index(
                fields=["owner", "trigger_digest"],
                name="rem_obs_owner_trigger_idx",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"ReminderObservation(id={self.id}, owner_id={self.owner_id}, "
            f"kind={self.activity_kind}, activity_id={self.activity_id})"
        )


class ReminderDeliveryClaim(models.Model):
    """Account-wide consumed reminder admission (`reminder_delivery_claims`).

    Enforces FR04 one account-wide entitlement per logical trigger via
    `UNIQUE (owner_id, trigger_digest)`. Intentionally has NO FK cascade to
    `tasks` or `occurrence_states` so consumed claims survive task deletion,
    completion, edits, and session logout until `expires_at` (>= 24h after
    last possible global eligibility). Hard account deletion cascades via
    `owner_id`.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        db_column="owner_id",
        related_name="reminder_delivery_claims",
        db_index=False,
    )
    activity_kind = models.CharField(max_length=16)
    activity_id = models.UUIDField()
    trigger_digest = models.BinaryField()
    trigger_at = models.DateTimeField()
    admitted_at = models.DateTimeField()
    grant_expires_at = models.DateTimeField()
    expires_at = models.DateTimeField()

    class Meta:
        db_table = "reminder_delivery_claims"
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "trigger_digest"],
                name="rem_claims_owner_trigger_uq",
            ),
            models.CheckConstraint(
                condition=Q(activity_kind__in=REMINDER_ACTIVITY_KIND_VALUES),
                name="rem_claims_activity_kind_chk",
            ),
            models.CheckConstraint(
                condition=Q(admitted_at__gte=models.F("trigger_at")),
                name="rem_claims_admitted_gte_trig_chk",
            ),
            models.CheckConstraint(
                condition=Q(grant_expires_at__gte=models.F("admitted_at")),
                name="rem_claims_grant_gte_admit_chk",
            ),
        ]
        indexes = [
            models.Index(
                fields=["expires_at"],
                name="rem_claims_expires_idx",
            ),
            models.Index(
                fields=["owner", "expires_at"],
                name="rem_claims_owner_exp_idx",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"ReminderDeliveryClaim(id={self.id}, owner_id={self.owner_id}, "
            f"kind={self.activity_kind}, activity_id={self.activity_id})"
        )
