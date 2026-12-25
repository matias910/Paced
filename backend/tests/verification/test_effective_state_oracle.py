from dataclasses import FrozenInstanceError
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

import pytest

from verification.recurrence.effective_state_oracle import (
    AllDayReminderConfig,
    AllDaySchedule,
    AllDayScheduleTemplate,
    EffectiveSegmentDefaults,
    LogicalSlotOrder,
    OccurrenceReminderMode,
    OccurrenceSlotIdentity,
    OccurrenceStateRecord,
    OverrideField,
    PriorityLevel,
    ReminderSource,
    SegmentReminderConfig,
    SegmentReminderMode,
    TimedReminderConfig,
    TimedSchedule,
    TimedScheduleTemplate,
    ValueOrigin,
    apply_structural_removal,
    clear_category_references,
    complete_occurrence,
    edit_occurrence_overrides,
    make_suppression_tombstone,
    reopen_occurrence,
    resolve_occurrence,
    update_segment_defaults,
)
from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.scoped_deletion_oracle import (
    LifecycleDisposition,
    SlotStatus,
)
from verification.recurrence.segment_oracle import OccurrenceCoordinate


def _uuid(n: int) -> UUID:
    return UUID(int=0xB0000000_0000_4000_8000_000000000000 + n)


SEG_A = _uuid(1)
SEG_B = _uuid(2)
CAT_WORK = _uuid(10)
CAT_HOME = _uuid(11)
TASK_DETACH_1 = _uuid(101)
TASK_DETACH_2 = _uuid(102)
TASK_DETACH_3 = _uuid(103)


def _slot(
    segment_id: UUID,
    index: int,
    nominal_date: date,
    *,
    segment_order: int = 0,
    current_segment_id: UUID | None = None,
    current_index: int | None = None,
) -> OccurrenceSlotIdentity:
    origin_coord = OccurrenceCoordinate(segment_id, index)
    curr_coord = OccurrenceCoordinate(
        current_segment_id or segment_id,
        index if current_index is None else current_index,
    )
    return OccurrenceSlotIdentity(
        occurrence_id=derive_occurrence_identity(segment_id, nominal_date),
        origin_coordinate=origin_coord,
        origin_nominal_date=nominal_date,
        current_coordinate=curr_coord,
        logical_order=LogicalSlotOrder(segment_order=segment_order, slot_index=index),
    )


def test_virtual_pending_occurrence_resolves_without_persisted_state() -> None:
    defaults = EffectiveSegmentDefaults(
        title="Morning standup",
        description="Sync with team",
        category_id=CAT_WORK,
        priority=PriorityLevel.MEDIUM,
        schedule_template=TimedScheduleTemplate(
            local_start_time=time(8, 0),
            duration_minutes=30,
            origin_timezone="UTC",
        ),
        reminder=SegmentReminderConfig(
            SegmentReminderMode.CUSTOM, TimedReminderConfig(15)
        ),
    )
    slot = _slot(SEG_A, 0, date(2027, 1, 4))

    resolved = resolve_occurrence(
        slot,
        defaults,
        state=None,
        as_of=datetime(2027, 1, 4, 7, 0, tzinfo=timezone.utc),
    )

    assert resolved.disposition == LifecycleDisposition.ACTIVE
    assert resolved.is_virtual is True
    assert resolved.status == SlotStatus.PENDING
    assert resolved.completed_at is None
    assert resolved.title == "Morning standup"
    assert resolved.description == "Sync with team"
    assert resolved.category_id == CAT_WORK
    assert resolved.priority == PriorityLevel.MEDIUM
    assert resolved.effective_schedule == TimedSchedule(
        start_at=datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc),
        due_at=datetime(2027, 1, 4, 8, 30, tzinfo=timezone.utc),
    )
    assert resolved.field_origins is not None
    assert resolved.field_origins.title == ValueOrigin.INHERITED
    assert resolved.field_origins.category == ValueOrigin.INHERITED
    assert resolved.field_origins.schedule == ValueOrigin.INHERITED
    assert resolved.effective_reminder == TimedReminderConfig(15)
    assert resolved.reminder_source == ReminderSource.INHERITED_CUSTOM
    assert resolved.is_reminder_delivery_eligible is True
    assert resolved.is_overdue is False
    assert resolved.is_currently_active is False


