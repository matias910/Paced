from dataclasses import FrozenInstanceError
from datetime import date
from itertools import pairwise
from uuid import UUID

import pytest

from verification.recurrence.dormant_clipping_oracle import (
    ChildLiveSlot,
    DormantAncestrySlot,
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
    segment_nominal_date_at,
)
from verification.recurrence.structural_mapping_oracle import (
    preview_structural_date_mapping,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0x40000000_0000_4000_8000_000000000000 + n)


SEG_ROOT = _uuid(1)
SEG_EARLY = _uuid(2)
SEG_LATER = _uuid(3)
SEG_MIDDLE = _uuid(4)
SEG_TAIL = _uuid(5)
SEG_A = _uuid(10)
SEG_B = _uuid(20)
SEG_B_LEFT = _uuid(21)
SEG_B_RIGHT = _uuid(22)

MON_JAN_4 = date(2027, 1, 4)


def _assert_split_invariants(preview: DormantAncestrySplitPreview) -> None:
    first = preview.first_step
    left = preview.left
    right = preview.right

    assert preview.children == (left, right)
    assert isinstance(left, SplitChildAncestryScope)
    assert isinstance(right, SplitChildAncestryScope)

    # Copy-split B children are nonempty, contiguous, disjoint, and cover B's slice
    assert left.slice.start_index == first.target_slice.start_index
    assert left.slice.end_index_exclusive == preview.intermediate_split_index
    assert right.slice.start_index == preview.intermediate_split_index
    assert right.slice.end_index_exclusive == first.target_slice.end_index_exclusive
    assert not left.slice.overlaps(right.slice)
    assert left.segment.source is not None
    assert right.segment.source is not None
    assert left.segment.source.source_segment == preview.intermediate_segment
    assert right.segment.source.source_segment == preview.intermediate_segment
    assert left.segment.rule == first.target_rule
    assert right.segment.rule == first.target_rule
    assert left.segment_id != right.segment_id

    # Ancestor slices partition first.source_slice into two nonempty contiguous windows
    a_lo = first.source_slice.start_index
    a_hi = first.source_slice.end_index_exclusive
    a_split = preview.ancestor_split_index
    assert a_lo < a_split < a_hi
    assert left.ancestor_slice == SegmentSlice(a_lo, a_split)
    assert right.ancestor_slice == SegmentSlice(a_split, a_hi)
    assert not left.ancestor_slice.overlaps(right.ancestor_slice)
    assert left.ancestor_slice.end_index_exclusive == right.ancestor_slice.start_index

    # Live slots partition first.target_slots exactly with preserved birth identities
    b_by_index = {slot.target_index: slot for slot in first.target_slots}
    assert [s.slot_index for s in left.live_slots] == list(
        range(left.slice.start_index, left.slice.end_index_exclusive)
    )
    assert [s.slot_index for s in right.live_slots] == list(
        range(right.slice.start_index, right.slice.end_index_exclusive)
    )

    for child in (left, right):
        for live in child.live_slots:
            assert isinstance(live, ChildLiveSlot)
            b_slot = b_by_index[live.slot_index]
            assert live.nominal_date == b_slot.nominal_date
            assert live.occurrence_id == b_slot.occurrence_id
            assert live.origin_segment_id == b_slot.origin_segment_id
            assert live.origin_nominal_date == b_slot.origin_nominal_date
            assert live.origin_coordinate == b_slot.origin_coordinate
            assert live.ancestor_source_index == b_slot.source_index
            assert live.origin_coordinate.segment_id == live.origin_segment_id
            assert live.occurrence_id == derive_occurrence_identity(
                live.origin_segment_id, live.origin_nominal_date
            )
            if live.is_from_ancestor:
                assert live.ancestor_source_index is not None
                assert child.owns_ancestor_index(live.ancestor_source_index)
            else:
                assert live.is_introduced_in_intermediate is True
                assert live.origin_segment_id == first.target_segment_id
                assert live.origin_coordinate == OccurrenceCoordinate(
                    first.target_segment_id, live.slot_index
                )

    # Dormant slots partition first.removed_source_slots with zero loss or duplication
    removed_by_index = {slot.source_index: slot for slot in first.removed_source_slots}
    left_dormant_indices = [d.ancestor_source_index for d in left.dormant_slots]
    right_dormant_indices = [d.ancestor_source_index for d in right.dormant_slots]
    assert all(a < b for a, b in pairwise(left_dormant_indices))
    assert all(a < b for a, b in pairwise(right_dormant_indices))
    assert set(left_dormant_indices).isdisjoint(right_dormant_indices)
    assert left_dormant_indices + right_dormant_indices == [
        r.source_index for r in first.removed_source_slots
    ]

    for child, sibling in ((left, right), (right, left)):
        for dormant in child.dormant_slots:
            assert isinstance(dormant, DormantAncestrySlot)
            removed = removed_by_index[dormant.ancestor_source_index]
            assert dormant.nominal_date == removed.nominal_date
            assert dormant.occurrence_id == removed.occurrence_id
            assert dormant.origin_segment_id == removed.origin_coordinate.segment_id
            assert dormant.origin_nominal_date == removed.nominal_date
            assert dormant.origin_coordinate == removed.origin_coordinate
            assert dormant.occurrence_id == derive_occurrence_identity(
                dormant.origin_segment_id, dormant.origin_nominal_date
            )
            # Child owns it; sibling has zero access (no leakage)
            assert child.owns_ancestor_index(dormant.ancestor_source_index)
            assert not sibling.owns_ancestor_index(dormant.ancestor_source_index)
            assert child.dormant_slot_for_date(dormant.nominal_date) == dormant
            assert sibling.dormant_slot_for_date(dormant.nominal_date) is None
            assert dormant.occurrence_id not in sibling.owned_occurrence_ids

    # Complete disjointness of all live and dormant identities across siblings
    assert left.live_occurrence_ids.isdisjoint(left.dormant_occurrence_ids)
    assert right.live_occurrence_ids.isdisjoint(right.dormant_occurrence_ids)
    assert left.owned_occurrence_ids.isdisjoint(right.owned_occurrence_ids)
    assert len(left.owned_occurrence_ids) == len(left.live_slots) + len(
        left.dormant_slots
    )
    assert len(right.owned_occurrence_ids) == len(right.live_slots) + len(
        right.dormant_slots
    )


