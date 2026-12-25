from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

import pytest

from verification.recurrence.effective_state_oracle import (
    AllDayScheduleTemplate,
    EffectiveSegmentDefaults,
    LogicalSlotOrder,
    OccurrenceSlotIdentity,
    TimedSchedule,
    TimedScheduleTemplate,
    complete_occurrence,
)
from verification.recurrence.exclusion_range_oracle import ProvenanceStep
from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.multipath_restoration_oracle import (
    AncestryPathCandidate,
    CandidateChannel,
    LogicalOrderKey,
)
from verification.recurrence.preview_parity_oracle import (
    AtomicWorkspaceCell,
    FailureStage,
    MutationChanges,
    MutationRequest,
    PlannedOperation,
    PlannedSegment,
    PlanRejectionReason,
    PlanScope,
    PlanValidationError,
    RecurrenceWorkspaceState,
    SimulatedCommitFailureError,
    build_mutation_plan,
    commit_mutation_plan,
    read_workspace_occurrences,
)
from verification.recurrence.scoped_deletion_oracle import (
    LifecycleDisposition,
    SlotStatus,
)
from verification.recurrence.segment_oracle import (
    Frequency,
    OccurrenceCoordinate,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
    resolve_occurrence_identity,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0xC0000000_0000_4000_8000_000000000000 + n)


OWNER_1 = _uuid(1)
OWNER_2 = _uuid(2)
SERIES_ID = _uuid(10)
OTHER_SERIES_ID = _uuid(11)
SEG_ROOT = _uuid(20)
SEG_SECOND = _uuid(21)

MON_JAN_4 = date(2027, 1, 4)


def _daily_timed_workspace(
    *,
    count: int = 4,
    start_hour: int = 10,
    duration_minutes: int = 60,
    is_open_ended: bool = False,
    completed_indices: tuple[int, ...] = (),
) -> tuple[RecurrenceWorkspaceState, RecurrenceSegment]:
    rule = RecurrenceRule(
        Frequency.DAILY,
        MON_JAN_4,
        1,
        max_occurrences=None if is_open_ended else count,
    )
    seg = RecurrenceSegment(SEG_ROOT, rule, SegmentSlice(0, count))
    defaults = EffectiveSegmentDefaults(
        title="Daily sync",
        schedule_template=TimedScheduleTemplate(
            local_start_time=time(start_hour, 0),
            duration_minutes=duration_minutes,
            origin_timezone="UTC",
        ),
    )
    states = []
    for idx in completed_indices:
        nom_date = MON_JAN_4 + timedelta(days=idx)
        slot = OccurrenceSlotIdentity(
            occurrence_id=resolve_occurrence_identity(seg, idx),
            origin_coordinate=OccurrenceCoordinate(SEG_ROOT, idx),
            origin_nominal_date=nom_date,
            current_coordinate=OccurrenceCoordinate(SEG_ROOT, idx),
            logical_order=LogicalSlotOrder(0, idx),
        )
        states.append(
            complete_occurrence(
                slot,
                defaults,
                None,
                completed_at=datetime(2027, 1, 4, 9, 0, tzinfo=timezone.utc),
            )
        )
    ws = RecurrenceWorkspaceState(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        version=1,
        active_segments=(PlannedSegment(seg, defaults, is_open_ended=is_open_ended),),
        states=tuple(states),
    )
    return ws, seg


def test_preview_never_modifies_state_and_valid_commit_matches_impact() -> None:
    ws, seg = _daily_timed_workspace(count=4, completed_indices=(3,))
    cell = AtomicWorkspaceCell(ws)
    occ_1 = resolve_occurrence_identity(seg, 1)

    req = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=occ_1,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 1),
        operation=PlannedOperation.STOP_REPEATING,
        scope=PlanScope.THIS_AND_FOLLOWING,
    )
    preview_time = datetime(2027, 1, 5, 9, 0, tzinfo=timezone.utc)
    plan = cell.preview(req, as_of=preview_time)

    # Preview MUST never modify workspace state or version
    assert cell.current == ws
    assert cell.current.version == 1

    # Commit with exact matching plan bindings succeeds and matches previewed impact
    commit_res = cell.commit(
        plan,
        req,
        commit_as_of=preview_time + timedelta(minutes=5),
    )
    assert commit_res.applied_impact == plan.impact
    assert commit_res.previous_version == 1
    assert commit_res.new_version == 2
    assert cell.current.version == 2
    assert len(cell.current.detached_tasks) == 1
    assert commit_res.applied_impact.protected_detached_ids == (
        resolve_occurrence_identity(seg, 3),
    )
    assert commit_res.applied_impact.invalidated_future_pending_ids == (
        resolve_occurrence_identity(seg, 2),
    )


def test_valid_mutations_match_preview_across_all_operation_kinds() -> None:
    # 1. Nonstructural edit (with whitespace normalization parity!)
    ws1, seg1 = _daily_timed_workspace(count=4)
    occ_1 = resolve_occurrence_identity(seg1, 1)
    t0 = datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc)
    req_edit_preview = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=occ_1,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 1),
        operation=PlannedOperation.EDIT_NONSTRUCTURAL,
        scope=PlanScope.THIS_AND_FOLLOWING,
        changes=MutationChanges(title="  Renamed sync  "),
    )
    req_edit_commit = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=occ_1,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 1),
        operation=PlannedOperation.EDIT_NONSTRUCTURAL,
        scope=PlanScope.THIS_AND_FOLLOWING,
        changes=MutationChanges(title="Renamed sync"),
    )
    plan1 = build_mutation_plan(ws1, req_edit_preview, as_of=t0)
    res1 = commit_mutation_plan(ws1, plan1, req_edit_commit, commit_as_of=t0)
    assert res1.applied_impact == plan1.impact
    assert res1.applied_impact.affected_slot_count == 3

    # 2. Delete this & following (open-ended compact range parity)
    ws2, seg2 = _daily_timed_workspace(count=4, is_open_ended=True)
    req_del = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=resolve_occurrence_identity(seg2, 2),
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
        operation=PlannedOperation.DELETE,
        scope=PlanScope.THIS_AND_FOLLOWING,
    )
    plan2 = build_mutation_plan(ws2, req_del, as_of=t0)
    res2 = commit_mutation_plan(ws2, plan2, req_del, commit_as_of=t0)
    assert res2.applied_impact == plan2.impact
    assert res2.applied_impact.is_unbounded_affected is True
    assert len(res2.applied_impact.added_exclusion_ranges) == 1

    # 3. Move to Inbox then Delete All (detached task survives Delete All)
    req_inbox = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=resolve_occurrence_identity(seg1, 0),
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.MOVE_TO_INBOX,
        scope=PlanScope.THIS,
    )
    plan_inbox = build_mutation_plan(ws1, req_inbox, as_of=t0)
    res_inbox = commit_mutation_plan(ws1, plan_inbox, req_inbox, commit_as_of=t0)
    assert res_inbox.applied_impact == plan_inbox.impact
    assert len(res_inbox.state.detached_tasks) == 1

    req_del_all = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=resolve_occurrence_identity(seg1, 1),
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 1),
        operation=PlannedOperation.DELETE,
        scope=PlanScope.ALL,
    )
    plan_all = build_mutation_plan(res_inbox.state, req_del_all, as_of=t0)
    res_all = commit_mutation_plan(
        res_inbox.state, plan_all, req_del_all, commit_as_of=t0
    )
    assert res_all.applied_impact == plan_all.impact
    assert res_all.state.lineage_deleted is True
    assert len(res_all.state.detached_tasks) == 1


