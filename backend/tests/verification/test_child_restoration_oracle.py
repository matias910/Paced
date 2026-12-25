from dataclasses import FrozenInstanceError
from datetime import date
from itertools import pairwise
from uuid import UUID

import pytest

from verification.recurrence.child_restoration_oracle import (
    ChildRestorationTargetSlot,
    ChildScopedRestorationPreview,
    RemovedChildLiveSlot,
    SplitChildSide,
    preview_child_scoped_restoration,
)
from verification.recurrence.dormant_ancestry_oracle import MappingResolutionKind
from verification.recurrence.dormant_clipping_oracle import (
    DormantAncestrySplitPreview,
    SplitChildAncestryScope,
    preview_split_dormant_ancestry,
)
from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.segment_oracle import (
    Frequency,
    OccurrenceCoordinate,
    RecurrenceLineage,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
    resolve_occurrence_identity,
)
from verification.recurrence.structural_mapping_oracle import (
    preview_structural_date_mapping,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0x50000000_0000_4000_8000_000000000000 + n)


SEG_ROOT = _uuid(1)
SEG_EARLY = _uuid(2)
SEG_LATER = _uuid(3)
SEG_MIDDLE = _uuid(4)
SEG_TAIL = _uuid(5)
SEG_A = _uuid(10)
SEG_B = _uuid(20)
SEG_B_LEFT = _uuid(21)
SEG_B_RIGHT = _uuid(22)
SEG_C = _uuid(30)
SEG_C_ALT = _uuid(31)

MON_JAN_4 = date(2027, 1, 4)


def _assert_child_restoration_invariants(
    preview: ChildScopedRestorationPreview,
) -> None:
    selected = preview.selected_scope
    sibling = preview.sibling_scope

    if preview.selected_child == SplitChildSide.LEFT:
        assert selected == preview.split_preview.left
        assert sibling == preview.split_preview.right
    else:
        assert preview.selected_child == SplitChildSide.RIGHT
        assert selected == preview.split_preview.right
        assert sibling == preview.split_preview.left

    expected_target_indices = list(
        range(
            preview.target_slice.start_index,
            preview.target_slice.end_index_exclusive,
        )
    )
    assert [s.target_index for s in preview.target_slots] == expected_target_indices
    target_ids = {s.occurrence_id for s in preview.target_slots}
    assert len(target_ids) == len(preview.target_slots)

    # Strict sibling isolation: zero live or dormant sibling identities may appear in C
    assert target_ids.isdisjoint(sibling.owned_occurrence_ids)
    assert target_ids.isdisjoint(sibling.live_occurrence_ids)
    assert target_ids.isdisjoint(sibling.dormant_occurrence_ids)

    live_by_index = {slot.slot_index: slot for slot in selected.live_slots}
    dormant_by_a_index = {
        slot.ancestor_source_index: slot for slot in selected.dormant_slots
    }

    for slot in preview.target_slots:
        assert isinstance(slot, ChildRestorationTargetSlot)
        assert isinstance(slot.origin_coordinate, OccurrenceCoordinate)
        assert slot.origin_coordinate.segment_id == slot.origin_segment_id
        assert slot.origin_nominal_date == slot.nominal_date
        assert slot.occurrence_id == derive_occurrence_identity(
            slot.origin_segment_id, slot.origin_nominal_date
        )

        if slot.resolution == MappingResolutionKind.DIRECT:
            assert slot.is_direct is True
            assert slot.is_dormant_restored is False
            assert slot.is_new is False
            assert slot.is_preserved is True
            assert slot.child_slot_index is not None
            assert slot.child_slot_index in selected.slice
            live = live_by_index[slot.child_slot_index]
            assert slot.occurrence_id == live.occurrence_id
            assert slot.origin_segment_id == live.origin_segment_id
            assert slot.origin_nominal_date == live.origin_nominal_date
            assert slot.origin_coordinate == live.origin_coordinate
            assert slot.ancestor_source_index == live.ancestor_source_index
            if slot.ancestor_source_index is not None:
                assert slot.ancestor_source_index in selected.ancestor_slice
        elif slot.resolution == MappingResolutionKind.DORMANT:
            assert slot.is_direct is False
            assert slot.is_dormant_restored is True
            assert slot.is_new is False
            assert slot.is_preserved is True
            assert slot.child_slot_index is None
            assert slot.ancestor_source_index is not None
            assert slot.ancestor_source_index in selected.ancestor_slice
            dormant = dormant_by_a_index[slot.ancestor_source_index]
            assert slot.occurrence_id == dormant.occurrence_id
            assert slot.origin_segment_id == dormant.origin_segment_id
            assert slot.origin_nominal_date == dormant.origin_nominal_date
            assert slot.origin_coordinate == dormant.origin_coordinate
        else:
            assert slot.resolution == MappingResolutionKind.NEW
            assert slot.is_direct is False
            assert slot.is_dormant_restored is False
            assert slot.is_new is True
            assert slot.is_preserved is False
            assert slot.child_slot_index is None
            assert slot.ancestor_source_index is None
            assert slot.origin_segment_id == preview.target_segment_id
            assert slot.origin_coordinate == OccurrenceCoordinate(
                preview.target_segment_id, slot.target_index
            )

    # Partition completeness across direct, dormant, and new
    assert len(preview.direct_slots) + len(preview.dormant_restored_slots) + len(
        preview.new_slots
    ) == len(preview.target_slots)
    assert len(preview.preserved_slots) == (
        len(preview.direct_slots) + len(preview.dormant_restored_slots)
    )

    # Survivor ordering invariants
    direct_child_indices = [
        s.child_slot_index
        for s in preview.direct_slots
        if s.child_slot_index is not None
    ]
    assert len(direct_child_indices) == len(preview.direct_slots)
    assert all(a < b for a, b in pairwise(direct_child_indices))

    dormant_a_indices = [
        s.ancestor_source_index
        for s in preview.dormant_restored_slots
        if s.ancestor_source_index is not None
    ]
    assert len(dormant_a_indices) == len(preview.dormant_restored_slots)
    assert all(a < b for a, b in pairwise(dormant_a_indices))

    combined_a_indices = [
        s.ancestor_source_index
        for s in preview.target_slots
        if s.ancestor_source_index is not None
    ]
    assert all(a < b for a, b in pairwise(combined_a_indices))

    # Removed live occurrences complement direct child matches strictly within child
    removed_indices = [r.child_slot_index for r in preview.removed_child_slots]
    assert all(a < b for a, b in pairwise(removed_indices))
    assert set(direct_child_indices).isdisjoint(removed_indices)
    expected_child_indices = set(
        range(selected.slice.start_index, selected.slice.end_index_exclusive)
    )
    assert set(direct_child_indices) | set(removed_indices) == expected_child_indices

    for removed in preview.removed_child_slots:
        assert isinstance(removed, RemovedChildLiveSlot)
        live = live_by_index[removed.child_slot_index]
        assert removed.nominal_date == live.nominal_date
        assert removed.occurrence_id == live.occurrence_id
        assert removed.origin_segment_id == live.origin_segment_id
        assert removed.origin_nominal_date == live.origin_nominal_date
        assert removed.origin_coordinate == live.origin_coordinate
        assert removed.ancestor_source_index == live.ancestor_source_index