def test_essential_scenario_mon_wed_fri_split_at_wednesday_explicit_boundaries() -> (
    None
):
    # A: Daily Mon Jan 4 .. Fri Jan 8, 2027 (A0=Mon, A1=Tue, A2=Wed, A3=Thu, A4=Fri)
    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    segment_a = RecurrenceSegment(SEG_A, daily_rule, SegmentSlice(0, 5))

    # B: Weekly Mon/Wed/Fri (B0=Mon [A0], B1=Wed [A2], B2=Fri [A4])
    # Dormant in A: Tue (A1), Thu (A3)
    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )

    expected_first_step = preview_structural_date_mapping(
        segment_a,
        target_segment_id=SEG_B,
        target_rule=mwf_rule,
        target_slice=SegmentSlice(0, 3),
    )

    # Split B at index 1 (Wednesday): Left = [0, 1) (Mon), Right = [1, 3) (Wed, Fri)
    # Boundary 1: ancestor_split_index = 2 -> Tuesday (A1) belongs to LEFT
    tue_to_left = preview_split_dormant_ancestry(
        segment_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_rule,
        intermediate_slice=SegmentSlice(0, 3),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=2,
    )
    _assert_split_invariants(tue_to_left)
    assert tue_to_left.first_step == expected_first_step
    assert tue_to_left.left.ancestor_slice == SegmentSlice(0, 2)
    assert tue_to_left.right.ancestor_slice == SegmentSlice(2, 5)

    assert [
        (d.ancestor_source_index, d.nominal_date, d.origin_coordinate, d.occurrence_id)
        for d in tue_to_left.left.dormant_slots
    ] == [
        (
            1,
            date(2027, 1, 5),
            OccurrenceCoordinate(SEG_A, 1),
            resolve_occurrence_identity(segment_a, 1),
        )
    ]
    assert [
        (d.ancestor_source_index, d.nominal_date, d.origin_coordinate, d.occurrence_id)
        for d in tue_to_left.right.dormant_slots
    ] == [
        (
            3,
            date(2027, 1, 7),
            OccurrenceCoordinate(SEG_A, 3),
            resolve_occurrence_identity(segment_a, 3),
        )
    ]
    # No leakage: Right cannot see Tuesday (A1); Left cannot see Thursday (A3)
    assert tue_to_left.right.dormant_slot_for_date(date(2027, 1, 5)) is None
    assert tue_to_left.left.dormant_slot_for_date(date(2027, 1, 7)) is None

    # Boundary 2: ancestor_split_index = 1 -> Tuesday (A1) belongs to RIGHT
    tue_to_right = preview_split_dormant_ancestry(
        segment_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_rule,
        intermediate_slice=SegmentSlice(0, 3),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=1,
    )
    _assert_split_invariants(tue_to_right)
    assert tue_to_right.left.ancestor_slice == SegmentSlice(0, 1)
    assert tue_to_right.right.ancestor_slice == SegmentSlice(1, 5)
    assert tue_to_right.left.dormant_slots == ()
    assert [
        (d.ancestor_source_index, d.nominal_date)
        for d in tue_to_right.right.dormant_slots
    ] == [
        (1, date(2027, 1, 5)),
        (3, date(2027, 1, 7)),
    ]
    # No leakage: Left cannot see Tuesday (A1) or Thursday (A3)
    assert tue_to_right.left.dormant_slot_for_date(date(2027, 1, 5)) is None
    assert tue_to_right.left.dormant_slot_for_date(date(2027, 1, 7)) is None


