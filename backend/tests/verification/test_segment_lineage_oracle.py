from dataclasses import FrozenInstanceError
from datetime import date
from itertools import pairwise
from uuid import UUID

import pytest

from verification.recurrence.calendar_oracle import (
    generate_daily_recurrence,
    generate_monthly_recurrence,
    generate_weekly_recurrence,
    generate_yearly_recurrence,
)
from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.segment_oracle import (
    CopySourceEdge,
    Frequency,
    OccurrenceCoordinate,
    RecurrenceLineage,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
    map_copied_coordinate,
    resolve_occurrence_identity,
    segment_nominal_date_at,
    split_lineage_segment,
    split_segment,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0x10000000_0000_4000_8000_000000000000 + n)


SEG_A = _uuid(1)
SEG_B = _uuid(2)
SEG_C = _uuid(3)
SEG_D = _uuid(4)
SEG_E = _uuid(5)
SEG_F = _uuid(6)
SEG_G = _uuid(7)
SEG_H = _uuid(8)
SEG_I = _uuid(9)
SEG_J = _uuid(10)
SEG_UNKNOWN = _uuid(9999)

JAN_1 = date(2027, 1, 1)


def _daily_root(
    *,
    segment_id: UUID = SEG_A,
    start_index: int = 0,
    end_index_exclusive: int = 10,
    max_occurrences: int | None = 10,
) -> RecurrenceSegment:
    rule = RecurrenceRule(
        frequency=Frequency.DAILY,
        start_date=JAN_1,
        interval=1,
        max_occurrences=max_occurrences,
    )
    return RecurrenceSegment(
        segment_id=segment_id,
        rule=rule,
        slice=SegmentSlice(start_index, end_index_exclusive),
    )


def _assert_lineage_contiguous_and_complete(lineage: RecurrenceLineage) -> None:
    active = lineage.active_segments
    assert len(active) >= 1
    assert active[0].slice.start_index == lineage.root.slice.start_index
    assert (
        active[-1].slice.end_index_exclusive == lineage.root.slice.end_index_exclusive
    )
    for left, right in pairwise(active):
        assert not left.slice.overlaps(right.slice)
        assert left.slice.end_index_exclusive == right.slice.start_index
    assert sum(len(seg.slice) for seg in active) == len(lineage.root.slice)


def test_initialize_from_root_and_immutability() -> None:
    root = _daily_root()
    lineage = RecurrenceLineage.from_root(root)

    assert lineage.root == root
    assert lineage.active_segments == (root,)
    assert lineage.retired_segments == ()
    assert lineage.descriptor_ids == frozenset({SEG_A})
    assert dict(lineage.descriptors) == {SEG_A: root}
    _assert_lineage_contiguous_and_complete(lineage)

    # Snapshot attributes and descriptor mapping are immutable
    with pytest.raises(FrozenInstanceError):
        lineage.active_segments = ()  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        lineage.retired_segments = (root,)  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        lineage.root = root  # type: ignore[misc]
    with pytest.raises(TypeError):
        lineage.descriptors[SEG_B] = root  # type: ignore[index]

    # Reject initializing from a child segment or non-segment
    child = split_segment(root, 0, later_segment_id=SEG_B).later
    with pytest.raises(ValueError):
        RecurrenceLineage.from_root(child)
    with pytest.raises(ValueError):
        RecurrenceLineage.from_root("not-a-segment")  # type: ignore[arg-type]


