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
    segment_nominal_date_at,
)
from verification.recurrence.structural_mapping_oracle import (
    StructuralMappingPreview,
    preview_structural_date_mapping,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0x20000000_0000_4000_8000_000000000000 + n)


SEG_A = _uuid(1)
SEG_B = _uuid(2)
SEG_C = _uuid(3)
SEG_D = _uuid(4)
SEG_E = _uuid(5)
SEG_TARGET = _uuid(100)

MON_JAN_4 = date(2027, 1, 4)
JAN_31 = date(2027, 1, 31)


def _assert_structural_invariants(preview: StructuralMappingPreview) -> None:
    # Every target slot has a mandatory birth coordinate matching origin_segment_id
    for slot in preview.target_slots:
        assert isinstance(slot.origin_coordinate, OccurrenceCoordinate)
        assert slot.origin_coordinate.segment_id == slot.origin_segment_id
        assert slot.occurrence_id == derive_occurrence_identity(
            slot.origin_segment_id, slot.origin_nominal_date
        )
        if not slot.is_preserved:
            assert slot.is_explicit_anchor is False
            assert slot.origin_nominal_date == slot.nominal_date
            assert slot.origin_coordinate == OccurrenceCoordinate(
                preview.target_segment_id, slot.target_index
            )
    expected_target_indices = list(
        range(
            preview.target_slice.start_index, preview.target_slice.end_index_exclusive
        )
    )
    assert [s.target_index for s in preview.target_slots] == expected_target_indices
    assert len({s.occurrence_id for s in preview.target_slots}) == len(
        preview.target_slots
    )

    # Preserved source indices are strictly increasing (survivor order + one-to-one)
    preserved_source_indices = [
        s.source_index for s in preview.preserved_slots if s.source_index is not None
    ]
    assert len(preserved_source_indices) == len(preview.preserved_slots)
    assert all(a < b for a, b in pairwise(preserved_source_indices))

    # Removed source indices are strictly increasing and complement preserved indices
    removed_source_indices = [r.source_index for r in preview.removed_source_slots]
    assert all(a < b for a, b in pairwise(removed_source_indices))
    assert set(preserved_source_indices).isdisjoint(removed_source_indices)
    expected_source_indices = set(
        range(
            preview.source_slice.start_index, preview.source_slice.end_index_exclusive
        )
    )
    assert (
        set(preserved_source_indices) | set(removed_source_indices)
        == expected_source_indices
    )


def test_daily_to_weekly_mon_wed_fri_preserves_identities_across_index_changes() -> (
    None
):
    # Daily Mon Jan 4 .. Fri Jan 8, 2027 (indices 0..4)
    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    source = RecurrenceSegment(SEG_A, daily_rule, SegmentSlice(0, 5))

    # Weekly Mon/Wed/Fri starting Mon Jan 4, 2027 (indices 0..2)
    weekly_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )

    preview = preview_structural_date_mapping(
        source,
        target_segment_id=SEG_TARGET,
        target_rule=weekly_rule,
        target_slice=SegmentSlice(0, 3),
    )

    _assert_structural_invariants(preview)
    assert preview.source_segment_id == SEG_A
    assert preview.target_segment_id == SEG_TARGET
    assert len(preview.preserved_slots) == 3
    assert len(preview.new_slots) == 0

    # Mon (0->0), Wed (2->1), Fri (4->2) preserve original birth identities
    expected_matches = [
        (0, 0, date(2027, 1, 4)),
        (1, 2, date(2027, 1, 6)),
        (2, 4, date(2027, 1, 8)),
    ]
    for slot, (target_idx, src_idx, expected_date) in zip(
        preview.target_slots, expected_matches, strict=True
    ):
        assert slot.target_index == target_idx
        assert slot.source_index == src_idx
        assert slot.nominal_date == expected_date
        assert slot.is_preserved is True
        assert slot.origin_segment_id == SEG_A
        assert slot.origin_coordinate == OccurrenceCoordinate(SEG_A, src_idx)
        assert slot.occurrence_id == resolve_occurrence_identity(source, src_idx)
        assert slot.occurrence_id == derive_occurrence_identity(SEG_A, expected_date)

    # Tue (1) and Thu (3) are removed source slots
    assert [(r.source_index, r.nominal_date) for r in preview.removed_source_slots] == [
        (1, date(2027, 1, 5)),
        (3, date(2027, 1, 7)),
    ]
    for removed in preview.removed_source_slots:
        assert removed.origin_coordinate == OccurrenceCoordinate(
            SEG_A, removed.source_index
        )
        assert removed.occurrence_id == resolve_occurrence_identity(
            source, removed.source_index
        )


