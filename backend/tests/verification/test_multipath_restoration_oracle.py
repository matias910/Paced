import random
from dataclasses import FrozenInstanceError
from datetime import date, datetime
from itertools import pairwise, permutations
from uuid import UUID

import pytest

from verification.recurrence.dormant_ancestry_oracle import MappingResolutionKind
from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.multipath_restoration_oracle import (
    AncestryPathCandidate,
    CandidateChannel,
    LogicalOrderKey,
    MultipathRestorationPreview,
    MultipathTargetSlot,
    preview_multipath_restoration,
)
from verification.recurrence.segment_oracle import (
    Frequency,
    OccurrenceCoordinate,
    RecurrenceRule,
    SegmentSlice,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0x70000000_0000_4000_8000_000000000000 + n)


SEG_ROOT = _uuid(1)
SEG_RETIRED_MID = _uuid(2)
SEG_A = _uuid(10)
SEG_B = _uuid(20)
SEG_X = _uuid(30)
SEG_Y = _uuid(31)
SEG_TARGET = _uuid(100)

MON_JAN_4 = date(2027, 1, 4)


def _cand(
    *,
    path_id: str,
    channel: CandidateChannel,
    nominal_date: date,
    origin_segment_id: UUID,
    origin_index: int,
    source_order: int,
    source_index: int,
    origin_nominal_date: date | None = None,
    occurrence_id: UUID | None = None,
    in_scope: bool = True,
    descriptor_ids: frozenset[UUID] = frozenset(),
) -> AncestryPathCandidate:
    birth_date = (
        origin_nominal_date if origin_nominal_date is not None else nominal_date
    )
    occ_id = (
        occurrence_id
        if occurrence_id is not None
        else derive_occurrence_identity(origin_segment_id, birth_date)
    )
    return AncestryPathCandidate(
        path_id=path_id,
        channel=channel,
        nominal_date=nominal_date,
        origin_coordinate=OccurrenceCoordinate(origin_segment_id, origin_index),
        origin_nominal_date=birth_date,
        occurrence_id=occ_id,
        logical_order=LogicalOrderKey(source_order, source_index),
        in_scope=in_scope,
        descriptor_ids=descriptor_ids,
    )


def _assert_multipath_invariants(preview: MultipathRestorationPreview) -> None:
    expected_indices = list(
        range(
            preview.target_slice.start_index,
            preview.target_slice.end_index_exclusive,
        )
    )
    assert [s.target_index for s in preview.target_slots] == expected_indices
    assert len({s.occurrence_id for s in preview.target_slots}) == len(
        preview.target_slots
    )
    assert preview.target_segment_id not in preview.historical_descriptor_ids

    for i, slot in enumerate(preview.target_slots):
        assert isinstance(slot, MultipathTargetSlot)
        assert isinstance(slot.origin_coordinate, OccurrenceCoordinate)
        assert slot.origin_coordinate.segment_id == slot.origin_segment_id
        assert slot.occurrence_id == derive_occurrence_identity(
            slot.origin_segment_id, slot.origin_nominal_date
        )
        assert list(slot.matched_path_ids) == sorted(set(slot.matched_path_ids))

        if preview.explicit_anchor_occurrence_id is not None and i == 0:
            assert slot.is_explicit_anchor is True
            assert slot.is_direct is True
            assert slot.occurrence_id == preview.explicit_anchor_occurrence_id
        else:
            assert slot.is_explicit_anchor is False

        if slot.is_preserved:
            assert slot.logical_order is not None
            assert len(slot.matched_path_ids) >= 1
            if not slot.is_explicit_anchor and slot.is_dormant_restored:
                assert slot.origin_nominal_date == slot.nominal_date
        else:
            assert slot.is_new is True
            assert slot.logical_order is None
            assert slot.matched_path_ids == ()
            assert slot.origin_segment_id == preview.target_segment_id
            assert slot.origin_nominal_date == slot.nominal_date
            assert slot.origin_coordinate == OccurrenceCoordinate(
                preview.target_segment_id, slot.target_index
            )

    assert len(preview.direct_slots) + len(preview.dormant_restored_slots) + len(
        preview.new_slots
    ) == len(preview.target_slots)
    assert len(preview.preserved_slots) == (
        len(preview.direct_slots) + len(preview.dormant_restored_slots)
    )

    preserved_orders = [
        s.logical_order for s in preview.preserved_slots if s.logical_order is not None
    ]
    assert len(preserved_orders) == len(preview.preserved_slots)
    assert all(a < b for a, b in pairwise(preserved_orders))