def test_inherited_values_and_explicitly_cleared_values_are_distinguishable() -> None:
    defaults = EffectiveSegmentDefaults(
        title="Weekly review",
        description="Default notes",
        category_id=CAT_WORK,
        priority=PriorityLevel.HIGH,
        schedule_template=AllDayScheduleTemplate(),
    )
    slot = _slot(SEG_A, 1, date(2027, 1, 11))

    # Explicitly clear category (Uncategorized) and description, while leaving
    # priority inherited.
    state = edit_occurrence_overrides(
        slot,
        defaults,
        state=None,
        category_id=None,
        description=None,
    )
    assert state is not None
    assert OverrideField.CATEGORY in state.override_mask
    assert OverrideField.DESCRIPTION in state.override_mask
    assert OverrideField.PRIORITY not in state.override_mask

    res_before = resolve_occurrence(slot, defaults, state)
    assert res_before.category_id is None
    assert res_before.description is None
    assert res_before.priority == PriorityLevel.HIGH
    assert res_before.field_origins is not None
    assert res_before.field_origins.category == ValueOrigin.EXPLICIT_CLEAR
    assert res_before.field_origins.description == ValueOrigin.EXPLICIT_CLEAR
    assert res_before.field_origins.priority == ValueOrigin.INHERITED

    # Changing segment defaults does NOT overwrite explicitly cleared fields,
    # whereas inherited fields follow the new segment defaults.
    new_defaults = update_segment_defaults(
        defaults,
        category_id=CAT_HOME,
        description="Updated default notes",
        priority=PriorityLevel.LOW,
    )
    res_after = resolve_occurrence(slot, new_defaults, state)
    assert res_after.category_id is None
    assert res_after.description is None
    assert res_after.priority == PriorityLevel.LOW
    assert res_after.field_origins is not None
    assert res_after.field_origins.category == ValueOrigin.EXPLICIT_CLEAR
    assert res_after.field_origins.priority == ValueOrigin.INHERITED

    # REC-12: Deleting an explicitly overridden category retains EXPLICIT_CLEAR
    # so it does not silently revert to inheriting a later segment category.
    state_with_home_override = edit_occurrence_overrides(
        slot,
        defaults,
        state=None,
        category_id=CAT_HOME,
    )
    assert state_with_home_override is not None
    cleared_defaults, cleared_states = clear_category_references(
        new_defaults,
        {slot.occurrence_id: state_with_home_override},
        CAT_HOME,
    )
    assert cleared_defaults.category_id is None
    cleared_state = cleared_states[slot.occurrence_id]
    assert OverrideField.CATEGORY in cleared_state.override_mask
    assert cleared_state.override_category_id is None

    reassigned_defaults = update_segment_defaults(
        cleared_defaults, category_id=CAT_WORK
    )
    res_reassigned = resolve_occurrence(slot, reassigned_defaults, cleared_state)
    assert res_reassigned.category_id is None
    assert res_reassigned.field_origins is not None
    assert res_reassigned.field_origins.category == ValueOrigin.EXPLICIT_CLEAR


def test_moving_occurrence_preserves_original_order_and_identity() -> None:
    defaults = EffectiveSegmentDefaults(
        title="Gym",
        schedule_template=AllDayScheduleTemplate(),
    )
    slot_1 = _slot(SEG_A, 1, date(2027, 1, 5))
    slot_2 = _slot(SEG_A, 2, date(2027, 1, 6))

    moved_state = edit_occurrence_overrides(
        slot_1,
        defaults,
        state=None,
        schedule=AllDaySchedule(date(2027, 1, 20)),
    )
    res_1 = resolve_occurrence(slot_1, defaults, moved_state)
    res_2 = resolve_occurrence(slot_2, defaults, None)

    assert res_1.effective_schedule == AllDaySchedule(date(2027, 1, 20))
    assert res_2.effective_schedule == AllDaySchedule(date(2027, 1, 6))
    # Identity, origin date, and logical order are completely unaffected by the move
    assert res_1.occurrence_id == slot_1.occurrence_id
    assert res_1.origin_coordinate == OccurrenceCoordinate(SEG_A, 1)
    assert res_1.origin_nominal_date == date(2027, 1, 5)
    assert res_1.logical_order < res_2.logical_order