def test_repeated_splits_across_different_branches_preserve_order_and_identity() -> (
    None
):
    root = _daily_root(start_index=0, end_index_exclusive=10, max_occurrences=10)
    pre_split_dates = {i: segment_nominal_date_at(root, i) for i in range(10)}
    pre_split_ids = {i: resolve_occurrence_identity(root, i) for i in range(10)}

    v0 = RecurrenceLineage.from_root(root)

    # Split A [0, 10) at 4 -> B [0, 4), C [4, 10)
    v1 = v0.split_segment(SEG_A, 4, earlier_segment_id=SEG_B, later_segment_id=SEG_C)
    assert [s.segment_id for s in v1.active_segments] == [SEG_B, SEG_C]
    assert [s.segment_id for s in v1.retired_segments] == [SEG_A]

    # Split right branch C [4, 10) at 7 -> D [4, 7), E [7, 10)
    v2 = v1.split_segment(SEG_C, 7, earlier_segment_id=SEG_D, later_segment_id=SEG_E)
    assert [s.segment_id for s in v2.active_segments] == [SEG_B, SEG_D, SEG_E]
    assert [s.segment_id for s in v2.retired_segments] == [SEG_A, SEG_C]

    # Split left branch B [0, 4) at 2 -> F [0, 2), G [2, 4)
    v3 = v2.split_segment(SEG_B, 2, earlier_segment_id=SEG_F, later_segment_id=SEG_G)
    assert [s.segment_id for s in v3.active_segments] == [SEG_F, SEG_G, SEG_D, SEG_E]
    assert [s.segment_id for s in v3.retired_segments] == [SEG_A, SEG_C, SEG_B]

    # Replace middle branch D [4, 7) at its first index (4) -> H [4, 7)
    v4 = v3.split_segment(SEG_D, 4, later_segment_id=SEG_H)
    assert [s.segment_id for s in v4.active_segments] == [SEG_F, SEG_G, SEG_H, SEG_E]
    assert [s.slice for s in v4.active_segments] == [
        SegmentSlice(0, 2),
        SegmentSlice(2, 4),
        SegmentSlice(4, 7),
        SegmentSlice(7, 10),
    ]
    assert [s.segment_id for s in v4.retired_segments] == [SEG_A, SEG_C, SEG_B, SEG_D]
    assert v4.descriptor_ids == frozenset(
        {SEG_A, SEG_B, SEG_C, SEG_D, SEG_E, SEG_F, SEG_G, SEG_H}
    )

    # Prior snapshots remain completely unchanged
    assert [s.segment_id for s in v0.active_segments] == [SEG_A]
    assert [s.segment_id for s in v1.active_segments] == [SEG_B, SEG_C]
    assert [s.segment_id for s in v2.active_segments] == [SEG_B, SEG_D, SEG_E]
    assert [s.segment_id for s in v3.active_segments] == [SEG_F, SEG_G, SEG_D, SEG_E]

    # Every snapshot preserves root slice, dates, origin coordinates & birth UUIDs
    for snapshot in (v0, v1, v2, v3, v4):
        _assert_lineage_contiguous_and_complete(snapshot)
        for idx in range(10):
            active_seg = snapshot.active_segment_for_index(idx)
            assert idx in active_seg.slice
            assert snapshot.nominal_date_at(idx) == pre_split_dates[idx]
            assert snapshot.origin_coordinate_at(idx) == OccurrenceCoordinate(
                SEG_A, idx
            )
            assert snapshot.occurrence_identity_at(idx) == pre_split_ids[idx]
            assert snapshot.occurrence_identity_at(idx) == derive_occurrence_identity(
                SEG_A, pre_split_dates[idx]
            )

    # Out-of-root-slice lookups rejected
    for bad_idx in (-1, 10, True, False, "0", None):
        with pytest.raises(ValueError):
            v4.active_segment_for_index(bad_idx)  # type: ignore[arg-type]


def test_root_slice_starting_above_zero_preserved_across_splits() -> None:
    root = _daily_root(start_index=3, end_index_exclusive=12, max_occurrences=15)
    v0 = RecurrenceLineage.from_root(root)
    v1 = v0.split_segment(SEG_A, 7, earlier_segment_id=SEG_B, later_segment_id=SEG_C)
    v2 = v1.split_segment(SEG_C, 10, earlier_segment_id=SEG_D, later_segment_id=SEG_E)

    _assert_lineage_contiguous_and_complete(v2)
    assert [s.slice for s in v2.active_segments] == [
        SegmentSlice(3, 7),
        SegmentSlice(7, 10),
        SegmentSlice(10, 12),
    ]
    for idx in range(3, 12):
        assert v2.origin_coordinate_at(idx) == OccurrenceCoordinate(SEG_A, idx)
        assert v2.occurrence_identity_at(idx) == resolve_occurrence_identity(root, idx)

    with pytest.raises(ValueError):
        v2.active_segment_for_index(2)
    with pytest.raises(ValueError):
        v2.active_segment_for_index(12)