def test_changed_version_invalidates_previous_plan() -> None:
    ws, seg = _daily_timed_workspace(count=4)
    cell = AtomicWorkspaceCell(ws)
    occ_0 = resolve_occurrence_identity(seg, 0)
    occ_2 = resolve_occurrence_identity(seg, 2)
    t0 = datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc)

    req_a = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=occ_0,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.EDIT_NONSTRUCTURAL,
        scope=PlanScope.THIS,
        changes=MutationChanges(title="Edit A"),
    )
    req_b = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=occ_2,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
        operation=PlannedOperation.DELETE,
        scope=PlanScope.THIS,
    )

    plan_a = cell.preview(req_a, as_of=t0)
    plan_b = cell.preview(req_b, as_of=t0)

    # First commit bumps version 1 -> 2
    cell.commit(plan_a, req_a, commit_as_of=t0 + timedelta(seconds=10))
    snapshot_after_a = cell.current
    assert snapshot_after_a.version == 2

    # Second plan bound to version 1 is now stale and MUST be rejected
    with pytest.raises(PlanValidationError) as exc_info:
        cell.commit(plan_b, req_b, commit_as_of=t0 + timedelta(seconds=20))
    assert exc_info.value.reason == PlanRejectionReason.STALE_VERSION
    assert cell.current == snapshot_after_a


def test_changed_owner_occurrence_operation_scope_parameters_or_tz_rejected() -> None:
    ws, seg = _daily_timed_workspace(count=4)
    occ_1 = resolve_occurrence_identity(seg, 1)
    occ_2 = resolve_occurrence_identity(seg, 2)
    t0 = datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc)

    base_req = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=occ_1,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 1),
        operation=PlannedOperation.EDIT_NONSTRUCTURAL,
        scope=PlanScope.THIS_AND_FOLLOWING,
        changes=MutationChanges(title="Plan A"),
    )
    plan = build_mutation_plan(ws, base_req, as_of=t0, display_timezone="UTC")

    # Changed owner
    with pytest.raises(PlanValidationError) as exc_owner:
        commit_mutation_plan(
            ws,
            plan,
            MutationRequest(
                owner_id=OWNER_2,
                series_id=SERIES_ID,
                selected_occurrence_id=occ_1,
                selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 1),
                operation=PlannedOperation.EDIT_NONSTRUCTURAL,
                scope=PlanScope.THIS_AND_FOLLOWING,
                changes=MutationChanges(title="Plan A"),
            ),
            commit_as_of=t0,
        )
    assert exc_owner.value.reason == PlanRejectionReason.OWNER_MISMATCH

    # Changed selected occurrence
    with pytest.raises(PlanValidationError) as exc_occ:
        commit_mutation_plan(
            ws,
            plan,
            MutationRequest(
                owner_id=OWNER_1,
                series_id=SERIES_ID,
                selected_occurrence_id=occ_2,
                selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
                operation=PlannedOperation.EDIT_NONSTRUCTURAL,
                scope=PlanScope.THIS_AND_FOLLOWING,
                changes=MutationChanges(title="Plan A"),
            ),
            commit_as_of=t0,
        )
    assert exc_occ.value.reason == PlanRejectionReason.OCCURRENCE_MISMATCH

    # Changed operation
    with pytest.raises(PlanValidationError) as exc_op:
        commit_mutation_plan(
            ws,
            plan,
            MutationRequest(
                owner_id=OWNER_1,
                series_id=SERIES_ID,
                selected_occurrence_id=occ_1,
                selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 1),
                operation=PlannedOperation.DELETE,
                scope=PlanScope.THIS_AND_FOLLOWING,
                changes=MutationChanges(title="Plan A"),
            ),
            commit_as_of=t0,
        )
    assert exc_op.value.reason == PlanRejectionReason.OPERATION_MISMATCH

    # Changed scope
    with pytest.raises(PlanValidationError) as exc_scope:
        commit_mutation_plan(
            ws,
            plan,
            MutationRequest(
                owner_id=OWNER_1,
                series_id=SERIES_ID,
                selected_occurrence_id=occ_1,
                selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 1),
                operation=PlannedOperation.EDIT_NONSTRUCTURAL,
                scope=PlanScope.ALL,
                changes=MutationChanges(title="Plan A"),
            ),
            commit_as_of=t0,
        )
    assert exc_scope.value.reason == PlanRejectionReason.SCOPE_MISMATCH

    # Changed parameters
    with pytest.raises(PlanValidationError) as exc_params:
        commit_mutation_plan(
            ws,
            plan,
            MutationRequest(
                owner_id=OWNER_1,
                series_id=SERIES_ID,
                selected_occurrence_id=occ_1,
                selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 1),
                operation=PlannedOperation.EDIT_NONSTRUCTURAL,
                scope=PlanScope.THIS_AND_FOLLOWING,
                changes=MutationChanges(title="Plan B"),
            ),
            commit_as_of=t0,
        )
    assert exc_params.value.reason == PlanRejectionReason.PARAMETERS_MISMATCH

    # Changed display timezone
    with pytest.raises(PlanValidationError) as exc_tz:
        commit_mutation_plan(
            ws,
            plan,
            base_req,
            commit_as_of=t0,
            display_timezone="America/New_York",
        )
    assert exc_tz.value.reason == PlanRejectionReason.TIMEZONE_MISMATCH


