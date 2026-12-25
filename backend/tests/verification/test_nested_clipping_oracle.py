from dataclasses import FrozenInstanceError
from datetime import date
from itertools import pairwise
from uuid import UUID

import pytest

from verification.recurrence.child_restoration_oracle import SplitChildSide
from verification.recurrence.dormant_ancestry_oracle import MappingResolutionKind
from verification.recurrence.dormant_clipping_oracle import (
    DormantAncestrySplitPreview,
    preview_split_dormant_ancestry,
)
from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.nested_clipping_oracle import (
    NestedChildRestorationPreview,
    NestedDormantAncestrySplitPreview,
    preview_nested_child_restoration,
    preview_nested_split_dormant_ancestry,
)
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
    return UUID(int=0x60000000_0000_4000_8000_000000000000 + n)


SEG_ROOT = _uuid(1)
SEG_EARLY = _uuid(2)
SEG_LATER = _uuid(3)
SEG_MIDDLE = _uuid(4)
SEG_TAIL = _uuid(5)
SEG_A = _uuid(10)
SEG_B = _uuid(20)
SEG_B_LEFT = _uuid(21)
SEG_B_RIGHT = _uuid(22)
SEG_NESTED_LEFT = _uuid(23)
SEG_NESTED_RIGHT = _uuid(24)
SEG_C = _uuid(30)
SEG_C_ALT = _uuid(31)

MON_JAN_4 = date(2027, 1, 4)


def _assert_nested_split_invariants(
    nested: NestedDormantAncestrySplitPreview,
) -> None:
    first_split = nested.first_split
    first_step = first_split.first_step

    if nested.selected_parent == SplitChildSide.LEFT:
        assert nested.parent_scope == first_split.left
        assert nested.unchanged_sibling == first_split.right
        assert nested.active_scopes == (
            nested.nested_left,
            nested.nested_right,
            nested.unchanged_sibling,
        )
    else:
        assert nested.selected_parent == SplitChildSide.RIGHT
        assert nested.parent_scope == first_split.right
        assert nested.unchanged_sibling == first_split.left
        assert nested.active_scopes == (
            nested.unchanged_sibling,
            nested.nested_left,
            nested.nested_right,
        )

    assert nested.descendants == (nested.nested_left, nested.nested_right)

    # Exact 2-level copy-source chain: B -> parent -> descendant
    assert nested.nested_left.segment.source is not None
    assert nested.nested_right.segment.source is not None
    assert (
        nested.nested_left.segment.source.source_segment == nested.parent_scope.segment
    )
    assert (
        nested.nested_right.segment.source.source_segment == nested.parent_scope.segment
    )
    assert nested.parent_scope.segment.source is not None
    assert (
        nested.parent_scope.segment.source.source_segment
        == first_split.intermediate_segment
    )

    # Complete, nonempty, contiguous B-slice partition across all 3 active scopes
    scopes = nested.active_scopes
    assert scopes[0].slice.start_index == first_step.target_slice.start_index
    assert scopes[-1].slice.end_index_exclusive == (
        first_step.target_slice.end_index_exclusive
    )
    for prev_scope, next_scope in pairwise(scopes):
        assert not prev_scope.slice.overlaps(next_scope.slice)
        assert prev_scope.slice.end_index_exclusive == next_scope.slice.start_index

    # Complete, nonempty, contiguous A-ancestry partition across all 3 active scopes
    assert scopes[0].ancestor_slice.start_index == first_step.source_slice.start_index
    assert scopes[-1].ancestor_slice.end_index_exclusive == (
        first_step.source_slice.end_index_exclusive
    )
    for prev_scope, next_scope in pairwise(scopes):
        assert not prev_scope.ancestor_slice.overlaps(next_scope.ancestor_slice)
        assert (
            prev_scope.ancestor_slice.end_index_exclusive
            == next_scope.ancestor_slice.start_index
        )

    # Descendant ancestry slices strictly narrow parent's ancestry slice
    pa_lo = nested.parent_scope.ancestor_slice.start_index
    pa_hi = nested.parent_scope.ancestor_slice.end_index_exclusive
    assert pa_lo < nested.nested_ancestor_split_index < pa_hi
    assert nested.nested_left.ancestor_slice == SegmentSlice(
        pa_lo, nested.nested_ancestor_split_index
    )
    assert nested.nested_right.ancestor_slice == SegmentSlice(
        nested.nested_ancestor_split_index, pa_hi
    )

    # Live slots partition first_step.target_slots with zero loss or duplication
    all_live_indices = [slot.slot_index for s in scopes for slot in s.live_slots]
    assert all_live_indices == [slot.target_index for slot in first_step.target_slots]

    # Dormant slots partition first_step.removed_source_slots with zero loss/duplication
    all_dormant_indices = [
        slot.ancestor_source_index for s in scopes for slot in s.dormant_slots
    ]
    assert all_dormant_indices == [
        slot.source_index for slot in first_step.removed_source_slots
    ]

    # Parent live and dormant slots partition cleanly across nested_left + nested_right
    assert nested.nested_left.live_slots + nested.nested_right.live_slots == (
        nested.parent_scope.live_slots
    )
    assert nested.nested_left.dormant_slots + nested.nested_right.dormant_slots == (
        nested.parent_scope.dormant_slots
    )

    # Pairwise disjointness across all 3 active scopes
    for i, scope_i in enumerate(scopes):
        for slot in scope_i.live_slots:
            if slot.ancestor_source_index is not None:
                assert scope_i.owns_ancestor_index(slot.ancestor_source_index)
        for dormant in scope_i.dormant_slots:
            assert scope_i.owns_ancestor_index(dormant.ancestor_source_index)
        for j, scope_j in enumerate(scopes):
            if i != j:
                assert scope_i.owned_occurrence_ids.isdisjoint(
                    scope_j.owned_occurrence_ids
                )

    # Historical descriptor IDs contain all lineage + split descriptors
    assert first_split.source_ancestry_ids.issubset(nested.historical_descriptor_ids)
    for expected_id in (
        first_step.source_segment_id,
        first_split.intermediate_segment.segment_id,
        first_split.left.segment_id,
        first_split.right.segment_id,
        nested.nested_left.segment_id,
        nested.nested_right.segment_id,
    ):
        assert expected_id in nested.historical_descriptor_ids