def test_reject_retired_unknown_reused_uuids_and_preserve_original_snapshot() -> None:
    root = _daily_root(start_index=0, end_index_exclusive=10, max_occurrences=10)
    v0 = RecurrenceLineage.from_root(root)
    v1 = v0.split_segment(SEG_A, 4, earlier_segment_id=SEG_B, later_segment_id=SEG_C)
    # Split left branch B -> D [0, 2), E [2, 4); active=(D, E, C), retired=(A, B)
    v2 = v1.split_segment(SEG_B, 2, earlier_segment_id=SEG_D, later_segment_id=SEG_E)

    expected_active = v2.active_segments
    expected_retired = v2.retired_segments
    expected_ids = v2.descriptor_ids
    expected_identities = {i: v2.occurrence_identity_at(i) for i in range(10)}

    # 1. Splitting a retired segment (root A or retired branch B) fails
    for retired_id in (SEG_A, SEG_B):
        with pytest.raises(ValueError):
            v2.split_segment(
                retired_id, 1, earlier_segment_id=SEG_F, later_segment_id=SEG_G
            )

    # 2. Splitting an unknown or invalid segment_id fails
    with pytest.raises(ValueError):
        v2.split_segment(
            SEG_UNKNOWN, 5, earlier_segment_id=SEG_F, later_segment_id=SEG_G
        )
    with pytest.raises(ValueError):
        split_lineage_segment(
            v2,
            "not-a-uuid",  # type: ignore[arg-type]
            5,
            earlier_segment_id=SEG_F,
            later_segment_id=SEG_G,
        )
    with pytest.raises(ValueError):
        split_lineage_segment(
            "not-a-lineage",  # type: ignore[arg-type]
            SEG_C,
            5,
            earlier_segment_id=SEG_F,
            later_segment_id=SEG_G,
        )

    # 3. Reusing ANY lineage UUID (active siblings D/E, target C, retired B, root A)
    for reused_id in (SEG_A, SEG_B, SEG_C, SEG_D, SEG_E):
        with pytest.raises(ValueError):
            v2.split_segment(
                SEG_C, 6, earlier_segment_id=reused_id, later_segment_id=SEG_F
            )
        with pytest.raises(ValueError):
            v2.split_segment(
                SEG_C, 6, earlier_segment_id=SEG_F, later_segment_id=reused_id
            )
        # Also rejected when replacing at first index
        with pytest.raises(ValueError):
            v2.split_segment(SEG_C, 4, later_segment_id=reused_id)

    # 4. Identical child UUIDs, missing earlier_segment_id, or out-of-slice split index
    with pytest.raises(ValueError):
        v2.split_segment(SEG_C, 6, earlier_segment_id=SEG_F, later_segment_id=SEG_F)
    with pytest.raises(ValueError):
        v2.split_segment(SEG_C, 6, later_segment_id=SEG_F)
    with pytest.raises(ValueError):
        v2.split_segment(SEG_C, 3, earlier_segment_id=SEG_F, later_segment_id=SEG_G)
    with pytest.raises(ValueError):
        v2.split_segment(SEG_C, 10, earlier_segment_id=SEG_F, later_segment_id=SEG_G)

    # Original snapshot v2 is completely untouched after all failed operations
    assert v2.active_segments == expected_active
    assert v2.retired_segments == expected_retired
    assert v2.descriptor_ids == expected_ids
    assert {i: v2.occurrence_identity_at(i) for i in range(10)} == expected_identities


