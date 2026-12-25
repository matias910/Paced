from dataclasses import FrozenInstanceError
from datetime import date, timedelta
from uuid import UUID

import pytest

from verification.recurrence.exclusion_range_oracle import (
    ExclusionRange,
    OccurrenceProvenance,
    ProvenanceStep,
    build_copy_segment_provenance,
)
from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.scoped_deletion_oracle import (
    STOP_EXTENSION_POLICY_ID,
    DeletionOperation,
    DeletionWorkspace,
    DetachedTask,
    LifecycleDisposition,
    ScopedLineageState,
    SlotStatus,
    StoppedCoordinateRange,
    TrackedSegment,
    TrackedSlotMetadata,
    apply_structural_rule_change,
    build_independent_slot_provenance,
    delete_all,
    delete_detached_task,
    delete_this,
    delete_this_and_following,
    evaluate_active_occurrences,
    evaluate_lineage_extension,
    evaluate_occurrence_lifecycle,
    move_to_inbox,
    stop_repeating,
)
from verification.recurrence.segment_oracle import (
    CopySourceEdge,
    Frequency,
    OccurrenceCoordinate,
    RecurrenceLineage,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
    resolve_occurrence_identity,
    segment_nominal_date_at,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0xA0000000_0000_4000_8000_000000000000 + n)


LINEAGE_ID = _uuid(1)
SEG_ROOT = _uuid(10)
SEG_RETAINED = _uuid(11)
SEG_EARLY = _uuid(12)
SEG_LATER = _uuid(13)
SEG_RETAINED_2 = _uuid(14)
SEG_EXT_COPY = _uuid(20)
SEG_EXT_INDEP = _uuid(21)
SEG_STRUCT_1 = _uuid(30)
SEG_STRUCT_2 = _uuid(31)

TASK_DETACH_1 = _uuid(101)
TASK_DETACH_2 = _uuid(102)
TASK_DETACH_3 = _uuid(103)

MON_JAN_4 = date(2027, 1, 4)


def _make_daily_workspace(
    count: int = 5,
    *,
    is_open_ended: bool = False,
    slot_metadata: tuple[TrackedSlotMetadata, ...] = (),
) -> tuple[DeletionWorkspace, RecurrenceSegment]:
    rule = RecurrenceRule(
        Frequency.DAILY,
        MON_JAN_4,
        1,
        max_occurrences=None if is_open_ended else count,
    )
    root = RecurrenceSegment(SEG_ROOT, rule, SegmentSlice(0, count))
    lineage = ScopedLineageState(
        lineage_id=LINEAGE_ID,
        active_segments=(TrackedSegment(root, is_open_ended=is_open_ended),),
        slot_metadata=slot_metadata,
        default_title="Daily standup",
    )
    return DeletionWorkspace(lineage=lineage), root


def test_delete_this_excludes_slot_and_still_consumes_finite_count() -> None:
    # REC-05: Delete occurrence #3 (index 2) of a 5-occurrence finite series ->
    # 4 visible occurrences, index 4 remains last, no 6th slot generated.
    workspace, root = _make_daily_workspace(count=5)
    occ_ids = [resolve_occurrence_identity(root, i) for i in range(5)]

    result = delete_this(workspace, OccurrenceCoordinate(SEG_ROOT, 2))

    assert result.operation == DeletionOperation.DELETE_THIS
    assert result.excluded_occurrence_ids == (occ_ids[2],)
    assert result.preserved_occurrence_ids == (
        occ_ids[0],
        occ_ids[1],
        occ_ids[3],
        occ_ids[4],
    )
    assert result.added_exclusion_ranges == (ExclusionRange(SEG_ROOT, 2, 3),)
    assert result.newly_detached_tasks == ()

    # Finite rule count and slice remain unchanged: slot 2 still consumes a slot in N=5
    assert result.workspace.lineage is not None
    active_seg = result.workspace.lineage.active_segments[0].segment
    assert active_seg.rule.max_occurrences == 5
    assert active_seg.slice == SegmentSlice(0, 5)
    assert active_seg.rule.nominal_date_at(5) is None

    evaluated = evaluate_active_occurrences(result.workspace)
    assert [(ev.origin_coordinate.index, ev.disposition) for ev in evaluated] == [
        (0, LifecycleDisposition.ACTIVE),
        (1, LifecycleDisposition.ACTIVE),
        (2, LifecycleDisposition.PERMANENTLY_EXCLUDED),
        (3, LifecycleDisposition.ACTIVE),
        (4, LifecycleDisposition.ACTIVE),
    ]

    # Original workspace fixture is completely immutable / unchanged
    assert evaluate_active_occurrences(workspace)[2].disposition == (
        LifecycleDisposition.ACTIVE
    )


