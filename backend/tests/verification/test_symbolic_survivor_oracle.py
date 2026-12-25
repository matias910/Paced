from datetime import date
from uuid import UUID

import pytest

from verification.recurrence.multipath_restoration_oracle import CandidateChannel
from verification.recurrence.segment_oracle import (
    Frequency,
    OccurrenceCoordinate,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
)
from verification.recurrence.structural_mapping_oracle import (
    SourceSelection,
    preview_multi_source_date_mapping,
)
from verification.recurrence.symbolic_intersection_oracle import RuleSliceSpec
from verification.recurrence.symbolic_survivor_oracle import (
    PROOF_ASSUMPTIONS_AND_COMPLEXITY,
    SurvivorConflictKind,
    SurvivorProofStatus,
    SymbolicAnchorSpec,
    SymbolicSourceStream,
    UnsafeSurvivorProofError,
    prove_symbolic_survivor_mapping,
    require_safe_survivor_proof,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0xD0000000_0000_4000_8000_000000000000 + n)


SEG_A = _uuid(1)
SEG_B = _uuid(2)
SEG_C = _uuid(3)
SEG_SIBLING = _uuid(4)
SEG_TARGET = _uuid(10)

MON_JAN_4 = date(2027, 1, 4)


def test_proves_survivor_order_and_uniqueness_for_finite_and_indefinite_rules() -> None:
    # 1. Single indefinite Daily -> indefinite Weekly Mon/Wed/Fri (no enumeration!)
    daily_inf = SymbolicSourceStream(
        stream_id="root-daily",
        source_order=0,
        origin_segment_id=SEG_A,
        slice_spec=RuleSliceSpec(RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1)),
    )
    mwf_inf = RuleSliceSpec(
        RecurrenceRule(Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4))
    )
    res_inf = prove_symbolic_survivor_mapping(
        (daily_inf,),
        target_segment_id=SEG_TARGET,
        target_slice_spec=mwf_inf,
    )
    assert res_inf.is_safe is True
    assert res_inf.conflict_kind == SurvivorConflictKind.NONE
    assert res_inf.stream_summaries[0].intersection.intersects is True
    assert require_safe_survivor_proof(res_inf) == res_inf

    # 2. Multi-segment ordered finite + indefinite tail (Jan 2027..Dec 2027 then
    #    indefinite from Jan 2028) -> Monthly 31st indefinitely:
    #    max(S_0 ∩ T) = 2027-12-31 < min(S_1 ∩ T) = 2028-01-31 -> PROVEN SAFE!
    seg_2027 = SymbolicSourceStream(
        stream_id="s-2027",
        source_order=0,
        origin_segment_id=SEG_A,
        slice_spec=RuleSliceSpec(
            RecurrenceRule(
                Frequency.MONTHLY,
                date(2027, 1, 31),
                1,
                end_date=date(2027, 12, 31),
            )
        ),
    )
    seg_2028_plus = SymbolicSourceStream(
        stream_id="s-2028-inf",
        source_order=1,
        origin_segment_id=SEG_B,
        slice_spec=RuleSliceSpec(
            RecurrenceRule(Frequency.MONTHLY, date(2028, 1, 31), 1)
        ),
    )
    target_monthly_30 = RuleSliceSpec(
        RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 30), 1)
    )
    res_multi = prove_symbolic_survivor_mapping(
        (seg_2027, seg_2028_plus),
        target_segment_id=SEG_TARGET,
        target_slice_spec=target_monthly_30,
    )
    assert res_multi.is_safe is True
    assert (
        res_multi.stream_summaries[0].intersection.latest_witness.nominal_date  # type: ignore[union-attr]
        == date(2027, 11, 30)
    )
    assert (
        res_multi.stream_summaries[1].intersection.earliest_witness.nominal_date  # type: ignore[union-attr]
        == date(2028, 2, 29)
    )