def test_weekly_to_daily_generates_new_identities_for_new_slots() -> None:
    weekly_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    source = RecurrenceSegment(SEG_A, weekly_rule, SegmentSlice(0, 3))

    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    preview = preview_structural_date_mapping(
        source,
        target_segment_id=SEG_TARGET,
        target_rule=daily_rule,
        target_slice=SegmentSlice(0, 5),
    )

    _assert_structural_invariants(preview)
    assert len(preview.preserved_slots) == 3
    assert len(preview.new_slots) == 2
    assert preview.removed_source_slots == ()

    # Preserved: Mon (0->0), Wed (1->2), Fri (2->4)
    assert [
        (s.source_index, s.target_index, s.nominal_date)
        for s in preview.preserved_slots
    ] == [
        (0, 0, date(2027, 1, 4)),
        (1, 2, date(2027, 1, 6)),
        (2, 4, date(2027, 1, 8)),
    ]

    # New: Tue (target 1) and Thu (target 3) derive fresh UUIDv5 from SEG_TARGET
    for new_slot, expected_idx, expected_date in zip(
        preview.new_slots,
        (1, 3),
        (date(2027, 1, 5), date(2027, 1, 7)),
        strict=True,
    ):
        assert new_slot.target_index == expected_idx
        assert new_slot.nominal_date == expected_date
        assert new_slot.is_preserved is False
        assert new_slot.source_index is None
        assert new_slot.origin_coordinate == OccurrenceCoordinate(
            SEG_TARGET, expected_idx
        )
        assert new_slot.origin_segment_id == SEG_TARGET
        assert new_slot.occurrence_id == derive_occurrence_identity(
            SEG_TARGET, expected_date
        )


def test_monthly_clamping_interval_changes_and_yearly_conversion() -> None:
    # 1. Monthly Jan 31 interval 1 -> interval 2: preserves Jan 31, Mar 31, May 31
    monthly_1 = RecurrenceRule(Frequency.MONTHLY, JAN_31, 1, max_occurrences=6)
    source = RecurrenceSegment(SEG_A, monthly_1, SegmentSlice(0, 6))
    monthly_2 = RecurrenceRule(Frequency.MONTHLY, JAN_31, 2, max_occurrences=3)

    interval_preview = preview_structural_date_mapping(
        source,
        target_segment_id=SEG_TARGET,
        target_rule=monthly_2,
        target_slice=SegmentSlice(0, 3),
    )
    _assert_structural_invariants(interval_preview)
    assert [
        (s.source_index, s.target_index, s.nominal_date)
        for s in interval_preview.preserved_slots
    ] == [
        (0, 0, date(2027, 1, 31)),
        (2, 1, date(2027, 3, 31)),
        (4, 2, date(2027, 5, 31)),
    ]
    assert [
        (r.source_index, r.nominal_date) for r in interval_preview.removed_source_slots
    ] == [
        (1, date(2027, 2, 28)),
        (3, date(2027, 4, 30)),
        (5, date(2027, 6, 30)),
    ]

    # 2. Monthly Jan 31 -> Monthly Feb 28: exact match ONLY on clamped 2027-02-28;
    # Mar 28 and Apr 28 are NOT matched to Mar 31 / Apr 30!
    monthly_28 = RecurrenceRule(
        Frequency.MONTHLY, date(2027, 2, 28), 1, max_occurrences=3
    )
    clamp_preview = preview_structural_date_mapping(
        source,
        target_segment_id=SEG_TARGET,
        target_rule=monthly_28,
        target_slice=SegmentSlice(0, 3),
    )
    _assert_structural_invariants(clamp_preview)
    assert len(clamp_preview.preserved_slots) == 1
    assert clamp_preview.preserved_slots[0].source_index == 1
    assert clamp_preview.preserved_slots[0].target_index == 0
    assert clamp_preview.preserved_slots[0].nominal_date == date(2027, 2, 28)
    assert clamp_preview.preserved_slots[0].occurrence_id == (
        resolve_occurrence_identity(source, 1)
    )
    assert [s.nominal_date for s in clamp_preview.new_slots] == [
        date(2027, 3, 28),
        date(2027, 4, 28),
    ]
    assert [r.source_index for r in clamp_preview.removed_source_slots] == [
        0,
        2,
        3,
        4,
        5,
    ]

    # 3. Leap-year Monthly Jan 31, 2028 -> Yearly Feb 29, 2028:
    # 2028-02-29 matches exactly across frequencies; 2029-02-28 is new.
    leap_monthly = RecurrenceRule(
        Frequency.MONTHLY, date(2028, 1, 31), 1, max_occurrences=3
    )
    leap_source = RecurrenceSegment(SEG_A, leap_monthly, SegmentSlice(0, 3))
    leap_yearly = RecurrenceRule(
        Frequency.YEARLY, date(2028, 2, 29), 1, max_occurrences=2
    )
    yearly_preview = preview_structural_date_mapping(
        leap_source,
        target_segment_id=SEG_TARGET,
        target_rule=leap_yearly,
        target_slice=SegmentSlice(0, 2),
    )
    _assert_structural_invariants(yearly_preview)
    assert len(yearly_preview.preserved_slots) == 1
    assert yearly_preview.preserved_slots[0].source_index == 1
    assert yearly_preview.preserved_slots[0].nominal_date == date(2028, 2, 29)
    assert yearly_preview.preserved_slots[0].occurrence_id == (
        resolve_occurrence_identity(leap_source, 1)
    )
    assert [s.nominal_date for s in yearly_preview.new_slots] == [date(2029, 2, 28)]
    assert [r.nominal_date for r in yearly_preview.removed_source_slots] == [
        date(2028, 1, 31),
        date(2028, 3, 31),
    ]


