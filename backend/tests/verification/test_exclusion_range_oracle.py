import random
from dataclasses import FrozenInstanceError
from datetime import date
from uuid import UUID

import pytest

from verification.recurrence.dormant_ancestry_oracle import (
    preview_two_step_structural_mapping,
)
from verification.recurrence.exclusion_range_oracle import (
    ExclusionBatchResult,
    ExclusionRange,
    OccurrenceDisposition,
    OccurrenceProvenance,
    ProvenanceStep,
    build_copy_segment_provenance,
    evaluate_exclusion_batch,
    evaluate_occurrence_exclusion,
)
from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.segment_oracle import (
    Frequency,
    OccurrenceCoordinate,
    RecurrenceLineage,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
    segment_nominal_date_at,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0x90000000_0000_4000_8000_000000000000 + n)


SEG_ROOT = _uuid(1)
SEG_EARLY = _uuid(2)
SEG_LATER = _uuid(3)
SEG_MIDDLE = _uuid(4)
SEG_TAIL = _uuid(5)
SEG_CHILD = _uuid(6)
SEG_A = _uuid(10)
SEG_B = _uuid(20)
SEG_C = _uuid(30)
SEG_UNRELATED = _uuid(99)

MON_JAN_4 = date(2027, 1, 4)


def _assert_batch_invariants(batch: ExclusionBatchResult) -> None:
    assert len(batch.results) == len({r.occurrence_id for r in batch.results})
    assert len(batch.active_results) + len(batch.temporarily_absent_results) + len(
        batch.excluded_results
    ) == len(batch.results)
    assert len(batch.excluded_results) == len(batch.excluded_occurrence_ids)
    for res in batch.results:
        assert res.occurrence_id == derive_occurrence_identity(
            res.origin_coordinate.segment_id, res.origin_nominal_date
        )
        if res.is_excluded:
            assert len(res.matching_ranges) >= 1
            assert res.occurrence_id in batch.excluded_occurrence_ids
        else:
            assert res.matching_ranges == ()
            assert res.occurrence_id not in batch.excluded_occurrence_ids


def test_finite_range_boundaries_are_half_open() -> None:
    daily_7 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=7)
    seg_a = RecurrenceSegment(SEG_A, daily_7, SegmentSlice(0, 7))
    provs = [build_copy_segment_provenance(seg_a, idx) for idx in range(7)]

    # Half-open [2, 5): excludes 2, 3, 4; keeps 0, 1, 5, 6 active
    finite_range = ExclusionRange(SEG_A, 2, 5)
    assert finite_range.is_open_ended is False
    assert OccurrenceCoordinate(SEG_A, 1) not in finite_range
    assert OccurrenceCoordinate(SEG_A, 2) in finite_range
    assert OccurrenceCoordinate(SEG_A, 4) in finite_range
    assert OccurrenceCoordinate(SEG_A, 5) not in finite_range

    batch = evaluate_exclusion_batch(provs, (finite_range,))
    _assert_batch_invariants(batch)
    assert [r.origin_coordinate.index for r in batch.excluded_results] == [2, 3, 4]
    assert [r.origin_coordinate.index for r in batch.active_results] == [0, 1, 5, 6]

    # Single-slot range [3, 4) excludes ONLY index 3
    single = evaluate_exclusion_batch(provs, (ExclusionRange(SEG_A, 3, 4),))
    _assert_batch_invariants(single)
    assert [r.origin_coordinate.index for r in single.excluded_results] == [3]