def test_converging_paths_reaching_same_canonical_identity_deduplicate() -> None:
    target_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=4)
    # Mon Jan 4: two converging DIRECT paths reaching canonical (SEG_ROOT, 0)
    # Tue Jan 5: three converging DORMANT paths reaching canonical (SEG_ROOT, 1)
    # Wed Jan 6: single DIRECT path reaching (SEG_B, 2)
    # Thu Jan 7: no candidate -> NEW
    candidates = [
        _cand(
            path_id="direct_path_b",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_ROOT,
            origin_index=0,
            source_order=0,
            source_index=0,
            descriptor_ids=frozenset({SEG_A, SEG_B}),
        ),
        _cand(
            path_id="direct_path_a",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_ROOT,
            origin_index=0,
            source_order=0,
            source_index=0,
            descriptor_ids=frozenset({SEG_RETIRED_MID}),
        ),
        _cand(
            path_id="dormant_path_c",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_ROOT,
            origin_index=1,
            source_order=0,
            source_index=1,
        ),
        _cand(
            path_id="dormant_path_a",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_ROOT,
            origin_index=1,
            source_order=0,
            source_index=1,
        ),
        _cand(
            path_id="dormant_path_b",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_ROOT,
            origin_index=1,
            source_order=0,
            source_index=1,
        ),
        _cand(
            path_id="direct_b_born",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 6),
            origin_segment_id=SEG_B,
            origin_index=2,
            source_order=1,
            source_index=0,
        ),
    ]

    preview = preview_multipath_restoration(
        candidates,
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 4),
    )
    _assert_multipath_invariants(preview)

    s0, s1, s2, s3 = preview.target_slots
    assert s0.resolution == MappingResolutionKind.DIRECT
    assert s0.matched_path_ids == ("direct_path_a", "direct_path_b")
    assert s0.origin_coordinate == OccurrenceCoordinate(SEG_ROOT, 0)

    assert s1.resolution == MappingResolutionKind.DORMANT
    assert s1.matched_path_ids == (
        "dormant_path_a",
        "dormant_path_b",
        "dormant_path_c",
    )
    assert s1.origin_coordinate == OccurrenceCoordinate(SEG_ROOT, 1)

    assert s2.resolution == MappingResolutionKind.DIRECT
    assert s2.matched_path_ids == ("direct_b_born",)
    assert s2.origin_coordinate == OccurrenceCoordinate(SEG_B, 2)

    assert s3.resolution == MappingResolutionKind.NEW
    assert s3.origin_coordinate == OccurrenceCoordinate(SEG_TARGET, 3)


def test_distinct_eligible_identities_on_same_date_are_rejected() -> None:
    target_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3)

    # 1. Two distinct eligible DIRECT identities on Tue Jan 5 -> REJECT
    ambiguous_direct = [
        _cand(
            path_id="path_a",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_A,
            origin_index=1,
            source_order=0,
            source_index=1,
        ),
        _cand(
            path_id="path_b",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_B,
            origin_index=0,
            source_order=1,
            source_index=0,
        ),
    ]
    with pytest.raises(ValueError, match="Ambiguous target date.*direct"):
        preview_multipath_restoration(
            ambiguous_direct,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 3),
        )

    # 2. Two distinct eligible DORMANT identities on Tue Jan 5 -> REJECT
    ambiguous_dormant = [
        _cand(
            path_id="dormant_a",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_A,
            origin_index=1,
            source_order=0,
            source_index=1,
        ),
        _cand(
            path_id="dormant_b",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_B,
            origin_index=1,
            source_order=1,
            source_index=1,
        ),
    ]
    with pytest.raises(ValueError, match="Ambiguous target date.*dormant"):
        preview_multipath_restoration(
            ambiguous_dormant,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 3),
        )

    # 3. Ambiguous candidates on a date NOT in target_slice do not block resolution
    non_overlapping_target = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 10), 1, max_occurrences=2
    )
    clean_preview = preview_multipath_restoration(
        ambiguous_direct,
        target_segment_id=SEG_TARGET,
        target_rule=non_overlapping_target,
        target_slice=SegmentSlice(0, 2),
    )
    _assert_multipath_invariants(clean_preview)
    assert len(clean_preview.new_slots) == 2