def test_respects_source_and_target_slice_boundaries() -> None:
    # Rule produces Jan 4..13 (indices 0..9), segment owns [2, 8) (Jan 6..11)
    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=10)
    source = RecurrenceSegment(SEG_A, daily_rule, SegmentSlice(2, 8))

    # Target rule covers Jan 4..13, target_slice is [1, 7) (Jan 5..10)
    # Narrow source_slice to [3, 6) (Jan 7..9):
    # - Jan 5, Jan 6 (idx 2, outside source_slice), Jan 10 (idx 6, outside source_slice)
    #   must NOT match!
    # - Only Jan 7 (src 3 -> tgt 3), Jan 8 (src 4 -> tgt 4), Jan 9 (src 5 -> tgt 5)
    #   match!
    target_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=10)
    preview = preview_structural_date_mapping(
        source,
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(1, 7),
        source_slice=SegmentSlice(3, 6),
    )

    _assert_structural_invariants(preview)
    assert preview.source_slice == SegmentSlice(3, 6)
    assert preview.target_slice == SegmentSlice(1, 7)
    assert [(s.source_index, s.target_index) for s in preview.preserved_slots] == [
        (3, 3),
        (4, 4),
        (5, 5),
    ]
    assert [s.target_index for s in preview.new_slots] == [1, 2, 6]
    assert preview.removed_source_slots == ()

    # Now narrow target_slice to [4, 6) (Jan 8..9) against full segment slice [2, 8):
    # src 2, 3, 6, 7 are removed; 0, 1, 8, 9 are outside segment slice and omitted
    narrow_target = preview_structural_date_mapping(
        source,
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(4, 6),
    )
    _assert_structural_invariants(narrow_target)
    assert [
        (s.source_index, s.target_index) for s in narrow_target.preserved_slots
    ] == [
        (4, 4),
        (5, 5),
    ]
    assert [r.source_index for r in narrow_target.removed_source_slots] == [2, 3, 6, 7]


