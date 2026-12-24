from dataclasses import FrozenInstanceError
from datetime import date
from itertools import pairwise
from uuid import UUID

import pytest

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
    MultiSourceMappingPreview,
    SourceSelection,
    preview_multi_source_date_mapping,
)

SEG_A = UUID("11111111-1111-4111-8111-111111111111")
SEG_B = UUID("22222222-2222-4222-8222-222222222222")
SEG_C = UUID("33333333-3333-4333-8333-333333333333")
SEG_D = UUID("44444444-4444-4444-8444-444444444444")
SEG_E = UUID("55555555-5555-4555-8555-555555555555")
SEG_UNKNOWN = UUID("88888888-8888-4888-8888-888888888888")
SEG_TARGET = UUID("99999999-9999-4999-8999-999999999999")


def _assert_anchor_preview_invariants(preview: MultiSourceMappingPreview) -> None:
    expected_target_indices = list(
        range(
            preview.target_slice.start_index, preview.target_slice.end_index_exclusive
        )
    )
    assert [s.target_index for s in preview.target_slots] == expected_target_indices
    assert len({s.occurrence_id for s in preview.target_slots}) == len(
        preview.target_slots
    )

    for i, slot in enumerate(preview.target_slots):
        assert isinstance(slot.origin_coordinate, OccurrenceCoordinate)
        assert slot.origin_coordinate.segment_id == slot.origin_segment_id
        assert slot.occurrence_id == derive_occurrence_identity(
            slot.origin_segment_id, slot.origin_nominal_date
        )
        if preview.explicit_anchor_source_coordinate is not None and i == 0:
            assert slot.is_explicit_anchor is True
            assert slot.is_preserved is True
            assert slot.source_coordinate == preview.explicit_anchor_source_coordinate
        else:
            assert slot.is_explicit_anchor is False

        if not slot.is_preserved:
            assert slot.source_coordinate is None
            assert slot.source_order is None
            assert slot.origin_nominal_date == slot.nominal_date
            assert slot.origin_coordinate == OccurrenceCoordinate(
                preview.target_segment_id, slot.target_index
            )

    preserved_logical = [
        (s.source_order, s.source_coordinate.index)
        for s in preview.preserved_slots
        if s.source_order is not None and s.source_coordinate is not None
    ]
    assert len(preserved_logical) == len(preview.preserved_slots)
    assert all(a < b for a, b in pairwise(preserved_logical))

    removed_coords = {r.source_coordinate for r in preview.removed_source_slots}
    if preview.explicit_anchor_source_coordinate is not None:
        assert preview.explicit_anchor_source_coordinate not in removed_coords

    preserved_coords = {
        s.source_coordinate
        for s in preview.preserved_slots
        if s.source_coordinate is not None
    }
    assert preserved_coords.isdisjoint(removed_coords)
    all_selected_coords = {
        OccurrenceCoordinate(sel.segment.segment_id, idx)
        for sel in preview.sources
        for idx in range(
            sel.selected_slice.start_index, sel.selected_slice.end_index_exclusive
        )
    }
    assert preserved_coords | removed_coords == all_selected_coords


