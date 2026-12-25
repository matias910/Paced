from dataclasses import FrozenInstanceError
from datetime import date
from itertools import pairwise
from uuid import UUID

import pytest

from verification.recurrence.default_transition_oracle import (
    UNSET,
    ConfiguredSourceSegment,
    DefaultsPatch,
    DefaultTransitionPreview,
    EditScope,
    NonstructuralEditPreview,
    SegmentDefaults,
    preview_nonstructural_default_edit,
    preview_structural_default_transition,
    select_logical_edit_scope,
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
)


def _uuid(n: int) -> UUID:
    return UUID(int=0x80000000_0000_4000_8000_000000000000 + n)


SEG_ROOT = _uuid(1)
SEG_EARLY = _uuid(2)
SEG_LATER = _uuid(3)
SEG_A = _uuid(10)
SEG_B = _uuid(20)
SEG_C = _uuid(30)
SEG_TARGET = _uuid(100)

MON_JAN_4 = date(2027, 1, 4)

DEFAULTS_STRENGTH = SegmentDefaults(
    title="Workout",
    category="Strength",
    time_of_day="08:00",
    reminder_minutes=30,
)
DEFAULTS_CALISTHENICS = SegmentDefaults(
    title="Workout",
    category="Calisthenics",
    time_of_day="08:00",
    reminder_minutes=60,
)
DEFAULTS_MOBILITY = SegmentDefaults(
    title="Workout",
    category="Mobility",
    time_of_day="09:00",
    reminder_minutes=15,
)


def _assert_transition_invariants(preview: DefaultTransitionPreview) -> None:
    target_slice = preview.mapping.target_slice
    expected_indices = list(
        range(target_slice.start_index, target_slice.end_index_exclusive)
    )
    assert [s.target_index for s in preview.target_slots] == expected_indices
    assert len({s.occurrence_id for s in preview.target_slots}) == len(
        preview.target_slots
    )

    # Partitions are nonempty, contiguous, disjoint, and cover target_slice
    assert len(preview.partitions) >= 1
    assert preview.partitions[0].target_slice.start_index == target_slice.start_index
    assert preview.partitions[-1].target_slice.end_index_exclusive == (
        target_slice.end_index_exclusive
    )
    for prev_part, next_part in pairwise(preview.partitions):
        assert not prev_part.target_slice.overlaps(next_part.target_slice)
        assert (
            prev_part.target_slice.end_index_exclusive
            == next_part.target_slice.start_index
        )
        assert prev_part.defaults != next_part.defaults

    assert len(preview.transition_target_indices) == len(preview.partitions) - 1
    for bound, (prev_part, next_part) in zip(
        preview.transition_target_indices, pairwise(preview.partitions), strict=True
    ):
        assert bound == prev_part.target_slice.end_index_exclusive
        assert bound == next_part.target_slice.start_index

    # Every target slot's defaults match its partition; surviving slots match patched
    # defaults of their exact source segment
    patched_by_order = {
        order: preview.patch.apply(scoped.defaults)
        for order, scoped in enumerate(preview.scope_selection.selected)
    }
    for slot in preview.target_slots:
        part = preview.partitions[slot.partition_index]
        assert slot.target_index in part.target_slice
        assert slot.defaults == part.defaults
        assert slot.occurrence_id == derive_occurrence_identity(
            slot.origin_segment_id, slot.origin_nominal_date
        )
        if slot.is_preserved:
            assert slot.mapped_slot.source_order is not None
            assert slot.defaults == patched_by_order[slot.mapped_slot.source_order]
            assert slot.mapped_slot.source_order in part.source_orders


def test_identical_segment_defaults_require_no_transition_evidence() -> None:
    daily_6 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=6)
    root = RecurrenceSegment(SEG_ROOT, daily_6, SegmentSlice(0, 6))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 3, earlier_segment_id=SEG_A, later_segment_id=SEG_B
    )
    cfg_a = ConfiguredSourceSegment(lineage.descriptors[SEG_A], DEFAULTS_STRENGTH)
    cfg_b = ConfiguredSourceSegment(lineage.descriptors[SEG_B], DEFAULTS_STRENGTH)

    # Structural edit: Daily -> every 2 days, changing title to "Training"
    every_two = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 2, max_occurrences=3)
    preview = preview_structural_default_transition(
        (cfg_a, cfg_b),
        scope=EditScope.ALL,
        patch=DefaultsPatch(title="Training"),
        target_segment_id=SEG_TARGET,
        target_rule=every_two,
        target_slice=SegmentSlice(0, 3),
    )
    _assert_transition_invariants(preview)

    expected_defaults = SegmentDefaults(
        title="Training",
        category="Strength",
        time_of_day="08:00",
        reminder_minutes=30,
    )
    assert len(preview.partitions) == 1
    assert preview.transition_target_indices == ()
    assert preview.unaffected_segments == ()
    assert all(slot.defaults == expected_defaults for slot in preview.target_slots)
    assert [slot.occurrence_id for slot in preview.preserved_slots] == [
        lineage.occurrence_identity_at(0),
        lineage.occurrence_identity_at(2),
        lineage.occurrence_identity_at(4),
    ]

    # Extraneous transition boundaries when defaults are identical are rejected
    with pytest.raises(ValueError, match="identical post-patch defaults"):
        preview_structural_default_transition(
            (cfg_a, cfg_b),
            scope=EditScope.ALL,
            patch=DefaultsPatch(title="Training"),
            target_segment_id=SEG_TARGET,
            target_rule=every_two,
            target_slice=SegmentSlice(0, 3),
            transition_target_indices=(1,),
        )


