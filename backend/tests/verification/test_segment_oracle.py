from datetime import date, timedelta
from uuid import UUID

import pytest

from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.segment_oracle import (
    CopySourceEdge,
    Frequency,
    OccurrenceCoordinate,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
    map_copied_coordinate,
    resolve_occurrence_identity,
    segment_nominal_date_at,
    split_segment,
)

SEG_A = UUID("11111111-1111-4111-8111-111111111111")
SEG_B = UUID("22222222-2222-4222-8222-222222222222")
SEG_C = UUID("33333333-3333-4333-8333-333333333333")
SEG_D = UUID("44444444-4444-4444-8444-444444444444")
SEG_E = UUID("55555555-5555-4555-8555-555555555555")

JAN_1 = date(2027, 1, 1)
JAN_31 = date(2027, 1, 31)


def _daily_segment(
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


def test_segment_slice_valid_half_open_boundaries() -> None:
    s = SegmentSlice(3, 10)
    assert len(s) == 7
    assert 2 not in s
    assert 3 in s
    assert 9 in s
    assert 10 not in s
    assert True not in s
    assert False not in s
    assert "3" not in s

    assert not SegmentSlice(0, 3).overlaps(SegmentSlice(3, 10))
    assert SegmentSlice(0, 4).overlaps(SegmentSlice(3, 10))
    assert SegmentSlice(3, 6).overlaps(SegmentSlice(5, 8))


@pytest.mark.parametrize(
    ("start_index", "end_index_exclusive"),
    [
        (-1, 5),
        (-5, -1),
        (0, -1),
        (0, 0),
        (3, 3),
        (5, 3),
        (1, 0),
        (False, 5),
        (0, True),
        (0.0, 5),
        (0, 5.0),
        ("0", 5),
        (None, 5),
        (0, None),
    ],
    ids=[
        "negative_start",
        "both_negative",
        "negative_end",
        "empty_at_zero",
        "empty_above_zero",
        "reversed_5_3",
        "reversed_1_0",
        "bool_start",
        "bool_end",
        "float_start",
        "float_end",
        "string_start",
        "none_start",
        "none_end",
    ],
)
def test_segment_slice_rejects_invalid_ranges(
    start_index: object,
    end_index_exclusive: object,
) -> None:
    with pytest.raises(ValueError):
        SegmentSlice(start_index, end_index_exclusive)  # type: ignore[arg-type]


def test_daily_prompt_example_split_at_index_3() -> None:
    seg_a = _daily_segment(segment_id=SEG_A, start_index=0, end_index_exclusive=10)
    pre_split_dates = {i: segment_nominal_date_at(seg_a, i) for i in range(10)}
    pre_split_ids = {i: resolve_occurrence_identity(seg_a, i) for i in range(10)}

    result = split_segment(
        seg_a,
        3,
        earlier_segment_id=SEG_B,
        later_segment_id=SEG_C,
    )

    assert result.earlier is not None
    seg_b = result.earlier
    seg_c = result.later

    # Distinct child segment UUIDs and non-overlapping partition equal to [0, 10)
    assert seg_b.segment_id == SEG_B
    assert seg_c.segment_id == SEG_C
    assert seg_b.segment_id != seg_a.segment_id
    assert seg_c.segment_id != seg_a.segment_id
    assert seg_b.segment_id != seg_c.segment_id

    assert seg_b.slice == SegmentSlice(0, 3)
    assert seg_c.slice == SegmentSlice(3, 10)
    assert not seg_b.slice.overlaps(seg_c.slice)
    assert seg_b.slice.end_index_exclusive == seg_c.slice.start_index
    assert len(seg_b.slice) + len(seg_c.slice) == len(seg_a.slice)

    # Rule, calendar anchor, and count preserved unchanged
    assert seg_b.rule == seg_a.rule
    assert seg_c.rule == seg_a.rule
    assert seg_c.rule.start_date == JAN_1
    assert seg_c.rule.max_occurrences == 10

    # Logical order, nominal indexes, dates, coordinates, and occurrence UUIDs preserved
    observed_indexes: list[int] = []
    for child in result.children:
        for idx in range(child.slice.start_index, child.slice.end_index_exclusive):
            observed_indexes.append(idx)
            assert map_copied_coordinate(child, idx) == OccurrenceCoordinate(SEG_A, idx)
            assert segment_nominal_date_at(child, idx) == pre_split_dates[idx]
            assert segment_nominal_date_at(child, idx) == JAN_1 + timedelta(days=idx)
            assert resolve_occurrence_identity(child, idx) == pre_split_ids[idx]
            assert resolve_occurrence_identity(child, idx) == (
                derive_occurrence_identity(SEG_A, pre_split_dates[idx])
            )

    assert observed_indexes == list(range(10))


def test_mandatory_regression_monthly_jan_31_split_at_feb_28() -> None:
    """REC-14: Splitting monthly Jan 31 pattern at index 1 (Feb 28) preserves anchor
    (Mar 31, Apr 30), original count (4), and all four occurrence UUIDs."""
    monthly_rule = RecurrenceRule(
        frequency=Frequency.MONTHLY,
        start_date=JAN_31,
        interval=1,
        max_occurrences=4,
    )
    seg_a = RecurrenceSegment(
        segment_id=SEG_A,
        rule=monthly_rule,
        slice=SegmentSlice(0, 4),
    )

    expected_dates = {
        0: date(2027, 1, 31),
        1: date(2027, 2, 28),
        2: date(2027, 3, 31),
        3: date(2027, 4, 30),
    }
    pre_split_ids = {i: resolve_occurrence_identity(seg_a, i) for i in range(4)}
    for i, expected_date in expected_dates.items():
        assert segment_nominal_date_at(seg_a, i) == expected_date
        assert pre_split_ids[i] == derive_occurrence_identity(SEG_A, expected_date)

    result = split_segment(
        seg_a,
        1,
        earlier_segment_id=SEG_B,
        later_segment_id=SEG_C,
    )

    assert result.earlier is not None
    seg_b = result.earlier
    seg_c = result.later

    assert seg_b.slice == SegmentSlice(0, 1)
    assert seg_c.slice == SegmentSlice(1, 4)

    # Anchor must remain Jan 31 (never drift to Feb 28) and count remains 4
    assert seg_c.rule.start_date == JAN_31
    assert seg_c.rule.max_occurrences == 4

    # Earlier segment covers index 0 (Jan 31)
    assert segment_nominal_date_at(seg_b, 0) == date(2027, 1, 31)
    assert map_copied_coordinate(seg_b, 0) == OccurrenceCoordinate(SEG_A, 0)
    assert resolve_occurrence_identity(seg_b, 0) == pre_split_ids[0]

    # Later segment covers indexes 1..3 (Feb 28, Mar 31, Apr 30) with original UUIDs
    for idx in (1, 2, 3):
        assert segment_nominal_date_at(seg_c, idx) == expected_dates[idx]
        assert map_copied_coordinate(seg_c, idx) == OccurrenceCoordinate(SEG_A, idx)
        assert resolve_occurrence_identity(seg_c, idx) == pre_split_ids[idx]

    # Out-of-slice lookups rejected on both children
    with pytest.raises(ValueError):
        resolve_occurrence_identity(seg_b, 1)
    with pytest.raises(ValueError):
        resolve_occurrence_identity(seg_c, 0)
    with pytest.raises(ValueError):
        resolve_occurrence_identity(seg_c, 4)


def test_split_at_first_index_omits_empty_earlier_segment() -> None:
    seg_a = _daily_segment(segment_id=SEG_A, start_index=0, end_index_exclusive=10)

    # Without passing earlier_segment_id
    result = split_segment(seg_a, 0, later_segment_id=SEG_C)
    assert result.earlier is None
    assert result.children == (result.later,)
    assert result.later.segment_id == SEG_C
    assert result.later.slice == SegmentSlice(0, 10)
    assert result.later.rule == seg_a.rule

    for idx in range(10):
        assert map_copied_coordinate(result.later, idx) == OccurrenceCoordinate(
            SEG_A, idx
        )
        assert resolve_occurrence_identity(
            result.later, idx
        ) == resolve_occurrence_identity(seg_a, idx)

    # Also accepted when a distinct valid earlier_segment_id is supplied
    result_with_unused_earlier = split_segment(
        seg_a, 0, earlier_segment_id=SEG_B, later_segment_id=SEG_C
    )
    assert result_with_unused_earlier.earlier is None
    assert result_with_unused_earlier.later.slice == SegmentSlice(0, 10)


def test_split_at_last_index() -> None:
    seg_a = _daily_segment(segment_id=SEG_A, start_index=0, end_index_exclusive=10)
    result = split_segment(
        seg_a,
        9,
        earlier_segment_id=SEG_B,
        later_segment_id=SEG_C,
    )

    assert result.earlier is not None
    assert result.earlier.slice == SegmentSlice(0, 9)
    assert result.later.slice == SegmentSlice(9, 10)
    assert not result.earlier.slice.overlaps(result.later.slice)
    assert len(result.earlier.slice) + len(result.later.slice) == 10

    assert map_copied_coordinate(result.earlier, 8) == OccurrenceCoordinate(SEG_A, 8)
    assert map_copied_coordinate(result.later, 9) == OccurrenceCoordinate(SEG_A, 9)
    assert resolve_occurrence_identity(result.later, 9) == resolve_occurrence_identity(
        seg_a, 9
    )


@pytest.mark.parametrize(
    ("start_index", "max_occurrences"),
    [
        (0, 1),
        (5, 10),
    ],
    ids=["single_slot_at_zero", "single_slot_above_zero"],
)
def test_split_single_occurrence_segment(
    start_index: int,
    max_occurrences: int,
) -> None:
    seg = _daily_segment(
        segment_id=SEG_A,
        start_index=start_index,
        end_index_exclusive=start_index + 1,
        max_occurrences=max_occurrences,
    )
    original_id = resolve_occurrence_identity(seg, start_index)

    result = split_segment(seg, start_index, later_segment_id=SEG_C)
    assert result.earlier is None
    assert result.children == (result.later,)
    assert result.later.slice == SegmentSlice(start_index, start_index + 1)
    assert map_copied_coordinate(result.later, start_index) == OccurrenceCoordinate(
        SEG_A, start_index
    )
    assert resolve_occurrence_identity(result.later, start_index) == original_id

    with pytest.raises(ValueError):
        split_segment(seg, start_index + 1, later_segment_id=SEG_C)


def test_source_slice_starting_above_zero_and_nested_splits() -> None:
    # Split A [0, 10) at 3 -> B [0, 3), C [3, 10)
    seg_a = _daily_segment(segment_id=SEG_A, start_index=0, end_index_exclusive=10)
    first_split = split_segment(
        seg_a, 3, earlier_segment_id=SEG_B, later_segment_id=SEG_C
    )
    seg_c = first_split.later
    assert seg_c.slice == SegmentSlice(3, 10)

    # Split C [3, 10) at its first index (3) -> earlier omitted, later [3, 10)
    at_first = split_segment(seg_c, 3, later_segment_id=SEG_D)
    assert at_first.earlier is None
    assert at_first.later.slice == SegmentSlice(3, 10)
    assert map_copied_coordinate(at_first.later, 7) == OccurrenceCoordinate(SEG_A, 7)

    # Split C [3, 10) in the interior at 6 -> D [3, 6), E [6, 10)
    second_split = split_segment(
        seg_c, 6, earlier_segment_id=SEG_D, later_segment_id=SEG_E
    )
    assert second_split.earlier is not None
    seg_d = second_split.earlier
    seg_e = second_split.later

    assert seg_d.slice == SegmentSlice(3, 6)
    assert seg_e.slice == SegmentSlice(6, 10)
    assert not seg_d.slice.overlaps(seg_e.slice)

    # Verify nested provenance resolves all the way back to root SEG_A
    combined = (first_split.earlier, seg_d, seg_e)
    all_indexes: list[int] = []
    for seg in combined:
        assert seg is not None
        for idx in range(seg.slice.start_index, seg.slice.end_index_exclusive):
            all_indexes.append(idx)
            assert map_copied_coordinate(seg, idx) == OccurrenceCoordinate(SEG_A, idx)
            assert resolve_occurrence_identity(seg, idx) == (
                resolve_occurrence_identity(seg_a, idx)
            )
    assert all_indexes == list(range(10))


def test_weekly_and_yearly_anchors_and_identities_preserved_across_split() -> None:
    # Weekly: start Fri Jan 1, Mon/Wed [0, 2], every 2 weeks ->
    # Jan 4 (#0), Jan 6 (#1), Jan 18 (#2), Jan 20 (#3), Feb 1 (#4), Feb 3 (#5)
    weekly_rule = RecurrenceRule(
        frequency=Frequency.WEEKLY,
        start_date=JAN_1,
        interval=2,
        weekdays=[2, 0, 2],  # type: ignore[arg-type]
        max_occurrences=6,
    )
    assert weekly_rule.weekdays == (0, 2)
    weekly_seg = RecurrenceSegment(SEG_A, weekly_rule, SegmentSlice(0, 6))
    weekly_split = split_segment(
        weekly_seg, 2, earlier_segment_id=SEG_B, later_segment_id=SEG_C
    )
    assert weekly_split.earlier is not None
    assert segment_nominal_date_at(weekly_split.later, 2) == date(2027, 1, 18)
    assert segment_nominal_date_at(weekly_split.later, 5) == date(2027, 2, 3)
    for idx in range(2, 6):
        assert resolve_occurrence_identity(
            weekly_split.later, idx
        ) == resolve_occurrence_identity(weekly_seg, idx)

    # Yearly: Feb 29 2024 every year -> split at index 1 (2025-02-28)
    # Index 4 must still restore to 2028-02-29!
    yearly_rule = RecurrenceRule(
        frequency=Frequency.YEARLY,
        start_date=date(2024, 2, 29),
        interval=1,
        max_occurrences=5,
    )
    yearly_seg = RecurrenceSegment(SEG_A, yearly_rule, SegmentSlice(0, 5))
    yearly_split = split_segment(
        yearly_seg, 1, earlier_segment_id=SEG_B, later_segment_id=SEG_C
    )
    assert yearly_split.earlier is not None
    assert segment_nominal_date_at(yearly_split.later, 1) == date(2025, 2, 28)
    assert segment_nominal_date_at(yearly_split.later, 4) == date(2028, 2, 29)
    for idx in range(1, 5):
        assert resolve_occurrence_identity(
            yearly_split.later, idx
        ) == resolve_occurrence_identity(yearly_seg, idx)


@pytest.mark.parametrize(
    "bad_split_index",
    [-1, 0, 2, 10, 11, True, False, 5.0, "5", None],
    ids=[
        "negative",
        "before_slice_zero",
        "just_before_slice_start",
        "at_exclusive_end",
        "beyond_exclusive_end",
        "bool_true",
        "bool_false",
        "float",
        "string",
        "none",
    ],
)
def test_split_rejects_indexes_outside_source_slice(bad_split_index: object) -> None:
    seg = _daily_segment(segment_id=SEG_A, start_index=3, end_index_exclusive=10)
    with pytest.raises(ValueError):
        split_segment(
            seg,
            bad_split_index,  # type: ignore[arg-type]
            earlier_segment_id=SEG_B,
            later_segment_id=SEG_C,
        )


def test_rejects_invalid_and_reused_segment_uuids() -> None:
    rule = RecurrenceRule(Frequency.DAILY, JAN_1, 1, max_occurrences=10)

    # Invalid segment_id on RecurrenceSegment
    for bad_id in ("11111111-1111-4111-8111-111111111111", 123, None, True):
        with pytest.raises(ValueError):
            RecurrenceSegment(bad_id, rule, SegmentSlice(0, 10))  # type: ignore[arg-type]

    seg_a = RecurrenceSegment(SEG_A, rule, SegmentSlice(0, 10))

    # Missing earlier_segment_id when earlier segment is non-empty
    with pytest.raises(ValueError):
        split_segment(seg_a, 3, later_segment_id=SEG_C)

    # Invalid earlier_segment_id / later_segment_id types
    with pytest.raises(ValueError):
        split_segment(
            seg_a,
            3,
            earlier_segment_id="not-a-uuid",  # type: ignore[arg-type]
            later_segment_id=SEG_C,
        )
    with pytest.raises(ValueError):
        split_segment(
            seg_a,
            3,
            earlier_segment_id=SEG_B,
            later_segment_id="not-a-uuid",  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        split_segment(
            seg_a,
            0,
            earlier_segment_id="not-a-uuid",  # type: ignore[arg-type]
            later_segment_id=SEG_C,
        )

    # Reused source UUID or identical child UUIDs
    with pytest.raises(ValueError):
        split_segment(seg_a, 3, earlier_segment_id=SEG_A, later_segment_id=SEG_C)
    with pytest.raises(ValueError):
        split_segment(seg_a, 3, earlier_segment_id=SEG_B, later_segment_id=SEG_A)
    with pytest.raises(ValueError):
        split_segment(seg_a, 3, earlier_segment_id=SEG_B, later_segment_id=SEG_B)
    with pytest.raises(ValueError):
        split_segment(seg_a, 0, later_segment_id=SEG_A)
    with pytest.raises(ValueError):
        split_segment(seg_a, 0, earlier_segment_id=SEG_A, later_segment_id=SEG_C)

    # Reusing an ancestor UUID in a subsequent split is also rejected
    first_split = split_segment(
        seg_a, 3, earlier_segment_id=SEG_B, later_segment_id=SEG_C
    )
    seg_c = first_split.later
    with pytest.raises(ValueError):
        split_segment(seg_c, 6, earlier_segment_id=SEG_A, later_segment_id=SEG_E)
    with pytest.raises(ValueError):
        split_segment(seg_c, 6, earlier_segment_id=SEG_D, later_segment_id=SEG_A)
    with pytest.raises(ValueError):
        split_segment(seg_c, 6, earlier_segment_id=SEG_C, later_segment_id=SEG_E)


def test_rejects_coordinate_and_identity_lookups_outside_child_slice() -> None:
    seg_a = _daily_segment(segment_id=SEG_A, start_index=0, end_index_exclusive=10)
    result = split_segment(seg_a, 3, earlier_segment_id=SEG_B, later_segment_id=SEG_C)
    assert result.earlier is not None
    seg_b = result.earlier
    seg_c = result.later

    for bad_idx in (-1, 3, 4, 10, True, False, 0.0, "0", None):
        with pytest.raises(ValueError):
            map_copied_coordinate(seg_b, bad_idx)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            segment_nominal_date_at(seg_b, bad_idx)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            resolve_occurrence_identity(seg_b, bad_idx)  # type: ignore[arg-type]

    for bad_idx in (-1, 0, 2, 10, 11, True, False, 3.0, "3", None):
        with pytest.raises(ValueError):
            map_copied_coordinate(seg_c, bad_idx)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            segment_nominal_date_at(seg_c, bad_idx)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            resolve_occurrence_identity(seg_c, bad_idx)  # type: ignore[arg-type]


def test_segment_and_rule_structural_invariants() -> None:
    # Slice cannot exceed configured max_occurrences
    rule_4 = RecurrenceRule(Frequency.DAILY, JAN_1, 1, max_occurrences=4)
    with pytest.raises(ValueError):
        RecurrenceSegment(SEG_A, rule_4, SegmentSlice(0, 5))

    # Unsupported frequency or weekdays on non-weekly rule rejected
    with pytest.raises(ValueError):
        RecurrenceRule("hourly", JAN_1, 1)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        RecurrenceRule(Frequency.DAILY, JAN_1, 1, weekdays=(0, 2))

    # CopySourceEdge must stay inside parent slice and match child slice/rule
    seg_a = RecurrenceSegment(SEG_A, rule_4, SegmentSlice(0, 4))
    with pytest.raises(ValueError):
        CopySourceEdge(seg_a, SegmentSlice(0, 5))  # out of parent slice
    with pytest.raises(ValueError):
        RecurrenceSegment(
            SEG_B,
            rule_4,
            SegmentSlice(1, 4),
            source=CopySourceEdge(seg_a, SegmentSlice(0, 4)),
        )
    different_rule = RecurrenceRule(Frequency.DAILY, JAN_1, 2, max_occurrences=4)
    with pytest.raises(ValueError):
        RecurrenceSegment(
            SEG_B,
            different_rule,
            SegmentSlice(0, 4),
            source=CopySourceEdge(seg_a, SegmentSlice(0, 4)),
        )