def test_essential_scenario_left_and_right_restoration_and_sibling_isolation() -> None:
    # A: Daily Mon Jan 4 .. Fri Jan 8 (A0=Mon, A1=Tue, A2=Wed, A3=Thu, A4=Fri)
    daily_5 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    seg_a = RecurrenceSegment(SEG_A, daily_5, SegmentSlice(0, 5))

    # B: Mon/Wed/Fri (B0=Mon[A0], B1=Wed[A2], B2=Fri[A4]); dormant: Tue(A1), Thu(A3)
    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )

    # Case 1: Split B at Wed (1), ancestor_split_index=2 -> Left: Tue, Right: Thu
    split_tue_left = preview_split_dormant_ancestry(
        seg_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_rule,
        intermediate_slice=SegmentSlice(0, 3),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=2,
    )

    # Restore LEFT child to Daily Mon..Fri: Mon=DIRECT, Tue=DORMANT, Wed/Thu/Fri=NEW
    left_res = preview_child_scoped_restoration(
        split_tue_left,
        selected_child=SplitChildSide.LEFT,
        target_segment_id=SEG_C,
        target_rule=daily_5,
        target_slice=SegmentSlice(0, 5),
    )
    _assert_child_restoration_invariants(left_res)
    assert [s.resolution for s in left_res.target_slots] == [
        MappingResolutionKind.DIRECT,
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
    ]
    assert left_res.target_slots[0].occurrence_id == resolve_occurrence_identity(
        seg_a, 0
    )
    assert left_res.target_slots[1].occurrence_id == resolve_occurrence_identity(
        seg_a, 1
    )
    # Wed(A2), Thu(A3), Fri(A4) belong to Right -> MUST be fresh SEG_C identities!
    for idx in (2, 3, 4):
        assert left_res.target_slots[idx].origin_segment_id == SEG_C
        assert left_res.target_slots[idx].occurrence_id != resolve_occurrence_identity(
            seg_a, idx
        )
    assert left_res.removed_child_slots == ()

    # Restore RIGHT to Daily Mon..Fri: Mon/Tue=NEW, Wed=DIRECT, Thu=DORMANT, Fri=DIRECT
    right_res = preview_child_scoped_restoration(
        split_tue_left,
        selected_child=SplitChildSide.RIGHT,
        target_segment_id=SEG_C_ALT,
        target_rule=daily_5,
        target_slice=SegmentSlice(0, 5),
    )
    _assert_child_restoration_invariants(right_res)
    assert [s.resolution for s in right_res.target_slots] == [
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
        MappingResolutionKind.DIRECT,
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.DIRECT,
    ]
    for idx in (0, 1):
        assert right_res.target_slots[idx].origin_segment_id == SEG_C_ALT
        assert right_res.target_slots[idx].occurrence_id != resolve_occurrence_identity(
            seg_a, idx
        )
    for idx in (2, 3, 4):
        assert right_res.target_slots[idx].origin_coordinate == OccurrenceCoordinate(
            SEG_A, idx
        )
        assert right_res.target_slots[idx].occurrence_id == resolve_occurrence_identity(
            seg_a, idx
        )
    assert right_res.removed_child_slots == ()

    # Case 2: Split B at Wed (1), ancestor_split_index=1 -> Right owns Tue(A1) & Thu(A3)
    split_tue_right = preview_split_dormant_ancestry(
        seg_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_rule,
        intermediate_slice=SegmentSlice(0, 3),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=1,
    )

    left_no_tue = preview_child_scoped_restoration(
        split_tue_right,
        selected_child=SplitChildSide.LEFT,
        target_segment_id=SEG_C,
        target_rule=daily_5,
        target_slice=SegmentSlice(0, 5),
    )
    _assert_child_restoration_invariants(left_no_tue)
    assert [s.resolution for s in left_no_tue.target_slots] == [
        MappingResolutionKind.DIRECT,
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
    ]

    right_with_tue = preview_child_scoped_restoration(
        split_tue_right,
        selected_child=SplitChildSide.RIGHT,
        target_segment_id=SEG_C_ALT,
        target_rule=daily_5,
        target_slice=SegmentSlice(0, 5),
    )
    _assert_child_restoration_invariants(right_with_tue)
    assert [s.resolution for s in right_with_tue.target_slots] == [
        MappingResolutionKind.NEW,
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.DIRECT,
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.DIRECT,
    ]
    assert [
        (s.target_index, s.ancestor_source_index)
        for s in right_with_tue.dormant_restored_slots
    ] == [(1, 1), (3, 3)]