def test_different_defaults_with_valid_transition_evidence() -> None:
    # Prompt example:
    # Segment A (Mon..Wed Jan 4..6): Workout / Strength / 30 min
    # Segment B (Sat..Mon Jan 9..11): Workout / Calisthenics / 60 min
    seg_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    seg_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 9), 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    cfg_a = ConfiguredSourceSegment(seg_a, DEFAULTS_STRENGTH)
    cfg_b = ConfiguredSourceSegment(seg_b, DEFAULTS_CALISTHENICS)

    # Target: Daily Jan 4..11 ([0, 8)):
    # - 0..2 (Jan 4..6): survivors from A (Strength / 30)
    # - 3, 4 (Jan 7, Jan 8): NEW slots in the gap between A and B!
    # - 5..7 (Jan 9..11): survivors from B (Calisthenics / 60)
    # Valid explicit transition boundaries: {3, 4, 5}
    target_daily = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=8)
    patch = DefaultsPatch(title="Training")

    expected_a = SegmentDefaults("Training", "Strength", "08:00", 30)
    expected_b = SegmentDefaults("Training", "Calisthenics", "08:00", 60)

    for boundary in (3, 4, 5):
        preview = preview_structural_default_transition(
            (cfg_a, cfg_b),
            scope=EditScope.ALL,
            patch=patch,
            target_segment_id=SEG_TARGET,
            target_rule=target_daily,
            target_slice=SegmentSlice(0, 8),
            transition_target_indices=(boundary,),
        )
        _assert_transition_invariants(preview)
        assert len(preview.partitions) == 2
        assert preview.partitions[0].target_slice == SegmentSlice(0, boundary)
        assert preview.partitions[0].defaults == expected_a
        assert preview.partitions[1].target_slice == SegmentSlice(boundary, 8)
        assert preview.partitions[1].defaults == expected_b

        for slot in preview.target_slots[:boundary]:
            assert slot.defaults == expected_a
        for slot in preview.target_slots[boundary:]:
            assert slot.defaults == expected_b

        # Surviving A and B occurrences preserve exact original identities
        for idx in range(3):
            assert preview.target_slots[idx].occurrence_id == (
                resolve_occurrence_identity(seg_a, idx)
            )
            assert preview.target_slots[5 + idx].occurrence_id == (
                resolve_occurrence_identity(seg_b, idx)
            )

    # 3 differently configured segments -> 2 explicit transition boundaries
    seg_c = RecurrenceSegment(
        SEG_C,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 13), 1, max_occurrences=2),
        SegmentSlice(0, 2),
    )
    cfg_c = ConfiguredSourceSegment(seg_c, DEFAULTS_MOBILITY)
    target_11 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=11)
    three_runs = preview_structural_default_transition(
        (cfg_a, cfg_b, cfg_c),
        scope=EditScope.ALL,
        patch=patch,
        target_segment_id=SEG_TARGET,
        target_rule=target_11,
        target_slice=SegmentSlice(0, 11),
        transition_target_indices=(4, 9),
    )
    _assert_transition_invariants(three_runs)
    assert [p.target_slice for p in three_runs.partitions] == [
        SegmentSlice(0, 4),
        SegmentSlice(4, 9),
        SegmentSlice(9, 11),
    ]
    assert [p.defaults.category for p in three_runs.partitions] == [
        "Strength",
        "Calisthenics",
        "Mobility",
    ]

    # Consecutive segments with identical defaults collapse into a single run
    cfg_b_same_as_a = ConfiguredSourceSegment(seg_b, DEFAULTS_STRENGTH)
    collapsed = preview_structural_default_transition(
        (cfg_a, cfg_b_same_as_a, cfg_c),
        scope=EditScope.ALL,
        patch=patch,
        target_segment_id=SEG_TARGET,
        target_rule=target_11,
        target_slice=SegmentSlice(0, 11),
        transition_target_indices=(9,),
    )
    _assert_transition_invariants(collapsed)
    assert len(collapsed.partitions) == 2
    assert collapsed.partitions[0].source_orders == (0, 1)
    assert collapsed.partitions[1].source_orders == (2,)


def test_explicit_patches_eliminate_default_conflicts() -> None:
    seg_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    seg_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 7), 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    cfg_a = ConfiguredSourceSegment(seg_a, DEFAULTS_STRENGTH)
    cfg_b = ConfiguredSourceSegment(seg_b, DEFAULTS_CALISTHENICS)

    # Disjoint target dates (zero survivors from either A or B!) would fail as a
    # disappearing transition if defaults still differed, but explicitly patching all
    # differing fields eliminates the conflict cleanly!
    feb_rule = RecurrenceRule(Frequency.DAILY, date(2027, 2, 1), 1, max_occurrences=3)

    # 1. Overwrite differing fields with explicit non-null values
    unified_values = preview_structural_default_transition(
        (cfg_a, cfg_b),
        scope=EditScope.ALL,
        patch=DefaultsPatch(
            title="Training",
            category="Hybrid",
            reminder_minutes=45,
        ),
        target_segment_id=SEG_TARGET,
        target_rule=feb_rule,
        target_slice=SegmentSlice(0, 3),
    )
    _assert_transition_invariants(unified_values)
    assert len(unified_values.partitions) == 1
    assert unified_values.partitions[0].defaults == SegmentDefaults(
        title="Training",
        category="Hybrid",
        time_of_day="08:00",
        reminder_minutes=45,
    )

    # 2. Overwrite differing fields with explicit None (clearing category & reminder)
    unified_nulls = preview_structural_default_transition(
        (cfg_a, cfg_b),
        scope=EditScope.ALL,
        patch=DefaultsPatch(
            title="Training",
            category=None,
            time_of_day=None,
            reminder_minutes=None,
        ),
        target_segment_id=SEG_TARGET,
        target_rule=feb_rule,
        target_slice=SegmentSlice(0, 3),
    )
    _assert_transition_invariants(unified_nulls)
    assert len(unified_nulls.partitions) == 1
    assert unified_nulls.partitions[0].defaults == SegmentDefaults(
        title="Training",
        category=None,
        time_of_day=None,
        reminder_minutes=None,
    )


