from dataclasses import FrozenInstanceError
from datetime import date
from itertools import pairwise
from uuid import UUID

import pytest

from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.segment_oracle import (
    CopySourceEdge,
    Frequency,
    OccurrenceCoordinate,
    RecurrenceLineage,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
    resolve_occurrence_identity,
    split_segment,
)
from verification.recurrence.structural_mapping_oracle import (
    MultiSourceMappingPreview,
    SourceSelection,
    preview_multi_source_date_mapping,
)

# Intentionally assign SEG_HIGH > SEG_LOW to verify logical order != UUID order
SEG_HIGH = UUID("ffffffff-ffff-4fff-8fff-ffffffffffff")
SEG_LOW = UUID("00000001-0001-4001-8001-000000000001")
SEG_A = UUID("11111111-1111-4111-8111-111111111111")
SEG_B = UUID("22222222-2222-4222-8222-222222222222")
SEG_C = UUID("33333333-3333-4333-8333-333333333333")
SEG_D = UUID("44444444-4444-4444-8444-444444444444")
SEG_E = UUID("55555555-5555-4555-8555-555555555555")
SEG_X = UUID("66666666-6666-4666-8666-666666666666")
SEG_Y = UUID("77777777-7777-4777-8777-777777777777")
SEG_Z = UUID("88888888-8888-4888-8888-888888888888")
SEG_TARGET = UUID("99999999-9999-4999-8999-999999999999")

MON_JAN_4 = date(2027, 1, 4)


def _assert_multi_source_invariants(preview: MultiSourceMappingPreview) -> None:
    expected_target_indices = list(
        range(
            preview.target_slice.start_index, preview.target_slice.end_index_exclusive
        )
    )
    assert [s.target_index for s in preview.target_slots] == expected_target_indices
    assert len({s.occurrence_id for s in preview.target_slots}) == len(
        preview.target_slots
    )

    # Every target slot has a mandatory birth coordinate consistent with UUID formula
    for slot in preview.target_slots:
        assert isinstance(slot.origin_coordinate, OccurrenceCoordinate)
        assert slot.origin_coordinate.segment_id == slot.origin_segment_id
        assert slot.occurrence_id == derive_occurrence_identity(
            slot.origin_segment_id, slot.origin_nominal_date
        )
        if slot.is_preserved:
            assert slot.source_coordinate is not None
            assert slot.source_order is not None
        else:
            assert slot.source_coordinate is None
            assert slot.source_order is None
            assert slot.origin_coordinate == OccurrenceCoordinate(
                preview.target_segment_id, slot.target_index
            )

    # Preserved logical positions (source_order, source_index) strictly increase
    preserved_logical = [
        (s.source_order, s.source_coordinate.index)
        for s in preview.preserved_slots
        if s.source_order is not None and s.source_coordinate is not None
    ]
    assert len(preserved_logical) == len(preview.preserved_slots)
    assert all(a < b for a, b in pairwise(preserved_logical))

    # Removed slots are in strictly increasing logical order and complement preserved
    removed_logical = [
        (r.source_order, r.source_coordinate.index)
        for r in preview.removed_source_slots
    ]
    assert all(a < b for a, b in pairwise(removed_logical))

    preserved_coords = {
        s.source_coordinate
        for s in preview.preserved_slots
        if s.source_coordinate is not None
    }
    removed_coords = {r.source_coordinate for r in preview.removed_source_slots}
    assert preserved_coords.isdisjoint(removed_coords)

    all_selected_coords = {
        OccurrenceCoordinate(sel.segment.segment_id, idx)
        for sel in preview.sources
        for idx in range(
            sel.selected_slice.start_index, sel.selected_slice.end_index_exclusive
        )
    }
    assert preserved_coords | removed_coords == all_selected_coords