def test_anchor_moves_to_unused_date_across_multiple_sources() -> None:
    # Matches assignment diagram:
    # Source A (order 0): Sun Jan 3 (A0), Tue Jan 5 (A1), Wed Jan 6 (A2)
    rule_a = RecurrenceRule(
        Frequency.WEEKLY,
        date(2027, 1, 3),
        1,
        weekdays=(1, 2, 6),
        max_occurrences=3,
    )
    source_a = RecurrenceSegment(SEG_A, rule_a, SegmentSlice(0, 3))

    # Source B (order 1): Fri Jan 8 (B0), Sat Jan 9 (B1), Tue Jan 12 (B2)
    rule_b = RecurrenceRule(
        Frequency.WEEKLY,
        date(2027, 1, 8),
        1,
        weekdays=(1, 4, 5),
        max_occurrences=3,
    )
    source_b = RecurrenceSegment(SEG_B, rule_b, SegmentSlice(0, 3))

    # Target C: every 2 days starting Mon Jan 4 ->
    # 0: Mon Jan 4 (explicit anchor A1, birth date Tue Jan 5)
    # 1: Wed Jan 6 (A2), 2: Fri Jan 8 (B0), 3: Sun Jan 10 (C3 new), 4: Tue Jan 12 (B2)
    rule_c = RecurrenceRule(Frequency.DAILY, date(2027, 1, 4), 2, max_occurrences=5)
    anchor_coord = OccurrenceCoordinate(SEG_A, 1)

    preview = preview_multi_source_date_mapping(
        (SourceSelection(source_a), SourceSelection(source_b)),
        target_segment_id=SEG_TARGET,
        target_rule=rule_c,
        target_slice=SegmentSlice(0, 5),
        explicit_anchor_source_coordinate=anchor_coord,
    )

    _assert_anchor_preview_invariants(preview)
    assert preview.explicit_anchor_source_coordinate == anchor_coord

    # Slot 0: A1 explicitly moved from Tue Jan 5 -> Mon Jan 4
    slot_0 = preview.target_slots[0]
    assert slot_0.is_explicit_anchor is True
    assert slot_0.source_order == 0
    assert slot_0.source_coordinate == anchor_coord
    assert slot_0.origin_coordinate == anchor_coord
    assert slot_0.origin_segment_id == SEG_A
    assert slot_0.origin_nominal_date == date(2027, 1, 5)
    assert slot_0.nominal_date == date(2027, 1, 4)
    assert slot_0.occurrence_id == resolve_occurrence_identity(source_a, 1)

    # Remaining exact-date survivors across both sources
    assert [
        (s.target_index, s.source_order, s.source_coordinate, s.nominal_date)
        for s in preview.preserved_slots[1:]
    ] == [
        (1, 0, OccurrenceCoordinate(SEG_A, 2), date(2027, 1, 6)),
        (2, 1, OccurrenceCoordinate(SEG_B, 0), date(2027, 1, 8)),
        (4, 1, OccurrenceCoordinate(SEG_B, 2), date(2027, 1, 12)),
    ]

    # New slot C3 at index 3 (Sun Jan 10)
    assert len(preview.new_slots) == 1
    assert preview.new_slots[0].target_index == 3
    assert preview.new_slots[0].nominal_date == date(2027, 1, 10)
    assert preview.new_slots[0].origin_coordinate == OccurrenceCoordinate(SEG_TARGET, 3)

    # Removed: A0 and B1 (reserved anchor A1 is NOT classified as removed)
    assert [r.source_coordinate for r in preview.removed_source_slots] == [
        OccurrenceCoordinate(SEG_A, 0),
        OccurrenceCoordinate(SEG_B, 1),
    ]


def test_anchor_in_second_source_and_same_date_noop_without_competing_source() -> None:
    # Both sources have index 0; anchor explicitly targets Source B index 0
    source_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 1), 1, max_occurrences=2),
        SegmentSlice(0, 2),
    )
    source_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 10), 2, max_occurrences=3),
        SegmentSlice(0, 3),
    )  # Jan 10 (B0), Jan 12 (B1), Jan 14 (B2)

    # Move B0 from Jan 10 -> Jan 11 (unused), target Jan 11, Jan 12, Jan 13, Jan 14
    # using non-zero target_slice [1, 5) so target_index 1 receives the anchor!
    target_rule = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 10), 1, max_occurrences=5
    )
    preview = preview_multi_source_date_mapping(
        (SourceSelection(source_a), SourceSelection(source_b)),
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(1, 5),
        explicit_anchor_source_coordinate=OccurrenceCoordinate(SEG_B, 0),
    )
    _assert_anchor_preview_invariants(preview)
    assert preview.target_slots[0].target_index == 1
    assert preview.target_slots[0].source_coordinate == OccurrenceCoordinate(SEG_B, 0)
    assert preview.target_slots[0].origin_nominal_date == date(2027, 1, 10)
    assert preview.target_slots[0].nominal_date == date(2027, 1, 11)
    assert [r.source_coordinate for r in preview.removed_source_slots] == [
        OccurrenceCoordinate(SEG_A, 0),
        OccurrenceCoordinate(SEG_A, 1),
    ]

    # Staying on B0's own date (Jan 10) with no competing source is valid
    same_date = preview_multi_source_date_mapping(
        (SourceSelection(source_a), SourceSelection(source_b)),
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 3),
        explicit_anchor_source_coordinate=OccurrenceCoordinate(SEG_B, 0),
    )
    _assert_anchor_preview_invariants(same_date)
    assert same_date.target_slots[0].origin_nominal_date == date(2027, 1, 10)
    assert same_date.target_slots[0].nominal_date == date(2027, 1, 10)