def test_preserves_a_born_and_b_born_identities_and_reports_removed_child_slots() -> (
    None
):
    # A: Mon/Wed/Fri (Jan 4=A0, Jan 6=A1, Jan 8=A2)
    rule_a = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    seg_a = RecurrenceSegment(SEG_A, rule_a, SegmentSlice(0, 3))

    # B: Mon(A0), Tue(B1, B-born), Thu(B2, B-born), Fri(A2); dormant A1=Wed
    rule_b = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 1, 3, 4), max_occurrences=4
    )
    # Split B at 2: Left=[Mon(A0), Tue(B1)], Right=[Thu(B2), Fri(A2)]
    # ancestor_split_index=1: Left owns [0, 1), Right owns [1, 3) (dormant A1=Wed)
    split_preview = preview_split_dormant_ancestry(
        seg_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=rule_b,
        intermediate_slice=SegmentSlice(0, 4),
        intermediate_split_index=2,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=1,
    )

    # 1. Edit LEFT to Tue/Sat -> keeps B-born Tue, drops A-born Mon, creates new Sat
    tue_sat = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(1, 5), max_occurrences=2
    )
    left_edit = preview_child_scoped_restoration(
        split_preview,
        selected_child=SplitChildSide.LEFT,
        target_segment_id=SEG_C,
        target_rule=tue_sat,
        target_slice=SegmentSlice(0, 2),
    )
    _assert_child_restoration_invariants(left_edit)

    c0, c1 = left_edit.target_slots
    assert c0.resolution == MappingResolutionKind.DIRECT
    assert c0.child_slot_index == 1
    assert c0.ancestor_source_index is None
    assert c0.origin_segment_id == SEG_B
    assert c0.origin_coordinate == OccurrenceCoordinate(SEG_B, 1)
    assert c0.occurrence_id == derive_occurrence_identity(SEG_B, date(2027, 1, 5))

    assert c1.resolution == MappingResolutionKind.NEW
    assert c1.origin_segment_id == SEG_C
    assert c1.origin_coordinate == OccurrenceCoordinate(SEG_C, 1)

    # Removed live slot is ONLY Left's A-born Mon (never Right's Thu/Fri)
    assert len(left_edit.removed_child_slots) == 1
    rem_mon = left_edit.removed_child_slots[0]
    assert rem_mon.child_slot_index == 0
    assert rem_mon.nominal_date == date(2027, 1, 4)
    assert rem_mon.origin_segment_id == SEG_A
    assert rem_mon.origin_coordinate == OccurrenceCoordinate(SEG_A, 0)
    assert rem_mon.ancestor_source_index == 0
    assert rem_mon.occurrence_id == resolve_occurrence_identity(seg_a, 0)

    # 2. Edit RIGHT to Tue/Wed/Thu/Sun:
    # - Tue is Left's B-born live slot -> MUST be NEW (no B-born sibling leakage!)
    # - Wed is Right's dormant A1 -> DORMANT (birth SEG_A, 1)
    # - Thu is Right's B-born live slot -> DIRECT (birth SEG_B, 2)
    # - Sun is genuinely new -> NEW (birth SEG_C_ALT, 3)
    # - Removed child slot: Right's A-born Fri (child_slot_index=3, birth SEG_A, 2)
    tue_wed_thu_sun = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(1, 2, 3, 6), max_occurrences=4
    )
    right_edit = preview_child_scoped_restoration(
        split_preview,
        selected_child=SplitChildSide.RIGHT,
        target_segment_id=SEG_C_ALT,
        target_rule=tue_wed_thu_sun,
        target_slice=SegmentSlice(0, 4),
    )
    _assert_child_restoration_invariants(right_edit)
    assert [s.resolution for s in right_edit.target_slots] == [
        MappingResolutionKind.NEW,
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.DIRECT,
        MappingResolutionKind.NEW,
    ]
    # Tue (0) did NOT leak Left's SEG_B identity
    assert right_edit.target_slots[0].occurrence_id != derive_occurrence_identity(
        SEG_B, date(2027, 1, 5)
    )
    # Wed (1) restored A1
    assert right_edit.target_slots[1].origin_coordinate == OccurrenceCoordinate(
        SEG_A, 1
    )
    # Thu (2) preserved Right's B-born identity
    assert right_edit.target_slots[2].origin_coordinate == OccurrenceCoordinate(
        SEG_B, 2
    )
    assert right_edit.target_slots[2].ancestor_source_index is None
    # Removed child slot: Fri (A-born, child_slot_index=3)
    assert [
        (r.child_slot_index, r.origin_coordinate, r.ancestor_source_index)
        for r in right_edit.removed_child_slots
    ] == [(3, OccurrenceCoordinate(SEG_A, 2), 2)]

    # 3. Edit RIGHT to Wed/Fri (drops Right's B-born Thu, keeps A-born Fri, restores A1)
    wed_fri = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(2, 4), max_occurrences=2
    )
    right_drop_b_born = preview_child_scoped_restoration(
        split_preview,
        selected_child=SplitChildSide.RIGHT,
        target_segment_id=SEG_C_ALT,
        target_rule=wed_fri,
        target_slice=SegmentSlice(0, 2),
    )
    _assert_child_restoration_invariants(right_drop_b_born)
    assert [
        (r.child_slot_index, r.origin_coordinate, r.ancestor_source_index)
        for r in right_drop_b_born.removed_child_slots
    ] == [(2, OccurrenceCoordinate(SEG_B, 2), None)]