def test_open_ended_suffix_suppresses_all_subsequent_occurrences() -> None:
    daily_10 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=10)
    seg_a = RecurrenceSegment(SEG_A, daily_10, SegmentSlice(0, 10))
    provs = [build_copy_segment_provenance(seg_a, idx) for idx in range(10)]

    # Single exclusion range [3, infinity) suppresses every index >= 3
    open_suffix = ExclusionRange(SEG_A, 3, None)
    assert open_suffix.is_open_ended is True

    batch = evaluate_exclusion_batch(provs, (open_suffix,))
    _assert_batch_invariants(batch)
    assert [r.origin_coordinate.index for r in batch.active_results] == [0, 1, 2]
    assert [r.origin_coordinate.index for r in batch.excluded_results] == list(
        range(3, 10)
    )

    # Open-ended from 0 [0, infinity) suppresses every occurrence
    all_excluded = evaluate_exclusion_batch(provs, (ExclusionRange(SEG_A, 0, None),))
    _assert_batch_invariants(all_excluded)
    assert all_excluded.active_results == ()
    assert len(all_excluded.excluded_results) == 10


def test_overlapping_and_duplicate_exclusions_never_double_count_identities() -> None:
    daily_9 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=9)
    root = RecurrenceSegment(SEG_ROOT, daily_9, SegmentSlice(0, 9))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 2, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    seg_later = lineage.descriptors[SEG_LATER]
    provs = [build_copy_segment_provenance(seg_later, idx) for idx in range(2, 9)]

    # Overlapping root finite/open ranges + exact duplicates + overlapping intermediate
    r_root_finite = ExclusionRange(SEG_ROOT, 3, 6)
    r_root_open = ExclusionRange(SEG_ROOT, 5, None)
    r_mid_overlap = ExclusionRange(SEG_LATER, 4, 7)

    ranges_order_1 = (
        r_root_open,
        r_root_finite,
        r_root_finite,  # exact duplicate
        r_mid_overlap,
        r_root_open,  # exact duplicate
    )
    ranges_order_2 = (r_mid_overlap, r_root_finite, r_root_open)

    batch_1 = evaluate_exclusion_batch(provs, ranges_order_1)
    batch_2 = evaluate_exclusion_batch(provs, ranges_order_2)
    _assert_batch_invariants(batch_1)
    assert batch_1 == batch_2

    # Index 2 active; indices 3..8 each excluded ONCE (total 6 unique IDs)
    assert [r.origin_coordinate.index for r in batch_1.active_results] == [2]
    assert [r.origin_coordinate.index for r in batch_1.excluded_results] == [
        3,
        4,
        5,
        6,
        7,
        8,
    ]
    assert len(batch_1.excluded_occurrence_ids) == 6

    # Index 5 matches all 3 distinct overlapping ranges (deduplicated, canonical order)
    res_5 = next(r for r in batch_1.results if r.origin_coordinate.index == 5)
    assert set(res_5.matching_ranges) == {r_root_finite, r_root_open, r_mid_overlap}
    assert len(res_5.matching_ranges) == 3


def test_exclusion_through_intermediate_ancestry_descriptors() -> None:
    # Multi-level copy lineage:
    # Root [0, 8) -> Later [2, 8) -> Middle [2, 7) -> Child [2, 6)
    daily_8 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=8)
    root = RecurrenceSegment(SEG_ROOT, daily_8, SegmentSlice(0, 8))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 2, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    lineage = lineage.split_segment(
        SEG_LATER, 7, earlier_segment_id=SEG_MIDDLE, later_segment_id=SEG_TAIL
    )
    lineage = lineage.split_segment(
        SEG_MIDDLE, 6, earlier_segment_id=SEG_CHILD, later_segment_id=_uuid(7)
    )
    seg_child = lineage.descriptors[SEG_CHILD]  # slice [2, 6)

    # Exclusion is anchored on intermediate descriptor SEG_LATER [4, infinity)
    provs = [build_copy_segment_provenance(seg_child, idx) for idx in range(2, 6)]
    batch = evaluate_exclusion_batch(provs, (ExclusionRange(SEG_LATER, 4, None),))
    _assert_batch_invariants(batch)

    assert [r.origin_coordinate.index for r in batch.active_results] == [2, 3]
    assert [r.origin_coordinate.index for r in batch.excluded_results] == [4, 5]
    # Canonical birth identity still traces to SEG_ROOT
    for res in batch.excluded_results:
        assert res.origin_coordinate.segment_id == SEG_ROOT
        assert res.occurrence_id == lineage.occurrence_identity_at(
            res.origin_coordinate.index
        )