def test_distinguishes_omitted_unset_from_explicit_null_properties() -> None:
    # Verify DefaultsPatch.apply directly
    assert DefaultsPatch().title is UNSET
    assert DefaultsPatch().category is UNSET
    assert DefaultsPatch().time_of_day is UNSET
    assert DefaultsPatch().reminder_minutes is UNSET

    omitted_patch = DefaultsPatch(title="Training")
    assert omitted_patch.apply(DEFAULTS_STRENGTH) == SegmentDefaults(
        title="Training",
        category="Strength",
        time_of_day="08:00",
        reminder_minutes=30,
    )

    explicit_null_patch = DefaultsPatch(
        category=None, time_of_day=None, reminder_minutes=None
    )
    assert explicit_null_patch.apply(DEFAULTS_STRENGTH) == SegmentDefaults(
        title="Workout",
        category=None,
        time_of_day=None,
        reminder_minutes=None,
    )

    # Partial null patch: clear category=None, omit reminder_minutes -> reminder still
    # differs (30 vs 60), so transition evidence is STILL required and preserves 30/60!
    seg_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=2),
        SegmentSlice(0, 2),
    )
    seg_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 6), 1, max_occurrences=2),
        SegmentSlice(0, 2),
    )
    cfg_a = ConfiguredSourceSegment(seg_a, DEFAULTS_STRENGTH)
    cfg_b = ConfiguredSourceSegment(seg_b, DEFAULTS_CALISTHENICS)
    daily_4 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=4)

    with pytest.raises(ValueError, match="Explicit transition_target_indices"):
        preview_structural_default_transition(
            (cfg_a, cfg_b),
            scope=EditScope.ALL,
            patch=DefaultsPatch(category=None),
            target_segment_id=SEG_TARGET,
            target_rule=daily_4,
            target_slice=SegmentSlice(0, 4),
        )

    partial_null = preview_structural_default_transition(
        (cfg_a, cfg_b),
        scope=EditScope.ALL,
        patch=DefaultsPatch(category=None),
        target_segment_id=SEG_TARGET,
        target_rule=daily_4,
        target_slice=SegmentSlice(0, 4),
        transition_target_indices=(2,),
    )
    _assert_transition_invariants(partial_null)
    assert partial_null.partitions[0].defaults == SegmentDefaults(
        title="Workout", category=None, time_of_day="08:00", reminder_minutes=30
    )
    assert partial_null.partitions[1].defaults == SegmentDefaults(
        title="Workout", category=None, time_of_day="08:00", reminder_minutes=60
    )


def test_rejects_missing_contradictory_disappearing_and_invalid_transitions() -> None:
    seg_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )  # Jan 4, 5, 6
    seg_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 7), 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )  # Jan 7, 8, 9
    cfg_a = ConfiguredSourceSegment(seg_a, DEFAULTS_STRENGTH)
    cfg_b = ConfiguredSourceSegment(seg_b, DEFAULTS_CALISTHENICS)
    daily_6 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=6)

    # 1. Missing transition evidence when defaults differ
    for missing in (None, ()):
        with pytest.raises(ValueError, match="Explicit transition_target_indices"):
            preview_structural_default_transition(
                (cfg_a, cfg_b),
                scope=EditScope.ALL,
                patch=DefaultsPatch(title="Training"),
                target_segment_id=SEG_TARGET,
                target_rule=daily_6,
                target_slice=SegmentSlice(0, 6),
                transition_target_indices=missing,
            )

    # 2. Wrong count of transition boundaries
    with pytest.raises(ValueError, match="Expected exactly 1"):
        preview_structural_default_transition(
            (cfg_a, cfg_b),
            scope=EditScope.ALL,
            patch=DefaultsPatch(title="Training"),
            target_segment_id=SEG_TARGET,
            target_rule=daily_6,
            target_slice=SegmentSlice(0, 6),
            transition_target_indices=(2, 4),
        )

    # 3. Endpoint / out-of-bounds / non-int transition boundaries
    for bad_bound in (0, 6, -1, 10, True, "3"):
        with pytest.raises(ValueError):
            preview_structural_default_transition(
                (cfg_a, cfg_b),
                scope=EditScope.ALL,
                patch=DefaultsPatch(title="Training"),
                target_segment_id=SEG_TARGET,
                target_rule=daily_6,
                target_slice=SegmentSlice(0, 6),
                transition_target_indices=(bad_bound,),  # type: ignore[arg-type]
            )

    # 4. Contradictory transition boundaries (A survives at 0..2, B survives at 3..5)
    for contradictory in (1, 2, 4, 5):
        with pytest.raises(ValueError, match="Contradictory transition boundary"):
            preview_structural_default_transition(
                (cfg_a, cfg_b),
                scope=EditScope.ALL,
                patch=DefaultsPatch(title="Training"),
                target_segment_id=SEG_TARGET,
                target_rule=daily_6,
                target_slice=SegmentSlice(0, 6),
                transition_target_indices=(contradictory,),
            )

    # 5. Disappearing transition: target only hits Jan 4..6 (B has zero survivors!)
    only_a_dates = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3)
    with pytest.raises(ValueError, match="Disappearing default transition"):
        preview_structural_default_transition(
            (cfg_a, cfg_b),
            scope=EditScope.ALL,
            patch=DefaultsPatch(title="Training"),
            target_segment_id=SEG_TARGET,
            target_rule=only_a_dates,
            target_slice=SegmentSlice(0, 3),
            transition_target_indices=(2,),
        )

    # 6. Structural edit using EditScope.THIS is rejected
    with pytest.raises(ValueError, match="cannot use 'this' scope"):
        preview_structural_default_transition(
            (cfg_a, cfg_b),
            scope=EditScope.THIS,
            selected_coordinate=OccurrenceCoordinate(SEG_A, 1),
            patch=DefaultsPatch(title="Training"),
            target_segment_id=SEG_TARGET,
            target_rule=daily_6,
            target_slice=SegmentSlice(0, 6),
        )

    # 7. Target UUID cannot reuse even an UNAFFECTED segment's UUID!
    with pytest.raises(ValueError, match="cannot reuse"):
        preview_structural_default_transition(
            (cfg_a, cfg_b),
            scope=EditScope.THIS_AND_FOLLOWING,
            selected_coordinate=OccurrenceCoordinate(SEG_B, 0),
            patch=DefaultsPatch(title="Training"),
            target_segment_id=SEG_A,  # unaffected segment!
            target_rule=RecurrenceRule(
                Frequency.DAILY, date(2027, 1, 7), 1, max_occurrences=3
            ),
            target_slice=SegmentSlice(0, 3),
        )


