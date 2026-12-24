from dataclasses import FrozenInstanceError
from datetime import date
from itertools import pairwise
from uuid import UUID

import pytest

from verification.recurrence.dormant_ancestry_oracle import (
    DormantAncestryTargetSlot,
    MappingResolutionKind,
    TwoStepStructuralMappingPreview,
    preview_two_step_structural_mapping,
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
    return UUID(int=0x30000000_0000_4000_8000_000000000000 + n)


SEG_ROOT = _uuid(1)
SEG_EARLY = _uuid(2)
SEG_LATER = _uuid(3)
SEG_MIDDLE = _uuid(4)
SEG_TAIL = _uuid(5)
SEG_A = _uuid(10)
SEG_B = _uuid(20)
SEG_C = _uuid(30)

MON_JAN_4 = date(2027, 1, 4)


def _assert_two_step_invariants(preview: TwoStepStructuralMappingPreview) -> None:
    expected_target_indices = list(
        range(
            preview.target_slice.start_index,
            preview.target_slice.end_index_exclusive,
        )
    )
    assert [s.target_index for s in preview.target_slots] == expected_target_indices
    assert len({s.occurrence_id for s in preview.target_slots}) == len(
        preview.target_slots
    )

    first_b_by_index = {
        slot.target_index: slot for slot in preview.first_step.target_slots
    }
    dormant_a_by_index = {
        slot.source_index: slot for slot in preview.first_step.removed_source_slots
    }

    for slot in preview.target_slots:
        assert isinstance(slot, DormantAncestryTargetSlot)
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
            assert slot.intermediate_index is not None
            assert slot.intermediate_index in preview.intermediate_source_slice
            b_slot = first_b_by_index[slot.intermediate_index]
            assert slot.occurrence_id == b_slot.occurrence_id
            assert slot.origin_segment_id == b_slot.origin_segment_id
            assert slot.origin_nominal_date == b_slot.origin_nominal_date
            assert slot.origin_coordinate == b_slot.origin_coordinate
            assert slot.ancestor_source_index == b_slot.source_index
        elif slot.resolution == MappingResolutionKind.DORMANT:
            assert slot.is_direct is False
            assert slot.is_dormant_restored is True
            assert slot.is_new is False
            assert slot.is_preserved is True
            assert slot.intermediate_index is None
            assert slot.ancestor_source_index is not None
            assert slot.ancestor_source_index in preview.first_step.source_slice
            dormant_a = dormant_a_by_index[slot.ancestor_source_index]
            assert slot.occurrence_id == dormant_a.occurrence_id
            assert slot.origin_segment_id == dormant_a.origin_coordinate.segment_id
            assert slot.origin_nominal_date == dormant_a.nominal_date
            assert slot.origin_coordinate == dormant_a.origin_coordinate
        else:
            assert slot.resolution == MappingResolutionKind.NEW
            assert slot.is_direct is False
            assert slot.is_dormant_restored is False
            assert slot.is_new is True
            assert slot.is_preserved is False
            assert slot.intermediate_index is None
            assert slot.ancestor_source_index is None
            assert slot.origin_segment_id == preview.target_segment_id
            assert slot.origin_coordinate == OccurrenceCoordinate(
                preview.target_segment_id, slot.target_index
            )

    # Partition completeness across direct, dormant, and new slots
    assert len(preview.direct_slots) + len(preview.dormant_restored_slots) + len(
        preview.new_slots
    ) == len(preview.target_slots)
    assert len(preview.preserved_slots) == (
        len(preview.direct_slots) + len(preview.dormant_restored_slots)
    )

    # Direct B survivor ordering (strictly increasing, one-to-one)
    direct_b_indices = [
        s.intermediate_index
        for s in preview.direct_slots
        if s.intermediate_index is not None
    ]
    assert len(direct_b_indices) == len(preview.direct_slots)
    assert all(a < b for a, b in pairwise(direct_b_indices))

    # Dormant A survivor ordering (strictly increasing, one-to-one)
    dormant_a_indices = [
        s.ancestor_source_index
        for s in preview.dormant_restored_slots
        if s.ancestor_source_index is not None
    ]
    assert len(dormant_a_indices) == len(preview.dormant_restored_slots)
    assert all(a < b for a, b in pairwise(dormant_a_indices))

    # Combined A-lineage survivor ordering across direct-from-A + dormant-from-A
    combined_a_indices = [
        s.ancestor_source_index
        for s in preview.target_slots
        if s.ancestor_source_index is not None
    ]
    assert all(a < b for a, b in pairwise(combined_a_indices))

    # Removed B slots are strictly increasing and complement direct B matches
    removed_b_indices = [
        r.intermediate_index for r in preview.removed_intermediate_slots
    ]
    assert all(a < b for a, b in pairwise(removed_b_indices))
    assert set(direct_b_indices).isdisjoint(removed_b_indices)
    expected_b_indices = set(
        range(
            preview.intermediate_source_slice.start_index,
            preview.intermediate_source_slice.end_index_exclusive,
        )
    )
    assert set(direct_b_indices) | set(removed_b_indices) == expected_b_indices

    for removed in preview.removed_intermediate_slots:
        b_slot = first_b_by_index[removed.intermediate_index]
        assert removed.nominal_date == b_slot.nominal_date
        assert removed.occurrence_id == b_slot.occurrence_id
        assert removed.origin_segment_id == b_slot.origin_segment_id
        assert removed.origin_nominal_date == b_slot.origin_nominal_date
        assert removed.origin_coordinate == b_slot.origin_coordinate
        assert removed.ancestor_source_index == b_slot.source_index


def test_daily_to_mon_wed_fri_to_daily_restores_all_original_identities() -> None:
    # A: Daily Mon Jan 4 .. Sun Jan 10, 2027 (A0..A6)
    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=7)
    segment_a = RecurrenceSegment(SEG_A, daily_rule, SegmentSlice(0, 7))

    # B: Weekly Mon/Wed/Fri (B0=Mon, B1=Wed, B2=Fri)
    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )

    # C: Daily again Mon Jan 4 .. Sun Jan 10, 2027 (C0..C6)
    preview = preview_two_step_structural_mapping(
        segment_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_rule,
        intermediate_slice=SegmentSlice(0, 3),
        target_segment_id=SEG_C,
        target_rule=daily_rule,
        target_slice=SegmentSlice(0, 7),
    )

    _assert_two_step_invariants(preview)

    # Reuses the exact existing A -> B structural preview
    expected_first_step = preview_structural_date_mapping(
        segment_a,
        target_segment_id=SEG_B,
        target_rule=mwf_rule,
        target_slice=SegmentSlice(0, 3),
    )
    assert preview.first_step == expected_first_step
    assert preview.intermediate_source_slice == SegmentSlice(0, 3)
    assert preview.target_segment_id == SEG_C

    # Direct survivors: Mon (0), Wed (2), Fri (4)
    assert [
        (s.target_index, s.intermediate_index, s.ancestor_source_index, s.nominal_date)
        for s in preview.direct_slots
    ] == [
        (0, 0, 0, date(2027, 1, 4)),
        (2, 1, 2, date(2027, 1, 6)),
        (4, 2, 4, date(2027, 1, 8)),
    ]

    # Dormant restorations: Tue (1), Thu (3), Sat (5), Sun (6)
    assert [
        (s.target_index, s.ancestor_source_index, s.nominal_date)
        for s in preview.dormant_restored_slots
    ] == [
        (1, 1, date(2027, 1, 5)),
        (3, 3, date(2027, 1, 7)),
        (5, 5, date(2027, 1, 9)),
        (6, 6, date(2027, 1, 10)),
    ]

    assert preview.new_slots == ()
    assert preview.removed_intermediate_slots == ()

    # Every single slot in C recovers its original A birth date, coordinate, and UUID
    for idx, slot in enumerate(preview.target_slots):
        expected_date = segment_nominal_date_at(segment_a, idx)
        assert slot.nominal_date == expected_date
        assert slot.origin_nominal_date == expected_date
        assert slot.origin_segment_id == SEG_A
        assert slot.origin_coordinate == OccurrenceCoordinate(SEG_A, idx)
        assert slot.occurrence_id == resolve_occurrence_identity(segment_a, idx)
        assert slot.occurrence_id == derive_occurrence_identity(SEG_A, expected_date)