def test_direct_construction_rejects_inconsistent_lineage_states() -> None:
    root = _daily_root(start_index=0, end_index_exclusive=10, max_occurrences=10)
    split_1 = split_segment(root, 4, earlier_segment_id=SEG_B, later_segment_id=SEG_C)
    assert split_1.earlier is not None
    seg_b = split_1.earlier
    seg_c = split_1.later

    # Empty active segments or non-tuple containers
    with pytest.raises(ValueError):
        RecurrenceLineage(root=root, active_segments=(), retired_segments=(root,))
    with pytest.raises(ValueError):
        RecurrenceLineage(
            root=root,
            active_segments=[root],  # type: ignore[arg-type]
            retired_segments=(),
        )
    with pytest.raises(ValueError):
        RecurrenceLineage(
            root=root,
            active_segments=(root,),
            retired_segments=[],  # type: ignore[arg-type]
        )

    # Active segments out of order
    with pytest.raises(ValueError):
        RecurrenceLineage(
            root=root, active_segments=(seg_c, seg_b), retired_segments=(root,)
        )

    # Missing root from retired segments while children are active
    with pytest.raises(ValueError):
        RecurrenceLineage(
            root=root, active_segments=(seg_b, seg_c), retired_segments=()
        )

    # Root present in both active and retired
    with pytest.raises(ValueError):
        RecurrenceLineage(root=root, active_segments=(root,), retired_segments=(root,))

    # Overlapping active slices: [0, 6) and [4, 10)
    seg_overlap = RecurrenceSegment(
        SEG_D,
        root.rule,
        SegmentSlice(0, 6),
        source=CopySourceEdge(root, SegmentSlice(0, 6)),
    )
    with pytest.raises(ValueError):
        RecurrenceLineage(
            root=root, active_segments=(seg_overlap, seg_c), retired_segments=(root,)
        )

    # Gap between active slices: [0, 3) and [4, 10)
    seg_gap = RecurrenceSegment(
        SEG_D,
        root.rule,
        SegmentSlice(0, 3),
        source=CopySourceEdge(root, SegmentSlice(0, 3)),
    )
    with pytest.raises(ValueError):
        RecurrenceLineage(
            root=root, active_segments=(seg_gap, seg_c), retired_segments=(root,)
        )

    # Incomplete coverage of root slice: [0, 4) only
    with pytest.raises(ValueError):
        RecurrenceLineage(root=root, active_segments=(seg_b,), retired_segments=(root,))

    # Unreferenced / dangling retired segment
    seg_dangling = RecurrenceSegment(
        SEG_E,
        root.rule,
        SegmentSlice(0, 2),
        source=CopySourceEdge(root, SegmentSlice(0, 2)),
    )
    with pytest.raises(ValueError):
        RecurrenceLineage(
            root=root,
            active_segments=(seg_b, seg_c),
            retired_segments=(root, seg_dangling),
        )

    # Foreign segment from a different root
    other_root = _daily_root(
        segment_id=SEG_I, start_index=0, end_index_exclusive=10, max_occurrences=10
    )
    foreign_child = split_segment(
        other_root, 4, earlier_segment_id=SEG_J, later_segment_id=SEG_H
    ).later
    with pytest.raises(ValueError):
        RecurrenceLineage(
            root=root,
            active_segments=(seg_b, foreign_child),
            retired_segments=(root,),
        )