def test_direct_takes_precedence_over_dormant_fallback() -> None:
    target_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3)

    # Mon Jan 4: direct (SEG_B, 0) AND dormant (SEG_A, 0) -> direct wins!
    # Tue Jan 5: two converging direct (SEG_ROOT, 1) AND dormant (SEG_ROOT, 1) -> direct
    # Wed Jan 6: dormant only (SEG_A, 2) -> dormant restored!
    candidates = [
        _cand(
            path_id="dormant_mon",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_A,
            origin_index=0,
            source_order=0,
            source_index=0,
        ),
        _cand(
            path_id="direct_mon",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_B,
            origin_index=0,
            source_order=0,
            source_index=0,
        ),
        _cand(
            path_id="dormant_tue",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_ROOT,
            origin_index=1,
            source_order=0,
            source_index=1,
        ),
        _cand(
            path_id="direct_tue_2",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_ROOT,
            origin_index=1,
            source_order=0,
            source_index=1,
        ),
        _cand(
            path_id="direct_tue_1",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_ROOT,
            origin_index=1,
            source_order=0,
            source_index=1,
        ),
        _cand(
            path_id="dormant_wed",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 6),
            origin_segment_id=SEG_A,
            origin_index=2,
            source_order=0,
            source_index=2,
        ),
    ]

    preview = preview_multipath_restoration(
        candidates,
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 3),
    )
    _assert_multipath_invariants(preview)

    s0, s1, s2 = preview.target_slots
    assert s0.resolution == MappingResolutionKind.DIRECT
    assert s0.origin_coordinate == OccurrenceCoordinate(SEG_B, 0)
    assert s0.matched_path_ids == ("direct_mon",)

    assert s1.resolution == MappingResolutionKind.DIRECT
    assert s1.origin_coordinate == OccurrenceCoordinate(SEG_ROOT, 1)
    assert s1.matched_path_ids == ("direct_tue_1", "direct_tue_2")

    assert s2.resolution == MappingResolutionKind.DORMANT
    assert s2.origin_coordinate == OccurrenceCoordinate(SEG_A, 2)
    assert s2.matched_path_ids == ("dormant_wed",)


def test_out_of_scope_candidates_are_excluded_from_matching_and_ambiguity() -> None:
    target_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=4)
    candidates = [
        # Mon Jan 4: out-of-scope direct (SEG_X) + in-scope direct (SEG_A) -> SEG_A wins
        _cand(
            path_id="oos_direct_mon",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_X,
            origin_index=0,
            source_order=0,
            source_index=0,
            in_scope=False,
            descriptor_ids=frozenset({SEG_RETIRED_MID}),
        ),
        _cand(
            path_id="in_scope_direct_mon",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_A,
            origin_index=0,
            source_order=0,
            source_index=0,
        ),
        # Tue Jan 5: out-of-scope direct (SEG_X) + in-scope dormant (SEG_A) -> dormant!
        _cand(
            path_id="oos_direct_tue",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_X,
            origin_index=1,
            source_order=0,
            source_index=1,
            in_scope=False,
        ),
        _cand(
            path_id="in_scope_dormant_tue",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_A,
            origin_index=1,
            source_order=0,
            source_index=1,
        ),
        # Wed Jan 6: out-of-scope dormant only -> NEW!
        _cand(
            path_id="oos_dormant_wed",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 6),
            origin_segment_id=SEG_Y,
            origin_index=2,
            source_order=0,
            source_index=2,
            in_scope=False,
        ),
    ]

    preview = preview_multipath_restoration(
        candidates,
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 4),
    )
    _assert_multipath_invariants(preview)

    assert [s.resolution for s in preview.target_slots] == [
        MappingResolutionKind.DIRECT,
        MappingResolutionKind.DORMANT,
        MappingResolutionKind.NEW,
        MappingResolutionKind.NEW,
    ]
    assert preview.target_slots[0].origin_segment_id == SEG_A
    assert preview.target_slots[1].origin_segment_id == SEG_A
    assert preview.target_slots[2].origin_segment_id == SEG_TARGET
    assert preview.target_slots[3].origin_segment_id == SEG_TARGET

    # Out-of-scope descriptor UUIDs are STILL protected against reuse by target_segment
    for reused_oos_id in (SEG_X, SEG_Y, SEG_RETIRED_MID):
        with pytest.raises(ValueError, match="cannot reuse"):
            preview_multipath_restoration(
                candidates,
                target_segment_id=reused_oos_id,
                target_rule=target_rule,
                target_slice=SegmentSlice(0, 4),
            )