def test_resolves_original_birth_identities_through_copy_ancestry() -> None:
    # Multi-level copy lineage: A [0, 10) -> B [0, 2), C [2, 10) -> D [2, 7), E [7, 10)
    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=10)
    root_a = RecurrenceSegment(SEG_A, daily_rule, SegmentSlice(0, 10))
    lineage = RecurrenceLineage.from_root(root_a)
    lineage = lineage.split_segment(
        SEG_A, 2, earlier_segment_id=SEG_B, later_segment_id=SEG_C
    )
    lineage = lineage.split_segment(
        SEG_C, 7, earlier_segment_id=SEG_D, later_segment_id=SEG_E
    )
    seg_d = lineage.descriptors[SEG_D]
    assert seg_d.slice == SegmentSlice(2, 7)  # Wed Jan 6 .. Sun Jan 10

    # Replace D with every-2-days from Wed Jan 6 (Jan 6, Jan 8, Jan 10, Jan 12)
    target_rule = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 6), 2, max_occurrences=4
    )
    preview = preview_structural_date_mapping(
        seg_d,
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 4),
    )

    _assert_structural_invariants(preview)
    # Survivors (Wed Jan 6 [2], Fri Jan 8 [4], Sun Jan 10 [6]) trace back to root SEG_A!
    for slot, src_idx in zip(preview.preserved_slots, (2, 4, 6), strict=True):
        expected_date = segment_nominal_date_at(root_a, src_idx)
        assert slot.origin_segment_id == SEG_A
        assert slot.origin_coordinate == OccurrenceCoordinate(SEG_A, src_idx)
        assert slot.occurrence_id == derive_occurrence_identity(SEG_A, expected_date)
        assert slot.occurrence_id == lineage.occurrence_identity_at(src_idx)

    # New slot (Tue Jan 12) has birth coordinate (SEG_TARGET, 3)
    assert len(preview.new_slots) == 1
    assert preview.new_slots[0].nominal_date == date(2027, 1, 12)
    assert preview.new_slots[0].origin_segment_id == SEG_TARGET
    assert preview.new_slots[0].origin_coordinate == OccurrenceCoordinate(SEG_TARGET, 3)
    assert preview.new_slots[0].occurrence_id == derive_occurrence_identity(
        SEG_TARGET, date(2027, 1, 12)
    )

    # Removed slots (Thu Jan 7 [3], Sat Jan 9 [5]) also carry root SEG_A birth identity
    assert [r.source_index for r in preview.removed_source_slots] == [3, 5]
    for removed in preview.removed_source_slots:
        assert removed.origin_coordinate == OccurrenceCoordinate(
            SEG_A, removed.source_index
        )
        assert removed.occurrence_id == lineage.occurrence_identity_at(
            removed.source_index
        )

    # Target UUID cannot reuse D, parent C, or root A
    for reused_id in (SEG_A, SEG_C, SEG_D):
        with pytest.raises(ValueError, match="cannot reuse"):
            preview_structural_date_mapping(
                seg_d,
                target_segment_id=reused_id,
                target_rule=target_rule,
                target_slice=SegmentSlice(0, 4),
            )


def test_all_matched_and_no_matched_scenarios() -> None:
    # All-matched: daily 7 days -> weekly all 7 weekdays over identical dates
    daily_7 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=7)
    source_daily = RecurrenceSegment(SEG_A, daily_7, SegmentSlice(0, 7))
    weekly_all = RecurrenceRule(
        Frequency.WEEKLY,
        MON_JAN_4,
        1,
        weekdays=(0, 1, 2, 3, 4, 5, 6),
        max_occurrences=7,
    )
    all_matched = preview_structural_date_mapping(
        source_daily,
        target_segment_id=SEG_TARGET,
        target_rule=weekly_all,
        target_slice=SegmentSlice(0, 7),
    )
    _assert_structural_invariants(all_matched)
    assert len(all_matched.preserved_slots) == 7
    assert all_matched.new_slots == ()
    assert all_matched.removed_source_slots == ()

    # No-matched (interleaved): every 2 days from Jan 4 vs every 2 days from Jan 5
    even_days = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=4)
    odd_days = RecurrenceRule(Frequency.DAILY, date(2027, 1, 5), 2, max_occurrences=4)
    source_even = RecurrenceSegment(SEG_A, even_days, SegmentSlice(0, 4))
    no_matched = preview_structural_date_mapping(
        source_even,
        target_segment_id=SEG_TARGET,
        target_rule=odd_days,
        target_slice=SegmentSlice(0, 4),
    )
    _assert_structural_invariants(no_matched)
    assert no_matched.preserved_slots == ()
    assert len(no_matched.new_slots) == 4
    assert len(no_matched.removed_source_slots) == 4

    # No-matched (disjoint calendar windows): Jan vs Feb
    feb_rule = RecurrenceRule(Frequency.DAILY, date(2027, 2, 1), 1, max_occurrences=3)
    disjoint = preview_structural_date_mapping(
        source_even,
        target_segment_id=SEG_TARGET,
        target_rule=feb_rule,
        target_slice=SegmentSlice(0, 3),
    )
    _assert_structural_invariants(disjoint)
    assert disjoint.preserved_slots == ()
    assert len(disjoint.new_slots) == 3
    assert len(disjoint.removed_source_slots) == 4