def test_preserves_unaffected_defaults_outside_selected_scope() -> None:
    seg_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=4),
        SegmentSlice(0, 4),
    )  # Jan 4..7
    seg_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 8), 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )  # Jan 8..10
    cfg_a = ConfiguredSourceSegment(seg_a, DEFAULTS_STRENGTH)
    cfg_b = ConfiguredSourceSegment(seg_b, DEFAULTS_CALISTHENICS)

    # 1. THIS_AND_FOLLOWING from (SEG_A, 2) [Wed Jan 6]:
    # - Unaffected: SEG_A [0, 2) keeps original title="Workout", Strength, 30 min
    # - Selected: SEG_A [2, 4) + SEG_B [0, 3)
    target_every_two = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 6), 2, max_occurrences=3
    )  # Jan 6 (A:2), Jan 8 (B:0), Jan 10 (B:2)
    mid_a_preview = preview_structural_default_transition(
        (cfg_a, cfg_b),
        scope=EditScope.THIS_AND_FOLLOWING,
        selected_coordinate=OccurrenceCoordinate(SEG_A, 2),
        patch=DefaultsPatch(title="Training"),
        target_segment_id=SEG_TARGET,
        target_rule=target_every_two,
        target_slice=SegmentSlice(0, 3),
        transition_target_indices=(1,),
    )
    _assert_transition_invariants(mid_a_preview)
    assert len(mid_a_preview.unaffected_segments) == 1
    unaff = mid_a_preview.unaffected_segments[0]
    assert unaff.segment.segment_id == SEG_A
    assert unaff.slice == SegmentSlice(0, 2)
    assert unaff.defaults == DEFAULTS_STRENGTH  # title is STILL "Workout"!
    assert unaff.occurrence_ids == (
        resolve_occurrence_identity(seg_a, 0),
        resolve_occurrence_identity(seg_a, 1),
    )
    assert mid_a_preview.target_slots[0].defaults == SegmentDefaults(
        "Training", "Strength", "08:00", 30
    )
    assert mid_a_preview.target_slots[1].defaults == SegmentDefaults(
        "Training", "Calisthenics", "08:00", 60
    )
    assert mid_a_preview.target_slots[2].defaults == SegmentDefaults(
        "Training", "Calisthenics", "08:00", 60
    )

    # 2. THIS_AND_FOLLOWING from (SEG_B, 0): only SEG_B is selected -> single default
    # run, NO transition evidence needed, SEG_A completely unaffected!
    b_only = preview_structural_default_transition(
        (cfg_a, cfg_b),
        scope=EditScope.THIS_AND_FOLLOWING,
        selected_coordinate=OccurrenceCoordinate(SEG_B, 0),
        patch=DefaultsPatch(title="Training"),
        target_segment_id=SEG_TARGET,
        target_rule=RecurrenceRule(
            Frequency.DAILY, date(2027, 1, 8), 2, max_occurrences=2
        ),
        target_slice=SegmentSlice(0, 2),
    )
    _assert_transition_invariants(b_only)
    assert len(b_only.unaffected_segments) == 1
    assert b_only.unaffected_segments[0].segment.segment_id == SEG_A
    assert b_only.unaffected_segments[0].slice == SegmentSlice(0, 4)
    assert b_only.unaffected_segments[0].defaults == DEFAULTS_STRENGTH
    assert len(b_only.partitions) == 1
    assert b_only.partitions[0].defaults == SegmentDefaults(
        "Training", "Calisthenics", "08:00", 60
    )