def test_expired_plans_are_rejected() -> None:
    ws, seg = _daily_timed_workspace(count=3)
    req = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=resolve_occurrence_identity(seg, 0),
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.DELETE,
        scope=PlanScope.THIS,
    )
    t0 = datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc)
    plan = build_mutation_plan(ws, req, as_of=t0, ttl=timedelta(minutes=10))

    # Exact expiry boundary and past expiry are both rejected
    for commit_time in (
        t0 + timedelta(minutes=10),
        t0 + timedelta(minutes=10, seconds=1),
        t0 - timedelta(seconds=1),
    ):
        with pytest.raises(PlanValidationError) as exc_exp:
            commit_mutation_plan(ws, plan, req, commit_as_of=commit_time)
        assert exc_exp.value.reason == PlanRejectionReason.PLAN_EXPIRED


def test_time_dependent_impact_drift_invalidates_stale_plans() -> None:
    # Case 1: Structural edit Daily -> Mon/Wed/Fri removes Tue (Jan 5 10:00-11:00).
    # - At preview_as_of = Jan 5 09:50 UTC: Tue is FUTURE pending (not detached).
    # - At commit_as_of  = Jan 5 10:05 UTC (within TTL!): Tue is now CURRENTLY ACTIVE
    #   and MUST be detached as protected -> IMPACT_DRIFT rejection!
    ws, seg = _daily_timed_workspace(count=5, start_hour=10, duration_minutes=60)
    occ_0 = resolve_occurrence_identity(seg, 0)
    occ_tue = resolve_occurrence_identity(seg, 1)

    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    req_struct = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=occ_0,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(target_rule=mwf_rule, target_slice=SegmentSlice(0, 3)),
    )
    preview_t = datetime(2027, 1, 5, 9, 50, tzinfo=timezone.utc)
    plan_struct = build_mutation_plan(
        ws, req_struct, as_of=preview_t, ttl=timedelta(minutes=30)
    )
    assert occ_tue in plan_struct.impact.invalidated_future_pending_ids
    assert occ_tue not in plan_struct.impact.protected_detached_ids

    commit_t = datetime(2027, 1, 5, 10, 5, tzinfo=timezone.utc)
    with pytest.raises(PlanValidationError) as exc_drift:
        commit_mutation_plan(ws, plan_struct, req_struct, commit_as_of=commit_t)
    assert exc_drift.value.reason == PlanRejectionReason.IMPACT_DRIFT

    # Case 2: Stop repeating at slot 0. Subsequent slot 1 is due at Jan 5 11:00 UTC.
    # - Preview at 10:55 UTC: slot 1 is NOT yet overdue (removed_overdue_ids == ()).
    # - Commit at 11:05 UTC (within TTL!): slot 1 is now OVERDUE -> IMPACT_DRIFT!
    req_stop = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=occ_0,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.STOP_REPEATING,
        scope=PlanScope.THIS_AND_FOLLOWING,
    )
    plan_stop = build_mutation_plan(
        ws,
        req_stop,
        as_of=datetime(2027, 1, 5, 10, 55, tzinfo=timezone.utc),
        ttl=timedelta(minutes=30),
    )
    assert plan_stop.impact.removed_overdue_ids == ()

    with pytest.raises(PlanValidationError) as exc_stop_drift:
        commit_mutation_plan(
            ws,
            plan_stop,
            req_stop,
            commit_as_of=datetime(2027, 1, 5, 11, 5, tzinfo=timezone.utc),
        )
    assert exc_stop_drift.value.reason == PlanRejectionReason.IMPACT_DRIFT

    # Case 3: All-day midnight boundary in America/New_York flips future -> active.
    all_day_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3)
    all_day_seg = RecurrenceSegment(SEG_ROOT, all_day_rule, SegmentSlice(0, 3))
    all_day_ws = RecurrenceWorkspaceState(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        version=1,
        active_segments=(
            PlannedSegment(
                all_day_seg,
                EffectiveSegmentDefaults(
                    title="All-day task", schedule_template=AllDayScheduleTemplate()
                ),
            ),
        ),
    )
    req_all_day_struct = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=resolve_occurrence_identity(all_day_seg, 0),
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=RecurrenceRule(
                Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2), max_occurrences=2
            ),
            target_slice=SegmentSlice(0, 2),
        ),
    )
    # 2027-01-05 04:55 UTC = 2027-01-04 23:55 EST (Tue Jan 5 is still future!)
    plan_ny = build_mutation_plan(
        all_day_ws,
        req_all_day_struct,
        as_of=datetime(2027, 1, 5, 4, 55, tzinfo=timezone.utc),
        display_timezone="America/New_York",
        ttl=timedelta(minutes=30),
    )
    # 2027-01-05 05:05 UTC = 2027-01-05 00:05 EST (Tue Jan 5 is now active today!)
    with pytest.raises(PlanValidationError) as exc_ny_drift:
        commit_mutation_plan(
            all_day_ws,
            plan_ny,
            req_all_day_struct,
            commit_as_of=datetime(2027, 1, 5, 5, 5, tzinfo=timezone.utc),
            display_timezone="America/New_York",
        )
    assert exc_ny_drift.value.reason == PlanRejectionReason.IMPACT_DRIFT