def test_completion_snapshot_protects_historical_schedule_and_reopen_preserves_it() -> (
    None
):
    # Prompt example & RA-14:
    # 1. Occurrence scheduled for 08:00 AM.
    # 2. User completes it -> snapshot captures 08:00 AM.
    # 3. Series default changes to 10:00 AM (and title changes).
    # 4. Completed occurrence retains its 08:00 AM snapshot (while inheriting title).
    # 5. User reopens it -> clears completion metadata & snapshot, writes explicit
    #    schedule override so effective schedule remains 08:00 AM!
    defaults_8am = EffectiveSegmentDefaults(
        title="Daily meds",
        schedule_template=TimedScheduleTemplate(
            local_start_time=time(8, 0),
            duration_minutes=30,
            origin_timezone="UTC",
        ),
    )
    slot = _slot(SEG_A, 0, date(2027, 1, 4))
    sched_8am = TimedSchedule(
        start_at=datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc),
        due_at=datetime(2027, 1, 4, 8, 30, tzinfo=timezone.utc),
    )
    completed_at = datetime(2027, 1, 4, 8, 10, tzinfo=timezone.utc)

    completed_state = complete_occurrence(
        slot, defaults_8am, state=None, completed_at=completed_at
    )
    assert completed_state.status == SlotStatus.COMPLETED
    assert completed_state.completed_at == completed_at
    assert completed_state.completion_snapshot == sched_8am
    assert OverrideField.SCHEDULE not in completed_state.override_mask

    # Series default changes to 10:00 AM (and even later to All-Day!)
    defaults_10am = update_segment_defaults(
        defaults_8am,
        title="Daily meds (updated)",
        schedule_template=TimedScheduleTemplate(
            local_start_time=time(10, 0),
            duration_minutes=30,
            origin_timezone="UTC",
        ),
    )
    res_completed = resolve_occurrence(slot, defaults_10am, completed_state)
    assert res_completed.status == SlotStatus.COMPLETED
    assert res_completed.completed_at == completed_at
    assert res_completed.effective_schedule == sched_8am
    assert res_completed.title == "Daily meds (updated)"
    assert res_completed.field_origins is not None
    assert res_completed.field_origins.schedule == ValueOrigin.COMPLETION_SNAPSHOT
    assert res_completed.field_origins.title == ValueOrigin.INHERITED

    # Reopen under 10:00 AM defaults -> clears completion metadata and adds
    # explicit SCHEDULE override preserving 08:00 AM!
    reopened_state = reopen_occurrence(slot, defaults_10am, completed_state)
    assert reopened_state is not None
    assert reopened_state.status == SlotStatus.PENDING
    assert reopened_state.completed_at is None
    assert reopened_state.completion_snapshot is None
    assert OverrideField.SCHEDULE in reopened_state.override_mask
    assert reopened_state.override_schedule == sched_8am

    res_reopened = resolve_occurrence(slot, defaults_10am, reopened_state)
    assert res_reopened.status == SlotStatus.PENDING
    assert res_reopened.effective_schedule == sched_8am
    assert res_reopened.field_origins is not None
    assert res_reopened.field_origins.schedule == ValueOrigin.OVERRIDE

    # Also verify mode switch Timed -> All-Day protects completed Timed snapshot
    defaults_all_day = update_segment_defaults(
        defaults_8am,
        schedule_template=AllDayScheduleTemplate(),
    )
    res_completed_all_day = resolve_occurrence(slot, defaults_all_day, completed_state)
    assert res_completed_all_day.effective_schedule == sched_8am

    # If defaults did NOT change, reopening compacts cleanly back to virtual pending!
    compacted = reopen_occurrence(slot, defaults_8am, completed_state)
    assert compacted is None

    # If user already had an explicit schedule override matching the snapshot,
    # reopening MUST retain that explicit override (never lose user intent!).
    explicit_state = edit_occurrence_overrides(
        slot, defaults_8am, state=None, schedule=sched_8am
    )
    completed_explicit = complete_occurrence(
        slot, defaults_8am, explicit_state, completed_at=completed_at
    )
    reopened_explicit = reopen_occurrence(slot, defaults_8am, completed_explicit)
    assert reopened_explicit is not None
    assert OverrideField.SCHEDULE in reopened_explicit.override_mask
    assert reopened_explicit.override_schedule == sched_8am