def test_rejects_contradictory_birth_metadata_and_order_evidence() -> None:
    target_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3)

    # 1. Forged occurrence_id mismatching canonical UUIDv5(origin_segment_id, date)
    forged_uuid_cand = _cand(
        path_id="forged",
        channel=CandidateChannel.DIRECT,
        nominal_date=date(2027, 1, 4),
        origin_segment_id=SEG_A,
        origin_index=0,
        source_order=0,
        source_index=0,
        occurrence_id=_uuid(999),
    )
    with pytest.raises(ValueError, match="canonical UUIDv5"):
        preview_multipath_restoration(
            [forged_uuid_cand],
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 3),
        )

    # 2. Same occurrence_id with differing origin_coordinate.index
    diff_coord = [
        _cand(
            path_id="p1",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_ROOT,
            origin_index=0,
            source_order=0,
            source_index=0,
        ),
        _cand(
            path_id="p2",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_ROOT,
            origin_index=9,  # contradicts index 0!
            source_order=0,
            source_index=0,
        ),
    ]
    with pytest.raises(ValueError, match="differing origin_coordinate"):
        preview_multipath_restoration(
            diff_coord,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 3),
        )

    # 3. Same occurrence_id with differing logical_order across converging paths
    diff_order = [
        _cand(
            path_id="p1",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_ROOT,
            origin_index=1,
            source_order=0,
            source_index=1,
        ),
        _cand(
            path_id="p2",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_ROOT,
            origin_index=1,
            source_order=1,  # contradicts source_order 0!
            source_index=1,
        ),
    ]
    with pytest.raises(ValueError, match="differing logical_order"):
        preview_multipath_restoration(
            diff_order,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 3),
        )

    # 4. Same occurrence_id appearing on differing nominal dates
    diff_nom_date = [
        _cand(
            path_id="p1",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_ROOT,
            origin_index=0,
            origin_nominal_date=date(2027, 1, 4),
            source_order=0,
            source_index=0,
        ),
        _cand(
            path_id="p2",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 6),  # contradicts Jan 4!
            origin_segment_id=SEG_ROOT,
            origin_index=0,
            origin_nominal_date=date(2027, 1, 4),
            source_order=0,
            source_index=0,
        ),
    ]
    with pytest.raises(ValueError, match="differing nominal dates"):
        preview_multipath_restoration(
            diff_nom_date,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 3),
        )

    # 5. Same origin_coordinate claiming differing origin_nominal_date / occurrence_id
    same_coord_diff_id = [
        _cand(
            path_id="p1",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_ROOT,
            origin_index=0,
            origin_nominal_date=date(2027, 1, 4),
            source_order=0,
            source_index=0,
        ),
        _cand(
            path_id="p2",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_ROOT,
            origin_index=0,  # same coordinate (SEG_ROOT, 0) but different birth date!
            origin_nominal_date=date(2027, 1, 5),
            source_order=0,
            source_index=1,
        ),
    ]
    with pytest.raises(ValueError, match="same origin_coordinate"):
        preview_multipath_restoration(
            same_coord_diff_id,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 3),
        )

    # 6. Dormant candidate carrying shifted origin_nominal_date != nominal_date
    shifted_dormant = _cand(
        path_id="shifted_dormant",
        channel=CandidateChannel.DORMANT,
        nominal_date=date(2027, 1, 5),
        origin_segment_id=SEG_ROOT,
        origin_index=0,
        origin_nominal_date=date(2027, 1, 4),
        source_order=0,
        source_index=0,
    )
    with pytest.raises(ValueError, match="Unsupported combination.*dormant"):
        preview_multipath_restoration(
            [shifted_dormant],
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 3),
        )


