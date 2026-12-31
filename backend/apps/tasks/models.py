"""Frozen Task and Recurrence persistence models (`tasks`, `recurring_series`,
`recurrence_segments`, `recurrence_segment_sources`,
`recurrence_exclusion_ranges`, `occurrence_states`).

Implements the Phase 06.1 frozen domain schema (V24) with zero occurrence
materialization.
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import F, Q

TASK_PRIORITY_VALUES = ("low", "medium", "high")
TASK_EFFORT_VALUES = ("low", "medium", "high")
TASK_STATUS_VALUES = ("pending", "completed")

RECURRENCE_FREQUENCY_VALUES = ("daily", "weekly", "monthly", "yearly")
RECURRENCE_END_TYPE_VALUES = ("never", "date", "count")
SEGMENT_SOURCE_MATCH_MODE_VALUES = ("copy", "date", "explicit_anchor")
OCCURRENCE_DISPOSITION_VALUES = ("active", "excluded", "detached")
OCCURRENCE_REMINDER_MODE_VALUES = ("inherit", "off", "custom")
OCCURRENCE_OVERRIDE_FIELDS = (
    "title",
    "description",
    "category",
    "priority",
    "effort",
    "schedule",
)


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
    detached_from_occurrence_id = models.UUIDField(null=True, blank=True)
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


class RecurringSeries(models.Model):
    """Permanent lineage root and lock/version aggregate (`recurring_series`)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="recurring_series",
        db_index=False,
    )
    version = models.BigIntegerField(default=1)
    reminder_semantic_generation = models.BigIntegerField(default=1)
    is_stopped = models.BooleanField(default=False)
    stopped_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "recurring_series"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "id"],
                name="recurring_series_user_id_uq",
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name="recurring_series_version_positive_chk",
            ),
            models.CheckConstraint(
                condition=Q(reminder_semantic_generation__gte=1),
                name="recurring_series_reminder_sem_gen_positive_chk",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(is_stopped=False) & Q(stopped_at__isnull=True))
                    | (Q(is_stopped=True) & Q(stopped_at__isnull=False))
                ),
                name="recurring_series_stopped_state_chk",
            ),
        ]
        indexes = [
            models.Index(
                fields=["user", "created_at"],
                name="rec_series_user_created_idx",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"RecurringSeries(id={self.id}, version={self.version}, "
            f"stopped={self.is_stopped})"
        )


class RecurrenceSegment(models.Model):
    """Immutable scheduling descriptor / live slice (`recurrence_segments`)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="recurrence_segments",
        db_index=False,
    )
    series = models.ForeignKey(
        RecurringSeries,
        on_delete=models.RESTRICT,
        related_name="segments",
        db_index=False,
    )
    active_order = models.IntegerField(null=True, blank=True)
    title = models.CharField(max_length=200)
    description = models.TextField(null=True, blank=True)
    category = models.ForeignKey(
        "categories.Category",
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="recurrence_segments",
        db_index=False,
    )
    priority = models.CharField(max_length=16, null=True, blank=True)
    effort = models.CharField(max_length=16, null=True, blank=True)
    frequency = models.CharField(max_length=16)
    interval_step = models.IntegerField(default=1)
    anchor_date = models.DateField()
    first_occurrence_date = models.DateField()
    weekdays = ArrayField(models.IntegerField(), null=True, blank=True)
    end_type = models.CharField(max_length=16, default="never")
    end_date = models.DateField(null=True, blank=True)
    end_count = models.IntegerField(null=True, blank=True)
    start_index = models.IntegerField(default=0)
    end_index_exclusive = models.IntegerField(null=True, blank=True)
    local_start_time = models.TimeField(null=True, blank=True)
    duration_minutes = models.IntegerField(null=True, blank=True)
    origin_timezone = models.CharField(max_length=100, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "recurrence_segments"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "id"],
                name="recurrence_segments_user_id_uq",
            ),
            models.UniqueConstraint(
                fields=["user", "series", "id"],
                name="recurrence_segments_user_series_id_uq",
            ),
            models.UniqueConstraint(
                fields=["series", "active_order"],
                condition=Q(active_order__isnull=False),
                name="segments_live_order_uq",
            ),
            models.CheckConstraint(
                condition=Q(active_order__isnull=True) | Q(active_order__gte=0),
                name="segments_active_order_nonneg_chk",
            ),
            models.CheckConstraint(
                condition=Q(priority__isnull=True)
                | Q(priority__in=TASK_PRIORITY_VALUES),
                name="segments_priority_enum_chk",
            ),
            models.CheckConstraint(
                condition=Q(effort__isnull=True) | Q(effort__in=TASK_EFFORT_VALUES),
                name="segments_effort_enum_chk",
            ),
            models.CheckConstraint(
                condition=Q(frequency__in=RECURRENCE_FREQUENCY_VALUES),
                name="segments_frequency_enum_chk",
            ),
            models.CheckConstraint(
                condition=Q(interval_step__gte=1) & Q(interval_step__lte=99),
                name="segments_interval_range_chk",
            ),
            models.CheckConstraint(
                condition=Q(first_occurrence_date__gte=F("anchor_date")),
                name="segments_first_occ_gte_anchor_chk",
            ),
            models.CheckConstraint(
                condition=Q(end_type__in=RECURRENCE_END_TYPE_VALUES),
                name="segments_end_type_enum_chk",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        Q(end_type="never")
                        & Q(end_date__isnull=True)
                        & Q(end_count__isnull=True)
                    )
                    | (
                        Q(end_type="date")
                        & Q(end_date__isnull=False)
                        & Q(end_count__isnull=True)
                        & Q(end_date__gte=F("first_occurrence_date"))
                    )
                    | (
                        Q(end_type="count")
                        & Q(end_date__isnull=True)
                        & Q(end_count__isnull=False)
                        & Q(end_count__gte=1)
                        & Q(end_count__lte=999)
                    )
                ),
                name="segments_end_condition_chk",
            ),
            models.CheckConstraint(
                condition=Q(start_index__gte=0),
                name="segments_start_index_nonneg_chk",
            ),
            models.CheckConstraint(
                condition=Q(end_index_exclusive__isnull=True)
                | Q(end_index_exclusive__gt=F("start_index")),
                name="segments_end_index_gt_start_chk",
            ),
            models.CheckConstraint(
                condition=Q(duration_minutes__isnull=True)
                | (Q(duration_minutes__gte=1) & Q(duration_minutes__lte=1439)),
                name="segments_duration_range_chk",
            ),
        ]
        indexes = [
            models.Index(
                fields=["user", "category"],
                name="segments_user_category_idx",
            ),
            models.Index(
                fields=["user", "series"],
                name="segments_user_series_idx",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"RecurrenceSegment(id={self.id}, series_id={self.series_id}, "
            f"order={self.active_order})"
        )


class RecurrenceSegmentSource(models.Model):
    """Immutable provenance edge between segments (`recurrence_segment_sources`)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="recurrence_segment_sources",
        db_index=False,
    )
    series = models.ForeignKey(
        RecurringSeries,
        on_delete=models.RESTRICT,
        related_name="segment_sources",
        db_index=False,
    )
    target_segment = models.ForeignKey(
        RecurrenceSegment,
        on_delete=models.RESTRICT,
        related_name="incoming_sources",
        db_index=False,
    )
    source_segment = models.ForeignKey(
        RecurrenceSegment,
        on_delete=models.RESTRICT,
        related_name="outgoing_sources",
        db_index=False,
    )
    source_order = models.IntegerField()
    source_start_index = models.IntegerField()
    source_end_index_exclusive = models.IntegerField(null=True, blank=True)
    target_start_index = models.IntegerField(default=0)
    target_end_index_exclusive = models.IntegerField(null=True, blank=True)
    match_mode = models.CharField(max_length=20)

    class Meta:
        db_table = "recurrence_segment_sources"
        constraints = [
            models.UniqueConstraint(
                fields=["target_segment", "source_order"],
                name="segment_sources_target_order_uq",
            ),
            models.CheckConstraint(
                condition=Q(source_order__gte=0),
                name="segment_sources_order_nonneg_chk",
            ),
            models.CheckConstraint(
                condition=Q(source_start_index__gte=0),
                name="segment_sources_src_start_nonneg_chk",
            ),
            models.CheckConstraint(
                condition=Q(source_end_index_exclusive__isnull=True)
                | Q(source_end_index_exclusive__gt=F("source_start_index")),
                name="segment_sources_src_end_gt_start_chk",
            ),
            models.CheckConstraint(
                condition=Q(target_start_index__gte=0),
                name="segment_sources_tgt_start_nonneg_chk",
            ),
            models.CheckConstraint(
                condition=Q(target_end_index_exclusive__isnull=True)
                | Q(target_end_index_exclusive__gt=F("target_start_index")),
                name="segment_sources_tgt_end_gt_start_chk",
            ),
            models.CheckConstraint(
                condition=Q(match_mode__in=SEGMENT_SOURCE_MATCH_MODE_VALUES),
                name="segment_sources_match_mode_enum_chk",
            ),
            models.CheckConstraint(
                condition=~Q(target_segment=F("source_segment")),
                name="segment_sources_distinct_segments_chk",
            ),
        ]
        indexes = [
            models.Index(
                fields=["source_segment"],
                name="segment_sources_source_idx",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"RecurrenceSegmentSource(target={self.target_segment_id}, "
            f"source={self.source_segment_id}, mode={self.match_mode})"
        )


class RecurrenceExclusionRange(models.Model):
    """Durable scoped-deletion range marker (`recurrence_exclusion_ranges`)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="recurrence_exclusion_ranges",
        db_index=False,
    )
    series = models.ForeignKey(
        RecurringSeries,
        on_delete=models.RESTRICT,
        related_name="exclusion_ranges",
        db_index=False,
    )
    source_segment = models.ForeignKey(
        RecurrenceSegment,
        on_delete=models.RESTRICT,
        related_name="exclusion_ranges",
        db_index=False,
    )
    start_index = models.IntegerField()
    end_index_exclusive = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "recurrence_exclusion_ranges"
        constraints = [
            models.CheckConstraint(
                condition=Q(start_index__gte=0),
                name="exclusion_ranges_start_nonneg_chk",
            ),
            models.CheckConstraint(
                condition=Q(end_index_exclusive__isnull=True)
                | Q(end_index_exclusive__gt=F("start_index")),
                name="exclusion_ranges_end_gt_start_chk",
            ),
        ]
        indexes = [
            models.Index(
                fields=["source_segment", "start_index"],
                name="exclusion_ranges_source_idx",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"RecurrenceExclusionRange(segment={self.source_segment_id}, "
            f"[{self.start_index}, {self.end_index_exclusive}))"
        )


class OccurrenceState(models.Model):
    """Sparse state, overrides, snapshots, and suppression (`occurrence_states`)."""

    occurrence_id = models.UUIDField(primary_key=True, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="occurrence_states",
        db_index=False,
    )
    series = models.ForeignKey(
        RecurringSeries,
        on_delete=models.RESTRICT,
        related_name="occurrence_states",
        db_index=False,
    )
    origin_segment = models.ForeignKey(
        RecurrenceSegment,
        on_delete=models.RESTRICT,
        related_name="origin_occurrence_states",
        db_index=False,
    )
    original_slot_date = models.DateField()
    last_segment = models.ForeignKey(
        RecurrenceSegment,
        on_delete=models.RESTRICT,
        related_name="last_occurrence_states",
        db_index=False,
    )
    last_slot_index = models.IntegerField()
    disposition = models.CharField(max_length=16, default="active")
    status = models.CharField(max_length=16, null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    snapshot_start_at = models.DateTimeField(null=True, blank=True)
    snapshot_due_at = models.DateTimeField(null=True, blank=True)
    snapshot_all_day_date = models.DateField(null=True, blank=True)
    override_mask = ArrayField(models.TextField(), default=list, blank=True)
    override_title = models.CharField(max_length=200, null=True, blank=True)
    override_description = models.TextField(null=True, blank=True)
    override_category = models.ForeignKey(
        "categories.Category",
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="override_occurrence_states",
        db_index=False,
    )
    override_priority = models.CharField(max_length=16, null=True, blank=True)
    override_effort = models.CharField(max_length=16, null=True, blank=True)
    override_start_at = models.DateTimeField(null=True, blank=True)
    override_due_at = models.DateTimeField(null=True, blank=True)
    override_all_day_date = models.DateField(null=True, blank=True)
    reminder_mode = models.CharField(max_length=16, null=True, blank=True)
    version = models.BigIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "occurrence_states"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "occurrence_id"],
                name="occurrence_states_user_occ_uq",
            ),
            models.UniqueConstraint(
                fields=["origin_segment", "original_slot_date"],
                name="occurrence_states_birth_uq",
            ),
            models.UniqueConstraint(
                fields=["last_segment", "last_slot_index"],
                name="occurrence_states_assignment_uq",
            ),
            models.CheckConstraint(
                condition=Q(last_slot_index__gte=0),
                name="occ_states_last_slot_nonneg_chk",
            ),
            models.CheckConstraint(
                condition=Q(disposition__in=OCCURRENCE_DISPOSITION_VALUES),
                name="occ_states_disposition_enum_chk",
            ),
            models.CheckConstraint(
                condition=Q(status__isnull=True) | Q(status__in=TASK_STATUS_VALUES),
                name="occ_states_status_enum_chk",
            ),
            models.CheckConstraint(
                condition=Q(override_priority__isnull=True)
                | Q(override_priority__in=TASK_PRIORITY_VALUES),
                name="occ_states_override_priority_enum_chk",
            ),
            models.CheckConstraint(
                condition=Q(override_effort__isnull=True)
                | Q(override_effort__in=TASK_EFFORT_VALUES),
                name="occ_states_override_effort_enum_chk",
            ),
            models.CheckConstraint(
                condition=Q(reminder_mode__isnull=True)
                | Q(reminder_mode__in=OCCURRENCE_REMINDER_MODE_VALUES),
                name="occ_states_reminder_mode_enum_chk",
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name="occ_states_version_positive_chk",
            ),
        ]
        indexes = [
            models.Index(
                fields=["user", "override_category"],
                condition=Q(override_category__isnull=False),
                name="occ_states_override_cat_idx",
            ),
            models.Index(
                fields=["user", "series", "original_slot_date"],
                name="occ_states_series_date_idx",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"OccurrenceState(id={self.occurrence_id}, disposition={self.disposition}, "
            f"status={self.status}, version={self.version})"
        )