def test_detects_overlapping_source_collisions_and_order_crossings() -> None:
    # 1. Distinct-origin indefinite Daily (interval 2) and Daily (interval 3) both
    #    hit 2027-01-04 (and every 6 days) -> OVERLAPPING_SOURCE_COLLISION!
    s_even = SymbolicSourceStream(
        stream_id="s-2",
        source_order=0,
        origin_segment_id=SEG_A,
        slice_spec=RuleSliceSpec(RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2)),
    )
    s_three = SymbolicSourceStream(
        stream_id="s-3",
        source_order=1,
        origin_segment_id=SEG_B,
        slice_spec=RuleSliceSpec(RecurrenceRule(Frequency.DAILY, MON_JAN_4, 3)),
    )
    res_col = prove_symbolic_survivor_mapping(
        (s_even, s_three),
        target_segment_id=SEG_TARGET,
        target_slice_spec=RuleSliceSpec(RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1)),
    )
    assert res_col.is_conflict is True
    assert res_col.conflict_kind == SurvivorConflictKind.OVERLAPPING_SOURCE_COLLISION
    assert res_col.conflict_witness is not None
    assert res_col.conflict_witness.dates == (MON_JAN_4,)
    with pytest.raises(UnsafeSurvivorProofError):
        require_safe_survivor_proof(res_col)

    # 2. Disjoint streams whose source_order is inverted vs calendar order
    #    (order 0 starts 2027-02-01, order 1 starts 2027-01-04) -> order conflict!
    s_later_date = SymbolicSourceStream(
        stream_id="s-feb",
        source_order=0,
        origin_segment_id=SEG_A,
        slice_spec=RuleSliceSpec(
            RecurrenceRule(Frequency.DAILY, date(2027, 2, 1), 1, max_occurrences=5)
        ),
    )
    s_earlier_date = SymbolicSourceStream(
        stream_id="s-jan",
        source_order=1,
        origin_segment_id=SEG_B,
        slice_spec=RuleSliceSpec(
            RecurrenceRule(Frequency.DAILY, date(2027, 1, 4), 1, max_occurrences=5)
        ),
    )
    res_order = prove_symbolic_survivor_mapping(
        (s_later_date, s_earlier_date),
        target_segment_id=SEG_TARGET,
        target_slice_spec=RuleSliceSpec(
            RecurrenceRule(Frequency.DAILY, date(2027, 1, 4), 1)
        ),
    )
    assert res_order.is_conflict is True
    assert res_order.conflict_kind == SurvivorConflictKind.SURVIVOR_ORDER_CONFLICT
    assert res_order.conflict_witness is not None
    assert res_order.conflict_witness.dates == (date(2027, 1, 4), date(2027, 2, 5))


def test_detects_anchor_collisions_and_anchor_order_conflicts() -> None:
    # Daily starting Jan 4 (slots: Jan 4, Jan 5, Jan 6, Jan 7, Jan 8)
    s_daily = SymbolicSourceStream(
        stream_id="s-daily",
        source_order=0,
        origin_segment_id=SEG_A,
        slice_spec=RuleSliceSpec(
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
        ),
    )

    # 1. Explicit anchor moves index 0 (Jan 4) to Jan 6, which collides with index 2!
    res_anchor_col = prove_symbolic_survivor_mapping(
        (s_daily,),
        target_segment_id=SEG_TARGET,
        target_slice_spec=RuleSliceSpec(
            RecurrenceRule(Frequency.DAILY, date(2027, 1, 6), 1, max_occurrences=3)
        ),
        explicit_anchor=SymbolicAnchorSpec(stream_id="s-daily", source_index=0),
    )
    assert res_anchor_col.is_conflict is True
    assert res_anchor_col.conflict_kind == SurvivorConflictKind.ANCHOR_COLLISION
    assert res_anchor_col.conflict_witness is not None
    assert res_anchor_col.conflict_witness.dates == (date(2027, 1, 6),)

    # 2. Explicit anchor moves index 2 (Jan 6) to unused date Jan 3, and target then
    #    generates Jan 4 (source index 0 < anchor index 2) -> ANCHOR_ORDER_CONFLICT!
    res_anchor_ord = prove_symbolic_survivor_mapping(
        (s_daily,),
        target_segment_id=SEG_TARGET,
        target_slice_spec=RuleSliceSpec(
            RecurrenceRule(Frequency.DAILY, date(2027, 1, 3), 1, max_occurrences=4)
        ),
        explicit_anchor=SymbolicAnchorSpec(stream_id="s-daily", source_index=2),
    )
    assert res_anchor_ord.is_conflict is True
    assert res_anchor_ord.conflict_kind == SurvivorConflictKind.ANCHOR_ORDER_CONFLICT

    # 3. Valid explicit anchor: moves index 0 (Jan 4) to unused date Jan 3, target
    #    then hits Jan 5, Jan 7 (indices 1, 3 > anchor 0) -> PROVEN SAFE!
    res_anchor_ok = prove_symbolic_survivor_mapping(
        (s_daily,),
        target_segment_id=SEG_TARGET,
        target_slice_spec=RuleSliceSpec(
            RecurrenceRule(Frequency.DAILY, date(2027, 1, 3), 2, max_occurrences=3)
        ),
        explicit_anchor=SymbolicAnchorSpec(stream_id="s-daily", source_index=0),
    )
    assert res_anchor_ok.is_safe is True