def test_immutability_determinism_and_no_source_mutation() -> None:
    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    root = RecurrenceSegment(SEG_A, daily_rule, SegmentSlice(0, 5))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_A, 1, earlier_segment_id=SEG_B, later_segment_id=SEG_C
    )
    seg_c = lineage.descriptors[SEG_C]
    before_active = lineage.active_segments
    before_retired = lineage.retired_segments
    before_ids = lineage.descriptor_ids

    target_rule = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )

    first = preview_structural_date_mapping(
        seg_c,
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 3),
    )
    second = preview_structural_date_mapping(
        seg_c,
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 3),
    )

    assert first == second
    assert lineage.active_segments == before_active
    assert lineage.retired_segments == before_retired
    assert lineage.descriptor_ids == before_ids

    # All preview result objects are frozen / immutable
    assert isinstance(first.target_slots, tuple)
    assert isinstance(first.removed_source_slots, tuple)
    with pytest.raises(FrozenInstanceError):
        first.target_slots = ()  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.target_slots[0].target_index = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.removed_source_slots[0].source_index = 99  # type: ignore[misc]


def test_rejects_invalid_inputs_uuids_rules_and_ranges() -> None:
    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    source = RecurrenceSegment(SEG_A, daily_rule, SegmentSlice(1, 5))
    target_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=4)

    # Invalid source_segment
    with pytest.raises(ValueError):
        preview_structural_date_mapping(
            "not-a-segment",  # type: ignore[arg-type]
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 4),
        )

    # Invalid target_segment_id
    for bad_id in ("not-a-uuid", 123, None, True):
        with pytest.raises(ValueError):
            preview_structural_date_mapping(
                source,
                target_segment_id=bad_id,  # type: ignore[arg-type]
                target_rule=target_rule,
                target_slice=SegmentSlice(0, 4),
            )

    # Reused source segment UUID
    with pytest.raises(ValueError):
        preview_structural_date_mapping(
            source,
            target_segment_id=SEG_A,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 4),
        )

    # Invalid target_rule
    with pytest.raises(ValueError):
        preview_structural_date_mapping(
            source,
            target_segment_id=SEG_TARGET,
            target_rule="not-a-rule",  # type: ignore[arg-type]
            target_slice=SegmentSlice(0, 4),
        )

    # Invalid target_slice or target_slice exceeding target_rule bounds
    with pytest.raises(ValueError):
        preview_structural_date_mapping(
            source,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=(0, 4),  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        preview_structural_date_mapping(
            source,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 5),  # max_occurrences is 4
        )

    # Invalid source_slice or source_slice outside source_segment.slice [1, 5)
    with pytest.raises(ValueError):
        preview_structural_date_mapping(
            source,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 4),
            source_slice=(1, 5),  # type: ignore[arg-type]
        )
    for out_of_bounds in (SegmentSlice(0, 5), SegmentSlice(1, 6), SegmentSlice(5, 6)):
        with pytest.raises(ValueError):
            preview_structural_date_mapping(
                source,
                target_segment_id=SEG_TARGET,
                target_rule=target_rule,
                target_slice=SegmentSlice(0, 4),
                source_slice=out_of_bounds,
            )


# ---------------------------------------------------------------------------
# Explicit anchor remapping and conflict detection tests
# ---------------------------------------------------------------------------

JAN_1 = date(2027, 1, 1)