def _assert_nested_restoration_invariants(
    preview: NestedChildRestorationPreview,
) -> None:
    _assert_nested_split_invariants(preview.nested_split)

    if preview.selected_descendant == SplitChildSide.LEFT:
        assert preview.selected_scope == preview.nested_split.nested_left
        assert preview.nested_sibling_scope == preview.nested_split.nested_right
    else:
        assert preview.selected_descendant == SplitChildSide.RIGHT
        assert preview.selected_scope == preview.nested_split.nested_right
        assert preview.nested_sibling_scope == preview.nested_split.nested_left

    assert preview.first_level_sibling_scope == preview.nested_split.unchanged_sibling

    expected_target_indices = list(
        range(
            preview.target_slice.start_index,
            preview.target_slice.end_index_exclusive,
        )
    )
    assert [s.target_index for s in preview.target_slots] == expected_target_indices
    target_ids = {s.occurrence_id for s in preview.target_slots}
    assert len(target_ids) == len(preview.target_slots)

    # Complete isolation from BOTH first-level sibling AND nested sibling
    assert target_ids.isdisjoint(preview.first_level_sibling_scope.owned_occurrence_ids)
    assert target_ids.isdisjoint(preview.nested_sibling_scope.owned_occurrence_ids)

    # Strict survivor ordering on direct child indices and combined A-lineage indices
    direct_indices = [
        s.child_slot_index
        for s in preview.direct_slots
        if s.child_slot_index is not None
    ]
    assert all(a < b for a, b in pairwise(direct_indices))
    combined_a = [
        s.ancestor_source_index
        for s in preview.target_slots
        if s.ancestor_source_index is not None
    ]
    assert all(a < b for a, b in pairwise(combined_a))
    for a_idx in combined_a:
        assert preview.selected_scope.owns_ancestor_index(a_idx)

    # Removed child slots strictly complement direct matches within selected descendant
    removed_indices = [r.child_slot_index for r in preview.removed_child_slots]
    assert all(a < b for a, b in pairwise(removed_indices))
    assert set(direct_indices).isdisjoint(removed_indices)
    expected_desc_indices = set(
        range(
            preview.selected_scope.slice.start_index,
            preview.selected_scope.slice.end_index_exclusive,
        )
    )
    assert set(direct_indices) | set(removed_indices) == expected_desc_indices

    # Birth coordinates and UUID formula preserved on every slot
    for slot in preview.target_slots:
        assert slot.origin_coordinate.segment_id == slot.origin_segment_id
        assert slot.origin_nominal_date == slot.nominal_date
        assert slot.occurrence_id == derive_occurrence_identity(
            slot.origin_segment_id, slot.origin_nominal_date
        )