def test_editing_completed_schedule_updates_override_and_snapshot_together() -> None:
    # RA-15: Individually editing a completed occurrence's schedule updates both
    # override_schedule and completion_snapshot together, keeping COMPLETED status.
    defaults = EffectiveSegmentDefaults(
        title="Workout",
        schedule_template=TimedScheduleTemplate(
            local_start_time=time(8, 0),
            duration_minutes=60,
            origin_timezone="UTC",
        ),
    )
    slot = _slot(SEG_A, 0, date(2027, 1, 4))
    completed_at = datetime(2027, 1, 4, 9, 5, tzinfo=timezone.utc)
    completed = complete_occurrence(slot, defaults, None, completed_at=completed_at)

    edited_sched = TimedSchedule(
        start_at=datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc),
        due_at=datetime(2027, 1, 4, 19, 0, tzinfo=timezone.utc),
    )
    updated = edit_occurrence_overrides(
        slot,
        defaults,
        completed,
        schedule=edited_sched,
    )
    assert updated is not None
    assert updated.status == SlotStatus.COMPLETED
    assert updated.completed_at == completed_at
    assert OverrideField.SCHEDULE in updated.override_mask
    assert updated.override_schedule == edited_sched
    assert updated.completion_snapshot == edited_sched

    resolved = resolve_occurrence(slot, defaults, updated)
    assert resolved.effective_schedule == edited_sched
    assert resolved.status == SlotStatus.COMPLETED