def test_scenario_a_valid_multi_source_mapping_and_qualified_coordinates() -> None:
    # Source A (order 0): Mon Jan 4 (A0), Tue Jan 5 (A1), Wed Jan 6 (A2)
    rule_a = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3)
    source_a = RecurrenceSegment(SEG_HIGH, rule_a, SegmentSlice(0, 3))

    # Source B (order 1, smaller UUID than A!): Fri Jan 8 (B0), Sat Jan 9 (B1),
    # Tue Jan 12 (B2) — using weekly Tue/Fri/Sat [1, 4, 5] starting Fri Jan 8
    rule_b = RecurrenceRule(
        Frequency.WEEKLY,
        date(2027, 1, 8),
        1,
        weekdays=(1, 4, 5),
        max_occurrences=3,
    )
    source_b = RecurrenceSegment(SEG_LOW, rule_b, SegmentSlice(0, 3))

    # Target C: every 2 days from Mon Jan 4 ->
    # 0: Jan 4 (A0), 1: Jan 6 (A2), 2: Jan 8 (B0), 3: Jan 10 (C3 new), 4: Jan 12 (B2)
    rule_c = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=5)

    preview = preview_multi_source_date_mapping(
        (SourceSelection(source_a), SourceSelection(source_b)),
        target_segment_id=SEG_TARGET,
        target_rule=rule_c,
        target_slice=SegmentSlice(0, 5),
    )

    _assert_multi_source_invariants(preview)
    assert len(preview.preserved_slots) == 4
    assert len(preview.new_slots) == 1

    # Notice index 2 in Source A (Jan 6) and index 2 in Source B (Jan 12) are both
    # preserved and distinguished by their qualified OccurrenceCoordinate!
    expected_preserved = [
        (0, 0, OccurrenceCoordinate(SEG_HIGH, 0), date(2027, 1, 4), source_a),
        (1, 0, OccurrenceCoordinate(SEG_HIGH, 2), date(2027, 1, 6), source_a),
        (2, 1, OccurrenceCoordinate(SEG_LOW, 0), date(2027, 1, 8), source_b),
        (4, 1, OccurrenceCoordinate(SEG_LOW, 2), date(2027, 1, 12), source_b),
    ]
    for slot, (tgt_idx, src_order, src_coord, exp_date, src_seg) in zip(
        preview.preserved_slots, expected_preserved, strict=True
    ):
        assert slot.target_index == tgt_idx
        assert slot.source_order == src_order
        assert slot.source_coordinate == src_coord
        assert slot.origin_coordinate == src_coord
        assert slot.nominal_date == exp_date
        assert slot.occurrence_id == resolve_occurrence_identity(
            src_seg, src_coord.index
        )

    # Target index 3 (Sun Jan 10) is C3: genuinely new identity from SEG_TARGET
    c3 = preview.new_slots[0]
    assert c3.target_index == 3
    assert c3.nominal_date == date(2027, 1, 10)
    assert c3.source_coordinate is None
    assert c3.source_order is None
    assert c3.origin_segment_id == SEG_TARGET
    assert c3.origin_coordinate == OccurrenceCoordinate(SEG_TARGET, 3)
    assert c3.occurrence_id == derive_occurrence_identity(SEG_TARGET, date(2027, 1, 10))

    # Removed slots: A1 (SEG_HIGH, 1) and B1 (SEG_LOW, 1) in logical source order
    assert [
        (r.source_order, r.source_coordinate, r.nominal_date)
        for r in preview.removed_source_slots
    ] == [
        (0, OccurrenceCoordinate(SEG_HIGH, 1), date(2027, 1, 5)),
        (1, OccurrenceCoordinate(SEG_LOW, 1), date(2027, 1, 9)),
    ]
    assert preview.removed_source_slots[0].occurrence_id == (
        resolve_occurrence_identity(source_a, 1)
    )
    assert preview.removed_source_slots[1].occurrence_id == (
        resolve_occurrence_identity(source_b, 1)
    )


def test_scenario_b_rejects_same_date_ambiguity_across_distinct_birth_identities() -> (
    None
):
    # Source A: Jan 8 (A0), Jan 9 (A1), Jan 10 (A2)
    rule_a = RecurrenceRule(Frequency.DAILY, date(2027, 1, 8), 1, max_occurrences=3)
    source_a = RecurrenceSegment(SEG_A, rule_a, SegmentSlice(0, 3))

    # Source B: Jan 5..10 -> index 5 is ALSO Jan 10 (distinct birth identity B5)
    rule_b = RecurrenceRule(Frequency.DAILY, date(2027, 1, 5), 1, max_occurrences=6)
    source_b = RecurrenceSegment(SEG_B, rule_b, SegmentSlice(0, 6))
    assert resolve_occurrence_identity(source_a, 2) != resolve_occurrence_identity(
        source_b, 5
    )

    # Target hits Jan 10 -> two distinct eligible source identities -> REJECT
    target_hits_jan_10 = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 10), 1, max_occurrences=2
    )
    with pytest.raises(ValueError, match="Ambiguous target date"):
        preview_multi_source_date_mapping(
            (SourceSelection(source_a), SourceSelection(source_b)),
            target_segment_id=SEG_TARGET,
            target_rule=target_hits_jan_10,
            target_slice=SegmentSlice(0, 2),
        )

    # If target does NOT include any overlapping date (e.g. Jan 12), no ambiguity occurs
    # and both Jan 10 slots appear in removed_source_slots with distinct coordinates
    target_no_overlap = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 12), 1, max_occurrences=1
    )
    preview = preview_multi_source_date_mapping(
        (
            SourceSelection(source_a, SegmentSlice(2, 3)),
            SourceSelection(source_b, SegmentSlice(5, 6)),
        ),
        target_segment_id=SEG_TARGET,
        target_rule=target_no_overlap,
        target_slice=SegmentSlice(0, 1),
    )
    _assert_multi_source_invariants(preview)
    assert preview.preserved_slots == ()
    assert [r.source_coordinate for r in preview.removed_source_slots] == [
        OccurrenceCoordinate(SEG_A, 2),
        OccurrenceCoordinate(SEG_B, 5),
    ]