def test_right_parent_nested_split_and_both_descendant_restorations() -> None:
    # A: Daily Mon Jan 4 .. Sun Jan 10 (A0..A6)
    daily_7 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=7)
    seg_a = RecurrenceSegment(SEG_A, daily_7, SegmentSlice(0, 7))

    # B: Every 2 days -> B0=Mon(A0), B1=Wed(A2), B2=Fri(A4), B3=Sun(A6)
    # Dormant in A: Tue(A1), Thu(A3), Sat(A5)
    every_two_b = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=4)

    # First split at B1 (Wed): Left=[0, 1) (Mon[A0], dormant Tue[A1]),
    # Right=[1, 4) (Wed[A2], Fri[A4], Sun[A6], dormant Thu[A3], Sat[A5])
    first_split = preview_split_dormant_ancestry(
        seg_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=every_two_b,
        intermediate_slice=SegmentSlice(0, 4),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=2,
    )

    # Nested split of RIGHT at B2 (Fri), nested_ancestor_split_index=4:
    # - unchanged_sibling = Left ([0, 1), ancestry [0, 2), dormant Tue[A1])
    # - nested_left = [1, 2) (Wed[A2], ancestry [2, 4), dormant Thu[A3])
    # - nested_right = [2, 4) (Fri[A4], Sun[A6], ancestry [4, 7), dormant Sat[A5])
    nested_thu_left = preview_nested_split_dormant_ancestry(
        first_split,
        selected_parent=SplitChildSide.RIGHT,
        nested_split_index=2,
        nested_left_segment_id=SEG_NESTED_LEFT,
        nested_right_segment_id=SEG_NESTED_RIGHT,
        nested_ancestor_split_index=4,
    )
    _assert_nested_split_invariants(nested_thu_left)
    assert nested_thu_left.unchanged_sibling == first_split.left

    # 1. Restore RIGHT -> LEFT (nested_left) back to Daily Mon..Sun [0, 7)
    res_rl = preview_nested_child_restoration(
        nested_thu_left,
        selected_descendant=SplitChildSide.LEFT,
        target_segment_id=SEG_C,
        target_rule=daily_7,
        target_slice=SegmentSlice(0, 7),
    )
    _assert_nested_restoration_invariants(res_rl)
    # Only Wed(2)=DIRECT and Thu(3)=DORMANT restore A identities!
    # Mon(0), Tue(1) [first-level sibling] and Fri(4), Sat(5), Sun(6) [nested sibling]
    # MUST all become NEW SEG_C identities!
    assert [s.resolution for s in res_rl.target_slots] == [
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
        MappingResolutionKind.DIRECT,
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
    ]
    assert res_rl.target_slots[2].occurrence_id == resolve_occurrence_identity(seg_a, 2)
    assert res_rl.target_slots[3].occurrence_id == resolve_occurrence_identity(seg_a, 3)
    for isolated_idx in (0, 1, 4, 5, 6):
        assert res_rl.target_slots[isolated_idx].origin_segment_id == SEG_C
        assert res_rl.target_slots[
            isolated_idx
        ].occurrence_id != resolve_occurrence_identity(seg_a, isolated_idx)
    assert res_rl.removed_child_slots == ()

    # 2. Restore RIGHT -> RIGHT (nested_right) back to Daily Mon..Sun [0, 7)
    res_rr = preview_nested_child_restoration(
        nested_thu_left,
        selected_descendant=SplitChildSide.RIGHT,
        target_segment_id=SEG_C_ALT,
        target_rule=daily_7,
        target_slice=SegmentSlice(0, 7),
    )
    _assert_nested_restoration_invariants(res_rr)
    assert [s.resolution for s in res_rr.target_slots] == [
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
        MappingResolutionKind.DIRECT,
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.DIRECT,
    ]
    for idx in (4, 5, 6):
        assert res_rr.target_slots[idx].occurrence_id == resolve_occurrence_identity(
            seg_a, idx
        )

    # 3. Alternative explicit boundary nested_ancestor_split_index=3 moves Thu(A3) to
    # nested_right: nested_left gets [2, 3) (no dormant), nested_right gets [3, 7)
    nested_thu_right = preview_nested_split_dormant_ancestry(
        first_split,
        selected_parent=SplitChildSide.RIGHT,
        nested_split_index=2,
        nested_left_segment_id=SEG_NESTED_LEFT,
        nested_right_segment_id=SEG_NESTED_RIGHT,
        nested_ancestor_split_index=3,
    )
    _assert_nested_split_invariants(nested_thu_right)
    res_rr_with_thu = preview_nested_child_restoration(
        nested_thu_right,
        selected_descendant=SplitChildSide.RIGHT,
        target_segment_id=SEG_C,
        target_rule=daily_7,
        target_slice=SegmentSlice(0, 7),
    )
    _assert_nested_restoration_invariants(res_rr_with_thu)
    assert [
        s.ancestor_source_index for s in res_rr_with_thu.dormant_restored_slots
    ] == [
        3,
        5,
    ]


def test_left_parent_nested_split_and_both_descendant_restorations() -> None:
    # A: Daily Mon Jan 4 .. Sun Jan 10 (A0..A6)
    daily_7 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=7)
    seg_a = RecurrenceSegment(SEG_A, daily_7, SegmentSlice(0, 7))

    # B: Every 2 days -> B0=Mon(A0), B1=Wed(A2), B2=Fri(A4), B3=Sun(A6)
    every_two_b = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=4)

    # First split at B3 (Sun): Left=[0, 3) (Mon, Wed, Fri; ancestry [0, 6)),
    # Right=[3, 4) (Sun; ancestry [6, 7))
    first_split = preview_split_dormant_ancestry(
        seg_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=every_two_b,
        intermediate_slice=SegmentSlice(0, 4),
        intermediate_split_index=3,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=6,
    )

    # Nested split of LEFT at B1 (Wed), nested_ancestor_split_index=2:
    # - nested_left = [0, 1) (Mon[A0], ancestry [0, 2), dormant Tue[A1])
    # - nested_right = [1, 3) (Wed[A2], Fri[A4], ancestry [2, 6), Thu[A3], Sat[A5])
    # - unchanged_sibling = Right ([3, 4), Sun[A6], ancestry [6, 7))
    nested = preview_nested_split_dormant_ancestry(
        first_split,
        selected_parent=SplitChildSide.LEFT,
        nested_split_index=1,
        nested_left_segment_id=SEG_NESTED_LEFT,
        nested_right_segment_id=SEG_NESTED_RIGHT,
        nested_ancestor_split_index=2,
    )
    _assert_nested_split_invariants(nested)
    assert nested.unchanged_sibling == first_split.right

    # 1. Restore LEFT -> LEFT (nested_left): Mon=DIRECT, Tue=DORMANT, Wed..Sun=NEW
    res_ll = preview_nested_child_restoration(
        nested,
        selected_descendant=SplitChildSide.LEFT,
        target_segment_id=SEG_C,
        target_rule=daily_7,
        target_slice=SegmentSlice(0, 7),
    )
    _assert_nested_restoration_invariants(res_ll)
    assert [s.resolution for s in res_ll.target_slots] == [
        MappingResolutionKind.DIRECT,
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
    ]

    # 2. Restore LEFT -> RIGHT (nested_right): Wed/Fri=DIRECT, Thu/Sat=DORMANT;
    # Mon/Tue (nested sibling) & Sun (first-level sibling) = NEW!
    res_lr = preview_nested_child_restoration(
        nested,
        selected_descendant=SplitChildSide.RIGHT,
        target_segment_id=SEG_C_ALT,
        target_rule=daily_7,
        target_slice=SegmentSlice(0, 7),
    )
    _assert_nested_restoration_invariants(res_lr)
    assert [s.resolution for s in res_lr.target_slots] == [
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
        MappingResolutionKind.DIRECT,
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.DIRECT,
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.NEW,
    ]
    # Also verify removed child slots when C drops Fri(B2) from nested_right
    wed_thu_only = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 6), 1, max_occurrences=2
    )
    res_lr_drop = preview_nested_child_restoration(
        nested,
        selected_descendant=SplitChildSide.RIGHT,
        target_segment_id=SEG_C_ALT,
        target_rule=wed_thu_only,
        target_slice=SegmentSlice(0, 2),
    )
    _assert_nested_restoration_invariants(res_lr_drop)
    assert [
        (r.child_slot_index, r.origin_coordinate, r.ancestor_source_index)
        for r in res_lr_drop.removed_child_slots
    ] == [(2, OccurrenceCoordinate(SEG_A, 4), 4)]