def test_preserves_b_introduced_identities_restores_dormant_a_and_creates_new_c() -> (
    None
):
    # A: Weekly Mon/Wed/Fri (Jan 4=A0, Jan 6=A1, Jan 8=A2)
    rule_a = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    segment_a = RecurrenceSegment(SEG_A, rule_a, SegmentSlice(0, 3))

    # B: Weekly Mon/Tue/Thu/Fri ->
    # B0=Mon Jan 4 (from A0), B1=Tue Jan 5 (NEW in B),
    # B2=Thu Jan 7 (NEW in B), B3=Fri Jan 8 (from A2).
    # Dormant from A: A1=Wed Jan 6.
    rule_b = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 1, 3, 4), max_occurrences=4
    )

    # C: Weekly Mon/Tue/Wed/Sat ->
    # C0=Mon Jan 4 (DIRECT from B0 -> birth A0)
    # C1=Tue Jan 5 (DIRECT from B1 -> birth B1, introduced in B!)
    # C2=Wed Jan 6 (DORMANT from A1 -> birth A1)
    # C3=Sat Jan 9 (NEW in C -> birth C3)
    # Removed B slots: B2=Thu Jan 7 (birth B2), B3=Fri Jan 8 (birth A2)
    rule_c = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 1, 2, 5), max_occurrences=4
    )

    preview = preview_two_step_structural_mapping(
        segment_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=rule_b,
        intermediate_slice=SegmentSlice(0, 4),
        target_segment_id=SEG_C,
        target_rule=rule_c,
        target_slice=SegmentSlice(0, 4),
    )

    _assert_two_step_invariants(preview)

    c0, c1, c2, c3 = preview.target_slots

    # C0: Direct B survivor originally born in A
    assert c0.resolution == MappingResolutionKind.DIRECT
    assert c0.intermediate_index == 0
    assert c0.ancestor_source_index == 0
    assert c0.origin_segment_id == SEG_A
    assert c0.origin_coordinate == OccurrenceCoordinate(SEG_A, 0)
    assert c0.occurrence_id == derive_occurrence_identity(SEG_A, date(2027, 1, 4))

    # C1: Direct B survivor originally introduced in B
    assert c1.resolution == MappingResolutionKind.DIRECT
    assert c1.intermediate_index == 1
    assert c1.ancestor_source_index is None
    assert c1.origin_segment_id == SEG_B
    assert c1.origin_coordinate == OccurrenceCoordinate(SEG_B, 1)
    assert c1.occurrence_id == derive_occurrence_identity(SEG_B, date(2027, 1, 5))

    # C2: Dormant restoration from A
    assert c2.resolution == MappingResolutionKind.DORMANT
    assert c2.intermediate_index is None
    assert c2.ancestor_source_index == 1
    assert c2.origin_segment_id == SEG_A
    assert c2.origin_coordinate == OccurrenceCoordinate(SEG_A, 1)
    assert c2.occurrence_id == derive_occurrence_identity(SEG_A, date(2027, 1, 6))

    # C3: Genuinely new identity in C
    assert c3.resolution == MappingResolutionKind.NEW
    assert c3.intermediate_index is None
    assert c3.ancestor_source_index is None
    assert c3.origin_segment_id == SEG_C
    assert c3.origin_coordinate == OccurrenceCoordinate(SEG_C, 3)
    assert c3.occurrence_id == derive_occurrence_identity(SEG_C, date(2027, 1, 9))

    # Removed B slots include both B-born (Thu Jan 7) and A-born (Fri Jan 8) slots
    assert len(preview.removed_intermediate_slots) == 2
    rem_b2, rem_b3 = preview.removed_intermediate_slots
    assert rem_b2.intermediate_index == 2
    assert rem_b2.nominal_date == date(2027, 1, 7)
    assert rem_b2.origin_segment_id == SEG_B
    assert rem_b2.origin_coordinate == OccurrenceCoordinate(SEG_B, 2)
    assert rem_b2.ancestor_source_index is None
    assert rem_b2.occurrence_id == derive_occurrence_identity(SEG_B, date(2027, 1, 7))

    assert rem_b3.intermediate_index == 3
    assert rem_b3.nominal_date == date(2027, 1, 8)
    assert rem_b3.origin_segment_id == SEG_A
    assert rem_b3.origin_coordinate == OccurrenceCoordinate(SEG_A, 2)
    assert rem_b3.ancestor_source_index == 2
    assert rem_b3.occurrence_id == derive_occurrence_identity(SEG_A, date(2027, 1, 8))


