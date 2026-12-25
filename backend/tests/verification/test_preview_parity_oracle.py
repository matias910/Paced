from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

import pytest

from verification.recurrence.effective_state_oracle import (
    AllDayScheduleTemplate,
    EffectiveSegmentDefaults,
    LogicalSlotOrder,
    OccurrenceSlotIdentity,
    TimedScheduleTemplate,
    complete_occurrence,
)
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