def test_protected_occurrences_detach_and_discarded_future_overrides_never_revive() -> (
    None
):
    # REC-08, REC-09, REC-17 & RA-07:
    # Four slots removed by a structural rule change at as_of = 2027-01-05 09:30 UTC:
    # - Slot 0 (Jan 4 08:00-09:00): virtual overdue pending -> DETACHED as pending
    # - Slot 1 (Jan 5 09:00-10:00): currently active pending -> DETACHED as pending
    # - Slot 2 (Jan 6 08:00-09:00): completed early (snapshot 07:00) -> DETACHED
    #   completed (retains 07:00 snapshot & completed_at, no active reminder!)
    # - Slot 3 (Jan 7 08:00-09:00): future pending with custom title + custom reminder
    #   -> DISCARDED (NOT detached, NOT permanently excluded); when Slot 3 later
    #   reappears under a new rule, its discarded title & custom reminder NEVER revive!
    defaults_v1 = EffectiveSegmentDefaults(
        title="Standup",
        schedule_template=TimedScheduleTemplate(
            local_start_time=time(9, 0),
            duration_minutes=60,
            origin_timezone="UTC",
        ),
        reminder=SegmentReminderConfig(
            SegmentReminderMode.CUSTOM, TimedReminderConfig(15)
        ),
    )
    slot_0 = _slot(SEG_A, 0, date(2027, 1, 4))
    slot_1 = _slot(SEG_A, 1, date(2027, 1, 5))
    slot_2 = _slot(SEG_A, 2, date(2027, 1, 6))
    slot_3 = _slot(SEG_A, 3, date(2027, 1, 7))

    # Slot 2 completed at 07:00-08:00 snapshot
    s2_custom = edit_occurrence_overrides(
        slot_2,
        defaults_v1,
        None,
        schedule=TimedSchedule(
            datetime(2027, 1, 6, 7, 0, tzinfo=timezone.utc),
            datetime(2027, 1, 6, 8, 0, tzinfo=timezone.utc),
        ),
        title="Early finished standup",
    )
    s2_completed = complete_occurrence(
        slot_2,
        defaults_v1,
        s2_custom,
        completed_at=datetime(2027, 1, 5, 8, 0, tzinfo=timezone.utc),
    )
    # Slot 3 future pending with custom override and custom reminder
    s3_future = edit_occurrence_overrides(
        slot_3,
        defaults_v1,
        None,
        title="Future custom title",
        reminder_mode=OccurrenceReminderMode.CUSTOM,
        custom_reminder=TimedReminderConfig(60),
    )
    assert s3_future is not None

    initial_states = {
        slot_2.occurrence_id: s2_completed,
        slot_3.occurrence_id: s3_future,
    }
    outcome = apply_structural_removal(
        (slot_0, slot_1, slot_2, slot_3),
        defaults_v1,
        initial_states,
        as_of=datetime(2027, 1, 5, 9, 30, tzinfo=timezone.utc),
        detached_task_ids={
            slot_0.occurrence_id: TASK_DETACH_1,
            slot_1.occurrence_id: TASK_DETACH_2,
            slot_2.occurrence_id: TASK_DETACH_3,
        },
    )

    assert outcome.detached_occurrence_ids == (
        slot_0.occurrence_id,
        slot_1.occurrence_id,
        slot_2.occurrence_id,
    )
    assert outcome.discarded_future_pending_ids == (slot_3.occurrence_id,)

    detached_by_origin = {t.origin_occurrence_id: t for t in outcome.detached_tasks}
    # Overdue virtual slot 0 detached as pending with inherited reminder
    assert detached_by_origin[slot_0.occurrence_id].status == SlotStatus.PENDING
    assert detached_by_origin[slot_0.occurrence_id].effective_reminder == (
        TimedReminderConfig(15)
    )
    # Currently active slot 1 detached as pending
    assert detached_by_origin[slot_1.occurrence_id].status == SlotStatus.PENDING
    # Completed slot 2 detached as completed with 07:00 snapshot and NO active reminder
    det_2 = detached_by_origin[slot_2.occurrence_id]
    assert det_2.status == SlotStatus.COMPLETED
    assert det_2.title == "Early finished standup"
    assert det_2.effective_schedule == TimedSchedule(
        datetime(2027, 1, 6, 7, 0, tzinfo=timezone.utc),
        datetime(2027, 1, 6, 8, 0, tzinfo=timezone.utc),
    )
    assert det_2.effective_reminder is None

    # Tombstones for detached slots 0, 1, 2 carry NO overrides, snapshot, or reminder
    for protected_slot in (slot_0, slot_1, slot_2):
        tombstone = outcome.updated_states[protected_slot.occurrence_id]
        assert tombstone.disposition == LifecycleDisposition.DETACHED
        assert tombstone.override_mask == frozenset()
        assert tombstone.completion_snapshot is None
        assert tombstone.custom_reminder is None
        res_suppressed = resolve_occurrence(protected_slot, defaults_v1, tombstone)
        assert res_suppressed.disposition == LifecycleDisposition.DETACHED
        assert res_suppressed.reminder_source == ReminderSource.SUPPRESSED
        assert res_suppressed.is_reminder_delivery_eligible is False

    # Slot 3 state was completely discarded (not in updated_states).
    # When a later rule reintroduces Slot 3's birth identity with new defaults,
    # it comes back as a fresh virtual pending occurrence — old overrides/reminder
    # NEVER revive!
    assert slot_3.occurrence_id not in outcome.updated_states
    defaults_v2 = EffectiveSegmentDefaults(
        title="Fresh standup",
        schedule_template=TimedScheduleTemplate(
            local_start_time=time(10, 0),
            duration_minutes=30,
            origin_timezone="UTC",
        ),
        reminder=SegmentReminderConfig(SegmentReminderMode.OFF),
    )
    reintroduced_slot_3 = _slot(
        SEG_A,
        3,
        date(2027, 1, 7),
        current_segment_id=SEG_B,
        current_index=0,
    )
    res_3 = resolve_occurrence(
        reintroduced_slot_3,
        defaults_v2,
        outcome.updated_states.get(reintroduced_slot_3.occurrence_id),
    )
    assert res_3.is_virtual is True
    assert res_3.disposition == LifecycleDisposition.ACTIVE
    assert res_3.title == "Fresh standup"
    assert res_3.effective_reminder is None
    assert res_3.reminder_source == ReminderSource.INHERITED_OFF