def test_scope_selection_uses_logical_order_not_overridden_effective_dates() -> None:
    # REC-06 / RA-05:
    # Segment A (Jan 4..7, indices 0..3):
    # - Slot 1 (nominal Jan 5) moved FORWARD to effective Jan 25 (beyond slot 2 & B!)
    # - Slot 2 (nominal Jan 6) moved BACKWARD to effective Jan 1 (before slot 0!)
    seg_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=4),
        SegmentSlice(0, 4),
    )
    seg_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 8), 1, max_occurrences=2),
        SegmentSlice(0, 2),
    )
    cfg_a = ConfiguredSourceSegment(
        seg_a,
        DEFAULTS_STRENGTH,
        effective_date_overrides=(
            (1, date(2027, 1, 25)),
            (2, date(2027, 1, 1)),
        ),
    )
    cfg_b = ConfiguredSourceSegment(seg_b, DEFAULTS_CALISTHENICS)
    assert cfg_a.effective_date_at(1) == date(2027, 1, 25)
    assert cfg_a.effective_date_at(2) == date(2027, 1, 1)

    # 1. EditScope.THIS on logical slot 1 selects ONLY slot 1 (not moved-in slot 2!)
    this_sel = select_logical_edit_scope(
        (cfg_a, cfg_b),
        scope=EditScope.THIS,
        selected_coordinate=OccurrenceCoordinate(SEG_A, 1),
    )
    assert [(s.segment.segment_id, s.slice) for s in this_sel.unaffected_before] == [
        (SEG_A, SegmentSlice(0, 1))
    ]
    assert [(s.segment.segment_id, s.slice) for s in this_sel.selected] == [
        (SEG_A, SegmentSlice(1, 2))
    ]
    assert [(s.segment.segment_id, s.slice) for s in this_sel.unaffected_after] == [
        (SEG_A, SegmentSlice(2, 4)),
        (SEG_B, SegmentSlice(0, 2)),
    ]

    # 2. EditScope.THIS_AND_FOLLOWING on logical slot 1 includes slot 2 (despite
    # effective Jan 1!) and leaves only slot 0 unaffected
    taf_from_1 = select_logical_edit_scope(
        (cfg_a, cfg_b),
        scope=EditScope.THIS_AND_FOLLOWING,
        selected_coordinate=OccurrenceCoordinate(SEG_A, 1),
    )
    assert [(s.segment.segment_id, s.slice) for s in taf_from_1.unaffected] == [
        (SEG_A, SegmentSlice(0, 1))
    ]
    assert [(s.segment.segment_id, s.slice) for s in taf_from_1.selected] == [
        (SEG_A, SegmentSlice(1, 4)),
        (SEG_B, SegmentSlice(0, 2)),
    ]

    # 3. Structural edit THIS_AND_FOLLOWING from logical slot 2 leaves slot 1
    # UNAFFECTED (even though slot 1's effective date is Jan 25, after slot 2 & B!)
    target_rule = RecurrenceRule(
        Frequency.DAILY, date(2027, 1, 6), 1, max_occurrences=4
    )
    preview = preview_structural_default_transition(
        (cfg_a, cfg_b),
        scope=EditScope.THIS_AND_FOLLOWING,
        selected_coordinate=OccurrenceCoordinate(SEG_A, 2),
        patch=DefaultsPatch(title="Training"),
        target_segment_id=SEG_TARGET,
        target_rule=target_rule,
        target_slice=SegmentSlice(0, 4),
        transition_target_indices=(2,),
    )
    _assert_transition_invariants(preview)
    assert [(s.segment.segment_id, s.slice) for s in preview.unaffected_segments] == [
        (SEG_A, SegmentSlice(0, 2))
    ]
    assert resolve_occurrence_identity(seg_a, 1) in (
        preview.unaffected_segments[0].occurrence_ids
    )
    assert resolve_occurrence_identity(seg_a, 1) not in {
        s.occurrence_id for s in preview.target_slots
    }

    # 4. EditScope.ALL selects everything regardless of selected_coordinate or overrides
    all_sel = select_logical_edit_scope(
        (cfg_a, cfg_b),
        scope=EditScope.ALL,
        selected_coordinate=OccurrenceCoordinate(SEG_A, 1),
    )
    assert all_sel.unaffected == ()
    assert [(s.segment.segment_id, s.slice) for s in all_sel.selected] == [
        (SEG_A, SegmentSlice(0, 4)),
        (SEG_B, SegmentSlice(0, 2)),
    ]


def test_nonzero_slice_indexes_and_copy_lineage_birth_identities() -> None:
    # Copy-split lineage: Root [0, 10) -> Early [0, 2), Later [2, 10)
    # -> Seg A [2, 6) (Strength/30), Seg B [6, 10) (Calisthenics/60)
    daily_10 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=10)
    root = RecurrenceSegment(SEG_ROOT, daily_10, SegmentSlice(0, 10))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 2, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    lineage = lineage.split_segment(
        SEG_LATER, 6, earlier_segment_id=SEG_A, later_segment_id=SEG_B
    )
    cfg_a = ConfiguredSourceSegment(lineage.descriptors[SEG_A], DEFAULTS_STRENGTH)
    cfg_b = ConfiguredSourceSegment(lineage.descriptors[SEG_B], DEFAULTS_CALISTHENICS)

    # Nonzero target_slice [2, 10) with THIS_AND_FOLLOWING starting at (SEG_A, 3)
    # Selected: SEG_A [3, 6) [Jan 7..9], SEG_B [6, 10) [Jan 10..13]
    # Target [2, 10): idx 2 is NEW (Jan 6 is in unaffected SEG_A [2, 3)!),
    # idx 3..5 survive from A, idx 6..9 survive from B -> unique transition at 6!
    preview = preview_structural_default_transition(
        (cfg_a, cfg_b),
        scope=EditScope.THIS_AND_FOLLOWING,
        selected_coordinate=OccurrenceCoordinate(SEG_A, 3),
        patch=DefaultsPatch(title="Training"),
        target_segment_id=SEG_TARGET,
        target_rule=daily_10,
        target_slice=SegmentSlice(2, 10),
        transition_target_indices=(6,),
    )
    _assert_transition_invariants(preview)
    assert preview.unaffected_segments[0].slice == SegmentSlice(2, 3)
    assert preview.unaffected_segments[0].occurrence_ids == (
        lineage.occurrence_identity_at(2),
    )
    assert preview.partitions[0].target_slice == SegmentSlice(2, 6)
    assert preview.partitions[1].target_slice == SegmentSlice(6, 10)

    # All preserved slots trace birth coordinates all the way to SEG_ROOT
    for slot in preview.preserved_slots:
        assert slot.origin_segment_id == SEG_ROOT
        assert slot.occurrence_id == lineage.occurrence_identity_at(
            slot.origin_coordinate.index
        )

    # Target UUID cannot reuse SEG_ROOT, SEG_LATER, SEG_A, or SEG_B
    for reused in (SEG_ROOT, SEG_LATER, SEG_A, SEG_B):
        with pytest.raises(ValueError, match="cannot reuse"):
            preview_structural_default_transition(
                (cfg_a, cfg_b),
                scope=EditScope.ALL,
                patch=DefaultsPatch(title="Training"),
                target_segment_id=reused,
                target_rule=daily_10,
                target_slice=SegmentSlice(2, 10),
                transition_target_indices=(6,),
            )