def test_ambiguous_provenance_is_rejected_fail_closed() -> None:
    # 1. Multi-source same-date collision across two active segments sharing Jan 5
    rule_1 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=2)
    rule_2 = RecurrenceRule(Frequency.DAILY, date(2027, 1, 5), 1, max_occurrences=2)
    seg_1 = RecurrenceSegment(SEG_ROOT, rule_1, SegmentSlice(0, 2))
    seg_2 = RecurrenceSegment(SEG_SECOND, rule_2, SegmentSlice(0, 2))
    defaults = EffectiveSegmentDefaults(
        title="Colliding series", schedule_template=AllDayScheduleTemplate()
    )
    ws_collide = RecurrenceWorkspaceState(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        version=1,
        active_segments=(
            PlannedSegment(seg_1, defaults),
            PlannedSegment(seg_2, defaults),
        ),
    )
    cell = AtomicWorkspaceCell(ws_collide)
    req_collide = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=resolve_occurrence_identity(seg_1, 0),
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=RecurrenceRule(
                Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3
            ),
            target_slice=SegmentSlice(0, 3),
        ),
    )
    with pytest.raises(PlanValidationError) as exc_ambig:
        cell.preview(req_collide, as_of=datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc))
    assert exc_ambig.value.reason == PlanRejectionReason.AMBIGUOUS_PROVENANCE
    assert cell.current == ws_collide

    # 2. Multipath distinct-birth dormant ambiguity rejected fail-closed
    ws_single, seg_single = _daily_timed_workspace(count=3)
    ambig_candidates = (
        AncestryPathCandidate(
            path_id="path-a",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 5),
            origin_coordinate=OccurrenceCoordinate(_uuid(70), 0),
            origin_nominal_date=date(2027, 1, 5),
            occurrence_id=derive_occurrence_identity(_uuid(70), date(2027, 1, 5)),
            logical_order=LogicalOrderKey(0, 0),
        ),
        AncestryPathCandidate(
            path_id="path-b",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 5),
            origin_coordinate=OccurrenceCoordinate(_uuid(71), 0),
            origin_nominal_date=date(2027, 1, 5),
            occurrence_id=derive_occurrence_identity(_uuid(71), date(2027, 1, 5)),
            logical_order=LogicalOrderKey(1, 0),
        ),
    )
    req_multipath = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=resolve_occurrence_identity(seg_single, 0),
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=RecurrenceRule(
                Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3
            ),
            target_slice=SegmentSlice(0, 3),
            multipath_candidates=ambig_candidates,
        ),
    )
    with pytest.raises(PlanValidationError) as exc_mp:
        build_mutation_plan(
            ws_single,
            req_multipath,
            as_of=datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc),
        )
    assert exc_mp.value.reason == PlanRejectionReason.AMBIGUOUS_PROVENANCE


@pytest.mark.parametrize(
    "failure_stage",
    [
        FailureStage.AFTER_SEGMENT_STAGING,
        FailureStage.AFTER_STATE_RECONCILIATION,
        FailureStage.BEFORE_VERSION_BUMP,
    ],
)
def test_simulated_failures_leave_original_state_unchanged(
    failure_stage: FailureStage,
) -> None:
    ws, seg = _daily_timed_workspace(count=4, completed_indices=(2,))
    cell = AtomicWorkspaceCell(ws)
    t0 = datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc)

    req = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=resolve_occurrence_identity(seg, 1),
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 1),
        operation=PlannedOperation.STOP_REPEATING,
        scope=PlanScope.THIS_AND_FOLLOWING,
    )
    plan = cell.preview(req, as_of=t0)

    with pytest.raises(SimulatedCommitFailureError) as exc_fail:
        cell.commit(plan, req, commit_as_of=t0, failure_stage=failure_stage)
    assert exc_fail.value.stage == failure_stage

    # Original state (version, segments, states, detached tasks) is 100% untouched!
    assert cell.current == ws
    assert cell.current.version == 1
    assert cell.current.detached_tasks == ()

    # Retrying cleanly without failure succeeds with exact preview parity
    res = cell.commit(plan, req, commit_as_of=t0)
    assert res.applied_impact == plan.impact
    assert cell.current.version == 2