def test_zero_overlap_intermediate_step_restores_dormant_a_and_preserves_b() -> None:
    # A: Mon/Wed/Fri (Jan 4, Jan 6, Jan 8)
    rule_a = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    segment_a = RecurrenceSegment(SEG_A, rule_a, SegmentSlice(0, 3))

    # B: Tue/Thu (Jan 5, Jan 7) — zero overlap with A, all of A is dormant
    rule_b = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(1, 3), max_occurrences=2
    )

    # C1: Daily Mon..Fri -> Mon/Wed/Fri dormant from A, Tue/Thu direct from B
    rule_c_daily = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    preview_daily = preview_two_step_structural_mapping(
        segment_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=rule_b,
        intermediate_slice=SegmentSlice(0, 2),
        target_segment_id=SEG_C,
        target_rule=rule_c_daily,
        target_slice=SegmentSlice(0, 5),
    )
    _assert_two_step_invariants(preview_daily)
    assert preview_daily.first_step.preserved_slots == ()
    assert [s.resolution for s in preview_daily.target_slots] == [
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.DIRECT,
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.DIRECT,
        MappingResolutionKind.DORMANT,
    ]
    assert [s.origin_coordinate for s in preview_daily.target_slots] == [
        OccurrenceCoordinate(SEG_A, 0),
        OccurrenceCoordinate(SEG_B, 0),
        OccurrenceCoordinate(SEG_A, 1),
        OccurrenceCoordinate(SEG_B, 1),
        OccurrenceCoordinate(SEG_A, 2),
    ]
    assert preview_daily.removed_intermediate_slots == ()

    # C2: Back to Mon/Wed/Fri only -> all 3 dormant from A, both B slots removed
    preview_mwf = preview_two_step_structural_mapping(
        segment_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=rule_b,
        intermediate_slice=SegmentSlice(0, 2),
        target_segment_id=SEG_C,
        target_rule=rule_a,
        target_slice=SegmentSlice(0, 3),
    )
    _assert_two_step_invariants(preview_mwf)
    assert preview_mwf.direct_slots == ()
    assert len(preview_mwf.dormant_restored_slots) == 3
    assert preview_mwf.new_slots == ()
    assert [
        (r.intermediate_index, r.nominal_date, r.origin_coordinate)
        for r in preview_mwf.removed_intermediate_slots
    ] == [
        (0, date(2027, 1, 5), OccurrenceCoordinate(SEG_B, 0)),
        (1, date(2027, 1, 7), OccurrenceCoordinate(SEG_B, 1)),
    ]