def test_explicit_anchor_scenario_a_valid_move_preserves_birth_date_and_uuid() -> None:
    # Source every 2 days: A0=Jan 1 (0), A1=Jan 3 (1), A2=Jan 5 (2)
    source_rule = RecurrenceRule(Frequency.DAILY, JAN_1, 2, max_occurrences=3)
    source = RecurrenceSegment(SEG_A, source_rule, SegmentSlice(0, 3))
    original_a0_uuid = resolve_occurrence_identity(source, 0)
    original_a1_uuid = resolve_occurrence_identity(source, 1)
    original_a2_uuid = resolve_occurrence_identity(source, 2)

    # Move A0 from Jan 1 -> Jan 2, daily target: Jan 2, Jan 3, Jan 4, Jan 5
    target_rule = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 2), 1, max_occurrences=4
    )
    preview = preview_structural_date_mapping(
        source,
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 4),
        explicit_anchor_source_index=0,
    )

    _assert_structural_invariants(preview)
    assert preview.explicit_anchor_source_index == 0
    assert preview.removed_source_slots == ()

    # Slot 0: A0 moved to Jan 2, retaining Jan 1 birth date and unchanged UUID
    slot_0 = preview.target_slots[0]
    assert slot_0.target_index == 0
    assert slot_0.is_preserved is True
    assert slot_0.is_explicit_anchor is True
    assert slot_0.source_index == 0
    assert slot_0.origin_segment_id == SEG_A
    assert slot_0.origin_coordinate == OccurrenceCoordinate(SEG_A, 0)
    assert slot_0.origin_nominal_date == date(2027, 1, 1)
    assert slot_0.nominal_date == date(2027, 1, 2)
    assert slot_0.occurrence_id == original_a0_uuid

    # Slot 1: A1 exact-date survivor on Jan 3
    slot_1 = preview.target_slots[1]
    assert slot_1.is_preserved is True
    assert slot_1.is_explicit_anchor is False
    assert slot_1.source_index == 1
    assert slot_1.origin_nominal_date == date(2027, 1, 3)
    assert slot_1.nominal_date == date(2027, 1, 3)
    assert slot_1.occurrence_id == original_a1_uuid

    # Slot 2: Jan 4 is genuinely new
    slot_2 = preview.target_slots[2]
    assert slot_2.is_preserved is False
    assert slot_2.source_index is None
    assert slot_2.origin_segment_id == SEG_TARGET
    assert slot_2.origin_coordinate == OccurrenceCoordinate(SEG_TARGET, 2)
    assert slot_2.origin_nominal_date == date(2027, 1, 4)
    assert slot_2.nominal_date == date(2027, 1, 4)
    assert slot_2.occurrence_id == derive_occurrence_identity(
        SEG_TARGET, date(2027, 1, 4)
    )

    # Slot 3: A2 exact-date survivor on Jan 5
    slot_3 = preview.target_slots[3]
    assert slot_3.is_preserved is True
    assert slot_3.is_explicit_anchor is False
    assert slot_3.source_index == 2
    assert slot_3.occurrence_id == original_a2_uuid


def test_explicit_anchor_scenario_b_rejects_collision_with_other_source_slot() -> None:
    # Source every 2 days: A0=Jan 1 (0), A1=Jan 3 (1), A2=Jan 5 (2)
    source_rule = RecurrenceRule(Frequency.DAILY, JAN_1, 2, max_occurrences=3)
    source = RecurrenceSegment(SEG_A, source_rule, SegmentSlice(0, 3))

    # Moving A0 to Jan 3 collides with A1 -> must reject
    colliding_target = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 3), 2, max_occurrences=3
    )
    with pytest.raises(ValueError, match="collides with another source occurrence"):
        preview_structural_date_mapping(
            source,
            target_segment_id=SEG_TARGET,
            target_rule=colliding_target,
            target_slice=SegmentSlice(0, 3),
            explicit_anchor_source_index=0,
        )

    # Moving A1 backward to Jan 1 collides with A0 -> must reject
    backward_collision = RecurrenceRule(Frequency.DAILY, JAN_1, 2, max_occurrences=3)
    with pytest.raises(ValueError, match="collides with another source occurrence"):
        preview_structural_date_mapping(
            source,
            target_segment_id=SEG_TARGET,
            target_rule=backward_collision,
            target_slice=SegmentSlice(0, 3),
            explicit_anchor_source_index=1,
        )

    # Moving A0 onto its own date (Jan 1) is NOT a collision with another slot
    same_date = preview_structural_date_mapping(
        source,
        target_segment_id=SEG_TARGET,
        target_rule=backward_collision,
        target_slice=SegmentSlice(0, 3),
        explicit_anchor_source_index=0,
    )
    _assert_structural_invariants(same_date)
    assert same_date.target_slots[0].is_explicit_anchor is True
    assert same_date.target_slots[0].origin_nominal_date == JAN_1
    assert same_date.target_slots[0].nominal_date == JAN_1