def test_preserves_b_born_identities_across_two_splits_and_reports_removals() -> None:
    # A: Mon/Wed/Fri/Sun (every 2 days from Jan 4: A0=Jan 4..A3=Jan 10)
    rule_a = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=4)
    seg_a = RecurrenceSegment(SEG_A, rule_a, SegmentSlice(0, 4))

    # B: Daily Jan 4..Jan 9 except Wed Jan 6 (Mon/Tue/Thu/Fri/Sat = 5 slots):
    # B0=Mon(A0), B1=Tue(B-born), B2=Thu(B-born), B3=Fri(A2), B4=Sat(B-born)
    # Dormant A: A1=Wed Jan 6, A3=Sun Jan 10
    rule_b = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 1, 3, 4, 5), max_occurrences=5
    )

    # First split at B1: Left=[Mon(A0)], Right=[Tue(B1), Thu(B2), Fri(A2), Sat(B4)]
    # ancestor_split=1 -> Left=[0, 1), Right=[1, 4) (dormant A1=Wed, A3=Sun)
    first_split = preview_split_dormant_ancestry(
        seg_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=rule_b,
        intermediate_slice=SegmentSlice(0, 5),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=1,
    )

    # Nested split of Right at B3 (Fri):
    # nested_left=[Tue(B1), Thu(B2)] (B-born only), nested_right=[Fri(A2), Sat(B4)]
    # nested_ancestor_split=2 -> nested_left=[1, 2) (dormant A1=Wed),
    # nested_right=[2, 4) (dormant A3=Sun)
    nested = preview_nested_split_dormant_ancestry(
        first_split,
        selected_parent=SplitChildSide.RIGHT,
        nested_split_index=3,
        nested_left_segment_id=SEG_NESTED_LEFT,
        nested_right_segment_id=SEG_NESTED_RIGHT,
        nested_ancestor_split_index=2,
    )
    _assert_nested_split_invariants(nested)

    # Restore nested_left to Tue/Wed/Sat:
    # Tue -> DIRECT B-born (SEG_B, 1), Wed -> DORMANT (SEG_A, 1),
    # Sat -> NEW (belongs to nested_right B-born -> isolated!),
    # Removed child slot: Thu (B-born SEG_B, 2)
    tue_wed_sat = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(1, 2, 5), max_occurrences=3
    )
    res_nl = preview_nested_child_restoration(
        nested,
        selected_descendant=SplitChildSide.LEFT,
        target_segment_id=SEG_C,
        target_rule=tue_wed_sat,
        target_slice=SegmentSlice(0, 3),
    )
    _assert_nested_restoration_invariants(res_nl)
    c0, c1, c2 = res_nl.target_slots
    assert c0.resolution == MappingResolutionKind.DIRECT
    assert c0.origin_segment_id == SEG_B
    assert c0.origin_coordinate == OccurrenceCoordinate(SEG_B, 1)
    assert c0.ancestor_source_index is None

    assert c1.resolution == MappingResolutionKind.DORMANT
    assert c1.origin_segment_id == SEG_A
    assert c1.origin_coordinate == OccurrenceCoordinate(SEG_A, 1)

    assert c2.resolution == MappingResolutionKind.NEW
    assert c2.origin_segment_id == SEG_C
    assert c2.occurrence_id != derive_occurrence_identity(SEG_B, date(2027, 1, 9))

    assert [
        (r.child_slot_index, r.origin_coordinate, r.ancestor_source_index)
        for r in res_nl.removed_child_slots
    ] == [(2, OccurrenceCoordinate(SEG_B, 2), None)]