def test_immutability_determinism_and_input_validation() -> None:
    seg_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    seg_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 7), 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    cfg_a = ConfiguredSourceSegment(seg_a, DEFAULTS_STRENGTH)
    cfg_b = ConfiguredSourceSegment(seg_b, DEFAULTS_CALISTHENICS)
    daily_6 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=6)

    first = preview_structural_default_transition(
        (cfg_a, cfg_b),
        scope=EditScope.ALL,
        patch=DefaultsPatch(title="Training"),
        target_segment_id=SEG_TARGET,
        target_rule=daily_6,
        target_slice=SegmentSlice(0, 6),
        transition_target_indices=(3,),
    )
    second = preview_structural_default_transition(
        (cfg_a, cfg_b),
        scope="all",  # type: ignore[arg-type]
        patch=DefaultsPatch(title="Training"),
        target_segment_id=SEG_TARGET,
        target_rule=daily_6,
        target_slice=SegmentSlice(0, 6),
        transition_target_indices=[3],
    )
    assert first == second

    with pytest.raises(FrozenInstanceError):
        first.partitions = ()  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.partitions[0].defaults = DEFAULTS_MOBILITY  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.target_slots[0].partition_index = 99  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        DEFAULTS_STRENGTH.title = "Mutated"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        DefaultsPatch(title="Training").title = "Mutated"  # type: ignore[misc]

    # Invalid defaults, patches, overrides, and scopes
    with pytest.raises(ValueError):
        SegmentDefaults(title="")
    with pytest.raises(ValueError):
        SegmentDefaults(title="Workout", reminder_minutes=-5)
    with pytest.raises(ValueError):
        SegmentDefaults(title="Workout", reminder_minutes=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        DefaultsPatch(title="   ")
    with pytest.raises(ValueError):
        DefaultsPatch(reminder_minutes=-1)
    with pytest.raises(ValueError):
        ConfiguredSourceSegment(
            seg_a, DEFAULTS_STRENGTH, effective_date_overrides=((9, MON_JAN_4),)
        )
    with pytest.raises(ValueError):
        select_logical_edit_scope((cfg_a,), scope="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        select_logical_edit_scope((cfg_a,), scope=EditScope.THIS_AND_FOLLOWING)


@pytest.mark.parametrize(
    (
        "patch",
        "transitions",
        "expect_valid",
        "expected_categories",
        "expected_reminders",
    ),
    [
        # Title-only edit: category & reminder stay distinct -> boundary 3..5 valid
        (
            DefaultsPatch(title="Training"),
            (3,),
            True,
            ("Strength", "Calisthenics"),
            (30, 60),
        ),
        (
            DefaultsPatch(title="Training"),
            (4,),
            True,
            ("Strength", "Calisthenics"),
            (30, 60),
        ),
        (
            DefaultsPatch(title="Training"),
            (5,),
            True,
            ("Strength", "Calisthenics"),
            (30, 60),
        ),
        # Contradictory boundaries 2 (cuts A survivor) and 6 (cuts B survivor)
        (DefaultsPatch(title="Training"), (2,), False, (), ()),
        (DefaultsPatch(title="Training"), (6,), False, (), ()),
        # Missing boundary when defaults differ
        (DefaultsPatch(title="Training"), None, False, (), ()),
        # Partial patch clearing category=None still leaves reminder 30 vs 60
        (DefaultsPatch(category=None), (4,), True, (None, None), (30, 60)),
        (DefaultsPatch(category=None), None, False, (), ()),
        # Full conflict-eliminating patch (non-null and explicit null) needs no boundary
        (
            DefaultsPatch(title="Training", category="Unified", reminder_minutes=15),
            None,
            True,
            ("Unified",),
            (15,),
        ),
        (
            DefaultsPatch(category=None, reminder_minutes=None),
            None,
            True,
            (None,),
            (None,),
        ),
        # Extraneous boundary rejected once patch eliminates differences
        (DefaultsPatch(category=None, reminder_minutes=None), (4,), False, (), ()),
    ],
)
def test_parametrized_default_transitions_and_patches(
    patch: DefaultsPatch,
    transitions: tuple[int, ...] | None,
    expect_valid: bool,
    expected_categories: tuple[str | None, ...],
    expected_reminders: tuple[int | None, ...],
) -> None:
    # A: Jan 4..6 (indices 0..2), B: Jan 9..11 (indices 0..2); target: Daily Jan 4..11
    seg_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    seg_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 9), 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    cfg_a = ConfiguredSourceSegment(seg_a, DEFAULTS_STRENGTH)
    cfg_b = ConfiguredSourceSegment(seg_b, DEFAULTS_CALISTHENICS)
    target_rule = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=8)

    if expect_valid:
        preview = preview_structural_default_transition(
            (cfg_a, cfg_b),
            scope=EditScope.ALL,
            patch=patch,
            target_segment_id=SEG_TARGET,
            target_rule=target_rule,
            target_slice=SegmentSlice(0, 8),
            transition_target_indices=transitions,
        )
        _assert_transition_invariants(preview)
        assert tuple(p.defaults.category for p in preview.partitions) == (
            expected_categories
        )
        assert tuple(p.defaults.reminder_minutes for p in preview.partitions) == (
            expected_reminders
        )
    else:
        with pytest.raises(ValueError):
            preview_structural_default_transition(
                (cfg_a, cfg_b),
                scope=EditScope.ALL,
                patch=patch,
                target_segment_id=SEG_TARGET,
                target_rule=target_rule,
                target_slice=SegmentSlice(0, 8),
                transition_target_indices=transitions,
            )


