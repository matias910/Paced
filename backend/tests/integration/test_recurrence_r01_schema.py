"""R01 PostgreSQL schema inventory and negative constraint tests."""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from uuid import uuid4

import pytest
from django.db import IntegrityError, connection, transaction

from apps.accounts.services import create_account
from apps.categories.models import Category
from apps.reminders.models import Reminder
from apps.tasks.models import (
    OccurrenceState,
    RecurrenceExclusionRange,
    RecurrenceSegment,
    RecurrenceSegmentSource,
    RecurringSeries,
    Task,
)
from apps.tasks.recurrence import derive_occurrence_id

pytestmark = pytest.mark.django_db


def _make_user(prefix: str):
    return create_account(
        email=f"{prefix}-{uuid4().hex[:8]}@example.com",
        password="StrongPassword!12345",
    ).user


def _make_series_and_segment(user, *, active_order: int | None = 0, **seg_kwargs):
    series = RecurringSeries.objects.create(user=user)
    defaults = {
        "user": user,
        "series": series,
        "active_order": active_order,
        "title": "Daily standup",
        "frequency": "daily",
        "interval_step": 1,
        "anchor_date": date(2026, 1, 1),
        "first_occurrence_date": date(2026, 1, 1),
        "end_type": "never",
        "start_index": 0,
    }
    defaults.update(seg_kwargs)
    segment = RecurrenceSegment.objects.create(**defaults)
    return series, segment