def test_rejects_anchor_collisions_across_and_within_source_segments() -> None:
    source_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 1), 2, max_occurrences=3),
        SegmentSlice(0, 3),
    )  # Jan 1 (A0), Jan 3 (A1), Jan 5 (A2)
    source_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 8), 2, max_occurrences=2),
        SegmentSlice(0, 2),
    )  # Jan 8 (B0), Jan 10 (B1)

    # 1. Cross-segment collision: A0 moves to B0's date (Jan 8)
    with pytest.raises(ValueError, match="collides with another source occurrence"):
        preview_multi_source_date_mapping(
            (SourceSelection(source_a), SourceSelection(source_b)),
            target_segment_id=SEG_TARGET,
            target_rule=RecurrenceRule(
                Frequency.DAILY, date(2027, 1, 8), 2, max_occurrences=2
            ),
            target_slice=SegmentSlice(0, 2),
            explicit_anchor_source_coordinate=OccurrenceCoordinate(SEG_A, 0),
        )

    # 2. Same-segment collision: A0 moves to A1's date (Jan 3)
    with pytest.raises(ValueError, match="collides with another source occurrence"):
        preview_multi_source_date_mapping(
            (SourceSelection(source_a), SourceSelection(source_b)),
            target_segment_id=SEG_TARGET,
            target_rule=RecurrenceRule(
                Frequency.DAILY, date(2027, 1, 3), 2, max_occurrences=2
            ),
            target_slice=SegmentSlice(0, 2),
            explicit_anchor_source_coordinate=OccurrenceCoordinate(SEG_A, 0),
        )

    # 3. Anchor stays on its own date (Jan 5), while Source C ALSO occupies Jan 5
    source_c = RecurrenceSegment(
        SEG_C,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 5), 2, max_occurrences=2),
        SegmentSlice(0, 2),
    )  # Jan 5 (C0), Jan 7 (C1)
    with pytest.raises(ValueError, match="collides with another source occurrence"):
        preview_multi_source_date_mapping(
            (SourceSelection(source_a), SourceSelection(source_c)),
            target_segment_id=SEG_TARGET,
            target_rule=RecurrenceRule(
                Frequency.DAILY, date(2027, 1, 5), 2, max_occurrences=2
            ),
            target_slice=SegmentSlice(0, 2),
            explicit_anchor_source_coordinate=OccurrenceCoordinate(SEG_A, 2),
        )


def test_reserved_source_date_reappearing_without_other_candidate_creates_new_id() -> (
    None
):
    # Source A: Jan 5 (A0), Jan 7 (A1); Source B: Jan 9 (B0)
    source_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 5), 2, max_occurrences=2),
        SegmentSlice(0, 2),
    )
    source_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 9), 2, max_occurrences=1),
        SegmentSlice(0, 1),
    )

    # Move A0 backward to Jan 4, target daily Jan 4..9:
    # Jan 4 -> reserved A0; Jan 5 (A0's old date, no other source) -> NEW identity!
    target_rule = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 4), 1, max_occurrences=6
    )
    preview = preview_multi_source_date_mapping(
        (SourceSelection(source_a), SourceSelection(source_b)),
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 6),
        explicit_anchor_source_coordinate=OccurrenceCoordinate(SEG_A, 0),
    )

    _assert_anchor_preview_invariants(preview)
    original_a0_uuid = resolve_occurrence_identity(source_a, 0)

    # Target 0 (Jan 4): reserved A0
    assert preview.target_slots[0].occurrence_id == original_a0_uuid
    assert preview.target_slots[0].origin_nominal_date == date(2027, 1, 5)
    assert preview.target_slots[0].nominal_date == date(2027, 1, 4)

    # Target 1 (Jan 5): must NOT reuse A0; creates fresh identity from SEG_TARGET
    jan_5_slot = preview.target_slots[1]
    assert jan_5_slot.nominal_date == date(2027, 1, 5)
    assert jan_5_slot.is_preserved is False
    assert jan_5_slot.source_coordinate is None
    assert jan_5_slot.origin_coordinate == OccurrenceCoordinate(SEG_TARGET, 1)
    assert jan_5_slot.occurrence_id != original_a0_uuid
    assert jan_5_slot.occurrence_id == derive_occurrence_identity(
        SEG_TARGET, date(2027, 1, 5)
    )

    # Target 3 (Jan 7) preserves A1; Target 5 (Jan 9) preserves B0
    assert preview.target_slots[3].source_coordinate == OccurrenceCoordinate(SEG_A, 1)
    assert preview.target_slots[5].source_coordinate == OccurrenceCoordinate(SEG_B, 0)
    assert preview.removed_source_slots == ()