def test_delete_this_and_following_uses_original_slot_order_not_moved_dates() -> None:
    # REC-06 / RA-05:
    # Slot 1 (Jan 5) moved past Slot 2 (Jan 6) to Jan 20;
    # Slot 3 (Jan 7) moved BEFORE Slot 1 to Jan 1;
    # Slot 2 (Jan 6) is COMPLETED.
    # Delete this & following at Slot 1 MUST remove Slots 1, 2 (completed!), 3, 4
    # and preserve ONLY Slot 0, regardless of effective moved dates.
    rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    root = RecurrenceSegment(SEG_ROOT, rule, SegmentSlice(0, 5))
    occ_ids = [resolve_occurrence_identity(root, i) for i in range(5)]

    metadata = (
        TrackedSlotMetadata(occ_ids[1], effective_date=date(2027, 1, 20)),
        TrackedSlotMetadata(occ_ids[2], status=SlotStatus.COMPLETED),
        TrackedSlotMetadata(
            occ_ids[3], effective_date=date(2027, 1, 1), is_overdue=True
        ),
    )
    workspace, _ = _make_daily_workspace(count=5, slot_metadata=metadata)

    result = delete_this_and_following(
        workspace,
        OccurrenceCoordinate(SEG_ROOT, 1),
        retained_segment_id=SEG_RETAINED,
    )

    assert result.operation == DeletionOperation.DELETE_THIS_AND_FOLLOWING
    assert result.preserved_occurrence_ids == (occ_ids[0],)
    assert result.excluded_occurrence_ids == (
        occ_ids[1],
        occ_ids[2],
        occ_ids[3],
        occ_ids[4],
    )
    # Completed slot 2 is permanently removed, NOT detached!
    assert result.removed_completed_ids == (occ_ids[2],)
    assert result.removed_pending_ids == (occ_ids[1], occ_ids[3], occ_ids[4])
    assert result.removed_overdue_ids == (occ_ids[3],)
    assert result.newly_detached_tasks == ()
    assert result.added_exclusion_ranges == (ExclusionRange(SEG_ROOT, 1, 5),)

    assert result.workspace.lineage is not None
    assert len(result.workspace.lineage.active_segments) == 1
    assert result.workspace.lineage.active_segments[0].slice == SegmentSlice(0, 1)
    assert result.workspace.lineage.slot_metadata == ()


def test_open_ended_deletion_uses_single_compact_exclusion_range() -> None:
    # RA-13: Delete this & following on an open-ended series records ONE compact
    # open-ended ExclusionRange [3, None) — never per-slot tombstones — and
    # suppresses arbitrary future indices (e.g., 3, 50, 10_000).
    workspace, root = _make_daily_workspace(count=6, is_open_ended=True)
    result = delete_this_and_following(
        workspace,
        OccurrenceCoordinate(SEG_ROOT, 3),
        retained_segment_id=SEG_RETAINED,
    )

    assert result.workspace.lineage is not None
    assert result.added_exclusion_ranges == (ExclusionRange(SEG_ROOT, 3, None),)
    assert result.workspace.lineage.exclusion_ranges == (
        ExclusionRange(SEG_ROOT, 3, None),
    )
    assert result.added_exclusion_ranges[0].is_open_ended is True

    # Far-future coordinates derived from SEG_ROOT are all suppressed by that 1 range
    for far_index in (3, 4, 50, 10_000):
        far_date = MON_JAN_4 + timedelta(days=far_index)
        far_prov = OccurrenceProvenance(
            origin_coordinate=OccurrenceCoordinate(SEG_ROOT, far_index),
            origin_nominal_date=far_date,
            occurrence_id=derive_occurrence_identity(SEG_ROOT, far_date),
            provenance_steps=(
                ProvenanceStep(
                    OccurrenceCoordinate(SEG_ROOT, far_index), in_scope=True
                ),
            ),
            current_coordinate=OccurrenceCoordinate(SEG_ROOT, far_index),
        )
        ev = evaluate_occurrence_lifecycle(result.workspace, far_prov)
        assert ev.disposition == LifecycleDisposition.PERMANENTLY_EXCLUDED
        assert ev.matching_exclusion_ranges == (ExclusionRange(SEG_ROOT, 3, None),)