def test_more_than_100_sequential_splits_and_replacements() -> None:
    total_slots = 150
    root = _daily_root(
        segment_id=_uuid(1),
        start_index=0,
        end_index_exclusive=total_slots,
        max_occurrences=total_slots,
    )
    expected_dates = [segment_nominal_date_at(root, i) for i in range(total_slots)]
    expected_ids = [resolve_occurrence_identity(root, i) for i in range(total_slots)]

    lineage = RecurrenceLineage.from_root(root)
    next_uid = 2
    operations = 120

    for step in range(operations):
        active = lineage.active_segments
        # Alternate across leftmost, middle, and rightmost active segments
        target = active[(step * 7) % len(active)]
        lo = target.slice.start_index
        hi = target.slice.end_index_exclusive

        if step % 4 == 0 or hi - lo == 1:
            # First-index replacement (produces 1 child, omits empty earlier)
            later_id = _uuid(next_uid)
            next_uid += 1
            lineage = lineage.split_segment(
                target.segment_id,
                lo,
                later_segment_id=later_id,
            )
        else:
            # Interior split (produces 2 children)
            split_idx = lo + 1 + (step % (hi - lo - 1))
            earlier_id = _uuid(next_uid)
            later_id = _uuid(next_uid + 1)
            next_uid += 2
            lineage = lineage.split_segment(
                target.segment_id,
                split_idx,
                earlier_segment_id=earlier_id,
                later_segment_id=later_id,
            )

    _assert_lineage_contiguous_and_complete(lineage)
    assert len(lineage.retired_segments) == operations
    assert len(lineage.descriptor_ids) == (
        len(lineage.active_segments) + len(lineage.retired_segments)
    )
    assert len(lineage.descriptor_ids) == next_uid - 1

    # Verify every occurrence retains exact original date, coordinate, and birth UUID
    for idx in range(total_slots):
        active_seg = lineage.active_segment_for_index(idx)
        assert map_copied_coordinate(active_seg, idx) == OccurrenceCoordinate(
            root.segment_id, idx
        )
        assert lineage.nominal_date_at(idx) == expected_dates[idx]
        assert lineage.occurrence_identity_at(idx) == expected_ids[idx]
        assert lineage.occurrence_identity_at(idx) == derive_occurrence_identity(
            root.segment_id, expected_dates[idx]
        )


@pytest.mark.parametrize(
    ("rule", "slot_count", "expected_dates"),
    [
        (
            RecurrenceRule(
                frequency=Frequency.DAILY,
                start_date=JAN_1,
                interval=3,
                max_occurrences=12,
            ),
            12,
            generate_daily_recurrence(JAN_1, 3, date(2028, 1, 1), max_occurrences=12),
        ),
        (
            RecurrenceRule(
                frequency=Frequency.WEEKLY,
                start_date=JAN_1,
                interval=2,
                weekdays=(0, 2, 4),
                max_occurrences=12,
            ),
            12,
            generate_weekly_recurrence(
                JAN_1, 2, date(2028, 1, 1), weekdays=[2, 0, 4], max_occurrences=12
            ),
        ),
        (
            RecurrenceRule(
                frequency=Frequency.MONTHLY,
                start_date=date(2027, 1, 31),
                interval=1,
                max_occurrences=16,
            ),
            16,
            generate_monthly_recurrence(
                date(2027, 1, 31), 1, date(2029, 12, 31), max_occurrences=16
            ),
        ),
        (
            RecurrenceRule(
                frequency=Frequency.YEARLY,
                start_date=date(2024, 2, 29),
                interval=1,
                max_occurrences=10,
            ),
            10,
            generate_yearly_recurrence(
                date(2024, 2, 29), 1, date(2040, 12, 31), max_occurrences=10
            ),
        ),
    ],
    ids=[
        "daily_interval_3",
        "weekly_reanchored_interval_2",
        "monthly_jan_31_across_leap_year",
        "yearly_feb_29_clamping_and_restoration",
    ],
)
def test_multi_split_lineage_matches_calendar_oracles_across_all_frequencies(
    rule: RecurrenceRule,
    slot_count: int,
    expected_dates: list[date],
) -> None:
    assert len(expected_dates) == slot_count

    root = RecurrenceSegment(SEG_A, rule, SegmentSlice(0, slot_count))
    lineage = RecurrenceLineage.from_root(root)

    # Split at index 1, then split later branch near midpoint, then replace middle slice
    lineage = lineage.split_segment(
        SEG_A, 1, earlier_segment_id=SEG_B, later_segment_id=SEG_C
    )
    mid = slot_count // 2
    lineage = lineage.split_segment(
        SEG_C, mid, earlier_segment_id=SEG_D, later_segment_id=SEG_E
    )
    lineage = lineage.split_segment(SEG_D, 1, later_segment_id=SEG_F)
    lineage = lineage.split_segment(
        SEG_E, slot_count - 1, earlier_segment_id=SEG_G, later_segment_id=SEG_H
    )

    _assert_lineage_contiguous_and_complete(lineage)
    assert [s.segment_id for s in lineage.active_segments] == [
        SEG_B,
        SEG_F,
        SEG_G,
        SEG_H,
    ]
    assert [s.segment_id for s in lineage.retired_segments] == [
        SEG_A,
        SEG_C,
        SEG_D,
        SEG_E,
    ]

    actual_dates = [lineage.nominal_date_at(i) for i in range(slot_count)]
    assert actual_dates == expected_dates

    for i, expected_date in enumerate(expected_dates):
        assert lineage.origin_coordinate_at(i) == OccurrenceCoordinate(SEG_A, i)
        assert lineage.occurrence_identity_at(i) == derive_occurrence_identity(
            SEG_A, expected_date
        )