def test_preserves_copy_ancestry_birth_uuids_and_excludes_out_of_scope_ancestors() -> (
    None
):
    # Multi-level copy lineage:
    # Root [0, 8) (Jan 4 .. Jan 11)
    #   -> Early [0, 1), Later [1, 8)
    #   -> Middle [1, 7) (Jan 5 .. Jan 10), Tail [7, 8)
    daily_8 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=8)
    root = RecurrenceSegment(SEG_ROOT, daily_8, SegmentSlice(0, 8))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 1, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    lineage = lineage.split_segment(
        SEG_LATER, 7, earlier_segment_id=SEG_MIDDLE, later_segment_id=SEG_TAIL
    )
    seg_middle = lineage.descriptors[SEG_MIDDLE]

    # Edit sub-slice [2, 7) (Wed Jan 6 .. Sun Jan 10); indices 0, 1, 7 are out-of-scope!
    # B: Wed(A2), Fri(A4), Sun(A6); dormant: Thu(A3), Sat(A5)
    every_two_b = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 6), 2, max_occurrences=3
    )
    # Split B at 1 -> Left=[Wed(A2)], Right=[Fri(A4), Sun(A6)]
    # ancestor_split_index=4 -> Left=[2, 4) (dormant A3), Right=[4, 7) (dormant A5)
    split_preview = preview_split_dormant_ancestry(
        seg_middle,
        source_slice=SegmentSlice(2, 7),
        intermediate_segment_id=SEG_B,
        intermediate_rule=every_two_b,
        intermediate_slice=SegmentSlice(0, 3),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=4,
    )

    # Restore LEFT across full Daily Jan 4..Jan 11 [0, 8):
    # Only Wed(2)=DIRECT and Thu(3)=DORMANT preserve SEG_ROOT; 0, 1, 4, 5, 6, 7 are NEW!
    left_full = preview_child_scoped_restoration(
        split_preview,
        selected_child=SplitChildSide.LEFT,
        target_segment_id=SEG_C,
        target_rule=daily_8,
        target_slice=SegmentSlice(0, 8),
    )
    _assert_child_restoration_invariants(left_full)
    assert [s.target_index for s in left_full.direct_slots] == [2]
    assert [s.target_index for s in left_full.dormant_restored_slots] == [3]
    assert [s.target_index for s in left_full.new_slots] == [0, 1, 4, 5, 6, 7]
    for preserved_idx in (2, 3):
        slot = left_full.target_slots[preserved_idx]
        assert slot.origin_segment_id == SEG_ROOT
        assert slot.origin_coordinate == OccurrenceCoordinate(SEG_ROOT, preserved_idx)
        assert slot.occurrence_id == lineage.occurrence_identity_at(preserved_idx)
    for new_idx in (0, 1, 4, 5, 6, 7):
        assert left_full.target_slots[
            new_idx
        ].occurrence_id != lineage.occurrence_identity_at(new_idx)