def test_explicit_anchor_reservation_collisions_reuse_and_dormant_rejection() -> None:
    # Direct candidates: A0=Jan 3 (0,0), A1=Jan 5 (0,1), A2=Jan 6 (0,2)
    a0_id = derive_occurrence_identity(SEG_A, date(2027, 1, 3))
    a1_id = derive_occurrence_identity(SEG_A, date(2027, 1, 5))
    direct_candidates = [
        _cand(
            path_id="p_a0",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 3),
            origin_segment_id=SEG_A,
            origin_index=0,
            source_order=0,
            source_index=0,
        ),
        # Two converging direct paths reach the anchor identity A1!
        _cand(
            path_id="p_a1_second",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_A,
            origin_index=1,
            source_order=0,
            source_index=1,
        ),
        _cand(
            path_id="p_a1_first",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_A,
            origin_index=1,
            source_order=0,
            source_index=1,
        ),
        _cand(
            path_id="p_a2",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 6),
            origin_segment_id=SEG_A,
            origin_index=2,
            source_order=0,
            source_index=2,
        ),
    ]

    # 1. Valid anchor move: A1 moved from Jan 5 -> Jan 4 (target_index=1 of nonzero
    # slice [1, 4): Jan 4, Jan 5, Jan 6).
    # - Jan 4 (idx 1): explicit anchor A1 (origin_nominal_date=Jan 5, deduplicated!)
    # - Jan 5 (idx 2): A1's old date MUST NOT reuse A1 -> NEW!
    # - Jan 6 (idx 3): A2 preserved directly!
    daily_from_jan3 = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 3), 1, max_occurrences=4
    )
    anchored = preview_multipath_restoration(
        direct_candidates,
        target_segment_id=SEG_TARGET,
        target_rule=daily_from_jan3,
        target_slice=SegmentSlice(1, 4),
        explicit_anchor_occurrence_id=a1_id,
    )
    _assert_multipath_invariants(anchored)
    s0, s1, s2 = anchored.target_slots
    assert s0.target_index == 1
    assert s0.is_explicit_anchor is True
    assert s0.nominal_date == date(2027, 1, 4)
    assert s0.origin_nominal_date == date(2027, 1, 5)
    assert s0.occurrence_id == a1_id
    assert s0.matched_path_ids == ("p_a1_first", "p_a1_second")

    # Old anchor date Jan 5 cannot reuse A1 -> fresh SEG_TARGET identity
    assert s1.target_index == 2
    assert s1.resolution == MappingResolutionKind.NEW
    assert s1.nominal_date == date(2027, 1, 5)
    assert s1.occurrence_id != a1_id

    # Jan 6 preserves A2
    assert s2.target_index == 3
    assert s2.resolution == MappingResolutionKind.DIRECT
    assert s2.origin_coordinate == OccurrenceCoordinate(SEG_A, 2)

    # 2. Explicit anchor target date collides with another direct candidate (A0)
    with pytest.raises(ValueError, match="Explicit anchor target date collides"):
        preview_multipath_restoration(
            direct_candidates,
            target_segment_id=SEG_TARGET,
            target_rule=daily_from_jan3,
            target_slice=SegmentSlice(0, 3),  # index 0 is Jan 3 (A0!)
            explicit_anchor_occurrence_id=a1_id,
        )

    # 3. Anchor + out-of-scope dormant candidate succeeds (out-of-scope excluded)
    oos_dormant = _cand(
        path_id="oos_dormant",
        channel=CandidateChannel.DORMANT,
        nominal_date=date(2027, 1, 4),
        origin_segment_id=SEG_X,
        origin_index=0,
        source_order=0,
        source_index=0,
        in_scope=False,
    )
    with_oos_dormant = preview_multipath_restoration(
        [*direct_candidates, oos_dormant],
        target_segment_id=SEG_TARGET,
        target_rule=daily_from_jan3,
        target_slice=SegmentSlice(1, 4),
        explicit_anchor_occurrence_id=a1_id,
    )
    _assert_multipath_invariants(with_oos_dormant)

    # 4. Unsupported combination: explicit anchor + eligible dormant candidate -> REJECT
    in_scope_dormant = _cand(
        path_id="dormant_jan4",
        channel=CandidateChannel.DORMANT,
        nominal_date=date(2027, 1, 4),
        origin_segment_id=SEG_X,
        origin_index=0,
        source_order=0,
        source_index=0,
    )
    with pytest.raises(ValueError, match="Unsupported combination.*explicit anchor"):
        preview_multipath_restoration(
            [*direct_candidates, in_scope_dormant],
            target_segment_id=SEG_TARGET,
            target_rule=daily_from_jan3,
            target_slice=SegmentSlice(1, 4),
            explicit_anchor_occurrence_id=a1_id,
        )

    # 5. Anchor targeting a dormant candidate directly -> REJECT
    dormant_id = derive_occurrence_identity(SEG_X, date(2027, 1, 4))
    with pytest.raises(ValueError, match="Unsupported combination.*explicit anchor"):
        preview_multipath_restoration(
            [*direct_candidates, in_scope_dormant],
            target_segment_id=SEG_TARGET,
            target_rule=daily_from_jan3,
            target_slice=SegmentSlice(1, 4),
            explicit_anchor_occurrence_id=dormant_id,
        )

    # 6. Anchor targeting unknown or out-of-scope identity -> REJECT
    with pytest.raises(ValueError, match="does not match any in-scope direct"):
        preview_multipath_restoration(
            direct_candidates,
            target_segment_id=SEG_TARGET,
            target_rule=daily_from_jan3,
            target_slice=SegmentSlice(1, 4),
            explicit_anchor_occurrence_id=_uuid(888),
        )

    # 7. Anchor causes survivor-order conflict (A2 moved to Jan 4, then A0 on Jan 3 or
    # A1 on Jan 5 -> A1 has order (0, 1) < A2's (0, 2))
    a2_id = derive_occurrence_identity(SEG_A, date(2027, 1, 6))
    with pytest.raises(ValueError, match="Survivor ordering conflict"):
        preview_multipath_restoration(
            direct_candidates,
            target_segment_id=SEG_TARGET,
            target_rule=daily_from_jan3,
            target_slice=SegmentSlice(1, 4),  # Jan 4=A2 (0,2), Jan 5=A1 (0,1)!
            explicit_anchor_occurrence_id=a2_id,
        )

    # Unused variable check: confirm A0 can anchor-stay on its own date Jan 3
    same_date_anchor = preview_multipath_restoration(
        direct_candidates,
        target_segment_id=SEG_TARGET,
        target_rule=daily_from_jan3,
        target_slice=SegmentSlice(0, 4),
        explicit_anchor_occurrence_id=a0_id,
    )
    _assert_multipath_invariants(same_date_anchor)
    assert same_date_anchor.target_slots[0].occurrence_id == a0_id