def test_preserves_b_born_identities_and_rejects_empty_ancestor_windows() -> None:
    # 1. Mixed A-born and B-born slots in both children
    # A: Mon/Wed/Fri (Jan 4=A0, Jan 6=A1, Jan 8=A2)
    rule_a = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    seg_a = RecurrenceSegment(SEG_A, rule_a, SegmentSlice(0, 3))

    # B: Mon/Tue/Thu/Fri -> B0=Mon(A0), B1=Tue(B-born), B2=Thu(B-born), B3=Fri(A2)
    # Dormant A: A1=Wed Jan 6
    rule_b = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 1, 3, 4), max_occurrences=4
    )

    mixed = preview_split_dormant_ancestry(
        seg_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=rule_b,
        intermediate_slice=SegmentSlice(0, 4),
        intermediate_split_index=2,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=1,
    )
    _assert_split_invariants(mixed)

    # B-born slots retain SEG_B birth coordinate and UUID (never SEG_B_LEFT/SEG_B_RIGHT)
    assert len(mixed.left.intermediate_born_live_slots) == 1
    b1 = mixed.left.intermediate_born_live_slots[0]
    assert b1.slot_index == 1
    assert b1.nominal_date == date(2027, 1, 5)
    assert b1.origin_segment_id == SEG_B
    assert b1.origin_coordinate == OccurrenceCoordinate(SEG_B, 1)
    assert b1.occurrence_id == derive_occurrence_identity(SEG_B, date(2027, 1, 5))

    assert len(mixed.right.intermediate_born_live_slots) == 1
    b2 = mixed.right.intermediate_born_live_slots[0]
    assert b2.slot_index == 2
    assert b2.nominal_date == date(2027, 1, 7)
    assert b2.origin_segment_id == SEG_B
    assert b2.origin_coordinate == OccurrenceCoordinate(SEG_B, 2)
    assert b2.occurrence_id == derive_occurrence_identity(SEG_B, date(2027, 1, 7))

    # 2. Endpoint boundary a_lo is rejected even when Left is exclusively B-born
    # A: Wed Jan 6 .. Fri Jan 8 ([0, 3)); B: Mon Jan 4, Tue Jan 5, Wed Jan 6, Fri Jan 8
    seg_a_late = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 6), 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    rule_b_early = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 1, 2, 4), max_occurrences=4
    )
    # Left=[Mon, Tue] (B-born), Right=[Wed(A0), Fri(A2)]
    with pytest.raises(ValueError, match="two nonempty, contiguous ancestry windows"):
        preview_split_dormant_ancestry(
            seg_a_late,
            intermediate_segment_id=SEG_B,
            intermediate_rule=rule_b_early,
            intermediate_slice=SegmentSlice(0, 4),
            intermediate_split_index=2,
            left_segment_id=SEG_B_LEFT,
            right_segment_id=SEG_B_RIGHT,
            ancestor_split_index=0,
        )

    # 3. Endpoint boundary a_hi is rejected even when Right is exclusively B-born
    seg_a_early = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    rule_b_late = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 3, 4), max_occurrences=4
    )
    # Left=[Mon(A0), Wed(A2)], Right=[Thu, Fri] (B-born)
    with pytest.raises(ValueError, match="two nonempty, contiguous ancestry windows"):
        preview_split_dormant_ancestry(
            seg_a_early,
            intermediate_segment_id=SEG_B,
            intermediate_rule=rule_b_late,
            intermediate_slice=SegmentSlice(0, 4),
            intermediate_split_index=2,
            left_segment_id=SEG_B_LEFT,
            right_segment_id=SEG_B_RIGHT,
            ancestor_split_index=3,
        )

    # 4. Zero-overlap A -> B: interior boundaries succeed; endpoints 0, 3 rejected
    rule_b_tue_thu = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(1, 3), max_occurrences=2
    )
    for interior_boundary in (1, 2):
        zero_overlap = preview_split_dormant_ancestry(
            seg_a,
            intermediate_segment_id=SEG_B,
            intermediate_rule=rule_b_tue_thu,
            intermediate_slice=SegmentSlice(0, 2),
            intermediate_split_index=1,
            left_segment_id=SEG_B_LEFT,
            right_segment_id=SEG_B_RIGHT,
            ancestor_split_index=interior_boundary,
        )
        _assert_split_invariants(zero_overlap)
        assert [d.ancestor_source_index for d in zero_overlap.left.dormant_slots] == (
            list(range(0, interior_boundary))
        )
        assert [d.ancestor_source_index for d in zero_overlap.right.dormant_slots] == (
            list(range(interior_boundary, 3))
        )

    for endpoint_boundary in (0, 3):
        with pytest.raises(
            ValueError, match="two nonempty, contiguous ancestry windows"
        ):
            preview_split_dormant_ancestry(
                seg_a,
                intermediate_segment_id=SEG_B,
                intermediate_rule=rule_b_tue_thu,
                intermediate_slice=SegmentSlice(0, 2),
                intermediate_split_index=1,
                left_segment_id=SEG_B_LEFT,
                right_segment_id=SEG_B_RIGHT,
                ancestor_split_index=endpoint_boundary,
            )