def test_rejects_intermediate_non_birth_ancestor_uuid_reuse_in_multilevel_lineage() -> (
    None
):
    # Lineage: Root -> Later -> Middle (A) -> B -> (Left, Right) -> C
    # Later is neither the original birth segment (Root) nor the immediate source
    # (Middle), yet C MUST still reject reusing Later's retired descriptor UUID.
    daily_8 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=8)
    root = RecurrenceSegment(SEG_ROOT, daily_8, SegmentSlice(0, 8))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 1, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    lineage = lineage.split_segment(
        SEG_LATER, 7, earlier_segment_id=SEG_MIDDLE, later_segment_id=SEG_TAIL
    )
    seg_middle = lineage.descriptors[SEG_MIDDLE]

    every_two_b = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 6), 2, max_occurrences=3
    )
    split_preview = preview_split_dormant_ancestry(
        seg_middle,
        source_slice=SegmentSlice(2, 7),
        intermediate_segment_id=SEG_B,
        intermediate_rule=every_two_b,
        intermediate_slice=SegmentSlice(0, 3),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=4,
    )

    assert split_preview.source_ancestry_ids == frozenset(
        {SEG_ROOT, SEG_LATER, SEG_MIDDLE}
    )
    for child_side in (SplitChildSide.LEFT, SplitChildSide.RIGHT):
        for reused_id in (
            SEG_ROOT,
            SEG_LATER,
            SEG_MIDDLE,
            SEG_B,
            SEG_B_LEFT,
            SEG_B_RIGHT,
        ):
            with pytest.raises(ValueError, match="cannot reuse"):
                preview_child_scoped_restoration(
                    split_preview,
                    selected_child=child_side,
                    target_segment_id=reused_id,
                    target_rule=daily_8,
                    target_slice=SegmentSlice(0, 8),
                )


def test_nonzero_slice_indexes_for_a_b_child_and_target() -> None:
    # A owns [2, 10) (Jan 6..Jan 13), selected source_slice=[3, 9) (Jan 7..Jan 12)
    daily_12 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=12)
    seg_a = RecurrenceSegment(SEG_A, daily_12, SegmentSlice(2, 10))

    # B rule: every 2 days from Jan 5 (1=Jan 7[A3], 2=Jan 9[A5], 3=Jan 11[A7])
    # B nonzero slice [1, 4) split at 2 -> Left=[1, 2), Right=[2, 4)
    # ancestor_split_index=5 -> Left=[3, 5) (A4 dormant), Right=[5, 9) (A6, A8 dormant)
    every_two_b = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 5), 2, max_occurrences=5
    )
    split_preview = preview_split_dormant_ancestry(
        seg_a,
        source_slice=SegmentSlice(3, 9),
        intermediate_segment_id=SEG_B,
        intermediate_rule=every_two_b,
        intermediate_slice=SegmentSlice(1, 4),
        intermediate_split_index=2,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=5,
    )

    # Target C uses nonzero slice [2, 10) of daily_12 (Jan 6 .. Jan 13)
    left_res = preview_child_scoped_restoration(
        split_preview,
        selected_child=SplitChildSide.LEFT,
        target_segment_id=SEG_C,
        target_rule=daily_12,
        target_slice=SegmentSlice(2, 10),
    )
    _assert_child_restoration_invariants(left_res)
    assert [
        (s.target_index, s.child_slot_index, s.ancestor_source_index)
        for s in left_res.direct_slots
    ] == [(3, 1, 3)]
    assert [
        (s.target_index, s.ancestor_source_index)
        for s in left_res.dormant_restored_slots
    ] == [(4, 4)]
    assert [s.target_index for s in left_res.new_slots] == [2, 5, 6, 7, 8, 9]

    right_res = preview_child_scoped_restoration(
        split_preview,
        selected_child=SplitChildSide.RIGHT,
        target_segment_id=SEG_C_ALT,
        target_rule=daily_12,
        target_slice=SegmentSlice(2, 10),
    )
    _assert_child_restoration_invariants(right_res)
    assert [
        (s.target_index, s.child_slot_index, s.ancestor_source_index)
        for s in right_res.direct_slots
    ] == [(5, 2, 5), (7, 3, 7)]
    assert [
        (s.target_index, s.ancestor_source_index)
        for s in right_res.dormant_restored_slots
    ] == [(6, 6), (8, 8)]
    assert [s.target_index for s in right_res.new_slots] == [2, 3, 4, 9]