def test_nonzero_slice_indexes_across_a_b_nested_splits_and_target() -> None:
    # A owns [1, 11) (Jan 5..Jan 14), selected source_slice=[2, 10) (Jan 6..Jan 13)
    daily_12 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=12)
    seg_a = RecurrenceSegment(SEG_A, daily_12, SegmentSlice(1, 11))

    # B rule: every 2 days from Jan 4 (0=Jan 4, 1=Jan 6[A2], 2=Jan 8[A4],
    # 3=Jan 10[A6], 4=Jan 12[A8], 5=Jan 14)
    # B nonzero slice [1, 5) -> B1=A2, B2=A4, B3=A6, B4=A8
    # Dormant in A [2, 10): A3=Jan 7, A5=Jan 9, A7=Jan 11, A9=Jan 13
    every_two_b = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=6)

    # First split B [1, 5) at 2 -> Left=[1, 2) (B1=A2), Right=[2, 5) (B2..B4)
    # ancestor_split=4 -> Left=[2, 4) (dormant A3), Right=[4, 10) (dormant A5, A7, A9)
    first_split = preview_split_dormant_ancestry(
        seg_a,
        source_slice=SegmentSlice(2, 10),
        intermediate_segment_id=SEG_B,
        intermediate_rule=every_two_b,
        intermediate_slice=SegmentSlice(1, 5),
        intermediate_split_index=2,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=4,
    )

    # Nested split Right [2, 5) at 3 -> nested_left=[2, 3) (B2=A4),
    # nested_right=[3, 5) (B3=A6, B4=A8)
    # nested_ancestor_split=6 -> nested_left=[4, 6) (A5), nested_right=[6, 10) (A7, A9)
    nested = preview_nested_split_dormant_ancestry(
        first_split,
        selected_parent=SplitChildSide.RIGHT,
        nested_split_index=3,
        nested_left_segment_id=SEG_NESTED_LEFT,
        nested_right_segment_id=SEG_NESTED_RIGHT,
        nested_ancestor_split_index=6,
    )
    _assert_nested_split_invariants(nested)

    # Restore nested_right against nonzero target_slice [2, 10) of daily_12
    res_nr = preview_nested_child_restoration(
        nested,
        selected_descendant=SplitChildSide.RIGHT,
        target_segment_id=SEG_C,
        target_rule=daily_12,
        target_slice=SegmentSlice(2, 10),
    )
    _assert_nested_restoration_invariants(res_nr)
    assert [
        (s.target_index, s.child_slot_index, s.ancestor_source_index)
        for s in res_nr.direct_slots
    ] == [(6, 3, 6), (8, 4, 8)]
    assert [
        (s.target_index, s.ancestor_source_index) for s in res_nr.dormant_restored_slots
    ] == [(7, 7), (9, 9)]
    assert [s.target_index for s in res_nr.new_slots] == [2, 3, 4, 5]


def test_historical_descriptor_uuid_reuse_rejected_across_multilevel_lineage() -> None:
    # Multilevel lineage:
    # Root [0, 9) -> Later [1, 9) -> Middle (A) [1, 8)
    #   -> B [0, 4) -> (B_LEFT, B_RIGHT) -> (NESTED_LEFT, NESTED_RIGHT) -> C
    daily_9 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=9)
    root = RecurrenceSegment(SEG_ROOT, daily_9, SegmentSlice(0, 9))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 1, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    lineage = lineage.split_segment(
        SEG_LATER, 8, earlier_segment_id=SEG_MIDDLE, later_segment_id=SEG_TAIL
    )
    seg_middle = lineage.descriptors[SEG_MIDDLE]

    every_two_b = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 5), 2, max_occurrences=4
    )
    first_split = preview_split_dormant_ancestry(
        seg_middle,
        intermediate_segment_id=SEG_B,
        intermediate_rule=every_two_b,
        intermediate_slice=SegmentSlice(0, 4),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=3,
    )

    # 1. Nested split rejects reusing ANY historical UUID from Root..B_RIGHT
    first_level_uuids = (
        SEG_ROOT,
        SEG_LATER,
        SEG_MIDDLE,
        SEG_B,
        SEG_B_LEFT,
        SEG_B_RIGHT,
    )
    for reused_id in first_level_uuids:
        with pytest.raises(ValueError, match="cannot reuse"):
            preview_nested_split_dormant_ancestry(
                first_split,
                selected_parent=SplitChildSide.RIGHT,
                nested_split_index=2,
                nested_left_segment_id=reused_id,
                nested_right_segment_id=SEG_NESTED_RIGHT,
                nested_ancestor_split_index=5,
            )
        with pytest.raises(ValueError, match="cannot reuse"):
            preview_nested_split_dormant_ancestry(
                first_split,
                selected_parent=SplitChildSide.RIGHT,
                nested_split_index=2,
                nested_left_segment_id=SEG_NESTED_LEFT,
                nested_right_segment_id=reused_id,
                nested_ancestor_split_index=5,
            )

    nested = preview_nested_split_dormant_ancestry(
        first_split,
        selected_parent=SplitChildSide.RIGHT,
        nested_split_index=2,
        nested_left_segment_id=SEG_NESTED_LEFT,
        nested_right_segment_id=SEG_NESTED_RIGHT,
        nested_ancestor_split_index=5,
    )
    _assert_nested_split_invariants(nested)

    # 2. Target C rejects ALL 8 historical UUIDs (including intermediate non-birth
    # SEG_LATER, retired parent SEG_B_RIGHT, unchanged sibling SEG_B_LEFT, and both
    # nested descendants!)
    all_historical_uuids = (
        SEG_ROOT,
        SEG_LATER,
        SEG_MIDDLE,
        SEG_B,
        SEG_B_LEFT,
        SEG_B_RIGHT,
        SEG_NESTED_LEFT,
        SEG_NESTED_RIGHT,
    )
    assert nested.historical_descriptor_ids == frozenset(all_historical_uuids)
    for descendant_side in (SplitChildSide.LEFT, SplitChildSide.RIGHT):
        for reused_id in all_historical_uuids:
            with pytest.raises(ValueError, match="cannot reuse"):
                preview_nested_child_restoration(
                    nested,
                    selected_descendant=descendant_side,
                    target_segment_id=reused_id,
                    target_rule=daily_9,
                    target_slice=SegmentSlice(0, 9),
                )

    # Valid C succeeds and preserves SEG_ROOT birth identities for selected descendant
    valid_c = preview_nested_child_restoration(
        nested,
        selected_descendant=SplitChildSide.LEFT,
        target_segment_id=SEG_C,
        target_rule=daily_9,
        target_slice=SegmentSlice(0, 9),
    )
    _assert_nested_restoration_invariants(valid_c)
    for slot in valid_c.preserved_slots:
        assert slot.origin_segment_id == SEG_ROOT
        assert slot.ancestor_source_index is not None
        assert slot.occurrence_id == lineage.occurrence_identity_at(
            slot.ancestor_source_index
        )