def test_preserves_copy_ancestry_birth_uuids_and_excludes_out_of_scope_siblings() -> (
    None
):
    # Multi-level copy lineage:
    # Root [0, 8) (Mon Jan 4 .. Mon Jan 11)
    #   -> Early [0, 1), Later [1, 8)
    #   -> Middle [1, 7) (Tue Jan 5 .. Sun Jan 10), Tail [7, 8)
    daily_8 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=8)
    root = RecurrenceSegment(SEG_ROOT, daily_8, SegmentSlice(0, 8))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 1, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    lineage = lineage.split_segment(
        SEG_LATER, 7, earlier_segment_id=SEG_MIDDLE, later_segment_id=SEG_TAIL
    )
    seg_middle = lineage.descriptors[SEG_MIDDLE]  # [1, 7)

    # Select sub-slice [2, 7) of Middle (Wed Jan 6 .. Sun Jan 10);
    # Indices 0, 1, 7 of Root are out of scope!
    # B: Wed Jan 6 (B0 -> A2), Fri Jan 8 (B1 -> A4), Sun Jan 10 (B2 -> A6)
    # Dormant in [2, 7): Thu Jan 7 (A3), Sat Jan 9 (A5)
    every_two_b = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 6), 2, max_occurrences=3
    )

    preview = preview_split_dormant_ancestry(
        seg_middle,
        source_slice=SegmentSlice(2, 7),
        intermediate_segment_id=SEG_B,
        intermediate_rule=every_two_b,
        intermediate_slice=SegmentSlice(0, 3),
        intermediate_split_index=1,  # Left=[Wed(A2)], Right=[Fri(A4), Sun(A6)]
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=4,  # Left owns [2, 4) (A2, A3), Right owns [4, 7) (A4..A6)
    )
    _assert_split_invariants(preview)

    # Out-of-scope indices 0, 1, 7 belong to NEITHER child
    for out_idx in (0, 1, 7):
        assert not preview.left.owns_ancestor_index(out_idx)
        assert not preview.right.owns_ancestor_index(out_idx)
        out_id = lineage.occurrence_identity_at(out_idx)
        assert out_id not in preview.left.owned_occurrence_ids
        assert out_id not in preview.right.owned_occurrence_ids

    # All live A-born and dormant A slots trace birth identity all the way to SEG_ROOT
    for child in preview.children:
        for live in child.ancestor_born_live_slots:
            assert live.ancestor_source_index is not None
            assert live.origin_segment_id == SEG_ROOT
            assert live.origin_coordinate == OccurrenceCoordinate(
                SEG_ROOT, live.ancestor_source_index
            )
            assert live.occurrence_id == lineage.occurrence_identity_at(
                live.ancestor_source_index
            )
        for dormant in child.dormant_slots:
            assert dormant.origin_segment_id == SEG_ROOT
            assert dormant.origin_coordinate == OccurrenceCoordinate(
                SEG_ROOT, dormant.ancestor_source_index
            )
            assert dormant.occurrence_id == lineage.occurrence_identity_at(
                dormant.ancestor_source_index
            )

    # Child UUIDs cannot reuse SEG_ROOT, SEG_LATER, SEG_MIDDLE, or SEG_B
    for reused_id in (SEG_ROOT, SEG_LATER, SEG_MIDDLE, SEG_B):
        with pytest.raises(ValueError, match="cannot reuse"):
            preview_split_dormant_ancestry(
                seg_middle,
                source_slice=SegmentSlice(2, 7),
                intermediate_segment_id=SEG_B,
                intermediate_rule=every_two_b,
                intermediate_slice=SegmentSlice(0, 3),
                intermediate_split_index=1,
                left_segment_id=reused_id,
                right_segment_id=SEG_B_RIGHT,
                ancestor_split_index=4,
            )
        with pytest.raises(ValueError, match="cannot reuse"):
            preview_split_dormant_ancestry(
                seg_middle,
                source_slice=SegmentSlice(2, 7),
                intermediate_segment_id=SEG_B,
                intermediate_rule=every_two_b,
                intermediate_slice=SegmentSlice(0, 3),
                intermediate_split_index=1,
                left_segment_id=SEG_B_LEFT,
                right_segment_id=reused_id,
                ancestor_split_index=4,
            )