def test_monthly_clamping_and_leap_day_child_scoped_restoration() -> None:
    # 1. Monthly Jan 31 (interval 1 -> interval 2 -> split at Mar 31)
    # A: Jan 31(0), Feb 28(1), Mar 31(2), Apr 30(3), May 31(4), Jun 30(5)
    # B: Jan 31(A0), Mar 31(A2), May 31(A4); split at 1, ancestor_split=2
    # Left=[0, 2) owns Feb 28(A1); Right=[2, 6) owns Apr 30(A3), Jun 30(A5)
    monthly_1 = RecurrenceRule(
        Frequency.MONTHLY, date(2027, 1, 31), 1, max_occurrences=6
    )
    monthly_2 = RecurrenceRule(
        Frequency.MONTHLY, date(2027, 1, 31), 2, max_occurrences=3
    )
    seg_m = RecurrenceSegment(SEG_A, monthly_1, SegmentSlice(0, 6))
    split_m = preview_split_dormant_ancestry(
        seg_m,
        intermediate_segment_id=SEG_B,
        intermediate_rule=monthly_2,
        intermediate_slice=SegmentSlice(0, 3),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=2,
    )

    left_m = preview_child_scoped_restoration(
        split_m,
        selected_child=SplitChildSide.LEFT,
        target_segment_id=SEG_C,
        target_rule=monthly_1,
        target_slice=SegmentSlice(0, 6),
    )
    _assert_child_restoration_invariants(left_m)
    assert [s.nominal_date for s in left_m.direct_slots] == [date(2027, 1, 31)]
    assert [s.nominal_date for s in left_m.dormant_restored_slots] == [
        date(2027, 2, 28)
    ]
    assert [s.nominal_date for s in left_m.new_slots] == [
        date(2027, 3, 31),
        date(2027, 4, 30),
        date(2027, 5, 31),
        date(2027, 6, 30),
    ]

    right_m = preview_child_scoped_restoration(
        split_m,
        selected_child=SplitChildSide.RIGHT,
        target_segment_id=SEG_C_ALT,
        target_rule=monthly_1,
        target_slice=SegmentSlice(0, 6),
    )
    _assert_child_restoration_invariants(right_m)
    assert [s.nominal_date for s in right_m.direct_slots] == [
        date(2027, 3, 31),
        date(2027, 5, 31),
    ]
    assert [s.nominal_date for s in right_m.dormant_restored_slots] == [
        date(2027, 4, 30),
        date(2027, 6, 30),
    ]
    assert [s.nominal_date for s in right_m.new_slots] == [
        date(2027, 1, 31),
        date(2027, 2, 28),
    ]

    # 2. Leap-year Yearly Feb 29 (2028..2032 -> interval 2 -> split at 2030-02-28)
    yearly_1 = RecurrenceRule(Frequency.YEARLY, date(2028, 2, 29), 1, max_occurrences=5)
    yearly_2 = RecurrenceRule(Frequency.YEARLY, date(2028, 2, 29), 2, max_occurrences=3)
    seg_y = RecurrenceSegment(SEG_A, yearly_1, SegmentSlice(0, 5))
    split_y = preview_split_dormant_ancestry(
        seg_y,
        intermediate_segment_id=SEG_B,
        intermediate_rule=yearly_2,
        intermediate_slice=SegmentSlice(0, 3),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=1,  # Right owns 2029-02-28 (A1) & 2031-02-28 (A3)
    )
    right_y = preview_child_scoped_restoration(
        split_y,
        selected_child=SplitChildSide.RIGHT,
        target_segment_id=SEG_C,
        target_rule=yearly_1,
        target_slice=SegmentSlice(0, 5),
    )
    _assert_child_restoration_invariants(right_y)
    assert [s.nominal_date for s in right_y.dormant_restored_slots] == [
        date(2029, 2, 28),
        date(2031, 2, 28),
    ]
    assert [s.nominal_date for s in right_y.new_slots] == [date(2028, 2, 29)]