def test_reject_overlapping_retired_parents_with_valid_looking_active_partition() -> (
    None
):
    """Review counterexample: A [0, 10) -> overlapping retired B [0, 6) and C [4, 10),
    each with an incomplete single child D [0, 5) and E [5, 10). Active (D, E) covers
    [0, 10), so only retired-descriptor partition validation catches it."""
    root_a = _daily_root(
        segment_id=SEG_A, start_index=0, end_index_exclusive=10, max_occurrences=10
    )
    seg_b = RecurrenceSegment(
        SEG_B,
        root_a.rule,
        SegmentSlice(0, 6),
        source=CopySourceEdge(root_a, SegmentSlice(0, 6)),
    )
    seg_c = RecurrenceSegment(
        SEG_C,
        root_a.rule,
        SegmentSlice(4, 10),
        source=CopySourceEdge(root_a, SegmentSlice(4, 10)),
    )
    seg_d = RecurrenceSegment(
        SEG_D,
        root_a.rule,
        SegmentSlice(0, 5),
        source=CopySourceEdge(seg_b, SegmentSlice(0, 5)),
    )
    seg_e = RecurrenceSegment(
        SEG_E,
        root_a.rule,
        SegmentSlice(5, 10),
        source=CopySourceEdge(seg_c, SegmentSlice(5, 10)),
    )

    with pytest.raises(ValueError, match="partition of the parent slice"):
        RecurrenceLineage(
            root=root_a,
            active_segments=(seg_d, seg_e),
            retired_segments=(root_a, seg_b, seg_c),
        )


def test_reject_incomplete_historical_partitions() -> None:
    root_a = _daily_root(
        segment_id=SEG_A, start_index=0, end_index_exclusive=10, max_occurrences=10
    )

    # Single child dropping suffix [0, 9) or prefix [1, 10)
    for incomplete_slice in (SegmentSlice(0, 9), SegmentSlice(1, 10)):
        child = RecurrenceSegment(
            SEG_B,
            root_a.rule,
            incomplete_slice,
            source=CopySourceEdge(root_a, incomplete_slice),
        )
        with pytest.raises(ValueError, match="Single child of a retired segment"):
            RecurrenceLineage(
                root=root_a,
                active_segments=(child,),
                retired_segments=(root_a,),
            )

    # Two children leaving a gap [0, 4) and [6, 10)
    seg_left = RecurrenceSegment(
        SEG_B,
        root_a.rule,
        SegmentSlice(0, 4),
        source=CopySourceEdge(root_a, SegmentSlice(0, 4)),
    )
    seg_right = RecurrenceSegment(
        SEG_C,
        root_a.rule,
        SegmentSlice(6, 10),
        source=CopySourceEdge(root_a, SegmentSlice(6, 10)),
    )
    with pytest.raises(ValueError, match="partition of the parent slice"):
        RecurrenceLineage(
            root=root_a,
            active_segments=(seg_left, seg_right),
            retired_segments=(root_a,),
        )

    # Two contiguous children missing start [1, 5) and [5, 10)
    seg_missing_start = RecurrenceSegment(
        SEG_D,
        root_a.rule,
        SegmentSlice(1, 5),
        source=CopySourceEdge(root_a, SegmentSlice(1, 5)),
    )
    seg_end = RecurrenceSegment(
        SEG_E,
        root_a.rule,
        SegmentSlice(5, 10),
        source=CopySourceEdge(root_a, SegmentSlice(5, 10)),
    )
    with pytest.raises(ValueError, match="partition of the parent slice"):
        RecurrenceLineage(
            root=root_a,
            active_segments=(seg_missing_start, seg_end),
            retired_segments=(root_a,),
        )