def test_all_direct_and_all_new_boundary_cases() -> None:
    daily_a = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=7)
    segment_a = RecurrenceSegment(SEG_A, daily_a, SegmentSlice(0, 7))
    mwf_b = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )

    # All direct: every-2-days Mon/Wed/Fri matches B exactly (no dormant, no new)
    every_two_c = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=3)
    all_direct = preview_two_step_structural_mapping(
        segment_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_b,
        intermediate_slice=SegmentSlice(0, 3),
        target_segment_id=SEG_C,
        target_rule=every_two_c,
        target_slice=SegmentSlice(0, 3),
    )
    _assert_two_step_invariants(all_direct)
    assert len(all_direct.direct_slots) == 3
    assert all_direct.dormant_restored_slots == ()
    assert all_direct.new_slots == ()
    assert all_direct.removed_intermediate_slots == ()

    # All new: completely disjoint calendar windows (Jan -> Feb -> Mar)
    feb_b = RecurrenceRule(Frequency.DAILY, date(2027, 2, 1), 1, max_occurrences=3)
    mar_c = RecurrenceRule(Frequency.DAILY, date(2027, 3, 1), 1, max_occurrences=2)
    all_new = preview_two_step_structural_mapping(
        segment_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=feb_b,
        intermediate_slice=SegmentSlice(0, 3),
        target_segment_id=SEG_C,
        target_rule=mar_c,
        target_slice=SegmentSlice(0, 2),
    )
    _assert_two_step_invariants(all_new)
    assert all_new.direct_slots == ()
    assert all_new.dormant_restored_slots == ()
    assert len(all_new.new_slots) == 2
    assert [r.intermediate_index for r in all_new.removed_intermediate_slots] == [
        0,
        1,
        2,
    ]


def test_preserves_copy_ancestry_and_never_restores_out_of_scope_siblings() -> None:
    # Multi-level copy lineage:
    # Root [0, 7) (Mon Jan 4..Sun Jan 10)
    #   -> Early [0, 2) (Mon, Tue) + Later [2, 7) (Wed..Sun)
    #   -> Middle [2, 6) (Wed, Thu, Fri, Sat) + Tail [6, 7) (Sun)
    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=7)
    root = RecurrenceSegment(SEG_ROOT, daily_rule, SegmentSlice(0, 7))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 2, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    lineage = lineage.split_segment(
        SEG_LATER, 6, earlier_segment_id=SEG_MIDDLE, later_segment_id=SEG_TAIL
    )
    seg_middle = lineage.descriptors[SEG_MIDDLE]
    assert seg_middle.slice == SegmentSlice(2, 6)  # Wed..Sat

    # B replaces Middle with Wed/Fri (Jan 6, Jan 8); Thu (3) and Sat (5) become dormant
    wf_rule = RecurrenceRule(
        Frequency.WEEKLY, date(2027, 1, 6), 1, weekdays=(2, 4), max_occurrences=2
    )

    # C expands to full Daily Mon Jan 4..Sun Jan 10 [0, 7)
    preview = preview_two_step_structural_mapping(
        seg_middle,
        intermediate_segment_id=SEG_B,
        intermediate_rule=wf_rule,
        intermediate_slice=SegmentSlice(0, 2),
        target_segment_id=SEG_C,
        target_rule=daily_rule,
        target_slice=SegmentSlice(0, 7),
    )

    _assert_two_step_invariants(preview)

    # Out-of-scope siblings Mon (0), Tue (1), Sun (6) MUST NOT restore SEG_ROOT!
    assert [s.target_index for s in preview.new_slots] == [0, 1, 6]
    for out_of_scope_idx in (0, 1, 6):
        slot = preview.target_slots[out_of_scope_idx]
        assert slot.resolution == MappingResolutionKind.NEW
        assert slot.origin_segment_id == SEG_C
        assert slot.occurrence_id != lineage.occurrence_identity_at(out_of_scope_idx)

    # In-scope Wed (2) and Fri (4) are DIRECT survivors tracing back to SEG_ROOT
    assert [
        (s.target_index, s.origin_coordinate, s.occurrence_id)
        for s in preview.direct_slots
    ] == [
        (2, OccurrenceCoordinate(SEG_ROOT, 2), lineage.occurrence_identity_at(2)),
        (4, OccurrenceCoordinate(SEG_ROOT, 4), lineage.occurrence_identity_at(4)),
    ]

    # In-scope Thu (3) and Sat (5) are DORMANT restorations tracing back to SEG_ROOT
    assert [
        (s.target_index, s.origin_coordinate, s.occurrence_id)
        for s in preview.dormant_restored_slots
    ] == [
        (3, OccurrenceCoordinate(SEG_ROOT, 3), lineage.occurrence_identity_at(3)),
        (5, OccurrenceCoordinate(SEG_ROOT, 5), lineage.occurrence_identity_at(5)),
    ]

    # Descriptor UUID uniqueness rejects SEG_ROOT, SEG_LATER, SEG_MIDDLE, and SEG_B
    for reused_id in (SEG_ROOT, SEG_LATER, SEG_MIDDLE, SEG_B):
        with pytest.raises(ValueError, match="cannot reuse"):
            preview_two_step_structural_mapping(
                seg_middle,
                intermediate_segment_id=SEG_B,
                intermediate_rule=wf_rule,
                intermediate_slice=SegmentSlice(0, 2),
                target_segment_id=reused_id,
                target_rule=daily_rule,
                target_slice=SegmentSlice(0, 7),
            )