def test_rejects_invalid_inputs_corrupted_split_preview_and_uuid_reuse() -> None:
    daily_5 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    root = RecurrenceSegment(SEG_ROOT, daily_5, SegmentSlice(0, 5))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 0, later_segment_id=SEG_A
    )  # copy root -> A
    seg_a = lineage.descriptors[SEG_A]

    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    split_preview = preview_split_dormant_ancestry(
        seg_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_rule,
        intermediate_slice=SegmentSlice(0, 3),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=2,
    )

    # 1. Invalid split_preview type
    with pytest.raises(ValueError, match="DormantAncestrySplitPreview"):
        preview_child_scoped_restoration(
            "not-a-split-preview",  # type: ignore[arg-type]
            selected_child=SplitChildSide.LEFT,
            target_segment_id=SEG_C,
            target_rule=daily_5,
            target_slice=SegmentSlice(0, 5),
        )

    # 2. Invalid selected_child (must select exactly one complete child: left or right)
    for bad_child in (None, "", "both", "all", "center", 0, 1, True):
        with pytest.raises(ValueError, match="selected_child"):
            preview_child_scoped_restoration(
                split_preview,
                selected_child=bad_child,  # type: ignore[arg-type]
                target_segment_id=SEG_C,
                target_rule=daily_5,
                target_slice=SegmentSlice(0, 5),
            )

    # 3. Descriptor UUID reuse: SEG_ROOT, SEG_A, SEG_B, SEG_B_LEFT, SEG_B_RIGHT
    for reused_id in (SEG_ROOT, SEG_A, SEG_B, SEG_B_LEFT, SEG_B_RIGHT):
        with pytest.raises(ValueError, match="cannot reuse"):
            preview_child_scoped_restoration(
                split_preview,
                selected_child=SplitChildSide.LEFT,
                target_segment_id=reused_id,
                target_rule=daily_5,
                target_slice=SegmentSlice(0, 5),
            )

    # 4. Invalid target_segment_id, target_rule, target_slice, out-of-bounds slice
    with pytest.raises(ValueError, match="target_segment_id must be a UUID"):
        preview_child_scoped_restoration(
            split_preview,
            selected_child=SplitChildSide.LEFT,
            target_segment_id="not-a-uuid",  # type: ignore[arg-type]
            target_rule=daily_5,
            target_slice=SegmentSlice(0, 5),
        )

    with pytest.raises(ValueError, match="target_rule must be a RecurrenceRule"):
        preview_child_scoped_restoration(
            split_preview,
            selected_child=SplitChildSide.LEFT,
            target_segment_id=SEG_C,
            target_rule="not-a-rule",  # type: ignore[arg-type]
            target_slice=SegmentSlice(0, 5),
        )

    with pytest.raises(ValueError, match="target_slice must be a SegmentSlice"):
        preview_child_scoped_restoration(
            split_preview,
            selected_child=SplitChildSide.LEFT,
            target_segment_id=SEG_C,
            target_rule=daily_5,
            target_slice=(0, 5),  # type: ignore[arg-type]
        )

    with pytest.raises(ValueError, match="exceeds target_rule bounds"):
        preview_child_scoped_restoration(
            split_preview,
            selected_child=SplitChildSide.LEFT,
            target_segment_id=SEG_C,
            target_rule=daily_5,
            target_slice=SegmentSlice(0, 6),  # max_occurrences=5
        )

    # 5. Corrupted split_preview with incomplete child live slots is rejected
    incomplete_right = SplitChildAncestryScope(
        segment=split_preview.right.segment,
        ancestor_slice=split_preview.right.ancestor_slice,
        live_slots=split_preview.right.live_slots[:1],  # missing B2
        dormant_slots=split_preview.right.dormant_slots,
    )
    corrupted_incomplete = DormantAncestrySplitPreview(
        first_step=split_preview.first_step,
        intermediate_segment=split_preview.intermediate_segment,
        intermediate_split_index=split_preview.intermediate_split_index,
        ancestor_split_index=split_preview.ancestor_split_index,
        left=split_preview.left,
        right=incomplete_right,
        source_ancestry_ids=split_preview.source_ancestry_ids,
    )
    with pytest.raises(ValueError, match="complete child"):
        preview_child_scoped_restoration(
            corrupted_incomplete,
            selected_child=SplitChildSide.RIGHT,
            target_segment_id=SEG_C,
            target_rule=daily_5,
            target_slice=SegmentSlice(0, 5),
        )

    # 6. Corrupted split_preview with missing source_ancestry_ids is rejected
    corrupted_missing_ancestry = DormantAncestrySplitPreview(
        first_step=split_preview.first_step,
        intermediate_segment=split_preview.intermediate_segment,
        intermediate_split_index=split_preview.intermediate_split_index,
        ancestor_split_index=split_preview.ancestor_split_index,
        left=split_preview.left,
        right=split_preview.right,
    )
    with pytest.raises(ValueError, match="source_ancestry_ids"):
        preview_child_scoped_restoration(
            corrupted_missing_ancestry,
            selected_child=SplitChildSide.LEFT,
            target_segment_id=SEG_C,
            target_rule=daily_5,
            target_slice=SegmentSlice(0, 5),
        )

    # 7. Corrupted split_preview with explicit anchor in first_step is rejected
    anchored_first_step = preview_structural_date_mapping(
        seg_a,
        target_segment_id=SEG_B,
        target_rule=mwf_rule,
        target_slice=SegmentSlice(0, 3),
        explicit_anchor_source_index=0,
    )
    corrupted_anchored = DormantAncestrySplitPreview(
        first_step=anchored_first_step,
        intermediate_segment=split_preview.intermediate_segment,
        intermediate_split_index=split_preview.intermediate_split_index,
        ancestor_split_index=split_preview.ancestor_split_index,
        left=split_preview.left,
        right=split_preview.right,
        source_ancestry_ids=split_preview.source_ancestry_ids,
    )
    with pytest.raises(ValueError, match="Explicit anchor"):
        preview_child_scoped_restoration(
            corrupted_anchored,
            selected_child=SplitChildSide.LEFT,
            target_segment_id=SEG_C,
            target_rule=daily_5,
            target_slice=SegmentSlice(0, 5),
        )