def test_reserved_date_with_one_other_eligible_candidate_respects_order() -> None:
    # Source A (order 0): Tue Jan 5 (A0), Thu Jan 7 (A1)
    # Source B (order 1): Tue Jan 5 (B0), Sat Jan 9 (B1)
    # Both A0 and B0 share Tue Jan 5 with distinct birth identities!
    source_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 5), 2, max_occurrences=2),
        SegmentSlice(0, 2),
    )
    source_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 5), 4, max_occurrences=2),
        SegmentSlice(0, 2),
    )

    # Case 1 (valid order): Move A0 (order 0) to Mon Jan 4; target Mon Jan 4,
    # Tue Jan 5, Sat Jan 9 (weekly Mon/Tue/Sat [0, 1, 5] starting Mon Jan 4).
    # Excluding reserved A0 leaves B0 as unique remaining candidate on Jan 5,
    # and (0, 0) < (1, 0) < (1, 1) preserves logical survivor order!
    valid_target = RecurrenceRule(
        Frequency.WEEKLY,
        date(2027, 1, 4),
        1,
        weekdays=(0, 1, 5),
        max_occurrences=3,
    )
    preview = preview_multi_source_date_mapping(
        (SourceSelection(source_a), SourceSelection(source_b)),
        target_segment_id=SEG_TARGET,
        target_rule=valid_target,
        target_slice=SegmentSlice(0, 3),
        explicit_anchor_source_coordinate=OccurrenceCoordinate(SEG_A, 0),
    )
    _assert_anchor_preview_invariants(preview)

    assert preview.target_slots[0].source_coordinate == OccurrenceCoordinate(SEG_A, 0)
    assert preview.target_slots[0].origin_nominal_date == date(2027, 1, 5)
    assert preview.target_slots[0].nominal_date == date(2027, 1, 4)

    assert preview.target_slots[1].source_coordinate == OccurrenceCoordinate(SEG_B, 0)
    assert preview.target_slots[1].source_order == 1
    assert preview.target_slots[1].occurrence_id == resolve_occurrence_identity(
        source_b, 0
    )

    assert preview.target_slots[2].source_coordinate == OccurrenceCoordinate(SEG_B, 1)
    assert preview.target_slots[2].occurrence_id == resolve_occurrence_identity(
        source_b, 1
    )
    assert [r.source_coordinate for r in preview.removed_source_slots] == [
        OccurrenceCoordinate(SEG_A, 1)
    ]

    # Case 2 (order reversed): Move B0 (order 1) to Mon Jan 4; target Jan 4, Jan 5.
    # Remaining candidate on Jan 5 is A0 (order 0) <= B0 (order 1) -> REJECT!
    with pytest.raises(ValueError, match="Survivor ordering conflict"):
        preview_multi_source_date_mapping(
            (SourceSelection(source_a), SourceSelection(source_b)),
            target_segment_id=SEG_TARGET,
            target_rule=RecurrenceRule(
                Frequency.DAILY, date(2027, 1, 4), 1, max_occurrences=2
            ),
            target_slice=SegmentSlice(0, 2),
            explicit_anchor_source_coordinate=OccurrenceCoordinate(SEG_B, 0),
        )

    # Case 3 (order crossing on later slot): Move A0 (0,0) to Jan 4; target
    # Jan 4 (A0: 0,0), Jan 5 (B0: 1,0), Jan 7 (A1: 0,1 <= 1,0) -> REJECT!
    with pytest.raises(ValueError, match="Survivor ordering conflict"):
        preview_multi_source_date_mapping(
            (SourceSelection(source_a), SourceSelection(source_b)),
            target_segment_id=SEG_TARGET,
            target_rule=RecurrenceRule(
                Frequency.DAILY, date(2027, 1, 4), 1, max_occurrences=4
            ),
            target_slice=SegmentSlice(0, 4),
            explicit_anchor_source_coordinate=OccurrenceCoordinate(SEG_A, 0),
        )