def test_explicit_anchor_prevents_reuse_of_reserved_identity_on_later_slots() -> None:
    # RA-09: A0=Jan 1 (0), A1=Jan 3 (1), A2=Jan 5 (2).
    # Move A0 backward to Dec 31, 2026 with daily rule: Dec 31, Jan 1, Jan 2, Jan 3.
    # Dec 31 consumes A0; Jan 1 (A0's old date) must NOT reuse A0's identity!
    source_rule = RecurrenceRule(Frequency.DAILY, JAN_1, 2, max_occurrences=3)
    source = RecurrenceSegment(SEG_A, source_rule, SegmentSlice(0, 3))
    original_a0_uuid = resolve_occurrence_identity(source, 0)

    target_rule = RecurrenceRule(
        Frequency.DAILY, date(2026, 12, 31), 1, max_occurrences=4
    )
    preview = preview_structural_date_mapping(
        source,
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 4),
        explicit_anchor_source_index=0,
    )

    _assert_structural_invariants(preview)

    # Target 0 (Dec 31) gets reserved A0 identity with original birth date Jan 1
    assert preview.target_slots[0].is_explicit_anchor is True
    assert preview.target_slots[0].source_index == 0
    assert preview.target_slots[0].origin_nominal_date == JAN_1
    assert preview.target_slots[0].nominal_date == date(2026, 12, 31)
    assert preview.target_slots[0].occurrence_id == original_a0_uuid

    # Target 1 (Jan 1) gets a NEW identity from SEG_TARGET instead of reusing A0
    regenerated_old_date = preview.target_slots[1]
    assert regenerated_old_date.nominal_date == JAN_1
    assert regenerated_old_date.is_preserved is False
    assert regenerated_old_date.source_index is None
    assert regenerated_old_date.origin_segment_id == SEG_TARGET
    assert regenerated_old_date.origin_coordinate == OccurrenceCoordinate(SEG_TARGET, 1)
    assert regenerated_old_date.occurrence_id != original_a0_uuid
    assert regenerated_old_date.occurrence_id == derive_occurrence_identity(
        SEG_TARGET, JAN_1
    )

    # Target 3 (Jan 3) preserves A1; A2 (Jan 5) is removed
    assert preview.target_slots[3].source_index == 1
    assert preview.target_slots[3].occurrence_id == resolve_occurrence_identity(
        source, 1
    )
    assert [r.source_index for r in preview.removed_source_slots] == [2]


def test_explicit_anchor_rejects_survivor_order_conflicts() -> None:
    # Source every 2 days: A0=Jan 1 (0), A1=Jan 3 (1), A2=Jan 5 (2)
    source_rule = RecurrenceRule(Frequency.DAILY, JAN_1, 2, max_occurrences=3)
    source = RecurrenceSegment(SEG_A, source_rule, SegmentSlice(0, 3))

    # Move A1 (index 1, Jan 3) backward to Dec 31 before A0 (index 0, Jan 1):
    # Target 0 (Dec 31) -> A1 (1), Target 1 (Jan 1) -> A0 (0 <= 1) -> order conflict!
    reversing_rule = RecurrenceRule(
        Frequency.DAILY, date(2026, 12, 31), 1, max_occurrences=3
    )
    with pytest.raises(ValueError, match="Survivor ordering conflict"):
        preview_structural_date_mapping(
            source,
            target_segment_id=SEG_TARGET,
            target_rule=reversing_rule,
            target_slice=SegmentSlice(0, 3),
            explicit_anchor_source_index=1,
        )

    # Move A2 (index 2, Jan 5) backward to Jan 2 (between A0 and A1):
    # Target 0 (Jan 2) -> A2 (2), Target 1 (Jan 3) -> A1 (1 <= 2) -> order conflict!
    mid_reverse_rule = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 2), 1, max_occurrences=2
    )
    with pytest.raises(ValueError, match="Survivor ordering conflict"):
        preview_structural_date_mapping(
            source,
            target_segment_id=SEG_TARGET,
            target_rule=mid_reverse_rule,
            target_slice=SegmentSlice(0, 2),
            explicit_anchor_source_index=2,
        )

    # Valid forward move: A0 (Jan 1) moves to Jan 4 (unused), target Jan 4 & Jan 5:
    # A0 (0) -> target 0, A2 (2) -> target 1 (0 < 2 order preserved), A1 (1) removed.
    valid_forward_rule = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 4), 1, max_occurrences=2
    )
    valid_forward = preview_structural_date_mapping(
        source,
        target_segment_id=SEG_TARGET,
        target_rule=valid_forward_rule,
        target_slice=SegmentSlice(0, 2),
        explicit_anchor_source_index=0,
    )
    _assert_structural_invariants(valid_forward)
    assert [
        (s.source_index, s.target_index) for s in valid_forward.preserved_slots
    ] == [
        (0, 0),
        (2, 1),
    ]
    assert [r.source_index for r in valid_forward.removed_source_slots] == [1]