def test_r01_schema_inventory_tables_functions_and_constraints() -> None:
    """Verify frozen recurrence tables, functions, indexes, and FKs exist in PG."""
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
            """
        )
        tables = {row[0] for row in cur.fetchall()}

        expected_tables = {
            "tasks",
            "recurring_series",
            "recurrence_segments",
            "recurrence_segment_sources",
            "recurrence_exclusion_ranges",
            "occurrence_states",
            "reminders",
        }
        assert expected_tables.issubset(tables)

        cur.execute(
            """
            SELECT proname, provolatile
            FROM pg_proc
            WHERE proname IN ('is_canonical_iso_weekdays', 'is_canonical_override_mask')
            """
        )
        funcs = {row[0]: row[1] for row in cur.fetchall()}
        assert funcs == {
            "is_canonical_iso_weekdays": "i",
            "is_canonical_override_mask": "i",
        }

        cur.execute(
            """
            SELECT conname
            FROM pg_constraint
            WHERE conname IN (
                'segments_owner_series_fk',
                'segments_owner_category_fk',
                'segment_sources_target_fk',
                'segment_sources_source_fk',
                'exclusion_ranges_source_fk',
                'occ_states_owner_series_fk',
                'occ_states_origin_segment_fk',
                'occ_states_last_segment_fk',
                'occ_states_override_category_fk',
                'reminders_owner_xor_chk',
                'reminders_owner_task_fk',
                'reminders_owner_segment_fk',
                'reminders_owner_occurrence_fk'
            )
            """
        )
        constraints = {row[0] for row in cur.fetchall()}
        assert len(constraints) == 13

        cur.execute(
            """
            SELECT indexname
            FROM pg_indexes
            WHERE schemaname = 'public' AND indexname = 'segments_live_order_uq'
            """
        )
        assert cur.fetchone() is not None


def test_recurring_series_negative_constraints() -> None:
    user = _make_user("r01-series")
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            RecurringSeries.objects.create(user=user, version=0)

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            RecurringSeries.objects.create(user=user, is_stopped=True, stopped_at=None)

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            RecurringSeries.objects.create(user=user, is_stopped=False, stopped_at=now)

    stopped = RecurringSeries.objects.create(user=user, is_stopped=True, stopped_at=now)
    assert stopped.is_stopped is True
    assert OccurrenceState.objects.filter(series=stopped).count() == 0


def test_recurrence_segment_negative_constraints_and_iso_weekdays() -> None:
    owner = _make_user("r01-seg-owner")
    other = _make_user("r01-seg-other")
    other_cat = Category.objects.create(user=other, name="OtherCat")
    series, seg0 = _make_series_and_segment(owner, active_order=0)

    # Duplicate live active_order rejected
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            RecurrenceSegment.objects.create(
                user=owner,
                series=series,
                active_order=0,
                title="Dup order",
                frequency="daily",
                interval_step=1,
                anchor_date=date(2026, 1, 1),
                first_occurrence_date=date(2026, 1, 1),
                end_type="never",
                start_index=0,
            )

    # Multiple retired segments (active_order=NULL) are allowed
    retired_a = RecurrenceSegment.objects.create(
        user=owner,
        series=series,
        active_order=None,
        title="Retired A",
        frequency="daily",
        interval_step=1,
        anchor_date=date(2026, 1, 1),
        first_occurrence_date=date(2026, 1, 1),
        end_type="never",
        start_index=0,
    )
    retired_b = RecurrenceSegment.objects.create(
        user=owner,
        series=series,
        active_order=None,
        title="Retired B",
        frequency="daily",
        interval_step=1,
        anchor_date=date(2026, 1, 1),
        first_occurrence_date=date(2026, 1, 1),
        end_type="never",
        start_index=0,
    )
    assert retired_a.id != retired_b.id

    # Cross-owner category rejected by composite FK
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            RecurrenceSegment.objects.create(
                user=owner,
                series=series,
                active_order=1,
                category=other_cat,
                title="Cross owner cat",
                frequency="daily",
                interval_step=1,
                anchor_date=date(2026, 1, 1),
                first_occurrence_date=date(2026, 1, 1),
                end_type="never",
                start_index=0,
            )

    # Cross-owner series rejected by composite FK
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            RecurrenceSegment.objects.create(
                user=other,
                series=series,
                active_order=2,
                title="Cross owner series",
                frequency="daily",
                interval_step=1,
                anchor_date=date(2026, 1, 1),
                first_occurrence_date=date(2026, 1, 1),
                end_type="never",
                start_index=0,
            )

    # Invalid ISO weekdays rejected (0, 8, unsorted, duplicate, empty)
    for bad_weekdays in ([0], [8], [3, 1], [2, 2], []):
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                RecurrenceSegment.objects.create(
                    user=owner,
                    series=series,
                    active_order=3,
                    title="Bad weekdays",
                    frequency="weekly",
                    interval_step=1,
                    weekdays=bad_weekdays,
                    anchor_date=date(2026, 1, 1),
                    first_occurrence_date=date(2026, 1, 1),
                    end_type="never",
                    start_index=0,
                )

    # Non-weekly with weekdays rejected
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            RecurrenceSegment.objects.create(
                user=owner,
                series=series,
                active_order=3,
                title="Daily with weekdays",
                frequency="daily",
                interval_step=1,
                weekdays=[1, 3],
                anchor_date=date(2026, 1, 1),
                first_occurrence_date=date(2026, 1, 1),
                end_type="never",
                start_index=0,
            )

    # Valid canonical ISO weekly segment succeeds
    weekly_seg = RecurrenceSegment.objects.create(
        user=owner,
        series=series,
        active_order=3,
        title="Weekly ISO",
        frequency="weekly",
        interval_step=2,
        weekdays=[1, 3, 7],
        anchor_date=date(2026, 1, 1),
        first_occurrence_date=date(2026, 1, 4),
        end_type="count",
        end_count=10,
        start_index=0,
    )
    assert weekly_seg.weekdays == [1, 3, 7]

    # Non-minute local_start_time rejected
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            RecurrenceSegment.objects.create(
                user=owner,
                series=series,
                active_order=4,
                title="Bad seconds",
                frequency="daily",
                interval_step=1,
                anchor_date=date(2026, 1, 1),
                first_occurrence_date=date(2026, 1, 1),
                end_type="never",
                start_index=0,
                local_start_time=time(9, 30, 15),
                duration_minutes=30,
                origin_timezone="America/New_York",
            )

    assert seg0.active_order == 0


def test_sources_and_exclusion_ranges_negative_constraints() -> None:
    user = _make_user("r01-src")
    series_a, seg_a1 = _make_series_and_segment(user, active_order=0)
    _, seg_b1 = _make_series_and_segment(user, active_order=0)

    # Self-reference source edge rejected
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            RecurrenceSegmentSource.objects.create(
                user=user,
                series=series_a,
                target_segment=seg_a1,
                source_segment=seg_a1,
                source_order=0,
                source_start_index=0,
                target_start_index=0,
                match_mode="copy",
            )

    # Cross-series source edge rejected by composite FK
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            RecurrenceSegmentSource.objects.create(
                user=user,
                series=series_a,
                target_segment=seg_a1,
                source_segment=seg_b1,
                source_order=0,
                source_start_index=0,
                target_start_index=0,
                match_mode="date",
            )

    # Exclusion range with invalid bounds rejected
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            RecurrenceExclusionRange.objects.create(
                user=user,
                series=series_a,
                source_segment=seg_a1,
                start_index=5,
                end_index_exclusive=5,
            )

    # Valid exclusion range succeeds
    ex = RecurrenceExclusionRange.objects.create(
        user=user,
        series=series_a,
        source_segment=seg_a1,
        start_index=5,
        end_index_exclusive=None,
    )
    assert ex.start_index == 5


def test_occurrence_states_and_reminders_dual_xor_constraints() -> None:
    user = _make_user("r01-occ")
    other = _make_user("r01-occ-other")
    series, seg = _make_series_and_segment(user, active_order=0)
    slot_date = date(2026, 1, 1)
    occ_id = derive_occurrence_id(seg.id, slot_date)

    # Tombstone with status rejected
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            OccurrenceState.objects.create(
                occurrence_id=occ_id,
                user=user,
                series=series,
                origin_segment=seg,
                original_slot_date=slot_date,
                last_segment=seg,
                last_slot_index=0,
                disposition="excluded",
                status="pending",
                reminder_mode=None,
            )

    # Active completed without snapshot rejected
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            OccurrenceState.objects.create(
                occurrence_id=occ_id,
                user=user,
                series=series,
                origin_segment=seg,
                original_slot_date=slot_date,
                last_segment=seg,
                last_slot_index=0,
                disposition="active",
                status="completed",
                completed_at=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
                reminder_mode="inherit",
            )

    # Mask/column mismatch rejected (override_title set without 'title' in mask)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            OccurrenceState.objects.create(
                occurrence_id=occ_id,
                user=user,
                series=series,
                origin_segment=seg,
                original_slot_date=slot_date,
                last_segment=seg,
                last_slot_index=0,
                disposition="active",
                status="pending",
                override_mask=[],
                override_title="Sneaky title",
                reminder_mode="inherit",
            )

    # Valid active completed occurrence state with all-day snapshot succeeds
    occ = OccurrenceState.objects.create(
        occurrence_id=occ_id,
        user=user,
        series=series,
        origin_segment=seg,
        original_slot_date=slot_date,
        last_segment=seg,
        last_slot_index=0,
        disposition="active",
        status="completed",
        completed_at=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
        snapshot_all_day_date=slot_date,
        override_mask=["title"],
        override_title="Renamed once",
        reminder_mode="custom",
    )

    # Reminder XOR: 0 owners rejected
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Reminder.objects.create(user=user, offset_minutes=30)

    # Standalone task + task reminder still work cleanly
    task = Task.objects.create(
        user=user,
        title="Standalone preserved",
        all_day_date=date(2026, 1, 2),
    )
    task_rem = Reminder.objects.create(
        user=user,
        task=task,
        local_reminder_time=time(9, 0),
    )
    assert task_rem.task_id == task.id

    # Reminder XOR: 2 owners rejected
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Reminder.objects.create(
                user=user,
                task=task,
                segment=seg,
                local_reminder_time=time(9, 0),
            )

    # Cross-owner segment reminder rejected
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Reminder.objects.create(
                user=other,
                segment=seg,
                local_reminder_time=time(9, 0),
            )

    # Valid segment reminder and occurrence reminder succeed
    seg_rem = Reminder.objects.create(
        user=user,
        segment=seg,
        local_reminder_time=time(8, 30),
    )
    occ_rem = Reminder.objects.create(
        user=user,
        occurrence=occ,
        local_reminder_time=time(10, 0),
    )
    assert seg_rem.segment_id == seg.id
    assert occ_rem.occurrence_id == occ.occurrence_id