def test_nested_copy_ancestry_clipping_isolates_siblings_and_out_of_scope_steps() -> (
    None
):
    # Root [0, 8) -> Early [0, 2) + Later [2, 8) -> Middle [2, 5) + Tail [5, 8)
    daily_8 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=8)
    root = RecurrenceSegment(SEG_ROOT, daily_8, SegmentSlice(0, 8))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 2, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    lineage = lineage.split_segment(
        SEG_LATER, 5, earlier_segment_id=SEG_MIDDLE, later_segment_id=SEG_TAIL
    )
    seg_early = lineage.descriptors[SEG_EARLY]  # [0, 2)
    seg_middle = lineage.descriptors[SEG_MIDDLE]  # [2, 5)
    seg_tail = lineage.descriptors[SEG_TAIL]  # [5, 8)

    # Exclusion on Middle [3, infinity) suppresses ONLY Middle's 3, 4;
    # neither Early [0, 2) nor sibling Tail [5, 8) is suppressed!
    excl_middle = ExclusionRange(SEG_MIDDLE, 3, None)
    early_batch = evaluate_exclusion_batch(
        [build_copy_segment_provenance(seg_early, i) for i in range(0, 2)],
        (excl_middle,),
    )
    middle_batch = evaluate_exclusion_batch(
        [build_copy_segment_provenance(seg_middle, i) for i in range(2, 5)],
        (excl_middle,),
    )
    tail_batch = evaluate_exclusion_batch(
        [build_copy_segment_provenance(seg_tail, i) for i in range(5, 8)],
        (excl_middle,),
    )
    assert len(early_batch.excluded_results) == 0
    assert [r.origin_coordinate.index for r in middle_batch.excluded_results] == [3, 4]
    assert len(tail_batch.excluded_results) == 0

    # Even if an out-of-scope provenance step references excluded (SEG_MIDDLE, 3),
    # in_scope=False prevents suppression!
    tail_5_with_oos_sibling = OccurrenceProvenance(
        origin_coordinate=OccurrenceCoordinate(SEG_ROOT, 5),
        origin_nominal_date=segment_nominal_date_at(root, 5),
        occurrence_id=lineage.occurrence_identity_at(5),
        current_coordinate=OccurrenceCoordinate(SEG_TAIL, 5),
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(SEG_TAIL, 5), in_scope=True),
            ProvenanceStep(OccurrenceCoordinate(SEG_LATER, 5), in_scope=True),
            ProvenanceStep(OccurrenceCoordinate(SEG_ROOT, 5), in_scope=True),
            ProvenanceStep(OccurrenceCoordinate(SEG_MIDDLE, 3), in_scope=False),
        ),
    )
    res_tail_5 = evaluate_occurrence_exclusion(tail_5_with_oos_sibling, (excl_middle,))
    assert res_tail_5.is_active is True
    assert res_tail_5.is_excluded is False