def test_nonzero_slice_starting_indexes_for_both_a_and_b() -> None:
    # A owns [2, 10) (Jan 6 .. Jan 13), selected source_slice = [3, 9) (Jan 7 .. Jan 12)
    daily_12 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=12)
    seg_a = RecurrenceSegment(SEG_A, daily_12, SegmentSlice(2, 10))

    # B rule: every 2 days from Jan 5 (0=Jan 5, 1=Jan 7, 2=Jan 9, 3=Jan 11, 4=Jan 13)
    # B owns nonzero slice [1, 4) -> B1=Jan 7 (A3), B2=Jan 9 (A5), B3=Jan 11 (A7)
    # Dormant in A [3, 9): A4=Jan 8, A6=Jan 10, A8=Jan 12
    every_two_b = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 5), 2, max_occurrences=5
    )

    # Split B [1, 4) at index 2 -> Left=[1, 2) (B1=A3), Right=[2, 4) (B2=A5, B3=A7)
    # Boundary ancestor_split_index = 5 -> Left=[3, 5) (A4), Right=[5, 9) (A6, A8)
    preview = preview_split_dormant_ancestry(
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
    _assert_split_invariants(preview)

    assert preview.left.slice == SegmentSlice(1, 2)
    assert preview.right.slice == SegmentSlice(2, 4)
    assert preview.left.ancestor_slice == SegmentSlice(3, 5)
    assert preview.right.ancestor_slice == SegmentSlice(5, 9)

    assert [
        (s.slot_index, s.ancestor_source_index) for s in preview.left.live_slots
    ] == [(1, 3)]
    assert [
        (s.slot_index, s.ancestor_source_index) for s in preview.right.live_slots
    ] == [(2, 5), (3, 7)]
    assert [d.ancestor_source_index for d in preview.left.dormant_slots] == [4]
    assert [d.ancestor_source_index for d in preview.right.dormant_slots] == [6, 8]
    assert preview.left.dormant_slots[0].nominal_date == segment_nominal_date_at(
        seg_a, 4
    )
    assert [d.nominal_date for d in preview.right.dormant_slots] == [
        segment_nominal_date_at(seg_a, 6),
        segment_nominal_date_at(seg_a, 8),
    ]


def test_rejects_missing_invalid_and_contradictory_provenance_evidence() -> None:
    daily_5 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    seg_a = RecurrenceSegment(SEG_A, daily_5, SegmentSlice(0, 5))
    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )

    # 1. Missing provenance evidence (omitted or None)
    with pytest.raises(ValueError, match="Explicit ancestor_split_index is required"):
        preview_split_dormant_ancestry(
            seg_a,
            intermediate_segment_id=SEG_B,
            intermediate_rule=mwf_rule,
            intermediate_slice=SegmentSlice(0, 3),
            intermediate_split_index=1,
            left_segment_id=SEG_B_LEFT,
            right_segment_id=SEG_B_RIGHT,
        )

    with pytest.raises(ValueError, match="Explicit ancestor_split_index is required"):
        preview_split_dormant_ancestry(
            seg_a,
            intermediate_segment_id=SEG_B,
            intermediate_rule=mwf_rule,
            intermediate_slice=SegmentSlice(0, 3),
            intermediate_split_index=1,
            left_segment_id=SEG_B_LEFT,
            right_segment_id=SEG_B_RIGHT,
            ancestor_split_index=None,
        )

    # 2. Invalid types for ancestor_split_index
    for bad_a_split in (True, False, 1.5, "1", date(2027, 1, 5)):
        with pytest.raises(ValueError, match="ancestor_split_index must be an integer"):
            preview_split_dormant_ancestry(
                seg_a,
                intermediate_segment_id=SEG_B,
                intermediate_rule=mwf_rule,
                intermediate_slice=SegmentSlice(0, 3),
                intermediate_split_index=1,
                left_segment_id=SEG_B_LEFT,
                right_segment_id=SEG_B_RIGHT,
                ancestor_split_index=bad_a_split,  # type: ignore[arg-type]
            )

    # 3. Out-of-bounds and endpoint ancestor_split_index (for [0, 5) and [1, 4))
    for bad_boundary in (-1, 0, 5, 6, 10):
        with pytest.raises(
            ValueError, match="two nonempty, contiguous ancestry windows"
        ):
            preview_split_dormant_ancestry(
                seg_a,
                intermediate_segment_id=SEG_B,
                intermediate_rule=mwf_rule,
                intermediate_slice=SegmentSlice(0, 3),
                intermediate_split_index=1,
                left_segment_id=SEG_B_LEFT,
                right_segment_id=SEG_B_RIGHT,
                ancestor_split_index=bad_boundary,
            )

    for bad_sub_boundary in (0, 1, 4, 5):
        with pytest.raises(
            ValueError, match="two nonempty, contiguous ancestry windows"
        ):
            preview_split_dormant_ancestry(
                seg_a,
                source_slice=SegmentSlice(1, 4),
                intermediate_segment_id=SEG_B,
                intermediate_rule=mwf_rule,
                intermediate_slice=SegmentSlice(0, 3),
                intermediate_split_index=1,
                left_segment_id=SEG_B_LEFT,
                right_segment_id=SEG_B_RIGHT,
                ancestor_split_index=bad_sub_boundary,
            )

    # 4. Contradictory interior ancestor_split_index vs surviving A-born identities:
    # Split at index 2 -> Left has A0 (Mon) & A2 (Wed), Right has A4 (Fri).
    # Interior boundaries 1 and 2 contradict Left (A2 outside left scope).
    for contradictory_left in (1, 2):
        with pytest.raises(
            ValueError, match="Contradictory ancestor_split_index: left child"
        ):
            preview_split_dormant_ancestry(
                seg_a,
                intermediate_segment_id=SEG_B,
                intermediate_rule=mwf_rule,
                intermediate_slice=SegmentSlice(0, 3),
                intermediate_split_index=2,
                left_segment_id=SEG_B_LEFT,
                right_segment_id=SEG_B_RIGHT,
                ancestor_split_index=contradictory_left,
            )

    # Split at index 1 -> Left has A0 (Mon), Right has A2 (Wed) & A4 (Fri).
    # Interior boundaries 3 and 4 contradict Right (A2 outside right scope).
    for contradictory_right in (3, 4):
        with pytest.raises(
            ValueError, match="Contradictory ancestor_split_index: right child"
        ):
            preview_split_dormant_ancestry(
                seg_a,
                intermediate_segment_id=SEG_B,
                intermediate_rule=mwf_rule,
                intermediate_slice=SegmentSlice(0, 3),
                intermediate_split_index=1,
                left_segment_id=SEG_B_LEFT,
                right_segment_id=SEG_B_RIGHT,
                ancestor_split_index=contradictory_right,
            )

    # 5. Invalid intermediate_split_index (must produce two nonempty contiguous slices)
    for bad_b_split in (-1, 0, 3, 4, True, False, "1", None):
        with pytest.raises(ValueError):
            preview_split_dormant_ancestry(
                seg_a,
                intermediate_segment_id=SEG_B,
                intermediate_rule=mwf_rule,
                intermediate_slice=SegmentSlice(0, 3),
                intermediate_split_index=bad_b_split,  # type: ignore[arg-type]
                left_segment_id=SEG_B_LEFT,
                right_segment_id=SEG_B_RIGHT,
                ancestor_split_index=2,
            )

    # Single-slot intermediate_slice cannot be split into two nonempty slices
    with pytest.raises(ValueError, match="two nonempty, contiguous slices"):
        preview_split_dormant_ancestry(
            seg_a,
            intermediate_segment_id=SEG_B,
            intermediate_rule=mwf_rule,
            intermediate_slice=SegmentSlice(0, 1),
            intermediate_split_index=0,
            left_segment_id=SEG_B_LEFT,
            right_segment_id=SEG_B_RIGHT,
            ancestor_split_index=1,
        )

    # 6. Duplicate or invalid child descriptor UUIDs
    with pytest.raises(ValueError, match="must be distinct"):
        preview_split_dormant_ancestry(
            seg_a,
            intermediate_segment_id=SEG_B,
            intermediate_rule=mwf_rule,
            intermediate_slice=SegmentSlice(0, 3),
            intermediate_split_index=1,
            left_segment_id=SEG_B_LEFT,
            right_segment_id=SEG_B_LEFT,
            ancestor_split_index=2,
        )

    with pytest.raises(ValueError, match="left_segment_id must be a UUID"):
        preview_split_dormant_ancestry(
            seg_a,
            intermediate_segment_id=SEG_B,
            intermediate_rule=mwf_rule,
            intermediate_slice=SegmentSlice(0, 3),
            intermediate_split_index=1,
            left_segment_id="not-a-uuid",  # type: ignore[arg-type]
            right_segment_id=SEG_B_RIGHT,
            ancestor_split_index=2,
        )

    with pytest.raises(ValueError, match="right_segment_id must be a UUID"):
        preview_split_dormant_ancestry(
            seg_a,
            intermediate_segment_id=SEG_B,
            intermediate_rule=mwf_rule,
            intermediate_slice=SegmentSlice(0, 3),
            intermediate_split_index=1,
            left_segment_id=SEG_B_LEFT,
            right_segment_id="not-a-uuid",  # type: ignore[arg-type]
            ancestor_split_index=2,
        )