def test_respects_selected_source_slice_for_a_and_never_restores_out_of_slice_a() -> (
    None
):
    # A covers Jan 4..13 ([0, 10)), but only source_slice [2, 7) (Jan 6..10) is edited!
    daily_10 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=10)
    segment_a = RecurrenceSegment(SEG_A, daily_10, SegmentSlice(0, 10))

    # B keeps Wed Jan 6 and Fri Jan 8; Thu Jan 7 (3), Sat Jan 9 (5), Sun Jan 10 (6)
    # are dormant in [2, 7). Indices 0, 1, 7, 8, 9 of A are out of scope!
    wf_rule = RecurrenceRule(
        Frequency.WEEKLY, date(2027, 1, 6), 1, weekdays=(2, 4), max_occurrences=2
    )

    preview = preview_two_step_structural_mapping(
        segment_a,
        source_slice=SegmentSlice(2, 7),
        intermediate_segment_id=SEG_B,
        intermediate_rule=wf_rule,
        intermediate_slice=SegmentSlice(0, 2),
        target_segment_id=SEG_C,
        target_rule=daily_10,
        target_slice=SegmentSlice(0, 10),
    )

    _assert_two_step_invariants(preview)
    assert preview.first_step.source_slice == SegmentSlice(2, 7)
    assert [s.target_index for s in preview.direct_slots] == [2, 4]
    assert [s.target_index for s in preview.dormant_restored_slots] == [3, 5, 6]
    assert [s.target_index for s in preview.new_slots] == [0, 1, 7, 8, 9]
    for idx in (0, 1, 7, 8, 9):
        assert preview.target_slots[idx].occurrence_id != resolve_occurrence_identity(
            segment_a, idx
        )


def test_rejects_partial_intermediate_source_slice_and_allows_full_slice() -> None:
    # A: Daily Mon Jan 4 .. Sun Jan 10 (A0..A6)
    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=7)
    segment_a = RecurrenceSegment(SEG_A, daily_rule, SegmentSlice(0, 7))

    # B: Weekly Mon/Wed/Fri (B0=Jan 4 [A0], B1=Jan 6 [A2], B2=Jan 8 [A4])
    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )

    # 1. Explicit full intermediate_source_slice matches default (None) behavior
    explicit_full = preview_two_step_structural_mapping(
        segment_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_rule,
        intermediate_slice=SegmentSlice(0, 3),
        intermediate_source_slice=SegmentSlice(0, 3),
        target_segment_id=SEG_C,
        target_rule=daily_rule,
        target_slice=SegmentSlice(0, 7),
    )
    default_full = preview_two_step_structural_mapping(
        segment_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_rule,
        intermediate_slice=SegmentSlice(0, 3),
        target_segment_id=SEG_C,
        target_rule=daily_rule,
        target_slice=SegmentSlice(0, 7),
    )
    _assert_two_step_invariants(explicit_full)
    assert explicit_full == default_full

    # 2. Any partial intermediate_source_slice (prefix, middle, suffix) is rejected
    for partial_slice in (
        SegmentSlice(0, 1),
        SegmentSlice(0, 2),
        SegmentSlice(1, 2),
        SegmentSlice(1, 3),
        SegmentSlice(2, 3),
    ):
        with pytest.raises(
            ValueError, match="Partial intermediate_source_slice is not supported"
        ):
            preview_two_step_structural_mapping(
                segment_a,
                intermediate_segment_id=SEG_B,
                intermediate_rule=mwf_rule,
                intermediate_slice=SegmentSlice(0, 3),
                intermediate_source_slice=partial_slice,
                target_segment_id=SEG_C,
                target_rule=daily_rule,
                target_slice=SegmentSlice(0, 7),
            )

    # 3. Non-zero intermediate_slice [1, 3) works for full slice, rejects partial [2, 3)
    nonzero_b_full = preview_two_step_structural_mapping(
        segment_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_rule,
        intermediate_slice=SegmentSlice(1, 3),
        intermediate_source_slice=SegmentSlice(1, 3),
        target_segment_id=SEG_C,
        target_rule=daily_rule,
        target_slice=SegmentSlice(0, 7),
    )
    _assert_two_step_invariants(nonzero_b_full)
    assert [s.target_index for s in nonzero_b_full.direct_slots] == [2, 4]
    assert [s.target_index for s in nonzero_b_full.dormant_restored_slots] == [
        0,
        1,
        3,
        5,
        6,
    ]

    with pytest.raises(
        ValueError, match="Partial intermediate_source_slice is not supported"
    ):
        preview_two_step_structural_mapping(
            segment_a,
            intermediate_segment_id=SEG_B,
            intermediate_rule=mwf_rule,
            intermediate_slice=SegmentSlice(1, 3),
            intermediate_source_slice=SegmentSlice(2, 3),
            target_segment_id=SEG_C,
            target_rule=daily_rule,
            target_slice=SegmentSlice(0, 7),
        )