def test_inherited_customized_and_disabled_reminders_resolve_correctly() -> None:
    defaults_on = EffectiveSegmentDefaults(
        title="Check-in",
        schedule_template=TimedScheduleTemplate(
            local_start_time=time(9, 0),
            duration_minutes=30,
            origin_timezone="UTC",
        ),
        reminder=SegmentReminderConfig(
            SegmentReminderMode.CUSTOM, TimedReminderConfig(30)
        ),
    )
    defaults_off = EffectiveSegmentDefaults(
        title="Check-in",
        schedule_template=defaults_on.schedule_template,
        reminder=SegmentReminderConfig(SegmentReminderMode.OFF),
    )
    slot = _slot(SEG_A, 0, date(2027, 1, 4))

    # 1. Inherited custom from segment default
    res_inh_on = resolve_occurrence(slot, defaults_on, None)
    assert res_inh_on.effective_reminder == TimedReminderConfig(30)
    assert res_inh_on.reminder_source == ReminderSource.INHERITED_CUSTOM
    assert res_inh_on.is_reminder_delivery_eligible is True

    # 2. Inherited off when segment default is OFF
    res_inh_off = resolve_occurrence(slot, defaults_off, None)
    assert res_inh_off.effective_reminder is None
    assert res_inh_off.reminder_source == ReminderSource.INHERITED_OFF
    assert res_inh_off.is_reminder_delivery_eligible is False

    # 3. Explicitly disabled (OFF) overrides segment default CUSTOM
    state_off = edit_occurrence_overrides(
        slot, defaults_on, None, reminder_mode=OccurrenceReminderMode.OFF
    )
    res_off = resolve_occurrence(slot, defaults_on, state_off)
    assert res_off.effective_reminder is None
    assert res_off.reminder_source == ReminderSource.EXPLICIT_OFF
    assert res_off.is_reminder_delivery_eligible is False

    # 4. Explicitly customized overrides segment default (even when segment is OFF)
    state_custom = edit_occurrence_overrides(
        slot,
        defaults_off,
        None,
        reminder_mode=OccurrenceReminderMode.CUSTOM,
        custom_reminder=TimedReminderConfig(5),
    )
    res_custom = resolve_occurrence(slot, defaults_off, state_custom)
    assert res_custom.effective_reminder == TimedReminderConfig(5)
    assert res_custom.reminder_source == ReminderSource.EXPLICIT_CUSTOM
    assert res_custom.is_reminder_delivery_eligible is True

    # 5. Completed occurrence retains reminder config for reopen, but delivery is
    # ineligible while completed!
    completed = complete_occurrence(
        slot,
        defaults_off,
        state_custom,
        completed_at=datetime(2027, 1, 4, 9, 10, tzinfo=timezone.utc),
    )
    res_completed = resolve_occurrence(slot, defaults_off, completed)
    assert res_completed.effective_reminder == TimedReminderConfig(5)
    assert res_completed.is_reminder_delivery_eligible is False

    reopened = reopen_occurrence(slot, defaults_off, completed)
    res_reopened = resolve_occurrence(slot, defaults_off, reopened)
    assert res_reopened.effective_reminder == TimedReminderConfig(5)
    assert res_reopened.is_reminder_delivery_eligible is True

    # 6. All-day reminder resolves cleanly
    all_day_defaults = EffectiveSegmentDefaults(
        title="Pay rent",
        schedule_template=AllDayScheduleTemplate(),
        reminder=SegmentReminderConfig(
            SegmentReminderMode.CUSTOM, AllDayReminderConfig(time(9, 0))
        ),
    )
    res_all_day = resolve_occurrence(slot, all_day_defaults, None)
    assert res_all_day.effective_reminder == AllDayReminderConfig(time(9, 0))
    assert res_all_day.reminder_source == ReminderSource.INHERITED_CUSTOM

    # 7. Incompatible custom reminder kind (all-day reminder on timed occurrence) fails
    with pytest.raises(ValueError, match="incompatible"):
        edit_occurrence_overrides(
            slot,
            defaults_on,
            None,
            reminder_mode=OccurrenceReminderMode.CUSTOM,
            custom_reminder=AllDayReminderConfig(time(9, 0)),
        )