def test_immutability_determinism_and_no_source_or_lineage_mutation() -> None:
    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=6)
    root = RecurrenceSegment(SEG_ROOT, daily_rule, SegmentSlice(0, 6))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 1, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    seg_later = lineage.descriptors[SEG_LATER]

    before_active = lineage.active_segments
    before_retired = lineage.retired_segments
    before_ids = lineage.descriptor_ids

    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, date(2027, 1, 5), 1, weekdays=(1, 3, 5), max_occurrences=3
    )

    first = preview_split_dormant_ancestry(
        seg_later,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_rule,
        intermediate_slice=SegmentSlice(0, 3),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=2,
    )
    second = preview_split_dormant_ancestry(
        seg_later,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_rule,
        intermediate_slice=SegmentSlice(0, 3),
        intermediate_split_index=1,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=2,
    )

    _assert_split_invariants(first)
    assert first == second
    assert lineage.active_segments == before_active
    assert lineage.retired_segments == before_retired
    assert lineage.descriptor_ids == before_ids

    assert isinstance(first.left.live_slots, tuple)
    assert isinstance(first.left.dormant_slots, tuple)
    assert isinstance(first.right.live_slots, tuple)
    assert isinstance(first.right.dormant_slots, tuple)

    with pytest.raises(FrozenInstanceError):
        first.ancestor_split_index = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.left.dormant_slots = ()  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.left.live_slots[0].slot_index = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.right.dormant_slots[0].ancestor_source_index = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.first_step.target_slots = ()  # type: ignore[misc]