def test_rejects_invalid_and_contradictory_nested_boundaries_and_inputs() -> None:
    daily_7 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=7)
    seg_a = RecurrenceSegment(SEG_A, daily_7, SegmentSlice(0, 7))
    every_two_b = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=4)

    # First split: Left=[0, 1) (A0; anc [0, 2)), Right=[1, 4) (A2, A4, A6; anc [2, 7))
    first_split = preview_split_dormant_ancestry(
        seg_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=every_two_b,
        intermediate_slice=SegmentSlice(0, 4),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=2,
    )

    # 1. Invalid first_split and selected_parent
    with pytest.raises(ValueError, match="DormantAncestrySplitPreview"):
        preview_nested_split_dormant_ancestry(
            "not-a-split",  # type: ignore[arg-type]
            selected_parent=SplitChildSide.RIGHT,
            nested_split_index=2,
            nested_left_segment_id=SEG_NESTED_LEFT,
            nested_right_segment_id=SEG_NESTED_RIGHT,
            nested_ancestor_split_index=4,
        )

    for bad_parent in (None, "both", "", 0, True):
        with pytest.raises(ValueError, match="selected_parent"):
            preview_nested_split_dormant_ancestry(
                first_split,
                selected_parent=bad_parent,  # type: ignore[arg-type]
                nested_split_index=2,
                nested_left_segment_id=SEG_NESTED_LEFT,
                nested_right_segment_id=SEG_NESTED_RIGHT,
                nested_ancestor_split_index=4,
            )

    # 2. Cannot split a 1-slot parent (Left=[0, 1)) into two nonempty descendants
    with pytest.raises(ValueError, match="two nonempty, contiguous descendant slices"):
        preview_nested_split_dormant_ancestry(
            first_split,
            selected_parent=SplitChildSide.LEFT,
            nested_split_index=0,
            nested_left_segment_id=SEG_NESTED_LEFT,
            nested_right_segment_id=SEG_NESTED_RIGHT,
            nested_ancestor_split_index=1,
        )

    # 3. Invalid nested_split_index for Right=[1, 4)
    for bad_split in (0, 1, 4, 5, True, False, "2", None):
        with pytest.raises(ValueError):
            preview_nested_split_dormant_ancestry(
                first_split,
                selected_parent=SplitChildSide.RIGHT,
                nested_split_index=bad_split,  # type: ignore[arg-type]
                nested_left_segment_id=SEG_NESTED_LEFT,
                nested_right_segment_id=SEG_NESTED_RIGHT,
                nested_ancestor_split_index=4,
            )

    # 4. Missing or non-int nested_ancestor_split_index
    with pytest.raises(ValueError, match="Explicit nested_ancestor_split_index"):
        preview_nested_split_dormant_ancestry(
            first_split,
            selected_parent=SplitChildSide.RIGHT,
            nested_split_index=2,
            nested_left_segment_id=SEG_NESTED_LEFT,
            nested_right_segment_id=SEG_NESTED_RIGHT,
        )

    for bad_a_split in (True, False, 3.5, "4", date(2027, 1, 7)):
        with pytest.raises(
            ValueError, match="nested_ancestor_split_index must be an integer"
        ):
            preview_nested_split_dormant_ancestry(
                first_split,
                selected_parent=SplitChildSide.RIGHT,
                nested_split_index=2,
                nested_left_segment_id=SEG_NESTED_LEFT,
                nested_right_segment_id=SEG_NESTED_RIGHT,
                nested_ancestor_split_index=bad_a_split,  # type: ignore[arg-type]
            )

    # 5. Endpoint and out-of-parent-scope boundaries (Right's ancestry is [2, 7)):
    # Includes 0, 1 (unchanged Left), 2 (left endpoint), 7 (right endpoint)
    for out_of_parent_ancestry in (-1, 0, 1, 2, 7, 8):
        with pytest.raises(
            ValueError, match="two nonempty, contiguous descendant ancestry windows"
        ):
            preview_nested_split_dormant_ancestry(
                first_split,
                selected_parent=SplitChildSide.RIGHT,
                nested_split_index=2,
                nested_left_segment_id=SEG_NESTED_LEFT,
                nested_right_segment_id=SEG_NESTED_RIGHT,
                nested_ancestor_split_index=out_of_parent_ancestry,
            )

    # 6. Contradictory interior nested_ancestor_split_index:
    # Split Right at 2 -> nested_left has A2, nested_right has A4 & A6.
    # Interior boundaries 5, 6 contradict nested_right (A4 < 5).
    for contradictory_right in (5, 6):
        with pytest.raises(
            ValueError, match="Contradictory nested_ancestor_split_index: right"
        ):
            preview_nested_split_dormant_ancestry(
                first_split,
                selected_parent=SplitChildSide.RIGHT,
                nested_split_index=2,
                nested_left_segment_id=SEG_NESTED_LEFT,
                nested_right_segment_id=SEG_NESTED_RIGHT,
                nested_ancestor_split_index=contradictory_right,
            )

    # Split Right at 3 -> nested_left has A2 & A4, nested_right has A6.
    # Interior boundaries 3, 4 contradict nested_left (A4 >= 4).
    for contradictory_left in (3, 4):
        with pytest.raises(
            ValueError, match="Contradictory nested_ancestor_split_index: left"
        ):
            preview_nested_split_dormant_ancestry(
                first_split,
                selected_parent=SplitChildSide.RIGHT,
                nested_split_index=3,
                nested_left_segment_id=SEG_NESTED_LEFT,
                nested_right_segment_id=SEG_NESTED_RIGHT,
                nested_ancestor_split_index=contradictory_left,
            )

    # 7. Duplicate or non-UUID descendant IDs
    with pytest.raises(ValueError, match="must be distinct"):
        preview_nested_split_dormant_ancestry(
            first_split,
            selected_parent=SplitChildSide.RIGHT,
            nested_split_index=2,
            nested_left_segment_id=SEG_NESTED_LEFT,
            nested_right_segment_id=SEG_NESTED_LEFT,
            nested_ancestor_split_index=4,
        )

    with pytest.raises(ValueError, match="nested_left_segment_id must be a UUID"):
        preview_nested_split_dormant_ancestry(
            first_split,
            selected_parent=SplitChildSide.RIGHT,
            nested_split_index=2,
            nested_left_segment_id="not-a-uuid",  # type: ignore[arg-type]
            nested_right_segment_id=SEG_NESTED_RIGHT,
            nested_ancestor_split_index=4,
        )

    # 8. Invalid inputs to preview_nested_child_restoration
    valid_nested = preview_nested_split_dormant_ancestry(
        first_split,
        selected_parent=SplitChildSide.RIGHT,
        nested_split_index=2,
        nested_left_segment_id=SEG_NESTED_LEFT,
        nested_right_segment_id=SEG_NESTED_RIGHT,
        nested_ancestor_split_index=4,
    )
    with pytest.raises(ValueError, match="NestedDormantAncestrySplitPreview"):
        preview_nested_child_restoration(
            "not-a-nested-split",  # type: ignore[arg-type]
            selected_descendant=SplitChildSide.LEFT,
            target_segment_id=SEG_C,
            target_rule=daily_7,
            target_slice=SegmentSlice(0, 7),
        )
    for bad_desc in (None, "both", "parent", 1, True):
        with pytest.raises(ValueError, match="selected_descendant"):
            preview_nested_child_restoration(
                valid_nested,
                selected_descendant=bad_desc,  # type: ignore[arg-type]
                target_segment_id=SEG_C,
                target_rule=daily_7,
                target_slice=SegmentSlice(0, 7),
            )

    # Corrupted nested_split missing historical_descriptor_ids is rejected
    corrupted_ids = NestedDormantAncestrySplitPreview(
        first_split=valid_nested.first_split,
        selected_parent=valid_nested.selected_parent,
        parent_scope=valid_nested.parent_scope,
        unchanged_sibling=valid_nested.unchanged_sibling,
        nested_split_index=valid_nested.nested_split_index,
        nested_ancestor_split_index=valid_nested.nested_ancestor_split_index,
        nested_left=valid_nested.nested_left,
        nested_right=valid_nested.nested_right,
        historical_descriptor_ids=frozenset(),
    )
    with pytest.raises(ValueError, match="historical_descriptor_ids"):
        preview_nested_child_restoration(
            corrupted_ids,
            selected_descendant=SplitChildSide.LEFT,
            target_segment_id=SEG_C,
            target_rule=daily_7,
            target_slice=SegmentSlice(0, 7),
        )

    # Corrupted first_split with explicit anchor is rejected
    anchored_step = preview_structural_date_mapping(
        seg_a,
        target_segment_id=SEG_B,
        target_rule=every_two_b,
        target_slice=SegmentSlice(0, 4),
        explicit_anchor_source_index=0,
    )
    corrupted_first = DormantAncestrySplitPreview(
        first_step=anchored_step,
        intermediate_segment=first_split.intermediate_segment,
        intermediate_split_index=first_split.intermediate_split_index,
        ancestor_split_index=first_split.ancestor_split_index,
        left=first_split.left,
        right=first_split.right,
        source_ancestry_ids=first_split.source_ancestry_ids,
    )
    with pytest.raises(ValueError, match="Explicit anchor"):
        preview_nested_split_dormant_ancestry(
            corrupted_first,
            selected_parent=SplitChildSide.RIGHT,
            nested_split_index=2,
            nested_left_segment_id=SEG_NESTED_LEFT,
            nested_right_segment_id=SEG_NESTED_RIGHT,
            nested_ancestor_split_index=4,
        )