def test_monthly_clamping_and_yearly_leap_day_dormant_restoration() -> None:
    # 1. Monthly Jan 31 (interval 1) -> Monthly Jan 31 (interval 2) -> interval 1
    monthly_1 = RecurrenceRule(
        Frequency.MONTHLY, date(2027, 1, 31), 1, max_occurrences=6
    )
    monthly_2 = RecurrenceRule(
        Frequency.MONTHLY, date(2027, 1, 31), 2, max_occurrences=3
    )
    seg_monthly = RecurrenceSegment(SEG_A, monthly_1, SegmentSlice(0, 6))

    clamped_roundtrip = preview_two_step_structural_mapping(
        seg_monthly,
        intermediate_segment_id=SEG_B,
        intermediate_rule=monthly_2,
        intermediate_slice=SegmentSlice(0, 3),
        target_segment_id=SEG_C,
        target_rule=monthly_1,
        target_slice=SegmentSlice(0, 6),
    )
    _assert_two_step_invariants(clamped_roundtrip)
    assert [s.nominal_date for s in clamped_roundtrip.direct_slots] == [
        date(2027, 1, 31),
        date(2027, 3, 31),
        date(2027, 5, 31),
    ]
    assert [s.nominal_date for s in clamped_roundtrip.dormant_restored_slots] == [
        date(2027, 2, 28),
        date(2027, 4, 30),
        date(2027, 6, 30),
    ]
    assert clamped_roundtrip.new_slots == ()

    # 2. Monthly Jan 31 -> Monthly Feb 28 -> Monthly Jan 31:
    # Feb 28 direct; Jan 31/Mar 31/Apr 30 dormant; Mar 28/Apr 28 removed B slots
    monthly_4 = RecurrenceRule(
        Frequency.MONTHLY, date(2027, 1, 31), 1, max_occurrences=4
    )
    seg_m4 = RecurrenceSegment(SEG_A, monthly_4, SegmentSlice(0, 4))
    monthly_28 = RecurrenceRule(
        Frequency.MONTHLY, date(2027, 2, 28), 1, max_occurrences=3
    )

    clamp_shift = preview_two_step_structural_mapping(
        seg_m4,
        intermediate_segment_id=SEG_B,
        intermediate_rule=monthly_28,
        intermediate_slice=SegmentSlice(0, 3),
        target_segment_id=SEG_C,
        target_rule=monthly_4,
        target_slice=SegmentSlice(0, 4),
    )
    _assert_two_step_invariants(clamp_shift)
    assert [s.resolution for s in clamp_shift.target_slots] == [
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.DIRECT,
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.DORMANT,
    ]
    assert [
        (r.intermediate_index, r.nominal_date, r.origin_coordinate)
        for r in clamp_shift.removed_intermediate_slots
    ] == [
        (1, date(2027, 3, 28), OccurrenceCoordinate(SEG_B, 1)),
        (2, date(2027, 4, 28), OccurrenceCoordinate(SEG_B, 2)),
    ]

    # 3. Cross-frequency leap-day dormant restoration:
    # Monthly Jan 31, 2028 (Jan 31, Feb 29, Mar 31)
    # -> Yearly Jan 31, 2028 (2028-01-31 [A0], 2029-01-31 [B1])
    # -> Yearly Feb 29, 2028 (2028-02-29 [DORMANT A1], 2029-02-28 [NEW C1])
    leap_monthly = RecurrenceRule(
        Frequency.MONTHLY, date(2028, 1, 31), 1, max_occurrences=3
    )
    seg_leap = RecurrenceSegment(SEG_A, leap_monthly, SegmentSlice(0, 3))
    yearly_jan31 = RecurrenceRule(
        Frequency.YEARLY, date(2028, 1, 31), 1, max_occurrences=2
    )
    yearly_feb29 = RecurrenceRule(
        Frequency.YEARLY, date(2028, 2, 29), 1, max_occurrences=2
    )

    leap_preview = preview_two_step_structural_mapping(
        seg_leap,
        intermediate_segment_id=SEG_B,
        intermediate_rule=yearly_jan31,
        intermediate_slice=SegmentSlice(0, 2),
        target_segment_id=SEG_C,
        target_rule=yearly_feb29,
        target_slice=SegmentSlice(0, 2),
    )
    _assert_two_step_invariants(leap_preview)
    assert leap_preview.direct_slots == ()
    assert len(leap_preview.dormant_restored_slots) == 1
    assert leap_preview.dormant_restored_slots[0].nominal_date == date(2028, 2, 29)
    assert leap_preview.dormant_restored_slots[0].origin_coordinate == (
        OccurrenceCoordinate(SEG_A, 1)
    )
    assert len(leap_preview.new_slots) == 1
    assert leap_preview.new_slots[0].nominal_date == date(2029, 2, 28)
    assert [
        (r.intermediate_index, r.origin_coordinate)
        for r in leap_preview.removed_intermediate_slots
    ] == [
        (0, OccurrenceCoordinate(SEG_A, 0)),
        (1, OccurrenceCoordinate(SEG_B, 1)),
    ]