def test_respects_selected_source_slices_for_scope_and_ambiguity() -> None:
    # Source A covers Jan 4..9 ([0, 6)), Source B covers Jan 7..12 ([0, 6))
    # They overlap on Jan 7, 8, 9 in their full slices!
    source_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 4), 1, max_occurrences=6),
        SegmentSlice(0, 6),
    )
    source_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 7), 1, max_occurrences=6),
        SegmentSlice(0, 6),
    )

    # Select only Jan 4..6 from A ([0, 3)) and Jan 9..11 from B ([2, 5)):
    # - Jan 7 and Jan 8 are out of scope for BOTH -> NEW slots in target
    # - Jan 9 is out of scope for A, in scope ONLY for B -> unambiguous match (SEG_B, 2)
    target_rule = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 5), 1, max_occurrences=6
    )  # Jan 5..10
    preview = preview_multi_source_date_mapping(
        (
            SourceSelection(source_a, SegmentSlice(0, 3)),
            SourceSelection(source_b, SegmentSlice(2, 5)),
        ),
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 6),
    )

    _assert_multi_source_invariants(preview)
    assert [
        (s.target_index, s.source_coordinate, s.nominal_date)
        for s in preview.preserved_slots
    ] == [
        (0, OccurrenceCoordinate(SEG_A, 1), date(2027, 1, 5)),
        (1, OccurrenceCoordinate(SEG_A, 2), date(2027, 1, 6)),
        (4, OccurrenceCoordinate(SEG_B, 2), date(2027, 1, 9)),
        (5, OccurrenceCoordinate(SEG_B, 3), date(2027, 1, 10)),
    ]
    assert [(s.target_index, s.nominal_date) for s in preview.new_slots] == [
        (2, date(2027, 1, 7)),
        (3, date(2027, 1, 8)),
    ]
    # Removed slots come strictly from A [0, 3) and B [2, 5): (SEG_A, 0) and (SEG_B, 4)
    assert [r.source_coordinate for r in preview.removed_source_slots] == [
        OccurrenceCoordinate(SEG_A, 0),
        OccurrenceCoordinate(SEG_B, 4),
    ]