def test_extension_after_exclusion_suppresses_deleted_and_keeps_new_identities() -> (
    None
):
    # Delete index 1 (delete_this) and indices >= 4 (open-ended suffix delete)
    workspace, root = _make_daily_workspace(count=6, is_open_ended=True)
    step1 = delete_this(workspace, OccurrenceCoordinate(SEG_ROOT, 1))
    step2 = delete_this_and_following(
        step1.workspace,
        OccurrenceCoordinate(SEG_ROOT, 4),
        retained_segment_id=SEG_RETAINED,
    )

    # Simulate extending the lineage:
    # - Returning coordinates whose provenance passes through SEG_ROOT at 1, 4, 5, 8
    #   MUST remain PERMANENTLY_EXCLUDED.
    # - Retained slots 0, 2, 3 remain ACTIVE.
    # - Newly introduced independent segment SEG_EXT_INDEP slots MUST remain ACTIVE.
    extended_candidates: list[OccurrenceProvenance] = []
    for idx in (0, 1, 2, 3, 4, 5, 8):
        nom_date = MON_JAN_4 + timedelta(days=idx)
        extended_candidates.append(
            OccurrenceProvenance(
                origin_coordinate=OccurrenceCoordinate(SEG_ROOT, idx),
                origin_nominal_date=nom_date,
                occurrence_id=derive_occurrence_identity(SEG_ROOT, nom_date),
                provenance_steps=(
                    ProvenanceStep(
                        OccurrenceCoordinate(SEG_EXT_COPY, idx), in_scope=True
                    ),
                    ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, idx), in_scope=True),
                ),
                current_coordinate=OccurrenceCoordinate(SEG_EXT_COPY, idx),
            )
        )

    indep_rule = RecurrenceRule(Frequency.DAILY, date(2027, 1, 8), 1, max_occurrences=3)
    indep_seg = RecurrenceSegment(SEG_EXT_INDEP, indep_rule, SegmentSlice(0, 3))
    indep_candidates = [
        build_independent_slot_provenance(indep_seg, i) for i in range(3)
    ]

    ext_eval = evaluate_lineage_extension(
        step2.workspace,
        extended_candidates + indep_candidates,
    )
    assert ext_eval.has_unresolved_policy is False

    by_id = {ev.occurrence_id: ev for ev in ext_eval.evaluated_candidates}
    for idx in (0, 2, 3):
        nom_date = MON_JAN_4 + timedelta(days=idx)
        occ_id = derive_occurrence_identity(SEG_ROOT, nom_date)
        assert by_id[occ_id].disposition == LifecycleDisposition.ACTIVE

    for idx in (1, 4, 5, 8):
        nom_date = MON_JAN_4 + timedelta(days=idx)
        occ_id = derive_occurrence_identity(SEG_ROOT, nom_date)
        assert by_id[occ_id].disposition == LifecycleDisposition.PERMANENTLY_EXCLUDED

    # Newly introduced independent identities remain ACTIVE even on matching dates!
    for prov in indep_candidates:
        assert by_id[prov.occurrence_id].disposition == LifecycleDisposition.ACTIVE


def test_stop_repeating_differs_from_delete_this_and_following() -> None:
    # REC-10: Stop repeating at slot 1 preserves slots 0 and 1, detaches subsequent
    # completed slot 3 into an independent task, removes subsequent pending slots 2
    # (overdue!) and 4, and records NO permanent ExclusionRange.
    rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    root = RecurrenceSegment(SEG_ROOT, rule, SegmentSlice(0, 5))
    occ_ids = [resolve_occurrence_identity(root, i) for i in range(5)]

    metadata = (
        TrackedSlotMetadata(
            occ_ids[1], effective_date=date(2027, 1, 25), title="Selected slot"
        ),
        TrackedSlotMetadata(
            occ_ids[2], effective_date=date(2027, 1, 1), is_overdue=True
        ),
        TrackedSlotMetadata(
            occ_ids[3],
            status=SlotStatus.COMPLETED,
            effective_date=date(2027, 1, 10),
            title="Completed early",
        ),
    )
    workspace, _ = _make_daily_workspace(count=5, slot_metadata=metadata)

    # Compare Stop repeating vs Delete this & following on the exact same starting state
    stop_res = stop_repeating(
        workspace,
        OccurrenceCoordinate(SEG_ROOT, 1),
        retained_segment_id=SEG_RETAINED,
        detached_task_ids={occ_ids[3]: TASK_DETACH_1},
    )
    del_res = delete_this_and_following(
        workspace,
        OccurrenceCoordinate(SEG_ROOT, 1),
        retained_segment_id=SEG_RETAINED,
    )

    # 1. Stop repeating keeps selected (1) & earlier (0); Delete removes selected (1)!
    assert stop_res.preserved_occurrence_ids == (occ_ids[0], occ_ids[1])
    assert del_res.preserved_occurrence_ids == (occ_ids[0],)

    # 2. Stop repeating detaches completed slot 3; Delete permanently deletes it!
    assert len(stop_res.newly_detached_tasks) == 1
    detached = stop_res.newly_detached_tasks[0]
    assert detached == DetachedTask(
        task_id=TASK_DETACH_1,
        origin_lineage_id=LINEAGE_ID,
        origin_occurrence_id=occ_ids[3],
        origin_nominal_date=date(2027, 1, 7),
        effective_date=date(2027, 1, 10),
        status=SlotStatus.COMPLETED,
        reason=DeletionOperation.STOP_REPEATING,
        title="Completed early",
    )
    assert del_res.newly_detached_tasks == ()
    assert del_res.removed_completed_ids == (occ_ids[3],)
    assert stop_res.removed_completed_ids == ()

    # 3. Stop repeating discloses removed overdue/pending subsequent slots
    assert stop_res.removed_pending_ids == (occ_ids[2], occ_ids[4])
    assert stop_res.removed_overdue_ids == (occ_ids[2],)

    # 4. Stop repeating does NOT write permanent ExclusionRanges; Delete DOES!
    assert stop_res.added_exclusion_ranges == ()
    assert stop_res.workspace.lineage is not None
    assert stop_res.workspace.lineage.exclusion_ranges == ()
    assert stop_res.workspace.lineage.stopped_pending_ranges == (
        StoppedCoordinateRange(SEG_ROOT, 2, 5),
    )
    assert del_res.added_exclusion_ranges == (ExclusionRange(SEG_ROOT, 1, 5),)

    # 5. Stop repeating explicitly flags the unresolved G2 stop/extension policy
    assert len(stop_res.unresolved_policies) == 1
    assert stop_res.unresolved_policies[0].policy_id == STOP_EXTENSION_POLICY_ID
    assert stop_res.unresolved_policies[0].affected_occurrence_ids == (
        occ_ids[2],
        occ_ids[4],
    )