def test_immutability_determinism_and_no_source_or_lineage_mutation() -> None:
    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=7)
    root = RecurrenceSegment(SEG_ROOT, daily_rule, SegmentSlice(0, 7))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 1, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    seg_later = lineage.descriptors[SEG_LATER]

    before_active = lineage.active_segments
    before_retired = lineage.retired_segments
    before_ids = lineage.descriptor_ids

    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, date(2027, 1, 5), 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    target_rule = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 5), 1, max_occurrences=6
    )

    first = preview_two_step_structural_mapping(
        seg_later,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_rule,
        intermediate_slice=SegmentSlice(0, 3),
        target_segment_id=SEG_C,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 6),
    )
    second = preview_two_step_structural_mapping(
        seg_later,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_rule,
        intermediate_slice=SegmentSlice(0, 3),
        target_segment_id=SEG_C,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 6),
    )

    _assert_two_step_invariants(first)
    assert first == second
    assert lineage.active_segments == before_active
    assert lineage.retired_segments == before_retired
    assert lineage.descriptor_ids == before_ids

    assert isinstance(first.target_slots, tuple)
    assert isinstance(first.removed_intermediate_slots, tuple)
    with pytest.raises(FrozenInstanceError):
        first.target_slots = ()  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.target_slots[0].target_index = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.removed_intermediate_slots[0].intermediate_index = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.first_step.target_slots = ()  # type: ignore[misc]