def test_survivor_order_conflicts_across_direct_and_dormant_channels() -> None:
    target_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3)

    # 1. Direct followed by dormant with lower logical order -> REJECT
    direct_then_earlier_dormant = [
        _cand(
            path_id="d_mon",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_B,
            origin_index=0,
            source_order=1,
            source_index=0,
        ),
        _cand(
            path_id="m_tue",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_A,
            origin_index=1,
            source_order=0,  # (0, 1) < (1, 0)!
            source_index=1,
        ),
    ]
    with pytest.raises(ValueError, match="Survivor ordering conflict"):
        preview_multipath_restoration(
            direct_then_earlier_dormant,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 3),
        )

    # 2. Dormant followed by direct with equal logical order -> REJECT
    equal_order_crossing = [
        _cand(
            path_id="m_mon",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_A,
            origin_index=0,
            source_order=0,
            source_index=1,
        ),
        _cand(
            path_id="d_tue",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_B,
            origin_index=1,
            source_order=0,
            source_index=1,  # equal (0, 1) <= (0, 1)!
        ),
    ]
    with pytest.raises(ValueError, match="Survivor ordering conflict"):
        preview_multipath_restoration(
            equal_order_crossing,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 3),
        )


def test_determinism_across_candidate_permutations_and_immutability() -> None:
    target_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=4)
    base_candidates = [
        _cand(
            path_id="p_direct_1",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_ROOT,
            origin_index=0,
            source_order=0,
            source_index=0,
        ),
        _cand(
            path_id="p_direct_2",
            channel=CandidateChannel.DIRECT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_ROOT,
            origin_index=0,
            source_order=0,
            source_index=0,
        ),
        _cand(
            path_id="p_dormant_mon",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 4),
            origin_segment_id=SEG_A,
            origin_index=0,
            source_order=0,
            source_index=0,
        ),
        _cand(
            path_id="p_dormant_tue_b",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_ROOT,
            origin_index=1,
            source_order=0,
            source_index=1,
        ),
        _cand(
            path_id="p_dormant_tue_a",
            channel=CandidateChannel.DORMANT,
            nominal_date=date(2027, 1, 5),
            origin_segment_id=SEG_ROOT,
            origin_index=1,
            source_order=0,
            source_index=1,
        ),
    ]

    reference = preview_multipath_restoration(
        base_candidates,
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 4),
    )
    _assert_multipath_invariants(reference)

    # Exhaustively test ALL 5! = 120 input permutations -> identical result every time
    for perm in permutations(base_candidates):
        result = preview_multipath_restoration(
            perm,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 4),
        )
        assert result == reference

    # Immutability checks across all returned and input records
    with pytest.raises(FrozenInstanceError):
        reference.target_slots = ()  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        reference.target_slots[0].target_index = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        base_candidates[0].in_scope = False  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        base_candidates[0].logical_order.source_order = 99  # type: ignore[misc]