def test_rejects_multiple_remaining_eligible_candidates_after_excluding_anchor() -> (
    None
):
    # Three sources all share Jan 5: A0, B0, C0
    source_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 5), 2, max_occurrences=2),
        SegmentSlice(0, 2),
    )
    source_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 5), 3, max_occurrences=2),
        SegmentSlice(0, 2),
    )
    source_c = RecurrenceSegment(
        SEG_C,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 5), 4, max_occurrences=2),
        SegmentSlice(0, 2),
    )

    # Move A0 to Jan 4; target Jan 4, Jan 5.
    # Excluding A0 still leaves B0 and C0 on Jan 5 -> ambiguous -> REJECT!
    with pytest.raises(ValueError, match="Ambiguous target date"):
        preview_multi_source_date_mapping(
            (
                SourceSelection(source_a),
                SourceSelection(source_b),
                SourceSelection(source_c),
            ),
            target_segment_id=SEG_TARGET,
            target_rule=RecurrenceRule(
                Frequency.DAILY, date(2027, 1, 4), 1, max_occurrences=2
            ),
            target_slice=SegmentSlice(0, 2),
            explicit_anchor_source_coordinate=OccurrenceCoordinate(SEG_A, 0),
        )


def test_rejects_cross_segment_and_same_segment_survivor_order_reversals() -> None:
    source_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 4), 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )  # Jan 4 (A0), Jan 5 (A1), Jan 6 (A2)
    source_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 8), 1, max_occurrences=2),
        SegmentSlice(0, 2),
    )  # Jan 8 (B0), Jan 9 (B1)

    # Cross-segment reversal: B0 (order 1) moves to Jan 3 before A0 (order 0) Jan 4
    with pytest.raises(ValueError, match="Survivor ordering conflict"):
        preview_multi_source_date_mapping(
            (SourceSelection(source_a), SourceSelection(source_b)),
            target_segment_id=SEG_TARGET,
            target_rule=RecurrenceRule(
                Frequency.DAILY, date(2027, 1, 3), 1, max_occurrences=2
            ),
            target_slice=SegmentSlice(0, 2),
            explicit_anchor_source_coordinate=OccurrenceCoordinate(SEG_B, 0),
        )

    # Same-segment reversal: A2 (0, 2) moves to Jan 3, followed by A0 (0, 0) Jan 4
    with pytest.raises(ValueError, match="Survivor ordering conflict"):
        preview_multi_source_date_mapping(
            (SourceSelection(source_a), SourceSelection(source_b)),
            target_segment_id=SEG_TARGET,
            target_rule=RecurrenceRule(
                Frequency.DAILY, date(2027, 1, 3), 1, max_occurrences=2
            ),
            target_slice=SegmentSlice(0, 2),
            explicit_anchor_source_coordinate=OccurrenceCoordinate(SEG_A, 2),
        )