def test_rejects_survivor_order_crossings_across_segments() -> None:
    # Source A (order 0): Jan 10, Jan 12, Jan 14
    source_a = RecurrenceSegment(
        SEG_HIGH,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 10), 2, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    # Source B (order 1): Jan 11, Jan 13, Jan 15
    source_b = RecurrenceSegment(
        SEG_LOW,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 11), 2, max_occurrences=3),
        SegmentSlice(0, 3),
    )

    # Target daily Jan 10..12 matches A0 (0,0) -> B0 (1,0) -> A1 (0,1): crossing!
    interleaved_target = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 10), 1, max_occurrences=3
    )
    with pytest.raises(ValueError, match="Survivor ordering conflict"):
        preview_multi_source_date_mapping(
            (SourceSelection(source_a), SourceSelection(source_b)),
            target_segment_id=SEG_TARGET,
            target_rule=interleaved_target,
            target_slice=SegmentSlice(0, 3),
        )

    # Fully reversed segments: order 0 has Jan 10..12, order 1 has Jan 1..3
    early_seg = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 1), 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    late_seg = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 10), 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    spanning_target = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 1), 1, max_occurrences=12
    )
    with pytest.raises(ValueError, match="Survivor ordering conflict"):
        preview_multi_source_date_mapping(
            (SourceSelection(late_seg), SourceSelection(early_seg)),
            target_segment_id=SEG_TARGET,
            target_rule=spanning_target,
            target_slice=SegmentSlice(0, 12),
        )

    # Valid non-crossing selection from the interleaved sources:
    # Target hits Jan 10 (A0: (0,0)), Jan 11 (B0: (1,0)), Jan 13 (B1: (1,1))
    # (using weekly Sun/Mon/Wed [6, 0, 2] starting Sun Jan 10, 2027)
    non_crossing_target = RecurrenceRule(
        Frequency.WEEKLY,
        date(2027, 1, 10),
        1,
        weekdays=(0, 2, 6),
        max_occurrences=3,
    )
    valid = preview_multi_source_date_mapping(
        (SourceSelection(source_a), SourceSelection(source_b)),
        target_segment_id=SEG_TARGET,
        target_rule=non_crossing_target,
        target_slice=SegmentSlice(0, 3),
    )
    _assert_multi_source_invariants(valid)
    assert [(s.source_order, s.source_coordinate) for s in valid.preserved_slots] == [
        (0, OccurrenceCoordinate(SEG_HIGH, 0)),
        (1, OccurrenceCoordinate(SEG_LOW, 0)),
        (1, OccurrenceCoordinate(SEG_LOW, 1)),
    ]


def test_preserves_birth_identity_through_copy_ancestry_across_multiple_sources() -> (
    None
):
    # Monthly Jan 31 lineage split into 3 active segments: B [0, 2), D [2, 4), E [4, 6)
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
    seg_d = lineage.descriptors[SEG_D]
    seg_e = lineage.descriptors[SEG_E]

    before_active = lineage.active_segments
    before_retired = lineage.retired_segments
    before_ids = lineage.descriptor_ids

    # Replace all 3 active segments with monthly Jan 31 every 2 months:
    # Jan 31 (B:0), Mar 31 (D:2), May 31 (E:4) — all trace birth identity back to SEG_A!
    target_rule = RecurrenceRule(
        Frequency.MONTHLY, date(2027, 1, 31), 2, max_occurrences=3
    )
    preview = preview_multi_source_date_mapping(
        (SourceSelection(seg_b), SourceSelection(seg_d), SourceSelection(seg_e)),
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 3),
    )

    _assert_multi_source_invariants(preview)
    assert [
        (s.source_order, s.source_coordinate, s.origin_coordinate, s.nominal_date)
        for s in preview.preserved_slots
    ] == [
        (
            0,
            OccurrenceCoordinate(SEG_B, 0),
            OccurrenceCoordinate(SEG_A, 0),
            date(2027, 1, 31),
        ),
        (
            1,
            OccurrenceCoordinate(SEG_D, 2),
            OccurrenceCoordinate(SEG_A, 2),
            date(2027, 3, 31),
        ),
        (
            2,
            OccurrenceCoordinate(SEG_E, 4),
            OccurrenceCoordinate(SEG_A, 4),
            date(2027, 5, 31),
        ),
    ]
    for slot in preview.preserved_slots:
        assert slot.occurrence_id == lineage.occurrence_identity_at(
            slot.origin_coordinate.index
        )

    assert [
        (r.source_order, r.source_coordinate, r.origin_coordinate, r.nominal_date)
        for r in preview.removed_source_slots
    ] == [
        (
            0,
            OccurrenceCoordinate(SEG_B, 1),
            OccurrenceCoordinate(SEG_A, 1),
            date(2027, 2, 28),
        ),
        (
            1,
            OccurrenceCoordinate(SEG_D, 3),
            OccurrenceCoordinate(SEG_A, 3),
            date(2027, 4, 30),
        ),
        (
            2,
            OccurrenceCoordinate(SEG_E, 5),
            OccurrenceCoordinate(SEG_A, 5),
            date(2027, 6, 30),
        ),
    ]
    for removed in preview.removed_source_slots:
        assert removed.occurrence_id == lineage.occurrence_identity_at(
            removed.origin_coordinate.index
        )

    # Immutability, determinism, and zero source/lineage mutation
    second = preview_multi_source_date_mapping(
        (SourceSelection(seg_b), SourceSelection(seg_d), SourceSelection(seg_e)),
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 3),
    )
    assert preview == second
    assert lineage.active_segments == before_active
    assert lineage.retired_segments == before_retired
    assert lineage.descriptor_ids == before_ids

    with pytest.raises(FrozenInstanceError):
        preview.target_slots = ()  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        preview.target_slots[0].target_index = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        preview.removed_source_slots[0].source_order = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        preview.sources[0].slice = None  # type: ignore[misc]