def test_v08_structural_edit_preserves_uuids_snapshots_and_subsequent_ops() -> None:
    # Issue #111 core reproduction & end-to-end persistence verification:
    # 1. Start with Daily Mon-Fri (10:00-11:00 UTC) and complete Wednesday (Jan 6).
    # 2. Structural edit #1: Daily -> Mon/Wed/Fri (and change default time to 14:00).
    # 3. Normal workspace read MUST resolve independently calculated SEG_ROOT UUIDv5s,
    #    keep Wednesday COMPLETED with its original 10:00-11:00 snapshot, and relocate
    #    its state.last_coordinate to the new target segment!
    # 4. Structural edit #2: Mon/Wed/Fri -> Wed/Fri still preserves SEG_ROOT UUIDs
    #    and Wednesday's completion snapshot!
    # 5. Nonstructural split + Delete this & following + Delete this + Stop repeating
    #    on the structurally edited workspace all use preserved SEG_ROOT provenance!
    ws, seg = _daily_timed_workspace(
        count=5, start_hour=10, duration_minutes=60, completed_indices=(2,)
    )
    cell = AtomicWorkspaceCell(ws)
    t0 = datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc)

    expected_mon = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 4))
    expected_wed = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 6))
    expected_fri = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 8))
    expected_wed_snapshot = TimedSchedule(
        start_at=datetime(2027, 1, 6, 10, 0, tzinfo=timezone.utc),
        due_at=datetime(2027, 1, 6, 11, 0, tzinfo=timezone.utc),
    )

    # Structural edit #1: Daily -> Mon/Wed/Fri + series default moved to 14:00
    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    req_struct_1 = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_mon,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=mwf_rule,
            target_slice=SegmentSlice(0, 3),
            schedule_template=TimedScheduleTemplate(
                local_start_time=time(14, 0),
                duration_minutes=60,
                origin_timezone="UTC",
            ),
        ),
    )
    plan_1 = cell.preview(req_struct_1, as_of=t0)
    commit_1 = cell.commit(plan_1, req_struct_1, commit_as_of=t0)
    assert commit_1.applied_impact == plan_1.impact
    assert commit_1.applied_impact.preserved_occurrence_ids == (
        expected_mon,
        expected_wed,
        expected_fri,
    )

    # Normal workspace read after structural edit #1
    read_1 = cell.read_occurrences(as_of=t0)
    assert [occ.occurrence_id for occ in read_1] == [
        expected_mon,
        expected_wed,
        expected_fri,
    ]
    assert [occ.origin_coordinate for occ in read_1] == [
        OccurrenceCoordinate(SEG_ROOT, 0),
        OccurrenceCoordinate(SEG_ROOT, 2),
        OccurrenceCoordinate(SEG_ROOT, 4),
    ]
    # Completed Wednesday survivor retains COMPLETED status & 10:00 snapshot!
    wed_read_1 = read_1[1]
    assert wed_read_1.status == SlotStatus.COMPLETED
    assert wed_read_1.effective_schedule == expected_wed_snapshot
    # Persisted state record relocated its last_coordinate to the new structural segment
    struct_1_seg_id = cell.current.active_segments[0].segment_id
    assert cell.current.states_by_id[
        expected_wed
    ].last_coordinate == OccurrenceCoordinate(struct_1_seg_id, 1)
    # Pending Mon & Fri pick up the new 14:00 default schedule
    assert read_1[0].effective_schedule == TimedSchedule(
        datetime(2027, 1, 4, 14, 0, tzinfo=timezone.utc),
        datetime(2027, 1, 4, 15, 0, tzinfo=timezone.utc),
    )

    # Delete Friday via DELETE THIS on the structurally edited segment, then run
    # Structural edit #2 (Mon/Wed/Fri -> Wed/Fri) and verify Fri stays suppressed!
    req_del_fri = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_fri,
        selected_coordinate=OccurrenceCoordinate(struct_1_seg_id, 2),
        operation=PlannedOperation.DELETE,
        scope=PlanScope.THIS,
    )
    plan_del_fri = cell.preview(req_del_fri, as_of=t0)
    cell.commit(plan_del_fri, req_del_fri, commit_as_of=t0)

    # Structural edit #2: replace with Wed/Fri (index 0=Wed, 1=Fri)
    wf_rule = RecurrenceRule(
        Frequency.WEEKLY, date(2027, 1, 6), 1, weekdays=(2, 4), max_occurrences=2
    )
    req_struct_2 = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_wed,
        selected_coordinate=OccurrenceCoordinate(struct_1_seg_id, 1),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.THIS_AND_FOLLOWING,
        changes=MutationChanges(target_rule=wf_rule, target_slice=SegmentSlice(0, 2)),
    )
    plan_2 = cell.preview(req_struct_2, as_of=t0)
    commit_2 = cell.commit(plan_2, req_struct_2, commit_as_of=t0)
    assert commit_2.applied_impact == plan_2.impact
    # Mon stays in unaffected early copy slice, Wed survives active; Fri is suppressed!
    assert commit_2.applied_impact.preserved_occurrence_ids == (
        expected_mon,
        expected_wed,
    )

    read_2 = cell.read_occurrences(as_of=t0)
    assert [(occ.occurrence_id, occ.disposition, occ.status) for occ in read_2] == [
        (expected_mon, LifecycleDisposition.ACTIVE, SlotStatus.PENDING),
        (expected_wed, LifecycleDisposition.ACTIVE, SlotStatus.COMPLETED),
        (expected_fri, LifecycleDisposition.PERMANENTLY_EXCLUDED, None),
    ]
    assert read_2[1].effective_schedule == expected_wed_snapshot

    # Nonstructural split (THIS_AND_FOLLOWING) after structural edit #1 preserves
    # SEG_ROOT UUIDs on BOTH the early and late split children!
    split_cell = AtomicWorkspaceCell(commit_1.state)
    req_split = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_wed,
        selected_coordinate=OccurrenceCoordinate(struct_1_seg_id, 1),
        operation=PlannedOperation.EDIT_NONSTRUCTURAL,
        scope=PlanScope.THIS_AND_FOLLOWING,
        changes=MutationChanges(title="Renamed tail"),
    )
    plan_split = split_cell.preview(req_split, as_of=t0)
    split_cell.commit(plan_split, req_split, commit_as_of=t0)
    read_split = split_cell.read_occurrences(as_of=t0)
    assert [occ.occurrence_id for occ in read_split] == [
        expected_mon,
        expected_wed,
        expected_fri,
    ]
    assert [occ.title for occ in read_split] == [
        "Daily sync",
        "Renamed tail",
        "Renamed tail",
    ]
    assert read_split[1].status == SlotStatus.COMPLETED
    assert read_split[1].effective_schedule == expected_wed_snapshot

    # Delete this & following on the split structurally-edited workspace preserves Mon
    late_seg_id = split_cell.current.active_segments[1].segment_id
    req_del_tail = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_wed,
        selected_coordinate=OccurrenceCoordinate(late_seg_id, 1),
        operation=PlannedOperation.DELETE,
        scope=PlanScope.THIS_AND_FOLLOWING,
    )
    plan_del_tail = split_cell.preview(req_del_tail, as_of=t0)
    res_del_tail = split_cell.commit(plan_del_tail, req_del_tail, commit_as_of=t0)
    assert res_del_tail.applied_impact.preserved_occurrence_ids == (expected_mon,)
    assert res_del_tail.applied_impact.removed_completed_ids == (expected_wed,)
    assert [occ.occurrence_id for occ in split_cell.read_occurrences(as_of=t0)] == [
        expected_mon
    ]


def test_v08_detached_occurrence_remains_suppressed_across_structural_edits() -> None:
    ws, seg = _daily_timed_workspace(count=5)
    cell = AtomicWorkspaceCell(ws)
    t0 = datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc)
    expected_mon = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 4))
    expected_wed = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 6))
    expected_fri = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 8))

    # Move Wednesday to Inbox (DETACHED tombstone + independent task)
    req_inbox = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_wed,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
        operation=PlannedOperation.MOVE_TO_INBOX,
        scope=PlanScope.THIS,
    )
    plan_inbox = cell.preview(req_inbox, as_of=t0)
    cell.commit(plan_inbox, req_inbox, commit_as_of=t0)

    # Structural edit Daily -> Mon/Wed/Fri MUST keep Wed DETACHED (not revived!)
    req_struct = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_mon,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=RecurrenceRule(
                Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
            ),
            target_slice=SegmentSlice(0, 3),
        ),
    )
    plan_struct = cell.preview(req_struct, as_of=t0)
    commit_struct = cell.commit(plan_struct, req_struct, commit_as_of=t0)
    assert commit_struct.applied_impact.preserved_occurrence_ids == (
        expected_mon,
        expected_fri,
    )
    read_after = read_workspace_occurrences(commit_struct.state, as_of=t0)
    assert [(occ.occurrence_id, occ.disposition) for occ in read_after] == [
        (expected_mon, LifecycleDisposition.ACTIVE),
        (expected_wed, LifecycleDisposition.DETACHED),
        (expected_fri, LifecycleDisposition.ACTIVE),
    ]