def test_dst_gap_and_fold_preserve_elapsed_duration() -> None:
    # REC-15: America/New_York 2027 spring-forward on 2027-03-14 (02:00 -> 03:00)
    # and fall-back on 2027-11-07 (01:00..02:00 repeats).
    ny_template = TimedScheduleTemplate(
        local_start_time=time(2, 30),
        duration_minutes=60,
        origin_timezone="America/New_York",
    )
    # Spring-forward gap: 02:30 does not exist -> shifts to 03:00 EDT (07:00 UTC)
    gap_sched = ny_template.resolve(date(2027, 3, 14))
    assert gap_sched.start_at == datetime(2027, 3, 14, 7, 0, tzinfo=timezone.utc)
    assert gap_sched.duration == timedelta(minutes=60)

    # Fall-back fold: 01:30 occurs twice -> fold=0 (EDT, UTC-4 -> 05:30 UTC)
    ny_fold_template = TimedScheduleTemplate(
        local_start_time=time(1, 30),
        duration_minutes=60,
        origin_timezone="America/New_York",
    )
    fold_sched = ny_fold_template.resolve(date(2027, 11, 7))
    assert fold_sched.start_at == datetime(2027, 11, 7, 5, 30, tzinfo=timezone.utc)
    assert fold_sched.duration == timedelta(minutes=60)


def test_immutability_and_state_constraint_guards() -> None:
    slot = _slot(SEG_A, 0, date(2027, 1, 4))
    tombstone = make_suppression_tombstone(
        slot, LifecycleDisposition.PERMANENTLY_EXCLUDED
    )

    with pytest.raises(FrozenInstanceError):
        tombstone.disposition = LifecycleDisposition.ACTIVE  # type: ignore[misc]

    # Tombstone cannot carry overrides or status
    with pytest.raises(ValueError, match="suppression tombstones"):
        OccurrenceStateRecord(
            occurrence_id=slot.occurrence_id,
            origin_coordinate=slot.origin_coordinate,
            origin_nominal_date=slot.origin_nominal_date,
            last_coordinate=slot.current_coordinate,
            disposition=LifecycleDisposition.PERMANENTLY_EXCLUDED,
            status=SlotStatus.PENDING,
            reminder_mode=OccurrenceReminderMode.INHERIT,
        )

    # Non-null override column without mask entry is rejected
    with pytest.raises(ValueError, match="not in mask"):
        OccurrenceStateRecord(
            occurrence_id=slot.occurrence_id,
            origin_coordinate=slot.origin_coordinate,
            origin_nominal_date=slot.origin_nominal_date,
            last_coordinate=slot.current_coordinate,
            override_category_id=CAT_WORK,
        )

    # Invalid timed reminder offset rejected
    with pytest.raises(ValueError, match="offset_minutes"):
        TimedReminderConfig(10)

    # Duration exceeding 23h59m rejected
    with pytest.raises(ValueError, match="23 hours 59 min"):
        TimedSchedule(
            datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc),
            datetime(2027, 1, 5, 8, 0, tzinfo=timezone.utc),
        )