def test_reintroduced_dormant_identities_remain_excluded_while_absent_differs() -> None:
    # A (Daily Mon..Sun [0, 7)) -> B (Mon/Wed/Fri) -> C (Daily Mon..Sun [0, 7))
    # Permanent exclusion range [3, infinity) on SEG_A excludes Thu..Sun (A3..A6),
    # while Tue (A1) is NOT excluded (merely temporarily absent in B!).
    daily_7 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=7)
    mwf_3 = RecurrenceRule(
        Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=3
    )
    seg_a = RecurrenceSegment(SEG_A, daily_7, SegmentSlice(0, 7))
    two_step = preview_two_step_structural_mapping(
        seg_a,
        intermediate_segment_id=SEG_B,
        intermediate_rule=mwf_3,
        intermediate_slice=SegmentSlice(0, 3),
        target_segment_id=SEG_C,
        target_rule=daily_7,
        target_slice=SegmentSlice(0, 7),
    )
    excl_a_from_thu = ExclusionRange(SEG_A, 3, None)

    # 1. Inspect dormant/absent slots in B (first_step.removed_source_slots):
    # Tue (A1) -> TEMPORARILY_ABSENT; Thu..Sun (A3, A5, A6) -> PERMANENTLY_EXCLUDED
    b_dormant_provs = [
        OccurrenceProvenance(
            origin_coordinate=rem.origin_coordinate,
            origin_nominal_date=rem.nominal_date,
            occurrence_id=rem.occurrence_id,
            current_coordinate=None,
            provenance_steps=(ProvenanceStep(rem.origin_coordinate, in_scope=True),),
        )
        for rem in two_step.first_step.removed_source_slots
    ]
    b_dormant_batch = evaluate_exclusion_batch(b_dormant_provs, (excl_a_from_thu,))
    _assert_batch_invariants(b_dormant_batch)
    assert [
        (r.origin_coordinate.index, r.disposition) for r in b_dormant_batch.results
    ] == [
        (1, OccurrenceDisposition.TEMPORARILY_ABSENT),
        (3, OccurrenceDisposition.PERMANENTLY_EXCLUDED),
        (5, OccurrenceDisposition.PERMANENTLY_EXCLUDED),
        (6, OccurrenceDisposition.PERMANENTLY_EXCLUDED),
    ]

    # 2. Inspect restored slots in C:
    # Mon(0), Tue(1, dormant), Wed(2) -> ACTIVE
    # Thu(3), Fri(4), Sat(5), Sun(6) -> PERMANENTLY_EXCLUDED
    c_provs: list[OccurrenceProvenance] = []
    for slot in two_step.target_slots:
        steps = [
            ProvenanceStep(
                OccurrenceCoordinate(SEG_C, slot.target_index), in_scope=True
            )
        ]
        if slot.intermediate_index is not None:
            steps.append(
                ProvenanceStep(
                    OccurrenceCoordinate(SEG_B, slot.intermediate_index), in_scope=True
                )
            )
        steps.append(ProvenanceStep(slot.origin_coordinate, in_scope=True))
        c_provs.append(
            OccurrenceProvenance(
                origin_coordinate=slot.origin_coordinate,
                origin_nominal_date=slot.origin_nominal_date,
                occurrence_id=slot.occurrence_id,
                current_coordinate=OccurrenceCoordinate(SEG_C, slot.target_index),
                provenance_steps=tuple(steps),
            )
        )

    c_batch = evaluate_exclusion_batch(c_provs, (excl_a_from_thu,))
    _assert_batch_invariants(c_batch)
    assert [r.origin_coordinate.index for r in c_batch.active_results] == [0, 1, 2]
    assert [r.origin_coordinate.index for r in c_batch.excluded_results] == [3, 4, 5, 6]
    assert c_batch.temporarily_absent_results == ()


def test_new_identities_on_previously_excluded_dates_remain_unaffected() -> None:
    # SEG_A permanently excludes Thu Jan 7 (index 3) and following [3, infinity).
    # SEG_C independently introduces a brand-new occurrence on Thu Jan 7 (index 0)
    # whose provenance does NOT pass through SEG_A -> MUST remain ACTIVE!
    excl_a = ExclusionRange(SEG_A, 3, None)
    thu_jan_7 = date(2027, 1, 7)

    old_a3_prov = OccurrenceProvenance(
        origin_coordinate=OccurrenceCoordinate(SEG_A, 3),
        origin_nominal_date=thu_jan_7,
        occurrence_id=derive_occurrence_identity(SEG_A, thu_jan_7),
        current_coordinate=OccurrenceCoordinate(SEG_A, 3),
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(SEG_A, 3), in_scope=True),
        ),
    )
    new_c0_prov = OccurrenceProvenance(
        origin_coordinate=OccurrenceCoordinate(SEG_C, 0),
        origin_nominal_date=thu_jan_7,
        occurrence_id=derive_occurrence_identity(SEG_C, thu_jan_7),
        current_coordinate=OccurrenceCoordinate(SEG_C, 0),
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(SEG_C, 0), in_scope=True),
        ),
    )

    old_res = evaluate_occurrence_exclusion(old_a3_prov, (excl_a,))
    new_res = evaluate_occurrence_exclusion(new_c0_prov, (excl_a,))

    assert old_res.is_excluded is True
    assert new_res.is_active is True
    assert new_res.is_excluded is False
    assert new_res.matching_ranges == ()
    assert new_res.occurrence_id != old_res.occurrence_id