def test_immutability_determinism_and_no_input_mutation() -> None:
    daily_7 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=7)
    seg_a = RecurrenceSegment(SEG_A, daily_7, SegmentSlice(0, 7))
    every_two_b = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=4)
    first_split = preview_split_dormant_ancestry(
        seg_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=every_two_b,
        intermediate_slice=SegmentSlice(0, 4),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=2,
    )

    nested_1 = preview_nested_split_dormant_ancestry(
        first_split,
        selected_parent=SplitChildSide.RIGHT,
        nested_split_index=2,
        nested_left_segment_id=SEG_NESTED_LEFT,
        nested_right_segment_id=SEG_NESTED_RIGHT,
        nested_ancestor_split_index=4,
    )
    nested_2 = preview_nested_split_dormant_ancestry(
        first_split,
        selected_parent="right",  # type: ignore[arg-type]
        nested_split_index=2,
        nested_left_segment_id=SEG_NESTED_LEFT,
        nested_right_segment_id=SEG_NESTED_RIGHT,
        nested_ancestor_split_index=4,
    )
    assert nested_1 == nested_2

    drop_rule = RecurrenceRule(Frequency.DAILY, date(2027, 1, 7), 1, max_occurrences=2)
    rest_1 = preview_nested_child_restoration(
        nested_1,
        selected_descendant=SplitChildSide.LEFT,
        target_segment_id=SEG_C,
        target_rule=drop_rule,
        target_slice=SegmentSlice(0, 2),
    )
    rest_2 = preview_nested_child_restoration(
        nested_2,
        selected_descendant="left",  # type: ignore[arg-type]
        target_segment_id=SEG_C,
        target_rule=drop_rule,
        target_slice=SegmentSlice(0, 2),
    )
    assert rest_1 == rest_2

    with pytest.raises(FrozenInstanceError):
        nested_1.nested_ancestor_split_index = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        nested_1.unchanged_sibling.dormant_slots = ()  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        rest_1.target_slots = ()  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        rest_1.target_slots[0].target_index = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        rest_1.removed_child_slots[0].child_slot_index = 99  # type: ignore[misc]