def test_deduplicates_convergent_paths_and_respects_clipped_siblings() -> None:
    # Two convergent paths with the SAME origin_segment_id & rule (overlapping slices)
    # + an out-of-scope clipped sibling stream with a DIFFERENT origin on the exact
    # same dates!
    rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1)
    path_1 = SymbolicSourceStream(
        stream_id="conv-1",
        source_order=0,
        origin_segment_id=SEG_A,
        slice_spec=RuleSliceSpec(rule, start_index=0, end_index_exclusive=10),
    )
    path_2 = SymbolicSourceStream(
        stream_id="conv-2",
        source_order=0,
        origin_segment_id=SEG_A,
        slice_spec=RuleSliceSpec(rule, start_index=5, end_index_exclusive=15),
    )
    clipped_sibling = SymbolicSourceStream(
        stream_id="clipped-sib",
        source_order=1,
        origin_segment_id=SEG_SIBLING,
        slice_spec=RuleSliceSpec(rule, start_index=0, end_index_exclusive=15),
        in_scope=False,
        descriptor_ids=frozenset({SEG_C}),
    )

    res = prove_symbolic_survivor_mapping(
        (path_1, path_2, clipped_sibling),
        target_segment_id=SEG_TARGET,
        target_slice_spec=RuleSliceSpec(
            RecurrenceRule(Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4))
        ),
    )
    assert res.is_safe is True
    assert res.clipped_stream_ids == ("clipped-sib",)
    assert len(res.convergent_groups) == 1
    assert res.convergent_groups[0].origin_segment_id == SEG_A
    assert res.convergent_groups[0].deduplicated_stream_ids == ("conv-1", "conv-2")

    # Even though clipped-sib is out of scope, reusing its descriptor UUID SEG_C
    # as target_segment_id is rejected!
    res_reused = prove_symbolic_survivor_mapping(
        (path_1, clipped_sibling),
        target_segment_id=SEG_C,
        target_slice_spec=RuleSliceSpec(rule),
    )
    assert res_reused.is_conflict is True
    assert res_reused.conflict_kind == SurvivorConflictKind.TARGET_ID_REUSED


def test_rejects_unsupported_and_unprovable_proofs_fail_closed() -> None:
    # 1. Explicit anchor + in-scope dormant stream -> UNSUPPORTED
    s_direct = SymbolicSourceStream(
        stream_id="direct",
        source_order=0,
        origin_segment_id=SEG_A,
        slice_spec=RuleSliceSpec(
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5)
        ),
    )
    s_dormant = SymbolicSourceStream(
        stream_id="dormant",
        source_order=0,
        origin_segment_id=SEG_B,
        slice_spec=RuleSliceSpec(
            RecurrenceRule(Frequency.DAILY, date(2027, 1, 10), 1, max_occurrences=3)
        ),
        channel=CandidateChannel.DORMANT,
    )
    res_combo = prove_symbolic_survivor_mapping(
        (s_direct, s_dormant),
        target_segment_id=SEG_TARGET,
        target_slice_spec=RuleSliceSpec(
            RecurrenceRule(Frequency.DAILY, date(2027, 1, 3), 2, max_occurrences=4)
        ),
        explicit_anchor=SymbolicAnchorSpec(stream_id="direct", source_index=0),
    )
    assert res_combo.status == SurvivorProofStatus.UNSUPPORTED
    assert res_combo.conflict_kind == SurvivorConflictKind.UNSUPPORTED_COMBINATION

    # 2. Exceeding max_cycle_residues budget -> UNSUPPORTED
    s_monthly = SymbolicSourceStream(
        stream_id="monthly",
        source_order=0,
        origin_segment_id=SEG_A,
        slice_spec=RuleSliceSpec(
            RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 1)
        ),
    )
    res_budget = prove_symbolic_survivor_mapping(
        (s_monthly,),
        target_segment_id=SEG_TARGET,
        target_slice_spec=RuleSliceSpec(
            RecurrenceRule(Frequency.DAILY, date(2027, 1, 1), 7)
        ),
        max_cycle_residues=50,
    )
    assert res_budget.is_unsupported is True
    assert res_budget.conflict_kind == SurvivorConflictKind.UNPROVABLE_INTERSECTION

    # 3. Documented proof assumptions & complexity metadata present
    assert "O(S^2 * C)" in PROOF_ASSUMPTIONS_AND_COMPLEXITY["time_complexity"]
    assert (
        "no occurrence enumeration"
        in (PROOF_ASSUMPTIONS_AND_COMPLEXITY["space_complexity"])
    )