def test_unrelated_descriptor_exclusions_are_isolated() -> None:
    daily_5 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
    seg_a = RecurrenceSegment(SEG_A, daily_5, SegmentSlice(0, 5))
    provs = [build_copy_segment_provenance(seg_a, i) for i in range(5)]

    unrelated_open = ExclusionRange(SEG_UNRELATED, 0, None)
    batch = evaluate_exclusion_batch(provs, (unrelated_open,))
    _assert_batch_invariants(batch)
    assert len(batch.active_results) == 5
    assert batch.excluded_results == ()


def test_very_distant_index_membership_evaluates_without_enumeration() -> None:
    # 1. Million-scale real RecurrenceSegment with unbounded daily rule
    unbounded_daily = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1)
    seg_large = RecurrenceSegment(SEG_A, unbounded_daily, SegmentSlice(0, 2_000_000))

    distant_prov = build_copy_segment_provenance(seg_large, 1_500_000)
    assert (
        evaluate_occurrence_exclusion(
            distant_prov, (ExclusionRange(SEG_A, 3, None),)
        ).is_excluded
        is True
    )
    assert (
        evaluate_occurrence_exclusion(
            distant_prov, (ExclusionRange(SEG_A, 1_500_000, None),)
        ).is_excluded
        is True
    )
    assert (
        evaluate_occurrence_exclusion(
            distant_prov, (ExclusionRange(SEG_A, 1_500_001, None),)
        ).is_active
        is True
    )

    # 2. Ultra-distant coordinate (10**15) evaluated in O(1) arithmetic
    huge_index = 10**15
    huge_date = date(2027, 1, 4)
    huge_prov = OccurrenceProvenance(
        origin_coordinate=OccurrenceCoordinate(SEG_A, huge_index),
        origin_nominal_date=huge_date,
        occurrence_id=derive_occurrence_identity(SEG_A, huge_date),
        current_coordinate=OccurrenceCoordinate(SEG_A, huge_index),
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(SEG_A, huge_index), in_scope=True),
        ),
    )
    assert (
        evaluate_occurrence_exclusion(
            huge_prov, (ExclusionRange(SEG_A, 3, None),)
        ).is_excluded
        is True
    )
    assert (
        evaluate_occurrence_exclusion(
            huge_prov, (ExclusionRange(SEG_A, 0, huge_index),)
        ).is_active
        is True
    )
    assert (
        evaluate_occurrence_exclusion(
            huge_prov, (ExclusionRange(SEG_A, 0, huge_index + 1),)
        ).is_excluded
        is True
    )