def test_unresolved_stop_extension_policy_is_explicitly_identified_not_invented() -> (
    None
):
    # Stop repeating at index 1 on an open-ended series with completed slot 2.
    rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1)
    root = RecurrenceSegment(SEG_ROOT, rule, SegmentSlice(0, 5))
    occ_ids = [resolve_occurrence_identity(root, i) for i in range(5)]

    workspace, _ = _make_daily_workspace(
        count=5,
        is_open_ended=True,
        slot_metadata=(TrackedSlotMetadata(occ_ids[2], status=SlotStatus.COMPLETED),),
    )
    stopped = stop_repeating(
        workspace,
        OccurrenceCoordinate(SEG_ROOT, 1),
        retained_segment_id=SEG_RETAINED,
        detached_task_ids={occ_ids[2]: TASK_DETACH_1},
    )

    # Now attempt to evaluate an extension referencing SEG_ROOT slots 0..4 plus a new
    # independent slot.
    candidates: list[OccurrenceProvenance] = []
    for idx in range(5):
        nom_date = MON_JAN_4 + timedelta(days=idx)
        candidates.append(
            OccurrenceProvenance(
                origin_coordinate=OccurrenceCoordinate(SEG_ROOT, idx),
                origin_nominal_date=nom_date,
                occurrence_id=occ_ids[idx],
                provenance_steps=(
                    ProvenanceStep(
                        OccurrenceCoordinate(SEG_EXT_COPY, idx), in_scope=True
                    ),
                    ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, idx), in_scope=True),
                ),
                current_coordinate=OccurrenceCoordinate(SEG_EXT_COPY, idx),
            )
        )
    indep_seg = RecurrenceSegment(
        SEG_EXT_INDEP,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 9), 1, max_occurrences=1),
        SegmentSlice(0, 1),
    )
    indep_prov = build_independent_slot_provenance(indep_seg, 0)
    candidates.append(indep_prov)

    ext = evaluate_lineage_extension(stopped.workspace, candidates)

    assert ext.has_unresolved_policy is True
    assert len(ext.unresolved_policies) == 1
    gap = ext.unresolved_policies[0]
    assert gap.policy_id == STOP_EXTENSION_POLICY_ID
    assert gap.affected_occurrence_ids == (occ_ids[3], occ_ids[4])

    by_id = {ev.occurrence_id: ev for ev in ext.evaluated_candidates}
    # Retained slots 0 & 1 are ACTIVE
    assert by_id[occ_ids[0]].disposition == LifecycleDisposition.ACTIVE
    assert by_id[occ_ids[1]].disposition == LifecycleDisposition.ACTIVE
    # Previously detached completed slot 2 remains DETACHED (never duplicated!)
    assert by_id[occ_ids[2]].disposition == LifecycleDisposition.DETACHED
    assert by_id[occ_ids[2]].unresolved_policy is None
    # Stopped pending slots 3 & 4 are explicitly surfaced as unresolved — neither
    # silently active nor silently permanently excluded!
    for idx in (3, 4):
        assert (
            by_id[occ_ids[idx]].disposition
            == LifecycleDisposition.STOPPED_PENDING_REMOVED
        )
        assert by_id[occ_ids[idx]].unresolved_policy is not None
        assert by_id[occ_ids[idx]].unresolved_policy.policy_id == (
            STOP_EXTENSION_POLICY_ID
        )
    # Independent new identity is unaffected and ACTIVE
    assert by_id[indep_prov.occurrence_id].disposition == LifecycleDisposition.ACTIVE


def test_detached_tasks_survive_delete_all_and_deleting_detached_does_not_restore() -> (
    None
):
    # RA-08 & RA-28:
    # 1. Detach slot 1 to Inbox and detach slot 3 via stop_repeating (or second move).
    # 2. Delete the detached task for slot 1 -> original slot 1 stays DETACHED!
    # 3. Delete all on the lineage -> lineage gone, remaining detached task SURVIVES!
    rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=4)
    root = RecurrenceSegment(SEG_ROOT, rule, SegmentSlice(0, 4))
    occ_ids = [resolve_occurrence_identity(root, i) for i in range(4)]

    workspace, _ = _make_daily_workspace(
        count=4,
        slot_metadata=(
            TrackedSlotMetadata(occ_ids[1], title="Inbox item"),
            TrackedSlotMetadata(occ_ids[3], status=SlotStatus.COMPLETED),
        ),
    )

    moved = move_to_inbox(
        workspace,
        OccurrenceCoordinate(SEG_ROOT, 1),
        detached_task_id=TASK_DETACH_1,
    )
    stopped = stop_repeating(
        moved.workspace,
        OccurrenceCoordinate(SEG_ROOT, 2),
        retained_segment_id=SEG_RETAINED,
        detached_task_ids={occ_ids[3]: TASK_DETACH_2},
    )

    # Delete independent detached task TASK_DETACH_1 -> slot 1 must NOT be restored!
    after_task_delete = delete_detached_task(stopped.workspace, TASK_DETACH_1)
    assert [t.task_id for t in after_task_delete.detached_tasks] == [TASK_DETACH_2]
    slot_1_prov = build_copy_segment_provenance(
        after_task_delete.lineage.active_segments[0].segment,  # type: ignore[union-attr]
        1,
    )
    assert (
        evaluate_occurrence_lifecycle(after_task_delete, slot_1_prov).disposition
        == LifecycleDisposition.DETACHED
    )

    # Delete all removes the entire lineage, while detached task TASK_DETACH_2 survives!
    deleted_all = delete_all(after_task_delete)
    assert deleted_all.operation == DeletionOperation.DELETE_ALL
    assert deleted_all.workspace.lineage is None
    assert [t.task_id for t in deleted_all.workspace.detached_tasks] == [TASK_DETACH_2]
    assert evaluate_active_occurrences(deleted_all.workspace) == ()
    assert (
        evaluate_occurrence_lifecycle(deleted_all.workspace, slot_1_prov).disposition
        == LifecycleDisposition.LINEAGE_DELETED
    )