def test_reject_overlapping_historical_partitions() -> None:
    root_a = _daily_root(
        segment_id=SEG_A, start_index=0, end_index_exclusive=10, max_occurrences=10
    )

    # Partially overlapping children: [0, 6) and [4, 10)
    seg_b = RecurrenceSegment(
        SEG_B,
        root_a.rule,
        SegmentSlice(0, 6),
        source=CopySourceEdge(root_a, SegmentSlice(0, 6)),
    )
    seg_c = RecurrenceSegment(
        SEG_C,
        root_a.rule,
        SegmentSlice(4, 10),
        source=CopySourceEdge(root_a, SegmentSlice(4, 10)),
    )
    with pytest.raises(ValueError, match="partition of the parent slice"):
        RecurrenceLineage(
            root=root_a,
            active_segments=(seg_b, seg_c),
            retired_segments=(root_a,),
        )

    # Identical / fully overlapping children: [0, 10) and [0, 10)
    seg_dup_1 = RecurrenceSegment(
        SEG_D,
        root_a.rule,
        SegmentSlice(0, 10),
        source=CopySourceEdge(root_a, SegmentSlice(0, 10)),
    )
    seg_dup_2 = RecurrenceSegment(
        SEG_E,
        root_a.rule,
        SegmentSlice(0, 10),
        source=CopySourceEdge(root_a, SegmentSlice(0, 10)),
    )
    with pytest.raises(ValueError, match="partition of the parent slice"):
        RecurrenceLineage(
            root=root_a,
            active_segments=(seg_dup_1, seg_dup_2),
            retired_segments=(root_a,),
        )


def test_reject_invalid_retired_child_counts() -> None:
    root_a = _daily_root(
        segment_id=SEG_A, start_index=0, end_index_exclusive=10, max_occurrences=10
    )

    # Three immediate children forming an exact active partition of [0, 10) -> invalid!
    seg_b = RecurrenceSegment(
        SEG_B,
        root_a.rule,
        SegmentSlice(0, 3),
        source=CopySourceEdge(root_a, SegmentSlice(0, 3)),
    )
    seg_c = RecurrenceSegment(
        SEG_C,
        root_a.rule,
        SegmentSlice(3, 6),
        source=CopySourceEdge(root_a, SegmentSlice(3, 6)),
    )
    seg_d = RecurrenceSegment(
        SEG_D,
        root_a.rule,
        SegmentSlice(6, 10),
        source=CopySourceEdge(root_a, SegmentSlice(6, 10)),
    )
    with pytest.raises(ValueError, match="either one or two immediate children"):
        RecurrenceLineage(
            root=root_a,
            active_segments=(seg_b, seg_c, seg_d),
            retired_segments=(root_a,),
        )

    # Zero immediate children (dangling retired descriptor) -> invalid!
    split_1 = split_segment(root_a, 4, earlier_segment_id=SEG_E, later_segment_id=SEG_F)
    assert split_1.earlier is not None
    dangling = RecurrenceSegment(
        SEG_G,
        root_a.rule,
        SegmentSlice(0, 2),
        source=CopySourceEdge(root_a, SegmentSlice(0, 2)),
    )
    with pytest.raises(ValueError, match="either one or two immediate children"):
        RecurrenceLineage(
            root=root_a,
            active_segments=(split_1.earlier, split_1.later),
            retired_segments=(root_a, dangling),
        )