def test_rejects_duplicate_source_descriptors_identities_and_target_uuid_reuse() -> (
    None
):
    rule_a = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=6)
    root_a = RecurrenceSegment(SEG_A, rule_a, SegmentSlice(0, 6))
    split_a = split_segment(root_a, 3, earlier_segment_id=SEG_B, later_segment_id=SEG_C)
    assert split_a.earlier is not None
    seg_b = split_a.earlier
    seg_c = split_a.later

    rule_x = RecurrenceRule(Frequency.DAILY, date(2027, 2, 1), 1, max_occurrences=4)
    root_x = RecurrenceSegment(SEG_X, rule_x, SegmentSlice(0, 4))
    seg_y = split_segment(root_x, 0, later_segment_id=SEG_Y).later
    seg_z = split_segment(seg_y, 0, later_segment_id=SEG_Z).later

    target_rule = RecurrenceRule(
        Frequency.DAILY, date(2027, 3, 1), 1, max_occurrences=2
    )

    # 1. Duplicate source descriptor UUID (even with disjoint sub-slices)
    with pytest.raises(ValueError, match="Duplicate source segment descriptor"):
        preview_multi_source_date_mapping(
            (
                SourceSelection(root_a, SegmentSlice(0, 3)),
                SourceSelection(root_a, SegmentSlice(3, 6)),
            ),
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 2),
        )

    # 2. Duplicate source birth identity (overlapping copy siblings from root_a),
    # rejected even though target_rule is in March and does not touch January dates!
    overlap_copy = RecurrenceSegment(
        SEG_D,
        rule_a,
        SegmentSlice(2, 5),
        source=CopySourceEdge(root_a, SegmentSlice(2, 5)),
    )
    with pytest.raises(ValueError, match="Duplicate source occurrence identity"):
        preview_multi_source_date_mapping(
            (SourceSelection(seg_b), SourceSelection(overlap_copy)),
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 2),
        )

    # 3. Duplicate birth identity when ancestor root_a and child seg_b both appear
    with pytest.raises(ValueError, match="Duplicate source occurrence identity"):
        preview_multi_source_date_mapping(
            (SourceSelection(root_a, SegmentSlice(0, 2)), SourceSelection(seg_b)),
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 2),
        )

    # 4. Target UUID reuse across ANY active source or ANY ancestor of ANY source
    for reused_id in (SEG_A, SEG_B, SEG_C, SEG_X, SEG_Y, SEG_Z):
        with pytest.raises(ValueError, match="cannot reuse"):
            preview_multi_source_date_mapping(
                (
                    SourceSelection(seg_b),
                    SourceSelection(seg_c),
                    SourceSelection(seg_z),
                ),
                target_segment_id=reused_id,
                target_rule=target_rule,
                target_slice=SegmentSlice(0, 2),
            )