def test_structural_rule_change_distinguishes_temporarily_absent_from_excluded() -> (
    None
):
    # RA-07: Daily Mon-Fri (indices 0..4: Jan 4..8).
    # - Permanently delete Tuesday (index 1, Jan 5) via delete_this.
    # - Complete Thursday (index 3, Jan 7).
    # - Wednesday (index 2, Jan 6) is ordinary future pending.
    # Step 1: Structural rule change Daily -> Mon/Fri (indices 0, 1: Jan 4, Jan 8).
    #   - Tue (Jan 5) was already PERMANENTLY_EXCLUDED.
    #   - Wed (Jan 6) becomes TEMPORARILY_ABSENT (NOT permanently excluded!).
    #   - Thu (Jan 7, completed) detaches as independent completed task (DETACHED).
    # Step 2: Structural rule change back to Daily Mon-Fri (Jan 4..8) with provenance
    #   reconnecting to SEG_ROOT:
    #   - Mon (Jan 4), Fri (Jan 8) -> ACTIVE
    #   - Wed (Jan 6) -> ACTIVE (temporarily absent slot returns!)
    #   - Tue (Jan 5) -> PERMANENTLY_EXCLUDED (stays suppressed via V05!)
    #   - Thu (Jan 7) -> DETACHED (stays suppressed; never duplicates detached task!)
    daily_5 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    root = RecurrenceSegment(SEG_ROOT, daily_5, SegmentSlice(0, 5))
    occ_ids = [resolve_occurrence_identity(root, i) for i in range(5)]

    workspace, _ = _make_daily_workspace(
        count=5,
        slot_metadata=(
            TrackedSlotMetadata(occ_ids[2], title="Temporary custom title"),
            TrackedSlotMetadata(
                occ_ids[3], status=SlotStatus.COMPLETED, title="Done Thu"
            ),
        ),
    )

    after_del_tue = delete_this(workspace, OccurrenceCoordinate(SEG_ROOT, 1)).workspace

    # Step 1: Structural rule Mon/Fri (weekdays 0 and 4)
    mon_fri_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 4), max_occurrences=2
    )
    mon_fri_provs = (
        OccurrenceProvenance(
            origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
            origin_nominal_date=date(2027, 1, 4),
            occurrence_id=occ_ids[0],
            provenance_steps=(
                ProvenanceStep(OccurrenceCoordinate(SEG_STRUCT_1, 0), in_scope=True),
                ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 0), in_scope=True),
            ),
            current_coordinate=OccurrenceCoordinate(SEG_STRUCT_1, 0),
        ),
        OccurrenceProvenance(
            origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 4),
            origin_nominal_date=date(2027, 1, 8),
            occurrence_id=occ_ids[4],
            provenance_steps=(
                ProvenanceStep(OccurrenceCoordinate(SEG_STRUCT_1, 1), in_scope=True),
                ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 4), in_scope=True),
            ),
            current_coordinate=OccurrenceCoordinate(SEG_STRUCT_1, 1),
        ),
    )
    step1 = apply_structural_rule_change(
        after_del_tue,
        target_segment_id=SEG_STRUCT_1,
        target_rule=mon_fri_rule,
        target_slice=SegmentSlice(0, 2),
        target_provenances=mon_fri_provs,
        detached_task_ids={occ_ids[3]: TASK_DETACH_3},
    )

    assert step1.temporarily_absent_ids == (occ_ids[2],)
    assert [t.origin_occurrence_id for t in step1.newly_detached_tasks] == [occ_ids[3]]
    assert step1.newly_detached_tasks[0].status == SlotStatus.COMPLETED
    assert step1.newly_detached_tasks[0].reason == (
        DeletionOperation.STRUCTURAL_RULE_CHANGE
    )

    # Check absent dispositions explicitly between step 1 and step 2:
    tue_absent_prov = OccurrenceProvenance(
        origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 1),
        origin_nominal_date=date(2027, 1, 5),
        occurrence_id=occ_ids[1],
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 1), in_scope=True),
        ),
        current_coordinate=None,
    )
    wed_absent_prov = OccurrenceProvenance(
        origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
        origin_nominal_date=date(2027, 1, 6),
        occurrence_id=occ_ids[2],
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 2), in_scope=True),
        ),
        current_coordinate=None,
    )
    assert (
        evaluate_occurrence_lifecycle(step1.workspace, tue_absent_prov).disposition
        == LifecycleDisposition.PERMANENTLY_EXCLUDED
    )
    assert (
        evaluate_occurrence_lifecycle(step1.workspace, wed_absent_prov).disposition
        == LifecycleDisposition.TEMPORARILY_ABSENT
    )

    # Step 2: Restore Daily Mon-Fri (SEG_STRUCT_2), chaining surviving Step 1 steps
    step1_coord_by_idx = {0: 0, 4: 1}
    restored_provs = tuple(
        OccurrenceProvenance(
            origin_coordinate=OccurrenceCoordinate(SEG_ROOT, idx),
            origin_nominal_date=segment_nominal_date_at(root, idx),
            occurrence_id=occ_ids[idx],
            provenance_steps=(
                ProvenanceStep(OccurrenceCoordinate(SEG_STRUCT_2, idx), in_scope=True),
                *(
                    (
                        ProvenanceStep(
                            OccurrenceCoordinate(SEG_STRUCT_1, step1_coord_by_idx[idx]),
                            in_scope=True,
                        ),
                    )
                    if idx in step1_coord_by_idx
                    else ()
                ),
                ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, idx), in_scope=True),
            ),
            current_coordinate=OccurrenceCoordinate(SEG_STRUCT_2, idx),
        )
        for idx in range(5)
    )
    step2 = apply_structural_rule_change(
        step1.workspace,
        target_segment_id=SEG_STRUCT_2,
        target_rule=daily_5,
        target_slice=SegmentSlice(0, 5),
        target_provenances=restored_provs,
    )

    dispositions = [ev.disposition for ev in step2.evaluated_target_slots]
    assert dispositions == [
        LifecycleDisposition.ACTIVE,  # Mon
        LifecycleDisposition.PERMANENTLY_EXCLUDED,  # Tue stays permanently excluded!
        LifecycleDisposition.ACTIVE,  # Wed returns fresh!
        LifecycleDisposition.DETACHED,  # Thu stays detached!
        LifecycleDisposition.ACTIVE,  # Fri
    ]
    # Discarded temporary custom title on Wed did NOT survive structural removal
    assert step2.workspace.lineage is not None
    assert occ_ids[2] not in step2.workspace.lineage.metadata_by_id