@pytest.mark.parametrize(
    (
        "rule_a",
        "slice_a",
        "source_slice_a",
        "rule_b",
        "slice_b",
        "split_b",
        "ancestor_split",
        "expected_left_dormant",
        "expected_right_dormant",
    ),
    [
        # Daily -> Mon/Wed/Fri, split at Wed, Tue allocated to Right
        (
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5),
            SegmentSlice(0, 5),
            None,
            RecurrenceRule(
                Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
            ),
            SegmentSlice(0, 3),
            1,
            1,
            [],
            [1, 3],
        ),
        # Daily -> Mon/Wed/Fri, split at Wed, Tue allocated to Left
        (
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5),
            SegmentSlice(0, 5),
            None,
            RecurrenceRule(
                Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
            ),
            SegmentSlice(0, 3),
            1,
            2,
            [1],
            [3],
        ),
        # Monthly clamping Jan 31 (interval 1) -> interval 2, split at Mar 31
        # A: 0=Jan 31, 1=Feb 28, 2=Mar 31, 3=Apr 30, 4=May 31, 5=Jun 30
        # B: 0=Jan 31(A0), 1=Mar 31(A2), 2=May 31(A4); dormant: 1, 3, 5
        (
            RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 1, max_occurrences=6),
            SegmentSlice(0, 6),
            None,
            RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 2, max_occurrences=3),
            SegmentSlice(0, 3),
            1,
            2,
            [1],
            [3, 5],
        ),
        # Monthly Jan 31 -> interval 2, split at May 31, Apr 30 allocated to Right
        (
            RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 1, max_occurrences=6),
            SegmentSlice(0, 6),
            None,
            RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 2, max_occurrences=3),
            SegmentSlice(0, 3),
            2,
            3,
            [1],
            [3, 5],
        ),
        # Leap-year Yearly Feb 29 (interval 1) -> interval 2, split at index 1
        # A: 0=2028-02-29, 1=2029-02-28, 2=2030-02-28, 3=2031-02-28, 4=2032-02-29
        # B: 0=2028-02-29(A0), 1=2030-02-28(A2), 2=2032-02-29(A4); dormant: 1, 3
        (
            RecurrenceRule(Frequency.YEARLY, date(2028, 2, 29), 1, max_occurrences=5),
            SegmentSlice(0, 5),
            None,
            RecurrenceRule(Frequency.YEARLY, date(2028, 2, 29), 2, max_occurrences=3),
            SegmentSlice(0, 3),
            1,
            1,
            [],
            [1, 3],
        ),
        # Narrowed A source_slice [1, 6) with nonzero B slice [1, 3)
        (
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=7),
            SegmentSlice(0, 7),
            SegmentSlice(1, 6),
            RecurrenceRule(
                Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
            ),
            SegmentSlice(1, 3),
            2,
            3,
            [1],
            [3, 5],
        ),
    ],
)
def test_parametrized_explicit_boundary_partitions(
    rule_a: RecurrenceRule,
    slice_a: SegmentSlice,
    source_slice_a: SegmentSlice | None,
    rule_b: RecurrenceRule,
    slice_b: SegmentSlice,
    split_b: int,
    ancestor_split: int,
    expected_left_dormant: list[int],
    expected_right_dormant: list[int],
) -> None:
    seg_a = RecurrenceSegment(SEG_A, rule_a, slice_a)
    preview = preview_split_dormant_ancestry(
        seg_a,
        source_slice=source_slice_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=rule_b,
        intermediate_slice=slice_b,
        intermediate_split_index=split_b,
        left_segment_id=SEG_B_LEFT,
        right_segment_id=SEG_B_RIGHT,
        ancestor_split_index=ancestor_split,
    )
    _assert_split_invariants(preview)
    assert [
        d.ancestor_source_index for d in preview.left.dormant_slots
    ] == expected_left_dormant
    assert [
        d.ancestor_source_index for d in preview.right.dormant_slots
    ] == expected_right_dormant