def test_rejects_invalid_range_bounds_and_missing_or_contradictory_provenance() -> None:
    # 1. Invalid ExclusionRange bounds and types
    with pytest.raises(ValueError, match="UUID"):
        ExclusionRange("not-a-uuid", 0, None)  # type: ignore[arg-type]
    for bad_start in (-1, True, False, "0", 1.5, None):
        with pytest.raises(ValueError):
            ExclusionRange(SEG_A, bad_start, None)  # type: ignore[arg-type]
    for bad_end in (0, 3, 2, -1, True, False, "5"):
        with pytest.raises(ValueError):
            ExclusionRange(SEG_A, 3, bad_end)  # type: ignore[arg-type]

    # 2. Missing provenance_steps
    empty_prov = OccurrenceProvenance(
        origin_coordinate=OccurrenceCoordinate(SEG_A, 0),
        origin_nominal_date=MON_JAN_4,
        occurrence_id=derive_occurrence_identity(SEG_A, MON_JAN_4),
        current_coordinate=OccurrenceCoordinate(SEG_A, 0),
        provenance_steps=(),
    )
    with pytest.raises(ValueError, match="Missing required provenance_steps"):
        evaluate_occurrence_exclusion(empty_prov, ())

    # 3. Missing / out-of-scope origin_coordinate
    oos_origin_prov = OccurrenceProvenance(
        origin_coordinate=OccurrenceCoordinate(SEG_A, 0),
        origin_nominal_date=MON_JAN_4,
        occurrence_id=derive_occurrence_identity(SEG_A, MON_JAN_4),
        current_coordinate=OccurrenceCoordinate(SEG_B, 0),
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(SEG_B, 0), in_scope=True),
            ProvenanceStep(OccurrenceCoordinate(SEG_A, 0), in_scope=False),
        ),
    )
    with pytest.raises(ValueError, match="origin_coordinate"):
        evaluate_occurrence_exclusion(oos_origin_prov, ())

    # 4. Missing current_coordinate in provenance_steps
    missing_curr_prov = OccurrenceProvenance(
        origin_coordinate=OccurrenceCoordinate(SEG_A, 0),
        origin_nominal_date=MON_JAN_4,
        occurrence_id=derive_occurrence_identity(SEG_A, MON_JAN_4),
        current_coordinate=OccurrenceCoordinate(SEG_B, 0),
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(SEG_A, 0), in_scope=True),
        ),
    )
    with pytest.raises(ValueError, match="current_coordinate"):
        evaluate_occurrence_exclusion(missing_curr_prov, ())

    # 5. Contradictory UUID mismatching canonical UUIDv5
    forged_id_prov = OccurrenceProvenance(
        origin_coordinate=OccurrenceCoordinate(SEG_A, 0),
        origin_nominal_date=MON_JAN_4,
        occurrence_id=_uuid(999),
        current_coordinate=OccurrenceCoordinate(SEG_A, 0),
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(SEG_A, 0), in_scope=True),
        ),
    )
    with pytest.raises(ValueError, match="canonical UUIDv5"):
        evaluate_occurrence_exclusion(forged_id_prov, ())

    # 6. Same coordinate marked both in-scope and out-of-scope
    dual_scope_prov = OccurrenceProvenance(
        origin_coordinate=OccurrenceCoordinate(SEG_A, 0),
        origin_nominal_date=MON_JAN_4,
        occurrence_id=derive_occurrence_identity(SEG_A, MON_JAN_4),
        current_coordinate=OccurrenceCoordinate(SEG_A, 0),
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(SEG_A, 0), in_scope=True),
            ProvenanceStep(OccurrenceCoordinate(SEG_A, 0), in_scope=False),
        ),
    )
    with pytest.raises(ValueError, match="both in-scope and out-of-scope"):
        evaluate_occurrence_exclusion(dual_scope_prov, ())

    # 7. Same segment_id appearing at multiple eligible indexes
    multi_idx_prov = OccurrenceProvenance(
        origin_coordinate=OccurrenceCoordinate(SEG_A, 0),
        origin_nominal_date=MON_JAN_4,
        occurrence_id=derive_occurrence_identity(SEG_A, MON_JAN_4),
        current_coordinate=OccurrenceCoordinate(SEG_A, 0),
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(SEG_A, 0), in_scope=True),
            ProvenanceStep(OccurrenceCoordinate(SEG_A, 2), in_scope=True),
        ),
    )
    with pytest.raises(ValueError, match="multiple indexes"):
        evaluate_occurrence_exclusion(multi_idx_prov, ())

    # 8. Batch rejects duplicate occurrence_id with contradictory provenance
    valid_present = OccurrenceProvenance(
        origin_coordinate=OccurrenceCoordinate(SEG_A, 0),
        origin_nominal_date=MON_JAN_4,
        occurrence_id=derive_occurrence_identity(SEG_A, MON_JAN_4),
        current_coordinate=OccurrenceCoordinate(SEG_A, 0),
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(SEG_A, 0), in_scope=True),
        ),
    )
    valid_absent = OccurrenceProvenance(
        origin_coordinate=OccurrenceCoordinate(SEG_A, 0),
        origin_nominal_date=MON_JAN_4,
        occurrence_id=derive_occurrence_identity(SEG_A, MON_JAN_4),
        current_coordinate=None,
        provenance_steps=(
            ProvenanceStep(OccurrenceCoordinate(SEG_A, 0), in_scope=True),
        ),
    )
    with pytest.raises(ValueError, match="duplicate occurrence_id"):
        evaluate_exclusion_batch((valid_present, valid_absent), ())