def test_historical_descriptor_uuid_reuse_and_invalid_inputs() -> None:
    target_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3)
    cand = _cand(
        path_id="p1",
        channel=CandidateChannel.DIRECT,
        nominal_date=date(2027, 1, 4),
        origin_segment_id=SEG_ROOT,
        origin_index=0,
        source_order=0,
        source_index=0,
        descriptor_ids=frozenset({SEG_RETIRED_MID, SEG_A}),
    )

    # 1. Target UUID reuse across origin, candidate descriptors, and explicit history
    for reused in (SEG_ROOT, SEG_RETIRED_MID, SEG_A, SEG_B):
        with pytest.raises(ValueError, match="cannot reuse"):
            preview_multipath_restoration(
                [cand],
                target_segment_id=reused,
                target_rule=target_rule,
                target_slice=SegmentSlice(0, 3),
                historical_descriptor_ids=(SEG_B,),
            )

    # 2. Empty candidates list produces all NEW identities
    all_new = preview_multipath_restoration(
        (),
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 3),
    )
    _assert_multipath_invariants(all_new)
    assert len(all_new.new_slots) == 3

    # 3. Invalid LogicalOrderKey and AncestryPathCandidate construction
    with pytest.raises(ValueError):
        LogicalOrderKey(-1, 0)
    with pytest.raises(ValueError):
        LogicalOrderKey(True, 0)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        LogicalOrderKey(0, -1)
    with pytest.raises(ValueError):
        AncestryPathCandidate(
            path_id="",
            channel=CandidateChannel.DIRECT,
            nominal_date=MON_JAN_4,
            origin_coordinate=OccurrenceCoordinate(SEG_A, 0),
            origin_nominal_date=MON_JAN_4,
            occurrence_id=derive_occurrence_identity(SEG_A, MON_JAN_4),
            logical_order=LogicalOrderKey(0, 0),
        )
    with pytest.raises(ValueError):
        AncestryPathCandidate(
            path_id="p",
            channel="invalid",  # type: ignore[arg-type]
            nominal_date=MON_JAN_4,
            origin_coordinate=OccurrenceCoordinate(SEG_A, 0),
            origin_nominal_date=MON_JAN_4,
            occurrence_id=derive_occurrence_identity(SEG_A, MON_JAN_4),
            logical_order=LogicalOrderKey(0, 0),
        )
    with pytest.raises(ValueError):
        AncestryPathCandidate(
            path_id="p",
            channel=CandidateChannel.DIRECT,
            nominal_date=datetime(2027, 1, 4, 9, 0),
            origin_coordinate=OccurrenceCoordinate(SEG_A, 0),
            origin_nominal_date=MON_JAN_4,
            occurrence_id=derive_occurrence_identity(SEG_A, MON_JAN_4),
            logical_order=LogicalOrderKey(0, 0),
        )

    # 4. Invalid preview_multipath_restoration parameters
    for bad_cands in ("candidates", b"candidates", 123, ["not-a-candidate"]):
        with pytest.raises(ValueError):
            preview_multipath_restoration(
                bad_cands,  # type: ignore[arg-type]
                target_segment_id=SEG_TARGET,
                target_rule=target_rule,
                target_slice=SegmentSlice(0, 3),
            )
    with pytest.raises(ValueError):
        preview_multipath_restoration(
            [cand],
            target_segment_id="not-a-uuid",  # type: ignore[arg-type]
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 3),
        )
    with pytest.raises(ValueError):
        preview_multipath_restoration(
            [cand],
            target_segment_id=SEG_TARGET,
            target_rule="not-a-rule",  # type: ignore[arg-type]
            target_slice=SegmentSlice(0, 3),
        )
    with pytest.raises(ValueError):
        preview_multipath_restoration(
            [cand],
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 4),  # exceeds max_occurrences=3
        )
    with pytest.raises(ValueError):
        preview_multipath_restoration(
            [cand],
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 3),
            explicit_anchor_occurrence_id="not-a-uuid",  # type: ignore[arg-type]
        )