def _assert_nonstructural_invariants(
    preview: NonstructuralEditPreview,
    configured_segments: tuple[ConfiguredSourceSegment, ...],
) -> None:
    expected_coords = [
        OccurrenceCoordinate(cfg.segment.segment_id, idx)
        for cfg in configured_segments
        for idx in range(
            cfg.segment.slice.start_index, cfg.segment.slice.end_index_exclusive
        )
    ]
    assert [occ.coordinate for occ in preview.occurrences] == expected_coords
    assert len({occ.occurrence_id for occ in preview.occurrences}) == len(
        preview.occurrences
    )
    assert len(preview.modified_occurrences) + len(
        preview.unaffected_occurrences
    ) == len(preview.occurrences)

    # Every occurrence preserves exact original rule, birth coordinate, and UUID
    seg_by_id = {cfg.segment.segment_id: cfg.segment for cfg in configured_segments}
    for occ in preview.occurrences:
        seg = seg_by_id[occ.coordinate.segment_id]
        assert occ.occurrence_id == resolve_occurrence_identity(
            seg, occ.coordinate.index
        )
        assert occ.occurrence_id == derive_occurrence_identity(
            occ.origin_coordinate.segment_id, occ.nominal_date
        )

    # Segment rules are completely unchanged across all segment_results
    for seg_res in preview.segment_results:
        assert seg_res.segment.rule == seg_by_id[seg_res.segment.segment_id].rule


def test_nonstructural_this_scope_overrides_single_occurrence_only() -> None:
    # Copy-split lineage with nonzero slices:
    # Root [0, 8) -> Early [0, 2), Later [2, 8) -> Seg A [2, 5) (Strength/30),
    # Seg B [5, 8) (Calisthenics/60); slot 3 moved forward to Jan 25, slot 4 moved back
    daily_8 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=8)
    root = RecurrenceSegment(SEG_ROOT, daily_8, SegmentSlice(0, 8))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 2, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    lineage = lineage.split_segment(
        SEG_LATER, 5, earlier_segment_id=SEG_A, later_segment_id=SEG_B
    )
    cfg_a = ConfiguredSourceSegment(
        lineage.descriptors[SEG_A],
        DEFAULTS_STRENGTH,
        effective_date_overrides=((3, date(2027, 1, 25)), (4, date(2027, 1, 1))),
    )
    cfg_b = ConfiguredSourceSegment(lineage.descriptors[SEG_B], DEFAULTS_CALISTHENICS)

    # Edit THIS occurrence at logical (SEG_A, 3): change title & clear category=None,
    # omit reminder_minutes -> preserves 30 min on the override!
    target_coord = OccurrenceCoordinate(SEG_A, 3)
    preview = preview_nonstructural_default_edit(
        (cfg_a, cfg_b),
        scope=EditScope.THIS,
        selected_coordinate=target_coord,
        patch=DefaultsPatch(title="Recovery Session", category=None),
    )
    _assert_nonstructural_invariants(preview, (cfg_a, cfg_b))

    # Shared segment defaults and full slices are completely UNCHANGED (no split!)
    assert len(preview.segment_results) == 2
    assert preview.segment_results[0].slice == SegmentSlice(2, 5)
    assert preview.segment_results[0].defaults == DEFAULTS_STRENGTH
    assert preview.segment_results[0].is_modified is False
    assert preview.segment_results[1].slice == SegmentSlice(5, 8)
    assert preview.segment_results[1].defaults == DEFAULTS_CALISTHENICS
    assert preview.segment_results[1].is_modified is False

    # Single-occurrence override is represented separately with exact birth coordinate
    override = preview.single_occurrence_override
    assert override is not None
    assert override.coordinate == target_coord
    assert override.origin_coordinate == OccurrenceCoordinate(SEG_ROOT, 3)
    assert override.occurrence_id == lineage.occurrence_identity_at(3)
    assert override.segment_defaults == DEFAULTS_STRENGTH
    assert override.effective_defaults == SegmentDefaults(
        title="Recovery Session",
        category=None,
        time_of_day="08:00",
        reminder_minutes=30,
    )

    # Exactly 1 modified occurrence (index 3); all 5 other occurrences unchanged
    assert len(preview.modified_occurrences) == 1
    assert preview.modified_occurrences[0].coordinate == target_coord
    assert preview.modified_occurrences[0].is_single_occurrence_override is True
    assert preview.modified_occurrences[0].defaults == override.effective_defaults
    assert len(preview.unaffected_occurrences) == 5
    for occ in preview.unaffected_occurrences:
        assert occ.is_single_occurrence_override is False
        expected = (
            DEFAULTS_STRENGTH
            if occ.coordinate.segment_id == SEG_A
            else DEFAULTS_CALISTHENICS
        )
        assert occ.defaults == expected