def test_multi_segment_lineage_scoped_deletion_and_stop_repeating() -> None:
    # Split root [0, 6) into Early [0, 3) and Later [3, 6)
    rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=6)
    root = RecurrenceSegment(SEG_ROOT, rule, SegmentSlice(0, 6))
    lineage_obj = RecurrenceLineage.from_root(root).split_segment(
        SEG_ROOT, 3, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    seg_early = lineage_obj.descriptors[SEG_EARLY]
    seg_later = lineage_obj.descriptors[SEG_LATER]
    occ_ids = [lineage_obj.occurrence_identity_at(i) for i in range(6)]

    workspace = DeletionWorkspace(
        lineage=ScopedLineageState(
            lineage_id=LINEAGE_ID,
            active_segments=(TrackedSegment(seg_early), TrackedSegment(seg_later)),
            retired_segments=(root,),
            slot_metadata=(
                TrackedSlotMetadata(occ_ids[4], status=SlotStatus.COMPLETED),
            ),
        )
    )

    # Delete this & following at Early[2] removes Early[2, 3) and all of Later[3, 6)
    del_res = delete_this_and_following(
        workspace,
        OccurrenceCoordinate(SEG_EARLY, 2),
        retained_segment_id=SEG_RETAINED,
    )
    assert del_res.preserved_occurrence_ids == (occ_ids[0], occ_ids[1])
    assert del_res.excluded_occurrence_ids == (
        occ_ids[2],
        occ_ids[3],
        occ_ids[4],
        occ_ids[5],
    )
    assert del_res.added_exclusion_ranges == (
        ExclusionRange(SEG_EARLY, 2, 3),
        ExclusionRange(SEG_LATER, 3, 6),
    )

    # Stop repeating at Early index 2 preserves Early[0..2], removes Later[3, 5],
    # and detaches completed Later[4]
    stop_res = stop_repeating(
        workspace,
        OccurrenceCoordinate(SEG_EARLY, 2),
        detached_task_ids={occ_ids[4]: TASK_DETACH_1},
    )
    assert stop_res.preserved_occurrence_ids == (occ_ids[0], occ_ids[1], occ_ids[2])
    assert stop_res.removed_pending_ids == (occ_ids[3], occ_ids[5])
    assert [t.origin_occurrence_id for t in stop_res.newly_detached_tasks] == [
        occ_ids[4]
    ]
    assert stop_res.workspace.lineage is not None
    assert stop_res.workspace.lineage.stopped_pending_ranges == (
        StoppedCoordinateRange(SEG_LATER, 3, 6),
    )


def test_delete_this_and_following_from_first_slot_leaves_no_active_segments() -> None:
    workspace, root = _make_daily_workspace(count=3)
    result = delete_this_and_following(workspace, OccurrenceCoordinate(SEG_ROOT, 0))
    assert result.preserved_occurrence_ids == ()
    assert result.workspace.lineage is not None
    assert result.workspace.lineage.active_segments == ()
    assert result.added_exclusion_ranges == (ExclusionRange(SEG_ROOT, 0, 3),)


def test_immutability_and_validation_guards() -> None:
    workspace, root = _make_daily_workspace(count=4)
    occ_0 = resolve_occurrence_identity(root, 0)

    with pytest.raises(FrozenInstanceError):
        workspace.lineage = None  # type: ignore[misc]

    # Open-ended flag rejected on finite rule
    with pytest.raises(ValueError, match="is_open_ended"):
        TrackedSegment(root, is_open_ended=True)

    # Open-ended active segment followed by another active segment rejected
    open_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1)
    seg_a = RecurrenceSegment(_uuid(50), open_rule, SegmentSlice(0, 3))
    seg_b = RecurrenceSegment(_uuid(51), open_rule, SegmentSlice(3, 6))
    with pytest.raises(ValueError, match="open-ended active segment"):
        ScopedLineageState(
            lineage_id=LINEAGE_ID,
            active_segments=(
                TrackedSegment(seg_a, is_open_ended=True),
                TrackedSegment(seg_b, is_open_ended=False),
            ),
        )

    # Detached task cannot reuse origin_occurrence_id
    with pytest.raises(ValueError, match="distinct from origin_occurrence_id"):
        move_to_inbox(
            workspace,
            OccurrenceCoordinate(SEG_ROOT, 0),
            detached_task_id=occ_0,
        )

    # Deleting already-excluded occurrence fails closed
    after_del = delete_this(workspace, OccurrenceCoordinate(SEG_ROOT, 0)).workspace
    with pytest.raises(ValueError, match="not active"):
        delete_this(after_del, OccurrenceCoordinate(SEG_ROOT, 0))

    # Reusing lineage UUID as retained_segment_id fails closed
    with pytest.raises(ValueError, match="cannot reuse"):
        delete_this_and_following(
            workspace,
            OccurrenceCoordinate(SEG_ROOT, 2),
            retained_segment_id=SEG_ROOT,
        )

    # Unknown detached task deletion fails closed
    with pytest.raises(ValueError, match="Unknown detached task_id"):
        delete_detached_task(workspace, _uuid(999))

    # Independent helper rejects copied segments
    copied = RecurrenceSegment(
        SEG_RETAINED_2,
        root.rule,
        SegmentSlice(0, 2),
        source=CopySourceEdge(root, SegmentSlice(0, 2)),
    )
    with pytest.raises(ValueError, match="copy source edge"):
        build_independent_slot_provenance(copied, 0)