def test_property_sweep_nested_splits_boundaries_and_restorations() -> None:
    configs = [
        (
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=9),
            SegmentSlice(0, 9),
            SegmentSlice(1, 9),
        ),
        (
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=5),
            SegmentSlice(0, 5),
            SegmentSlice(0, 5),
        ),
        (
            RecurrenceRule(
                Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=5
            ),
            SegmentSlice(0, 5),
            SegmentSlice(0, 5),
        ),
        (
            RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 1, max_occurrences=7),
            SegmentSlice(0, 7),
            SegmentSlice(0, 7),
        ),
    ]

    checked_splits = 0
    checked_restorations = 0

    for rule_a, full_a, sub_a in configs:
        seg_a = RecurrenceSegment(SEG_A, rule_a, full_a)
        for rule_b, full_b, _ in configs:
            if len(full_b) < 3:
                continue
            for selected_a in (None, sub_a) if sub_a != full_a else (None,):
                first_step = preview_structural_date_mapping(
                    seg_a,
                    target_segment_id=SEG_B,
                    target_rule=rule_b,
                    target_slice=full_b,
                    source_slice=selected_a,
                )
                a_lo = first_step.source_slice.start_index
                a_hi = first_step.source_slice.end_index_exclusive

                for split_b in range(
                    full_b.start_index + 1, full_b.end_index_exclusive
                ):
                    left_surv = [
                        s.source_index
                        for s in first_step.target_slots
                        if s.target_index < split_b and s.source_index is not None
                    ]
                    right_surv = [
                        s.source_index
                        for s in first_step.target_slots
                        if s.target_index >= split_b and s.source_index is not None
                    ]
                    v_lo = max(max(left_surv) + 1, a_lo + 1) if left_surv else a_lo + 1
                    v_hi = min(min(right_surv), a_hi - 1) if right_surv else a_hi - 1
                    if v_lo > v_hi:
                        continue

                    first_split = preview_split_dormant_ancestry(
                        seg_a,
                        source_slice=selected_a,
                        intermediate_segment_id=SEG_B,
                        intermediate_rule=rule_b,
                        intermediate_slice=full_b,
                        intermediate_split_index=split_b,
                        left_segment_id=SEG_B_LEFT,
                        right_segment_id=SEG_B_RIGHT,
                        ancestor_split_index=(v_lo + v_hi) // 2,
                    )

                    for parent_side in (SplitChildSide.LEFT, SplitChildSide.RIGHT):
                        parent = (
                            first_split.left
                            if parent_side == SplitChildSide.LEFT
                            else first_split.right
                        )
                        if len(parent.slice) < 2:
                            continue
                        pa_lo = parent.ancestor_slice.start_index
                        pa_hi = parent.ancestor_slice.end_index_exclusive

                        for nested_b in range(
                            parent.slice.start_index + 1,
                            parent.slice.end_index_exclusive,
                        ):
                            nl_surv = [
                                s.ancestor_source_index
                                for s in parent.live_slots
                                if s.slot_index < nested_b
                                and s.ancestor_source_index is not None
                            ]
                            nr_surv = [
                                s.ancestor_source_index
                                for s in parent.live_slots
                                if s.slot_index >= nested_b
                                and s.ancestor_source_index is not None
                            ]
                            nv_lo = (
                                max(max(nl_surv) + 1, pa_lo + 1)
                                if nl_surv
                                else pa_lo + 1
                            )
                            nv_hi = (
                                min(min(nr_surv), pa_hi - 1) if nr_surv else pa_hi - 1
                            )

                            # Exact soundness & completeness over [pa_lo - 1, pa_hi + 1]
                            for cand_a in range(pa_lo - 1, pa_hi + 2):
                                if nv_lo <= cand_a <= nv_hi:
                                    nested = preview_nested_split_dormant_ancestry(
                                        first_split,
                                        selected_parent=parent_side,
                                        nested_split_index=nested_b,
                                        nested_left_segment_id=SEG_NESTED_LEFT,
                                        nested_right_segment_id=SEG_NESTED_RIGHT,
                                        nested_ancestor_split_index=cand_a,
                                    )
                                    _assert_nested_split_invariants(nested)
                                    checked_splits += 1

                                    if cand_a == nv_lo:
                                        for desc_side in (
                                            SplitChildSide.LEFT,
                                            SplitChildSide.RIGHT,
                                        ):
                                            rest = preview_nested_child_restoration(
                                                nested,
                                                selected_descendant=desc_side,
                                                target_segment_id=SEG_C,
                                                target_rule=rule_a,
                                                target_slice=full_a,
                                            )
                                            _assert_nested_restoration_invariants(rest)
                                            checked_restorations += 1
                                else:
                                    with pytest.raises(ValueError):
                                        preview_nested_split_dormant_ancestry(
                                            first_split,
                                            selected_parent=parent_side,
                                            nested_split_index=nested_b,
                                            nested_left_segment_id=SEG_NESTED_LEFT,
                                            nested_right_segment_id=SEG_NESTED_RIGHT,
                                            nested_ancestor_split_index=cand_a,
                                        )

    assert checked_splits > 150
    assert checked_restorations > 150