def test_anchor_with_copy_ancestry_immutability_and_no_mutation_on_failure() -> None:
    # Monthly Jan 31 lineage split into B [0, 2), D [2, 4), E [4, 6)
    monthly_rule = RecurrenceRule(
        Frequency.MONTHLY, date(2027, 1, 31), 1, max_occurrences=6
    )
    root_a = RecurrenceSegment(SEG_A, monthly_rule, SegmentSlice(0, 6))
    lineage = RecurrenceLineage.from_root(root_a)
    lineage = lineage.split_segment(
        SEG_A, 2, earlier_segment_id=SEG_B, later_segment_id=SEG_C
    )
    lineage = lineage.split_segment(
        SEG_C, 4, earlier_segment_id=SEG_D, later_segment_id=SEG_E
    )
    seg_b = lineage.descriptors[SEG_B]
    seg_d = lineage.descriptors[SEG_D]  # index 2 = Mar 31, index 3 = Apr 30
    seg_e = lineage.descriptors[SEG_E]  # index 4 = May 31, index 5 = Jun 30

    before_active = lineage.active_segments
    before_retired = lineage.retired_segments
    before_ids = lineage.descriptor_ids

    # Move D's index 2 (Mar 31) to Mar 15 (unused); target monthly on 15th:
    # Mar 15 (anchor D:2 -> root A:2), Apr 15 (new), May 15 (new)
    target_rule = RecurrenceRule(
        Frequency.MONTHLY, date(2027, 3, 15), 1, max_occurrences=3
    )
    anchor = OccurrenceCoordinate(SEG_D, 2)
    first = preview_multi_source_date_mapping(
        (SourceSelection(seg_b), SourceSelection(seg_d), SourceSelection(seg_e)),
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 3),
        explicit_anchor_source_coordinate=anchor,
    )
    second = preview_multi_source_date_mapping(
        (SourceSelection(seg_b), SourceSelection(seg_d), SourceSelection(seg_e)),
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 3),
        explicit_anchor_source_coordinate=anchor,
    )

    assert first == second
    _assert_anchor_preview_invariants(first)

    anchor_slot = first.target_slots[0]
    assert anchor_slot.source_coordinate == OccurrenceCoordinate(SEG_D, 2)
    assert anchor_slot.source_order == 1
    assert anchor_slot.origin_coordinate == OccurrenceCoordinate(SEG_A, 2)
    assert anchor_slot.origin_segment_id == SEG_A
    assert anchor_slot.origin_nominal_date == date(2027, 3, 31)
    assert anchor_slot.nominal_date == date(2027, 3, 15)
    assert anchor_slot.occurrence_id == lineage.occurrence_identity_at(2)

    # Retired ancestor coordinate (SEG_A, 2) is NOT a selected source -> rejected
    with pytest.raises(ValueError, match="not in selected sources"):
        preview_multi_source_date_mapping(
            (SourceSelection(seg_b), SourceSelection(seg_d), SourceSelection(seg_e)),
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 3),
            explicit_anchor_source_coordinate=OccurrenceCoordinate(SEG_A, 2),
        )

    # Immutability & no mutation of lineage
    with pytest.raises(FrozenInstanceError):
        first.explicit_anchor_source_coordinate = None  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.target_slots[0].is_explicit_anchor = False  # type: ignore[misc]
    assert lineage.active_segments == before_active
    assert lineage.retired_segments == before_retired
    assert lineage.descriptor_ids == before_ids


def test_rejects_invalid_and_out_of_slice_anchor_coordinates() -> None:
    source_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 1), 1, max_occurrences=5),
        SegmentSlice(0, 5),
    )
    source_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 10), 1, max_occurrences=4),
        SegmentSlice(0, 4),
    )
    sources = (
        SourceSelection(source_a, SegmentSlice(1, 4)),
        SourceSelection(source_b, SegmentSlice(1, 3)),
    )
    target_rule = RecurrenceRule(
        Frequency.DAILY, date(2027, 2, 1), 1, max_occurrences=2
    )

    # Invalid types
    for bad_coord in ((SEG_A, 1), 1, "SEG_A:1", True, False):
        with pytest.raises(ValueError):
            preview_multi_source_date_mapping(
                sources,
                target_segment_id=SEG_TARGET,
                target_rule=target_rule,
                target_slice=SegmentSlice(0, 2),
                explicit_anchor_source_coordinate=bad_coord,  # type: ignore[arg-type]
            )

    # Unknown segment UUID
    with pytest.raises(ValueError, match="not in selected sources"):
        preview_multi_source_date_mapping(
            sources,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 2),
            explicit_anchor_source_coordinate=OccurrenceCoordinate(SEG_UNKNOWN, 1),
        )

    # Indexes outside narrowed selected_slice (even when inside segment.slice!)
    for out_of_slice in (
        OccurrenceCoordinate(SEG_A, 0),
        OccurrenceCoordinate(SEG_A, 4),
        OccurrenceCoordinate(SEG_B, 0),
        OccurrenceCoordinate(SEG_B, 3),
    ):
        with pytest.raises(ValueError, match="within the selected source slice"):
            preview_multi_source_date_mapping(
                sources,
                target_segment_id=SEG_TARGET,
                target_rule=target_rule,
                target_slice=SegmentSlice(0, 2),
                explicit_anchor_source_coordinate=out_of_slice,
            )