def test_v08_conflicting_segment_defaults_are_never_silently_flattened() -> None:
    # Two consecutive active segments with DIFFERENT titles ("Phase A" vs "Phase B"):
    # - Seg 1: Daily Jan 4..5 (indices 0..1), title="Phase A"
    # - Seg 2: Daily Jan 6..8 (indices 0..2), title="Phase B"
    seg_1 = RecurrenceSegment(
        SEG_ROOT,
        RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=2),
        SegmentSlice(0, 2),
    )
    seg_2 = RecurrenceSegment(
        SEG_SECOND,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 6), 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    defaults_a = EffectiveSegmentDefaults(
        title="Phase A", schedule_template=AllDayScheduleTemplate()
    )
    defaults_b = EffectiveSegmentDefaults(
        title="Phase B", schedule_template=AllDayScheduleTemplate()
    )
    ws = RecurrenceWorkspaceState(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        version=1,
        active_segments=(
            PlannedSegment(seg_1, defaults_a),
            PlannedSegment(seg_2, defaults_b),
        ),
    )
    t0 = datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc)
    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )

    # 1. Without explicit transition_target_indices -> REJECTED (never flatten!)
    req_no_transition = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=resolve_occurrence_identity(seg_1, 0),
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(target_rule=mwf_rule, target_slice=SegmentSlice(0, 3)),
    )
    with pytest.raises(PlanValidationError) as exc_flat:
        build_mutation_plan(ws, req_no_transition, as_of=t0)
    assert exc_flat.value.reason == PlanRejectionReason.AMBIGUOUS_PROVENANCE

    # 2. With explicit transition_target_indices=(1,) -> succeeds, partitioning target
    #    into [0, 1) with "Phase A" (Mon) and [1, 3) with "Phase B" (Wed, Fri),
    #    preserving exact birth UUIDs from SEG_ROOT and SEG_SECOND!
    req_with_transition = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=resolve_occurrence_identity(seg_1, 0),
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=mwf_rule,
            target_slice=SegmentSlice(0, 3),
            transition_target_indices=(1,),
        ),
    )
    plan = build_mutation_plan(ws, req_with_transition, as_of=t0)
    commit = commit_mutation_plan(ws, plan, req_with_transition, commit_as_of=t0)
    assert commit.applied_impact == plan.impact

    read_after = read_workspace_occurrences(commit.state, as_of=t0)
    assert [(occ.occurrence_id, occ.title) for occ in read_after] == [
        (derive_occurrence_identity(SEG_ROOT, date(2027, 1, 4)), "Phase A"),
        (derive_occurrence_identity(SEG_SECOND, date(2027, 1, 6)), "Phase B"),
        (derive_occurrence_identity(SEG_SECOND, date(2027, 1, 8)), "Phase B"),
    ]

    # 3. Contradictory transition boundary (putting Wed in Phase A) -> REJECTED
    req_bad_transition = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=resolve_occurrence_identity(seg_1, 0),
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=mwf_rule,
            target_slice=SegmentSlice(0, 3),
            transition_target_indices=(2,),
        ),
    )
    with pytest.raises(PlanValidationError) as exc_bad:
        build_mutation_plan(ws, req_bad_transition, as_of=t0)
    assert exc_bad.value.reason == PlanRejectionReason.AMBIGUOUS_PROVENANCE


def test_dormant_restoration_preserves_intermediate_exclusion_provenance() -> None:
    # Issue #117 exact reproduction sequence:
    # 1. Create a Daily Mon-Fri series (SEG_ROOT).
    # 2. Change it to Mon/Wed/Fri (SEG_MWF).
    # 3. Permanently delete Wednesday & following (ExclusionRange on SEG_MWF [1, 3)).
    # 4. Extend the series restoring Wednesday's dormant identity (SEG_ROOT, 2).
    # Expected: Wednesday preserves intermediate coordinate (SEG_MWF, 1) and stays
    # PERMANENTLY_EXCLUDED — NEVER becoming active again!
    ws, _ = _daily_timed_workspace(count=5)
    cell = AtomicWorkspaceCell(ws)
    t0 = datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc)

    expected_mon = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 4))
    expected_wed = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 6))
    expected_fri = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 8))

    # Step 1: Daily -> Mon/Wed/Fri
    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    req_mwf = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_mon,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(target_rule=mwf_rule, target_slice=SegmentSlice(0, 3)),
    )
    plan_mwf = cell.preview(req_mwf, as_of=t0)
    cell.commit(plan_mwf, req_mwf, commit_as_of=t0)
    seg_mwf_id = cell.current.active_segments[0].segment_id

    # Step 2: Permanently delete Wednesday & following
    req_del_wed_tail = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_wed,
        selected_coordinate=OccurrenceCoordinate(seg_mwf_id, 1),
        operation=PlannedOperation.DELETE,
        scope=PlanScope.THIS_AND_FOLLOWING,
    )
    plan_del = cell.preview(req_del_wed_tail, as_of=t0)
    cell.commit(plan_del, req_del_wed_tail, commit_as_of=t0)
    seg_retained_id = cell.current.active_segments[0].segment_id

    # Step 3: Extend back to Mon/Wed/Fri (plus next Mon as brand-new slot),
    # supplying dormant ancestry candidates for Wed and Fri!
    ext_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=4
    )
    dormant_wed = AncestryPathCandidate(
        path_id="dormant-wed",
        channel=CandidateChannel.DORMANT,
        nominal_date=date(2027, 1, 6),
        origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
        origin_nominal_date=date(2027, 1, 6),
        occurrence_id=expected_wed,
        logical_order=LogicalOrderKey(0, 2),
    )
    dormant_fri = AncestryPathCandidate(
        path_id="dormant-fri",
        channel=CandidateChannel.DORMANT,
        nominal_date=date(2027, 1, 8),
        origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 4),
        origin_nominal_date=date(2027, 1, 8),
        occurrence_id=expected_fri,
        logical_order=LogicalOrderKey(0, 4),
    )
    req_ext = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_mon,
        selected_coordinate=OccurrenceCoordinate(seg_retained_id, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=ext_rule,
            target_slice=SegmentSlice(0, 4),
            multipath_candidates=(dormant_wed, dormant_fri),
        ),
    )
    plan_ext = cell.preview(req_ext, as_of=t0)
    commit_ext = cell.commit(plan_ext, req_ext, commit_as_of=t0)
    assert commit_ext.applied_impact == plan_ext.impact
    # Only Monday is active survivor; Wed & Fri stay permanently excluded!
    assert commit_ext.applied_impact.preserved_occurrence_ids == (expected_mon,)
    assert commit_ext.applied_impact.newly_created_slot_count == 1

    # Persisted provenance on the extended segment MUST contain (seg_mwf_id, 1)
    ext_seg = cell.current.active_segments[0]
    wed_prov = ext_seg.provenance_at(1)
    assert OccurrenceCoordinate(seg_mwf_id, 1) in wed_prov.eligible_coordinates
    assert OccurrenceCoordinate(SEG_ROOT, 2) in wed_prov.eligible_coordinates

    # Normal workspace read confirms Wed & Fri remain PERMANENTLY_EXCLUDED while
    # Mon and the brand-new 4th occurrence (next Mon Jan 11) are ACTIVE!
    read_ext = cell.read_occurrences(as_of=t0)
    assert [(occ.occurrence_id, occ.disposition) for occ in read_ext] == [
        (expected_mon, LifecycleDisposition.ACTIVE),
        (expected_wed, LifecycleDisposition.PERMANENTLY_EXCLUDED),
        (expected_fri, LifecycleDisposition.PERMANENTLY_EXCLUDED),
        (
            derive_occurrence_identity(ext_seg.segment_id, date(2027, 1, 11)),
            LifecycleDisposition.ACTIVE,
        ),
    ]