def test_rejects_invalid_multi_source_inputs() -> None:
    rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=4)
    seg = RecurrenceSegment(SEG_A, rule, SegmentSlice(1, 4))
    valid_sources = (SourceSelection(seg),)

    # Invalid SourceSelection construction
    with pytest.raises(ValueError):
        SourceSelection("not-a-segment")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        SourceSelection(seg, (1, 4))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        SourceSelection(seg, SegmentSlice(0, 4))  # starts before seg.slice
    with pytest.raises(ValueError):
        SourceSelection(seg, SegmentSlice(1, 5))  # ends after seg.slice

    # Invalid sources collection
    for bad_sources in ([], (), "sources", b"sources", 123, None, [seg]):
        with pytest.raises(ValueError):
            preview_multi_source_date_mapping(
                bad_sources,  # type: ignore[arg-type]
                target_segment_id=SEG_TARGET,
                target_rule=rule,
                target_slice=SegmentSlice(0, 4),
            )

    # Invalid target parameters
    with pytest.raises(ValueError):
        preview_multi_source_date_mapping(
            valid_sources,
            target_segment_id="not-a-uuid",  # type: ignore[arg-type]
            target_rule=rule,
            target_slice=SegmentSlice(0, 4),
        )
    with pytest.raises(ValueError):
        preview_multi_source_date_mapping(
            valid_sources,
            target_segment_id=SEG_TARGET,
            target_rule="not-a-rule",  # type: ignore[arg-type]
            target_slice=SegmentSlice(0, 4),
        )
    with pytest.raises(ValueError):
        preview_multi_source_date_mapping(
            valid_sources,
            target_segment_id=SEG_TARGET,
            target_rule=rule,
            target_slice=(0, 4),  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        preview_multi_source_date_mapping(
            valid_sources,
            target_segment_id=SEG_TARGET,
            target_rule=rule,
            target_slice=SegmentSlice(0, 5),  # exceeds max_occurrences=4
        )


def test_rejects_conflicting_ancestor_descriptors_sharing_uuid() -> None:
    # Review counterexample: two distinct ancestors with the SAME UUID (SEG_X),
    # non-overlapping dates (Jan 1..2 vs Jan 3..4), different immutable rules.
    ancestor_a = RecurrenceSegment(
        SEG_X,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 1), 1, max_occurrences=2),
        SegmentSlice(0, 2),
    )
    ancestor_b = RecurrenceSegment(
        SEG_X,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 3), 1, max_occurrences=2),
        SegmentSlice(0, 2),
    )
    child_from_a = split_segment(ancestor_a, 0, later_segment_id=SEG_B).later
    child_from_b = split_segment(ancestor_b, 0, later_segment_id=SEG_C).later

    target_jan = RecurrenceRule(Frequency.DAILY, date(2027, 1, 1), 1, max_occurrences=4)
    with pytest.raises(ValueError, match="Conflicting descriptor definitions"):
        preview_multi_source_date_mapping(
            (SourceSelection(child_from_a), SourceSelection(child_from_b)),
            target_segment_id=SEG_TARGET,
            target_rule=target_jan,
            target_slice=SegmentSlice(0, 4),
        )

    # Also rejected when target dates don't touch either ancestor's dates at all
    target_mar = RecurrenceRule(Frequency.DAILY, date(2027, 3, 1), 1, max_occurrences=2)
    with pytest.raises(ValueError, match="Conflicting descriptor definitions"):
        preview_multi_source_date_mapping(
            (SourceSelection(child_from_a), SourceSelection(child_from_b)),
            target_segment_id=SEG_TARGET,
            target_rule=target_mar,
            target_slice=SegmentSlice(0, 2),
        )

    # Conflicting ancestor descriptors with the SAME rule but DIFFERENT slices
    shared_rule = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 1), 1, max_occurrences=4
    )
    ancestor_slice_1 = RecurrenceSegment(SEG_X, shared_rule, SegmentSlice(0, 2))
    ancestor_slice_2 = RecurrenceSegment(SEG_X, shared_rule, SegmentSlice(2, 4))
    child_slice_1 = split_segment(ancestor_slice_1, 0, later_segment_id=SEG_D).later
    child_slice_2 = split_segment(ancestor_slice_2, 2, later_segment_id=SEG_E).later
    with pytest.raises(ValueError, match="Conflicting descriptor definitions"):
        preview_multi_source_date_mapping(
            (SourceSelection(child_slice_1), SourceSelection(child_slice_2)),
            target_segment_id=SEG_TARGET,
            target_rule=target_jan,
            target_slice=SegmentSlice(0, 4),
        )

    # Active source segment sharing UUID with a conflicting ancestor of another source
    with pytest.raises(ValueError, match="Conflicting descriptor definitions"):
        preview_multi_source_date_mapping(
            (SourceSelection(ancestor_a), SourceSelection(child_from_b)),
            target_segment_id=SEG_TARGET,
            target_rule=target_jan,
            target_slice=SegmentSlice(0, 4),
        )

    # Positive control: two descendants referencing the same valid ancestor definition
    valid_root = RecurrenceSegment(SEG_X, shared_rule, SegmentSlice(0, 4))
    valid_split = split_segment(
        valid_root, 2, earlier_segment_id=SEG_B, later_segment_id=SEG_C
    )
    assert valid_split.earlier is not None
    valid_preview = preview_multi_source_date_mapping(
        (SourceSelection(valid_split.earlier), SourceSelection(valid_split.later)),
        target_segment_id=SEG_TARGET,
        target_rule=target_jan,
        target_slice=SegmentSlice(0, 4),
    )
    _assert_multi_source_invariants(valid_preview)
    assert len(valid_preview.preserved_slots) == 4
    assert [s.origin_coordinate for s in valid_preview.preserved_slots] == [
        OccurrenceCoordinate(SEG_X, i) for i in range(4)
    ]