def test_nonstructural_this_and_following_patches_suffix_only() -> None:
    daily_8 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=8)
    root = RecurrenceSegment(SEG_ROOT, daily_8, SegmentSlice(0, 8))
    lineage = RecurrenceLineage.from_root(root)
    lineage = lineage.split_segment(
        SEG_ROOT, 2, earlier_segment_id=SEG_EARLY, later_segment_id=SEG_LATER
    )
    lineage = lineage.split_segment(
        SEG_LATER, 5, earlier_segment_id=SEG_A, later_segment_id=SEG_B
    )
    cfg_a = ConfiguredSourceSegment(
        lineage.descriptors[SEG_A],
        DEFAULTS_STRENGTH,
        # Slot 2 moved forward past slot 3; slot 4 moved backward before slot 2
        effective_date_overrides=((2, date(2027, 1, 25)), (4, date(2027, 1, 1))),
    )
    cfg_b = ConfiguredSourceSegment(lineage.descriptors[SEG_B], DEFAULTS_CALISTHENICS)

    # THIS_AND_FOLLOWING from logical (SEG_A, 3), patch title="Training" only:
    # - Unaffected: SEG_A [2, 3) stays Workout / Strength / 30 (even though eff Jan 25!)
    # - Modified SEG_A [3, 5): Training / Strength / 30 (includes slot 4, eff Jan 1!)
    # - Modified SEG_B [5, 8): Training / Calisthenics / 60 (unedited defaults kept!)
    preview = preview_nonstructural_default_edit(
        (cfg_a, cfg_b),
        scope=EditScope.THIS_AND_FOLLOWING,
        selected_coordinate=OccurrenceCoordinate(SEG_A, 3),
        patch=DefaultsPatch(title="Training"),
    )
    _assert_nonstructural_invariants(preview, (cfg_a, cfg_b))
    assert preview.single_occurrence_override is None

    assert [
        (r.segment.segment_id, r.slice, r.defaults, r.is_modified)
        for r in preview.segment_results
    ] == [
        (SEG_A, SegmentSlice(2, 3), DEFAULTS_STRENGTH, False),
        (
            SEG_A,
            SegmentSlice(3, 5),
            SegmentDefaults("Training", "Strength", "08:00", 30),
            True,
        ),
        (
            SEG_B,
            SegmentSlice(5, 8),
            SegmentDefaults("Training", "Calisthenics", "08:00", 60),
            True,
        ),
    ]
    assert [occ.coordinate for occ in preview.unaffected_occurrences] == [
        OccurrenceCoordinate(SEG_A, 2)
    ]
    assert [occ.coordinate for occ in preview.modified_occurrences] == [
        OccurrenceCoordinate(SEG_A, 3),
        OccurrenceCoordinate(SEG_A, 4),
        OccurrenceCoordinate(SEG_B, 5),
        OccurrenceCoordinate(SEG_B, 6),
        OccurrenceCoordinate(SEG_B, 7),
    ]
    assert all(not occ.is_single_occurrence_override for occ in preview.occurrences)


def test_nonstructural_all_scope_patches_every_segment_and_preserves_immutability() -> (
    None
):
    seg_a = RecurrenceSegment(
        SEG_A,
        RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=3),
        SegmentSlice(0, 3),
    )
    seg_b = RecurrenceSegment(
        SEG_B,
        RecurrenceRule(Frequency.DAILY, date(2027, 1, 7), 1, max_occurrences=2),
        SegmentSlice(0, 2),
    )
    cfg_a = ConfiguredSourceSegment(seg_a, DEFAULTS_STRENGTH)
    cfg_b = ConfiguredSourceSegment(seg_b, DEFAULTS_CALISTHENICS)

    # Patch title="Training" and clear time_of_day=None; omit category & reminder
    patch = DefaultsPatch(title="Training", time_of_day=None)
    first = preview_nonstructural_default_edit(
        (cfg_a, cfg_b),
        scope=EditScope.ALL,
        patch=patch,
    )
    second = preview_nonstructural_default_edit(
        (cfg_a, cfg_b),
        scope="all",  # type: ignore[arg-type]
        patch=patch,
    )
    _assert_nonstructural_invariants(first, (cfg_a, cfg_b))
    assert first == second
    assert first.single_occurrence_override is None
    assert first.unaffected_occurrences == ()
    assert len(first.modified_occurrences) == 5

    assert first.segment_results[0].defaults == SegmentDefaults(
        title="Training", category="Strength", time_of_day=None, reminder_minutes=30
    )
    assert first.segment_results[1].defaults == SegmentDefaults(
        title="Training", category="Calisthenics", time_of_day=None, reminder_minutes=60
    )

    # Immutability and invalid patch rejection
    with pytest.raises(FrozenInstanceError):
        first.segment_results = ()  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.segment_results[0].is_modified = False  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.occurrences[0].is_modified = False  # type: ignore[misc]

    with pytest.raises(ValueError, match="patch must be a DefaultsPatch"):
        preview_nonstructural_default_edit(
            (cfg_a, cfg_b),
            scope=EditScope.ALL,
            patch={"title": "Training"},  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="selected_coordinate is required"):
        preview_nonstructural_default_edit(
            (cfg_a, cfg_b),
            scope=EditScope.THIS,
            patch=patch,
        )