def test_ordinary_dormant_restoration_and_sibling_exclusion_isolation() -> None:
    # 1. Ordinary dormant occurrence (removed by rule change, NOT deleted) restores
    #    cleanly as ACTIVE!
    ws, _ = _daily_timed_workspace(count=5)
    cell = AtomicWorkspaceCell(ws)
    t0 = datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc)
    expected_mon = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 4))
    expected_wed = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 6))
    expected_fri = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 8))

    # Daily -> Mon/Fri (Wed is ordinary temporarily-removed pending slot)
    mf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 4), max_occurrences=2
    )
    req_mf = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_mon,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(target_rule=mf_rule, target_slice=SegmentSlice(0, 2)),
    )
    cell.commit(cell.preview(req_mf, as_of=t0), req_mf, commit_as_of=t0)
    seg_mf_id = cell.current.active_segments[0].segment_id

    # Restore Mon/Wed/Fri -> ordinary dormant Wednesday becomes ACTIVE!
    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    dormant_wed = AncestryPathCandidate(
        path_id="ordinary-wed",
        channel=CandidateChannel.DORMANT,
        nominal_date=date(2027, 1, 6),
        origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
        origin_nominal_date=date(2027, 1, 6),
        occurrence_id=expected_wed,
        logical_order=LogicalOrderKey(0, 2),
    )
    req_restore = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_mon,
        selected_coordinate=OccurrenceCoordinate(seg_mf_id, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=mwf_rule,
            target_slice=SegmentSlice(0, 3),
            multipath_candidates=(dormant_wed,),
        ),
    )
    plan_r = cell.preview(req_restore, as_of=t0)
    commit_r = cell.commit(plan_r, req_restore, commit_as_of=t0)
    assert commit_r.applied_impact.preserved_occurrence_ids == (
        expected_mon,
        expected_wed,
        expected_fri,
    )
    read_r = cell.read_occurrences(as_of=t0)
    assert [(occ.occurrence_id, occ.disposition) for occ in read_r] == [
        (expected_mon, LifecycleDisposition.ACTIVE),
        (expected_wed, LifecycleDisposition.ACTIVE),
        (expected_fri, LifecycleDisposition.ACTIVE),
    ]

    # 2. Sibling exclusion does NOT suppress an unrelated dormant occurrence:
    #    Split Daily [0, 5) at index 2 -> Early [0, 2), Late [2, 5).
    #    Delete Late [2, 5) (creates ExclusionRange on Late).
    #    Change Early to Mon-only (Tue index 1 becomes ordinary dormant).
    #    Restore Tue with an out-of-scope sibling step referencing Late -> stays ACTIVE!
    ws_sib, _ = _daily_timed_workspace(count=5)
    sib_cell = AtomicWorkspaceCell(ws_sib)
    expected_tue = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 5))

    req_split = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_wed,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
        operation=PlannedOperation.EDIT_NONSTRUCTURAL,
        scope=PlanScope.THIS_AND_FOLLOWING,
        changes=MutationChanges(title="Late sibling"),
    )
    sib_cell.commit(sib_cell.preview(req_split, as_of=t0), req_split, commit_as_of=t0)
    seg_early_id = sib_cell.current.active_segments[0].segment_id
    seg_late_id = sib_cell.current.active_segments[1].segment_id

    req_del_late = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_wed,
        selected_coordinate=OccurrenceCoordinate(seg_late_id, 2),
        operation=PlannedOperation.DELETE,
        scope=PlanScope.THIS_AND_FOLLOWING,
    )
    sib_cell.commit(
        sib_cell.preview(req_del_late, as_of=t0), req_del_late, commit_as_of=t0
    )

    # Structurally narrow Early [0, 2) to Mon-only [0, 1) so Tue becomes dormant
    req_mon_only = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_mon,
        selected_coordinate=OccurrenceCoordinate(seg_early_id, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=RecurrenceRule(
                Frequency.DAILY, MON_JAN_4, 1, max_occurrences=1
            ),
            target_slice=SegmentSlice(0, 1),
        ),
    )
    sib_cell.commit(
        sib_cell.preview(req_mon_only, as_of=t0), req_mon_only, commit_as_of=t0
    )
    seg_mon_id = sib_cell.current.active_segments[0].segment_id

    # Restore Tue with explicit clipped provenance (in_scope=False on sibling Late)
    dormant_tue = AncestryPathCandidate(
        path_id="dormant-tue-clipped",
        channel=CandidateChannel.DORMANT,
        nominal_date=date(2027, 1, 5),
        origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 1),
        origin_nominal_date=date(2027, 1, 5),
        occurrence_id=expected_tue,
        logical_order=LogicalOrderKey(0, 1),
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(seg_early_id, 1), in_scope=True),
            ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 1), in_scope=True),
            ProvenanceStep(OccurrenceCoordinate(seg_late_id, 2), in_scope=False),
        ),
    )
    req_restore_tue = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_mon,
        selected_coordinate=OccurrenceCoordinate(seg_mon_id, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=RecurrenceRule(
                Frequency.DAILY, MON_JAN_4, 1, max_occurrences=2
            ),
            target_slice=SegmentSlice(0, 2),
            multipath_candidates=(dormant_tue,),
        ),
    )
    sib_cell.commit(
        sib_cell.preview(req_restore_tue, as_of=t0), req_restore_tue, commit_as_of=t0
    )
    assert [
        (occ.occurrence_id, occ.disposition)
        for occ in sib_cell.read_occurrences(as_of=t0)
    ] == [
        (expected_mon, LifecycleDisposition.ACTIVE),
        (expected_tue, LifecycleDisposition.ACTIVE),
    ]