def test_immutability_determinism_and_no_input_mutation() -> None:
    daily_5 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    seg_a = RecurrenceSegment(SEG_A, daily_5, SegmentSlice(0, 5))
    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    split_preview = preview_split_dormant_ancestry(
        seg_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_rule,
        intermediate_slice=SegmentSlice(0, 3),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=2,
    )
    target_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(1, 3, 5), max_occurrences=3
    )

    first = preview_child_scoped_restoration(
        split_preview,
        selected_child=SplitChildSide.LEFT,
        target_segment_id=SEG_C,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 3),
    )
    second = preview_child_scoped_restoration(
        split_preview,
        selected_child="left",  # type: ignore[arg-type]
        target_segment_id=SEG_C,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 3),
    )

    _assert_child_restoration_invariants(first)
    assert first == second
    assert isinstance(first.target_slots, tuple)
    assert isinstance(first.removed_child_slots, tuple)

    with pytest.raises(FrozenInstanceError):
        first.target_slots = ()  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.target_slots[0].target_index = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.removed_child_slots[0].child_slot_index = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.split_preview.ancestor_split_index = 99  # type: ignore[misc]


def test_property_sweep_child_scoped_restoration_and_sibling_isolation() -> None:
    configs = [
        (
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=8),
            SegmentSlice(0, 8),
            SegmentSlice(1, 7),
        ),
        (
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=4),
            SegmentSlice(0, 4),
            SegmentSlice(0, 4),
        ),
        (
            RecurrenceRule(
                Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=4
            ),
            SegmentSlice(0, 4),
            SegmentSlice(1, 4),
        ),
        (
            RecurrenceRule(
                Frequency.WEEKLY,
                date(2027, 1, 5),
                1,
                weekdays=(1, 3, 5),
                max_occurrences=4,
            ),
            SegmentSlice(0, 4),
            SegmentSlice(0, 4),
        ),
        (
            RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 1, max_occurrences=5),
            SegmentSlice(0, 5),
            SegmentSlice(0, 5),
        ),
    ]

    checked_cases = 0
    for rule_a, full_a, sub_a in configs:
        seg_a = RecurrenceSegment(SEG_A, rule_a, full_a)
        for rule_b, full_b, _ in configs:
            for selected_a in (None, sub_a):
                first = preview_structural_date_mapping(
                    seg_a,
                    target_segment_id=SEG_B,
                    target_rule=rule_b,
                    target_slice=full_b,
                    source_slice=selected_a,
                )
                a_lo = first.source_slice.start_index
                a_hi = first.source_slice.end_index_exclusive

                for split_b in range(
                    full_b.start_index + 1, full_b.end_index_exclusive
                ):
                    left_a_survivors = [
                        s.source_index
                        for s in first.target_slots
                        if s.target_index < split_b and s.source_index is not None
                    ]
                    right_a_survivors = [
                        s.source_index
                        for s in first.target_slots
                        if s.target_index >= split_b and s.source_index is not None
                    ]
                    valid_lo = (
                        max(max(left_a_survivors) + 1, a_lo + 1)
                        if left_a_survivors
                        else a_lo + 1
                    )
                    valid_hi = (
                        min(min(right_a_survivors), a_hi - 1)
                        if right_a_survivors
                        else a_hi - 1
                    )
                    if valid_lo > valid_hi:
                        continue

                    # Check both extremes of valid explicit boundaries
                    boundaries = (
                        (valid_lo,) if valid_lo == valid_hi else (valid_lo, valid_hi)
                    )
                    for ancestor_split in boundaries:
                        split_preview = preview_split_dormant_ancestry(
                            seg_a,
                            source_slice=selected_a,
                            intermediate_segment_id=SEG_B,
                            intermediate_rule=rule_b,
                            intermediate_slice=full_b,
                            intermediate_split_index=split_b,
                            left_segment_id=SEG_B_LEFT,
                            right_segment_id=SEG_B_RIGHT,
                            ancestor_split_index=ancestor_split,
                        )
                        for rule_c, full_c, _ in configs:
                            for child_side in (
                                SplitChildSide.LEFT,
                                SplitChildSide.RIGHT,
                            ):
                                preview = preview_child_scoped_restoration(
                                    split_preview,
                                    selected_child=child_side,
                                    target_segment_id=SEG_C,
                                    target_rule=rule_c,
                                    target_slice=full_c,
                                )
                                _assert_child_restoration_invariants(preview)
                                checked_cases += 1

    assert checked_cases > 500