def test_v06_structural_change_persists_provenance_across_reads_edits_and_deletes() -> (
    None
):
    # Issue #111 regression test:
    # Daily Mon-Fri -> Mon/Wed/Fri with completed Wednesday.
    # Subsequent workspace read, delete_this, delete_this_and_following,
    # stop_repeating, and a second structural edit MUST all resolve the
    # independently derived SEG_ROOT UUIDv5 identities and retain completion/exclusions.
    expected_mon = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 4))
    expected_wed = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 6))
    expected_fri = derive_occurrence_identity(SEG_ROOT, date(2027, 1, 8))

    workspace, _ = _make_daily_workspace(
        count=5,
        slot_metadata=(
            TrackedSlotMetadata(
                expected_wed, status=SlotStatus.COMPLETED, title="Completed Wed"
            ),
        ),
    )

    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    mwf_provs = (
        OccurrenceProvenance(
            origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 0),
            origin_nominal_date=date(2027, 1, 4),
            occurrence_id=expected_mon,
            provenance_steps=(
                ProvenanceStep(OccurrenceCoordinate(SEG_STRUCT_1, 0), in_scope=True),
                ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 0), in_scope=True),
            ),
            current_coordinate=OccurrenceCoordinate(SEG_STRUCT_1, 0),
        ),
        OccurrenceProvenance(
            origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
            origin_nominal_date=date(2027, 1, 6),
            occurrence_id=expected_wed,
            provenance_steps=(
                ProvenanceStep(OccurrenceCoordinate(SEG_STRUCT_1, 1), in_scope=True),
                ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 2), in_scope=True),
            ),
            current_coordinate=OccurrenceCoordinate(SEG_STRUCT_1, 1),
        ),
        OccurrenceProvenance(
            origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 4),
            origin_nominal_date=date(2027, 1, 8),
            occurrence_id=expected_fri,
            provenance_steps=(
                ProvenanceStep(OccurrenceCoordinate(SEG_STRUCT_1, 2), in_scope=True),
                ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 4), in_scope=True),
            ),
            current_coordinate=OccurrenceCoordinate(SEG_STRUCT_1, 2),
        ),
    )

    step1 = apply_structural_rule_change(
        workspace,
        target_segment_id=SEG_STRUCT_1,
        target_rule=mwf_rule,
        target_slice=SegmentSlice(0, 3),
        target_provenances=mwf_provs,
    )

    # 1. Normal workspace read after structural edit resolves preserved SEG_ROOT UUIDs
    read_after_step1 = evaluate_active_occurrences(step1.workspace)
    assert [ev.occurrence_id for ev in read_after_step1] == [
        expected_mon,
        expected_wed,
        expected_fri,
    ]
    assert read_after_step1[1].status == SlotStatus.COMPLETED
    assert read_after_step1[1].origin_coordinate == OccurrenceCoordinate(SEG_ROOT, 2)

    # 2. Deleting Fri with delete_this excludes preserved expected_fri
    after_del_fri = delete_this(step1.workspace, OccurrenceCoordinate(SEG_STRUCT_1, 2))
    assert after_del_fri.excluded_occurrence_ids == (expected_fri,)
    assert after_del_fri.preserved_occurrence_ids == (expected_mon, expected_wed)

    # 3. delete_this_and_following at Wed splits SEG_STRUCT_1 -> SEG_RETAINED [0, 1)
    #    while preserving expected_mon's SEG_ROOT provenance on the retained slice!
    after_del_tail = delete_this_and_following(
        step1.workspace,
        OccurrenceCoordinate(SEG_STRUCT_1, 1),
        retained_segment_id=SEG_RETAINED,
    )
    assert after_del_tail.preserved_occurrence_ids == (expected_mon,)
    assert after_del_tail.removed_completed_ids == (expected_wed,)
    retained_read = evaluate_active_occurrences(after_del_tail.workspace)
    assert [ev.occurrence_id for ev in retained_read] == [expected_mon]
    assert retained_read[0].origin_coordinate == OccurrenceCoordinate(SEG_ROOT, 0)

    # 4. stop_repeating at Mon detaches completed Wed with its preserved SEG_ROOT UUID!
    after_stop = stop_repeating(
        step1.workspace,
        OccurrenceCoordinate(SEG_STRUCT_1, 0),
        retained_segment_id=SEG_RETAINED_2,
        detached_task_ids={expected_wed: TASK_DETACH_1},
    )
    assert after_stop.preserved_occurrence_ids == (expected_mon,)
    assert [t.origin_occurrence_id for t in after_stop.newly_detached_tasks] == [
        expected_wed
    ]

    # 5. Second structural edit (after deleting Fri) chains provenance and keeps
    #    Fri permanently excluded and Wed completed!
    step2_provs = (
        OccurrenceProvenance(
            origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
            origin_nominal_date=date(2027, 1, 6),
            occurrence_id=expected_wed,
            provenance_steps=(
                ProvenanceStep(OccurrenceCoordinate(SEG_STRUCT_2, 0), in_scope=True),
                ProvenanceStep(OccurrenceCoordinate(SEG_STRUCT_1, 1), in_scope=True),
                ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 2), in_scope=True),
            ),
            current_coordinate=OccurrenceCoordinate(SEG_STRUCT_2, 0),
        ),
        OccurrenceProvenance(
            origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 4),
            origin_nominal_date=date(2027, 1, 8),
            occurrence_id=expected_fri,
            provenance_steps=(
                ProvenanceStep(OccurrenceCoordinate(SEG_STRUCT_2, 1), in_scope=True),
                ProvenanceStep(OccurrenceCoordinate(SEG_STRUCT_1, 2), in_scope=True),
                ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 4), in_scope=True),
            ),
            current_coordinate=OccurrenceCoordinate(SEG_STRUCT_2, 1),
        ),
    )
    wf_rule = RecurrenceRule(
        Frequency.WEEKLY, date(2027, 1, 6), 1, weekdays=(2, 4), max_occurrences=2
    )
    step2 = apply_structural_rule_change(
        after_del_fri.workspace,
        target_segment_id=SEG_STRUCT_2,
        target_rule=wf_rule,
        target_slice=SegmentSlice(0, 2),
        target_provenances=step2_provs,
    )
    read_after_step2 = evaluate_active_occurrences(step2.workspace)
    assert [
        (ev.occurrence_id, ev.disposition, ev.status) for ev in read_after_step2
    ] == [
        (expected_wed, LifecycleDisposition.ACTIVE, SlotStatus.COMPLETED),
        (expected_fri, LifecycleDisposition.PERMANENTLY_EXCLUDED, None),
    ]

    # 6. Missing intermediate ancestor step in second structural edit is rejected!
    missing_ancestor_prov = (
        OccurrenceProvenance(
            origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 2),
            origin_nominal_date=date(2027, 1, 6),
            occurrence_id=expected_wed,
            provenance_steps=(
                ProvenanceStep(OccurrenceCoordinate(SEG_STRUCT_2, 0), in_scope=True),
                # Intentionally omits (SEG_STRUCT_1, 1)!
                ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 2), in_scope=True),
            ),
            current_coordinate=OccurrenceCoordinate(SEG_STRUCT_2, 0),
        ),
    )
    with pytest.raises(ValueError, match="Missing ancestor provenance evidence"):
        apply_structural_rule_change(
            step1.workspace,
            target_segment_id=SEG_STRUCT_2,
            target_rule=RecurrenceRule(
                Frequency.WEEKLY, date(2027, 1, 6), 1, weekdays=(2,), max_occurrences=1
            ),
            target_slice=SegmentSlice(0, 1),
            target_provenances=missing_ancestor_prov,
        )