def test_incomplete_or_ambiguous_dormant_provenance_rejects_atomically() -> None:
    ws, _ = _daily_timed_workspace(count=5)
    cell = AtomicWorkspaceCell(ws)
    t0 = datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc)
    expected_mon = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 4))
    expected_wed = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 6))

    # Daily -> Mon/Wed/Fri -> Delete Wed & following
    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    req_mwf = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_mon,
        selected_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(target_rule=mwf_rule, target_slice=SegmentSlice(0, 3)),
    )
    cell.commit(cell.preview(req_mwf, as_of=t0), req_mwf, commit_as_of=t0)
    seg_mwf_id = cell.current.active_segments[0].segment_id

    req_del = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_wed,
        selected_coordinate=OccurrenceCoordinate(seg_mwf_id, 1),
        operation=PlannedOperation.DELETE,
        scope=PlanScope.THIS_AND_FOLLOWING,
    )
    cell.commit(cell.preview(req_del, as_of=t0), req_del, commit_as_of=t0)
    seg_ret_id = cell.current.active_segments[0].segment_id
    snapshot_before = cell.current

    # 1. Explicit provenance_steps omits intermediate (seg_mwf_id, 1) -> REJECTED!
    dropped_intermediate = AncestryPathCandidate(
        path_id="incomplete-wed",
        channel=CandidateChannel.DORMANT,
        nominal_date=date(2027, 1, 6),
        origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
        origin_nominal_date=date(2027, 1, 6),
        occurrence_id=expected_wed,
        logical_order=LogicalOrderKey(0, 2),
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 2), in_scope=True),
        ),
    )
    req_dropped = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_mon,
        selected_coordinate=OccurrenceCoordinate(seg_ret_id, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=mwf_rule,
            target_slice=SegmentSlice(0, 3),
            multipath_candidates=(dropped_intermediate,),
        ),
    )
    with pytest.raises(PlanValidationError) as exc_drop:
        cell.preview(req_dropped, as_of=t0)
    assert exc_drop.value.reason == PlanRejectionReason.AMBIGUOUS_PROVENANCE
    assert cell.current == snapshot_before

    # 2. Candidate references an unrecorded intermediate descriptor in descriptor_ids
    #    without coordinate evidence -> REJECTED!
    unrecorded_desc = _uuid(888)
    incomplete_desc = AncestryPathCandidate(
        path_id="missing-coord",
        channel=CandidateChannel.DORMANT,
        nominal_date=date(2027, 1, 6),
        origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
        origin_nominal_date=date(2027, 1, 6),
        occurrence_id=expected_wed,
        logical_order=LogicalOrderKey(0, 2),
        descriptor_ids=frozenset({unrecorded_desc}),
    )
    req_missing_coord = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_mon,
        selected_coordinate=OccurrenceCoordinate(seg_ret_id, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=mwf_rule,
            target_slice=SegmentSlice(0, 3),
            multipath_candidates=(incomplete_desc,),
        ),
    )
    with pytest.raises(PlanValidationError) as exc_missing:
        cell.preview(req_missing_coord, as_of=t0)
    assert exc_missing.value.reason == PlanRejectionReason.AMBIGUOUS_PROVENANCE
    assert cell.current == snapshot_before

    # 3. Convergent paths disagreeing on intermediate coordinate index -> REJECTED!
    cand_a = AncestryPathCandidate(
        path_id="path-a",
        channel=CandidateChannel.DORMANT,
        nominal_date=date(2027, 1, 6),
        origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
        origin_nominal_date=date(2027, 1, 6),
        occurrence_id=expected_wed,
        logical_order=LogicalOrderKey(0, 2),
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(seg_mwf_id, 1), in_scope=True),
            ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 2), in_scope=True),
        ),
    )
    cand_b = AncestryPathCandidate(
        path_id="path-b",
        channel=CandidateChannel.DORMANT,
        nominal_date=date(2027, 1, 6),
        origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
        origin_nominal_date=date(2027, 1, 6),
        occurrence_id=expected_wed,
        logical_order=LogicalOrderKey(0, 2),
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(seg_mwf_id, 2), in_scope=True),
            ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 2), in_scope=True),
        ),
    )
    req_conflict = MutationRequest(
        owner_id=OWNER_1,
        series_id=SERIES_ID,
        selected_occurrence_id=expected_mon,
        selected_coordinate=OccurrenceCoordinate(seg_ret_id, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=mwf_rule,
            target_slice=SegmentSlice(0, 3),
            multipath_candidates=(cand_a, cand_b),
        ),
    )
    with pytest.raises(PlanValidationError) as exc_conflict:
        cell.preview(req_conflict, as_of=t0)
    assert exc_conflict.value.reason == PlanRejectionReason.AMBIGUOUS_PROVENANCE
    assert cell.current == snapshot_before