def test_explicit_anchor_copied_ancestry_nonzero_target_and_no_mutation() -> None:
    # Multi-level copy lineage: A [0, 8) -> B [0, 2), C [2, 8) -> D [2, 6), E [6, 8)
    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=8)
    root_a = RecurrenceSegment(SEG_A, daily_rule, SegmentSlice(0, 8))
    lineage = RecurrenceLineage.from_root(root_a)
    lineage = lineage.split_segment(
        SEG_A, 2, earlier_segment_id=SEG_B, later_segment_id=SEG_C
    )
    lineage = lineage.split_segment(
        SEG_C, 6, earlier_segment_id=SEG_D, later_segment_id=SEG_E
    )
    seg_d = lineage.descriptors[SEG_D]  # [2, 6): Wed Jan 6 .. Sat Jan 9

    before_active = lineage.active_segments
    before_retired = lineage.retired_segments
    before_ids = lineage.descriptor_ids

    # Move D's first slot (index 2, Wed Jan 6) backward to Tue Jan 5 (index 1 in A,
    # outside D's slice [2, 6)), using non-zero target_slice [1, 4) (Jan 5..7)
    target_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=6)
    preview = preview_structural_date_mapping(
        seg_d,
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(1, 4),
        explicit_anchor_source_index=2,
    )

    _assert_structural_invariants(preview)
    # First slot of target_slice (index 1, Tue Jan 5) preserves root SEG_A's (SEG_A, 2)
    anchor_slot = preview.target_slots[0]
    assert anchor_slot.target_index == 1
    assert anchor_slot.is_explicit_anchor is True
    assert anchor_slot.source_index == 2
    assert anchor_slot.origin_segment_id == SEG_A
    assert anchor_slot.origin_coordinate == OccurrenceCoordinate(SEG_A, 2)
    assert anchor_slot.origin_nominal_date == date(2027, 1, 6)
    assert anchor_slot.nominal_date == date(2027, 1, 5)
    assert anchor_slot.occurrence_id == lineage.occurrence_identity_at(2)

    # Target index 2 (Wed Jan 6, old anchor date) gets fresh SEG_TARGET identity
    assert preview.target_slots[1].is_preserved is False
    assert preview.target_slots[1].origin_coordinate == OccurrenceCoordinate(
        SEG_TARGET, 2
    )
    # Target index 3 (Thu Jan 7) preserves root SEG_A's (SEG_A, 3)
    assert preview.target_slots[2].source_index == 3
    assert preview.target_slots[2].origin_coordinate == OccurrenceCoordinate(SEG_A, 3)
    assert preview.target_slots[2].occurrence_id == lineage.occurrence_identity_at(3)

    # Failed colliding preview on D (index 2 moved to Thu Jan 7 = index 3 in D)
    # leaves lineage and seg_d completely unchanged
    with pytest.raises(ValueError, match="collides with another source occurrence"):
        preview_structural_date_mapping(
            seg_d,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(3, 5),
            explicit_anchor_source_index=2,
        )

    assert lineage.active_segments == before_active
    assert lineage.retired_segments == before_retired
    assert lineage.descriptor_ids == before_ids


@pytest.mark.parametrize(
    "bad_anchor",
    [-1, 0, 1, 4, 5, True, False, 2.0, "2"],
    ids=[
        "negative",
        "before_segment_slice",
        "before_narrowed_source_slice",
        "at_exclusive_end_of_source_slice",
        "past_source_slice",
        "bool_true",
        "bool_false",
        "float",
        "string",
    ],
)
def test_explicit_anchor_rejects_invalid_and_out_of_slice_anchor_index(
    bad_anchor: object,
) -> None:
    daily_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=6)
    source = RecurrenceSegment(SEG_A, daily_rule, SegmentSlice(1, 6))
    target_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=3)

    with pytest.raises(ValueError):
        preview_structural_date_mapping(
            source,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 3),
            source_slice=SegmentSlice(2, 4),
            explicit_anchor_source_index=bad_anchor,  # type: ignore[arg-type]
        )