def test_validates_descriptor_uuid_uniqueness_and_invalid_inputs() -> None:
    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    root = RecurrenceSegment(SEG_ROOT, daily_rule, SegmentSlice(0, 5))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 1, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_A
    )
    seg_a = lineage.descriptors[SEG_A]  # slice [1, 5), ancestor SEG_ROOT
    mwf_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )

    # 1. Intermediate UUID cannot reuse A or copy ancestor of A
    for bad_b_id in (SEG_ROOT, SEG_A):
        with pytest.raises(ValueError, match="cannot reuse"):
            preview_two_step_structural_mapping(
                seg_a,
                intermediate_segment_id=bad_b_id,
                intermediate_rule=mwf_rule,
                intermediate_slice=SegmentSlice(0, 3),
                target_segment_id=SEG_C,
                target_rule=daily_rule,
                target_slice=SegmentSlice(0, 5),
            )

    # 2. Target UUID cannot reuse B, A, or copy ancestor of A
    for bad_c_id in (SEG_ROOT, SEG_A, SEG_B):
        with pytest.raises(ValueError, match="cannot reuse"):
            preview_two_step_structural_mapping(
                seg_a,
                intermediate_segment_id=SEG_B,
                intermediate_rule=mwf_rule,
                intermediate_slice=SegmentSlice(0, 3),
                target_segment_id=bad_c_id,
                target_rule=daily_rule,
                target_slice=SegmentSlice(0, 5),
            )

    # 3. Invalid types and bounds
    with pytest.raises(ValueError):
        preview_two_step_structural_mapping(
            "not-a-segment",  # type: ignore[arg-type]
            intermediate_segment_id=SEG_B,
            intermediate_rule=mwf_rule,
            intermediate_slice=SegmentSlice(0, 3),
            target_segment_id=SEG_C,
            target_rule=daily_rule,
            target_slice=SegmentSlice(0, 5),
        )

    with pytest.raises(ValueError):
        preview_two_step_structural_mapping(
            seg_a,
            intermediate_segment_id=SEG_B,
            intermediate_rule=mwf_rule,
            intermediate_slice=SegmentSlice(0, 3),
            target_segment_id="not-a-uuid",  # type: ignore[arg-type]
            target_rule=daily_rule,
            target_slice=SegmentSlice(0, 5),
        )

    with pytest.raises(ValueError):
        preview_two_step_structural_mapping(
            seg_a,
            intermediate_segment_id=SEG_B,
            intermediate_rule=mwf_rule,
            intermediate_slice=SegmentSlice(0, 3),
            target_segment_id=SEG_C,
            target_rule="not-a-rule",  # type: ignore[arg-type]
            target_slice=SegmentSlice(0, 5),
        )

    with pytest.raises(ValueError):
        preview_two_step_structural_mapping(
            seg_a,
            intermediate_segment_id=SEG_B,
            intermediate_rule=mwf_rule,
            intermediate_slice=SegmentSlice(0, 3),
            target_segment_id=SEG_C,
            target_rule=daily_rule,
            target_slice=(0, 5),  # type: ignore[arg-type]
        )

    with pytest.raises(ValueError, match="exceeds target_rule bounds"):
        preview_two_step_structural_mapping(
            seg_a,
            intermediate_segment_id=SEG_B,
            intermediate_rule=mwf_rule,
            intermediate_slice=SegmentSlice(0, 3),
            target_segment_id=SEG_C,
            target_rule=daily_rule,
            target_slice=SegmentSlice(0, 6),  # max_occurrences=5
        )

    # Invalid source_slice for A (seg_a.slice is [1, 5))
    with pytest.raises(ValueError, match="contained within source_segment"):
        preview_two_step_structural_mapping(
            seg_a,
            source_slice=SegmentSlice(0, 5),
            intermediate_segment_id=SEG_B,
            intermediate_rule=mwf_rule,
            intermediate_slice=SegmentSlice(0, 3),
            target_segment_id=SEG_C,
            target_rule=daily_rule,
            target_slice=SegmentSlice(0, 5),
        )

    # Invalid intermediate_source_slice type & bounds (intermediate_slice is [1, 3))
    with pytest.raises(ValueError, match="SegmentSlice"):
        preview_two_step_structural_mapping(
            seg_a,
            intermediate_segment_id=SEG_B,
            intermediate_rule=mwf_rule,
            intermediate_slice=SegmentSlice(1, 3),
            intermediate_source_slice=(1, 3),  # type: ignore[arg-type]
            target_segment_id=SEG_C,
            target_rule=daily_rule,
            target_slice=SegmentSlice(0, 5),
        )

    for bad_b_slice in (SegmentSlice(0, 3), SegmentSlice(1, 4)):
        with pytest.raises(ValueError, match="contained within intermediate_slice"):
            preview_two_step_structural_mapping(
                seg_a,
                intermediate_segment_id=SEG_B,
                intermediate_rule=mwf_rule,
                intermediate_slice=SegmentSlice(1, 3),
                intermediate_source_slice=bad_b_slice,
                target_segment_id=SEG_C,
                target_rule=daily_rule,
                target_slice=SegmentSlice(0, 5),
            )


def test_finite_property_sweep_across_frequencies_and_slices() -> None:
    rules_and_slices = [
        (
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=14),
            SegmentSlice(0, 14),
            SegmentSlice(2, 12),
        ),
        (
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=8),
            SegmentSlice(0, 8),
            SegmentSlice(1, 7),
        ),
        (
            RecurrenceRule(
                Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=6
            ),
            SegmentSlice(0, 6),
            SegmentSlice(1, 5),
        ),
        (
            RecurrenceRule(
                Frequency.WEEKLY,
                date(2027, 1, 5),
                1,
                weekdays=(1, 3, 5),
                max_occurrences=6,
            ),
            SegmentSlice(0, 6),
            SegmentSlice(0, 4),
        ),
        (
            RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 1, max_occurrences=6),
            SegmentSlice(0, 6),
            SegmentSlice(1, 5),
        ),
        (
            RecurrenceRule(Frequency.YEARLY, date(2027, 1, 31), 1, max_occurrences=3),
            SegmentSlice(0, 3),
            SegmentSlice(0, 2),
        ),
    ]

    for rule_a, full_a, sub_a in rules_and_slices:
        seg_a = RecurrenceSegment(SEG_A, rule_a, full_a)
        for rule_b, full_b, _ in rules_and_slices:
            for rule_c, full_c, _ in rules_and_slices:
                for selected_a in (None, sub_a):
                    preview = preview_two_step_structural_mapping(
                        seg_a,
                        source_slice=selected_a,
                        intermediate_segment_id=SEG_B,
                        intermediate_rule=rule_b,
                        intermediate_slice=full_b,
                        target_segment_id=SEG_C,
                        target_rule=rule_c,
                        target_slice=full_c,
                    )
                    _assert_two_step_invariants(preview)