def test_differential_agreement_with_finite_multi_source_reference_oracle() -> None:
    # Compare V11's symbolic proof verdict against V03's finite brute-force
    # `preview_multi_source_date_mapping` across safe, colliding, crossing, and
    # explicit-anchor cases!
    cases: list[
        tuple[
            tuple[RecurrenceSegment, ...],
            RecurrenceRule,
            SegmentSlice,
            tuple[int, int] | None,
            bool,
        ]
    ] = [
        # Safe sequential segments -> Weekly Mon/Wed/Fri
        (
            (
                RecurrenceSegment(
                    SEG_A,
                    RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5),
                    SegmentSlice(0, 5),
                ),
                RecurrenceSegment(
                    SEG_B,
                    RecurrenceRule(
                        Frequency.DAILY, date(2027, 1, 11), 1, max_occurrences=5
                    ),
                    SegmentSlice(0, 5),
                ),
            ),
            RecurrenceRule(
                Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=6
            ),
            SegmentSlice(0, 6),
            None,
            True,
        ),
        # Colliding overlapping segments on Jan 6 -> conflict
        (
            (
                RecurrenceSegment(
                    SEG_A,
                    RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=4),
                    SegmentSlice(0, 4),
                ),
                RecurrenceSegment(
                    SEG_B,
                    RecurrenceRule(
                        Frequency.DAILY, date(2027, 1, 6), 1, max_occurrences=4
                    ),
                    SegmentSlice(0, 4),
                ),
            ),
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=6),
            SegmentSlice(0, 6),
            None,
            False,
        ),
        # Inverted source order -> survivor order conflict
        (
            (
                RecurrenceSegment(
                    SEG_A,
                    RecurrenceRule(
                        Frequency.DAILY, date(2027, 1, 11), 1, max_occurrences=3
                    ),
                    SegmentSlice(0, 3),
                ),
                RecurrenceSegment(
                    SEG_B,
                    RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3),
                    SegmentSlice(0, 3),
                ),
            ),
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=10),
            SegmentSlice(0, 10),
            None,
            False,
        ),
        # Valid explicit anchor move to Jan 3
        (
            (
                RecurrenceSegment(
                    SEG_A,
                    RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5),
                    SegmentSlice(0, 5),
                ),
            ),
            RecurrenceRule(Frequency.DAILY, date(2027, 1, 3), 2, max_occurrences=3),
            SegmentSlice(0, 3),
            (0, 0),
            True,
        ),
        # Colliding explicit anchor move to Jan 6
        (
            (
                RecurrenceSegment(
                    SEG_A,
                    RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=5),
                    SegmentSlice(0, 5),
                ),
            ),
            RecurrenceRule(Frequency.DAILY, date(2027, 1, 6), 1, max_occurrences=3),
            SegmentSlice(0, 3),
            (0, 0),
            False,
        ),
    ]

    for segs, t_rule, t_slice, anchor_pair, expected_safe in cases:
        streams = tuple(
            SymbolicSourceStream(
                stream_id=f"src-{order}",
                source_order=order,
                origin_segment_id=seg.segment_id,
                slice_spec=RuleSliceSpec.from_segment(seg),
            )
            for order, seg in enumerate(segs)
        )
        sym_anchor = (
            SymbolicAnchorSpec(
                stream_id=f"src-{anchor_pair[0]}", source_index=anchor_pair[1]
            )
            if anchor_pair is not None
            else None
        )
        sym_res = prove_symbolic_survivor_mapping(
            streams,
            target_segment_id=SEG_TARGET,
            target_slice_spec=RuleSliceSpec(
                t_rule,
                start_index=t_slice.start_index,
                end_index_exclusive=t_slice.end_index_exclusive,
            ),
            explicit_anchor=sym_anchor,
        )

        # Compare against independent finite V03 oracle
        finite_selections = tuple(SourceSelection(seg, seg.slice) for seg in segs)
        finite_anchor = (
            OccurrenceCoordinate(segs[anchor_pair[0]].segment_id, anchor_pair[1])
            if anchor_pair is not None
            else None
        )
        if expected_safe:
            assert sym_res.is_safe is True
            preview_multi_source_date_mapping(
                finite_selections,
                target_segment_id=SEG_TARGET,
                target_rule=t_rule,
                target_slice=t_slice,
                explicit_anchor_source_coordinate=finite_anchor,
            )
        else:
            assert sym_res.is_conflict is True
            with pytest.raises(ValueError):
                preview_multi_source_date_mapping(
                    finite_selections,
                    target_segment_id=SEG_TARGET,
                    target_rule=t_rule,
                    target_slice=t_slice,
                    explicit_anchor_source_coordinate=finite_anchor,
                )