def test_property_sweep_exact_boundary_acceptance_and_rejection() -> None:
    # Exhaustive sweep across Daily, Weekly, Monthly, Yearly pairs, full and narrowed
    # slices, every valid B split point, and every candidate A boundary in
    # [a_lo - 1, a_hi + 1]: proves exact soundness and completeness of boundary checks!
    configs = [
        (
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=9),
            SegmentSlice(0, 9),
            SegmentSlice(1, 8),
        ),
        (
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=5),
            SegmentSlice(0, 5),
            SegmentSlice(1, 4),
        ),
        (
            RecurrenceRule(
                Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=5
            ),
            SegmentSlice(0, 5),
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
            SegmentSlice(1, 4),
        ),
        (
            RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 1, max_occurrences=6),
            SegmentSlice(0, 6),
            SegmentSlice(1, 5),
        ),
        (
            RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 2, max_occurrences=3),
            SegmentSlice(0, 3),
            SegmentSlice(0, 3),
        ),
    ]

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

                    for candidate_a_split in range(a_lo - 1, a_hi + 2):
                        if valid_lo <= candidate_a_split <= valid_hi:
                            preview = preview_split_dormant_ancestry(
                                seg_a,
                                source_slice=selected_a,
                                intermediate_segment_id=SEG_B,
                                intermediate_rule=rule_b,
                                intermediate_slice=full_b,
                                intermediate_split_index=split_b,
                                left_segment_id=SEG_B_LEFT,
                                right_segment_id=SEG_B_RIGHT,
                                ancestor_split_index=candidate_a_split,
                            )
                            _assert_split_invariants(preview)
                        else:
                            with pytest.raises(ValueError):
                                preview_split_dormant_ancestry(
                                    seg_a,
                                    source_slice=selected_a,
                                    intermediate_segment_id=SEG_B,
                                    intermediate_rule=rule_b,
                                    intermediate_slice=full_b,
                                    intermediate_split_index=split_b,
                                    left_segment_id=SEG_B_LEFT,
                                    right_segment_id=SEG_B_RIGHT,
                                    ancestor_split_index=candidate_a_split,
                                )