def test_immutability_and_property_style_overlap_verification() -> None:
    rng = random.Random(102)
    daily_20 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=20)
    root = RecurrenceSegment(SEG_ROOT, daily_20, SegmentSlice(0, 20))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 5, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    lineage = lineage.split_segment(
        SEG_LATER, 15, earlier_segment_id=SEG_MIDDLE, later_segment_id=SEG_TAIL
    )
    seg_middle = lineage.descriptors[SEG_MIDDLE]  # [5, 15), ancestors SEG_LATER, ROOT

    provs = [
        build_copy_segment_provenance(seg_middle, idx, is_present=(idx % 3 != 0))
        for idx in range(5, 15)
    ]

    # Immutability checks
    sample_range = ExclusionRange(SEG_ROOT, 6, 12)
    sample_batch = evaluate_exclusion_batch(provs, (sample_range,))
    with pytest.raises(FrozenInstanceError):
        sample_range.start_index = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        provs[0].occurrence_id = SEG_A  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        sample_batch.results = ()  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        sample_batch.results[0].disposition = OccurrenceDisposition.ACTIVE  # type: ignore[misc]

    # 120 randomized trials with overlapping finite, open-ended, duplicate, and
    # unrelated ranges: verify exact agreement with brute-force membership and
    # order-independent determinism!
    candidate_segments = (SEG_ROOT, SEG_LATER, SEG_MIDDLE, SEG_EARLY, SEG_UNRELATED)
    in_lineage_segments = {SEG_ROOT, SEG_LATER, SEG_MIDDLE}

    for _ in range(120):
        ranges: list[ExclusionRange] = []
        for _ in range(rng.randint(0, 6)):
            seg_id = rng.choice(candidate_segments)
            start = rng.randint(0, 18)
            end = None if rng.random() < 0.35 else rng.randint(start + 1, 22)
            r = ExclusionRange(seg_id, start, end)
            ranges.append(r)
            if rng.random() < 0.3:
                ranges.append(r)  # inject exact duplicates

        batch = evaluate_exclusion_batch(provs, ranges)
        _assert_batch_invariants(batch)

        # Brute-force finite reference check
        expected_excluded: set[int] = set()
        for r in ranges:
            if r.source_segment_id not in in_lineage_segments:
                continue
            hi = 15 if r.end_index_exclusive is None else min(15, r.end_index_exclusive)
            for idx in range(max(5, r.start_index), hi):
                expected_excluded.add(idx)

        actual_excluded = {r.origin_coordinate.index for r in batch.excluded_results}
        assert actual_excluded == expected_excluded

        for res in batch.results:
            idx = res.origin_coordinate.index
            if idx in expected_excluded:
                assert res.disposition == OccurrenceDisposition.PERMANENTLY_EXCLUDED
            elif idx % 3 == 0:
                assert res.disposition == OccurrenceDisposition.TEMPORARILY_ABSENT
            else:
                assert res.disposition == OccurrenceDisposition.ACTIVE

        # Shuffled range input order produces bit-for-bit identical batch result
        shuffled = list(ranges)
        rng.shuffle(shuffled)
        assert evaluate_exclusion_batch(provs, shuffled) == batch