def test_property_sweep_permutation_invariance_ambiguity_and_order_rejection() -> None:
    rng = random.Random(98)
    rules_and_slices = [
        (
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=8),
            SegmentSlice(0, 8),
        ),
        (
            RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=8),
            SegmentSlice(2, 7),
        ),
        (
            RecurrenceRule(
                Frequency.WEEKLY, MON_JAN_4, 1, weekdays=(0, 2, 4), max_occurrences=6
            ),
            SegmentSlice(0, 6),
        ),
        (
            RecurrenceRule(Frequency.MONTHLY, date(2027, 1, 31), 1, max_occurrences=6),
            SegmentSlice(0, 6),
        ),
    ]

    for trial in range(120):
        target_rule, target_slice = rules_and_slices[trial % len(rules_and_slices)]
        dates = [
            target_rule.nominal_date_at(idx)
            for idx in range(target_slice.start_index, target_slice.end_index_exclusive)
        ]

        candidates: list[AncestryPathCandidate] = []
        expected_resolutions: list[MappingResolutionKind] = []
        logical_counter = 0

        for pos, d in enumerate(dates):
            assert d is not None
            mode = rng.choice(
                [
                    "direct_single",
                    "direct_converge",
                    "direct_over_dormant",
                    "dormant_converge",
                    "oos_only",
                    "none",
                ]
            )
            if mode == "direct_single":
                logical_counter += rng.randint(1, 3)
                candidates.append(
                    _cand(
                        path_id=f"d_{pos}",
                        channel=CandidateChannel.DIRECT,
                        nominal_date=d,
                        origin_segment_id=SEG_A,
                        origin_index=pos,
                        source_order=0,
                        source_index=logical_counter,
                    )
                )
                expected_resolutions.append(MappingResolutionKind.DIRECT)
            elif mode == "direct_converge":
                logical_counter += rng.randint(1, 3)
                for k in range(rng.randint(2, 3)):
                    candidates.append(
                        _cand(
                            path_id=f"dc_{pos}_{k}",
                            channel=CandidateChannel.DIRECT,
                            nominal_date=d,
                            origin_segment_id=SEG_ROOT,
                            origin_index=pos,
                            source_order=0,
                            source_index=logical_counter,
                        )
                    )
                expected_resolutions.append(MappingResolutionKind.DIRECT)
            elif mode == "direct_over_dormant":
                logical_counter += rng.randint(1, 3)
                candidates.append(
                    _cand(
                        path_id=f"dod_direct_{pos}",
                        channel=CandidateChannel.DIRECT,
                        nominal_date=d,
                        origin_segment_id=SEG_B,
                        origin_index=pos,
                        source_order=0,
                        source_index=logical_counter,
                    )
                )
                candidates.append(
                    _cand(
                        path_id=f"dod_dormant_{pos}",
                        channel=CandidateChannel.DORMANT,
                        nominal_date=d,
                        origin_segment_id=SEG_A,
                        origin_index=pos,
                        source_order=0,
                        source_index=logical_counter,
                    )
                )
                expected_resolutions.append(MappingResolutionKind.DIRECT)
            elif mode == "dormant_converge":
                logical_counter += rng.randint(1, 3)
                for k in range(2):
                    candidates.append(
                        _cand(
                            path_id=f"mc_{pos}_{k}",
                            channel=CandidateChannel.DORMANT,
                            nominal_date=d,
                            origin_segment_id=SEG_A,
                            origin_index=pos,
                            source_order=0,
                            source_index=logical_counter,
                        )
                    )
                expected_resolutions.append(MappingResolutionKind.DORMANT)
            elif mode == "oos_only":
                candidates.append(
                    _cand(
                        path_id=f"oos_{pos}",
                        channel=CandidateChannel.DIRECT,
                        nominal_date=d,
                        origin_segment_id=SEG_X,
                        origin_index=pos,
                        source_order=0,
                        source_index=pos,
                        in_scope=False,
                    )
                )
                expected_resolutions.append(MappingResolutionKind.NEW)
            else:
                expected_resolutions.append(MappingResolutionKind.NEW)

        ref = preview_multipath_restoration(
            candidates,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=target_slice,
        )
        _assert_multipath_invariants(ref)
        assert [s.resolution for s in ref.target_slots] == expected_resolutions

        # Shuffled input orders always produce identical previews
        for _ in range(3):
            shuffled = list(candidates)
            rng.shuffle(shuffled)
            assert (
                preview_multipath_restoration(
                    shuffled,
                    target_segment_id=SEG_TARGET,
                    target_rule=target_rule,
                    target_slice=target_slice,
                )
                == ref
            )

        # Injecting a distinct conflicting identity in the winning channel MUST reject
        if ref.preserved_slots:
            victim = rng.choice(ref.preserved_slots)
            conflict_channel = (
                CandidateChannel.DIRECT
                if victim.is_direct
                else CandidateChannel.DORMANT
            )
            conflicting = _cand(
                path_id="conflict_injected",
                channel=conflict_channel,
                nominal_date=victim.nominal_date,
                origin_segment_id=SEG_Y,
                origin_index=victim.target_index,
                source_order=2,
                source_index=victim.target_index,
            )
            with pytest.raises(ValueError, match="Ambiguous target date"):
                preview_multipath_restoration(
                    [*candidates, conflicting],
                    target_segment_id=SEG_TARGET,
                    target_rule=target_rule,
                    target_slice=target_slice,
                )
