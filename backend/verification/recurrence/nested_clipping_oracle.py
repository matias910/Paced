from dataclasses import dataclass
from uuid import UUID

from verification.recurrence.child_restoration_oracle import (
    ChildRestorationTargetSlot,
    ChildScopedRestorationPreview,
    RemovedChildLiveSlot,
    SplitChildSide,
    preview_child_scoped_restoration,
)
from verification.recurrence.dormant_clipping_oracle import (
    ChildLiveSlot,
    DormantAncestrySlot,
    DormantAncestrySplitPreview,
    SplitChildAncestryScope,
)
from verification.recurrence.segment_oracle import (
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
    split_segment,
)
from verification.recurrence.structural_mapping_oracle import (
    MappedTargetSlot,
    RemovedSourceSlot,
    StructuralMappingPreview,
)


@dataclass(frozen=True, slots=True)
class NestedDormantAncestrySplitPreview:
    first_split: DormantAncestrySplitPreview
    selected_parent: SplitChildSide
    parent_scope: SplitChildAncestryScope
    unchanged_sibling: SplitChildAncestryScope
    nested_split_index: int
    nested_ancestor_split_index: int
    nested_left: SplitChildAncestryScope
    nested_right: SplitChildAncestryScope
    historical_descriptor_ids: frozenset[UUID]

    @property
    def descendants(
        self,
    ) -> tuple[SplitChildAncestryScope, SplitChildAncestryScope]:
        return (self.nested_left, self.nested_right)

    @property
    def active_scopes(
        self,
    ) -> tuple[
        SplitChildAncestryScope,
        SplitChildAncestryScope,
        SplitChildAncestryScope,
    ]:
        if self.selected_parent == SplitChildSide.LEFT:
            return (self.nested_left, self.nested_right, self.unchanged_sibling)
        return (self.unchanged_sibling, self.nested_left, self.nested_right)


@dataclass(frozen=True, slots=True)
class NestedChildRestorationPreview:
    nested_split: NestedDormantAncestrySplitPreview
    selected_descendant: SplitChildSide
    selected_scope: SplitChildAncestryScope
    nested_sibling_scope: SplitChildAncestryScope
    first_level_sibling_scope: SplitChildAncestryScope
    restoration: ChildScopedRestorationPreview
    target_segment_id: UUID
    target_rule: RecurrenceRule
    target_slice: SegmentSlice
    target_slots: tuple[ChildRestorationTargetSlot, ...]
    removed_child_slots: tuple[RemovedChildLiveSlot, ...]

    @property
    def direct_slots(self) -> tuple[ChildRestorationTargetSlot, ...]:
        return self.restoration.direct_slots

    @property
    def dormant_restored_slots(self) -> tuple[ChildRestorationTargetSlot, ...]:
        return self.restoration.dormant_restored_slots

    @property
    def preserved_slots(self) -> tuple[ChildRestorationTargetSlot, ...]:
        return self.restoration.preserved_slots

    @property
    def new_slots(self) -> tuple[ChildRestorationTargetSlot, ...]:
        return self.restoration.new_slots


def _validate_non_bool_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    return value


def _validate_child_side(value: object, name: str) -> SplitChildSide:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be 'left' or 'right'.")
    try:
        return SplitChildSide(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be 'left' or 'right'.") from exc


def _collect_first_split_descriptor_ids(
    first_split: DormantAncestrySplitPreview,
) -> set[UUID]:
    ids: set[UUID] = set(first_split.source_ancestry_ids) | {
        first_split.first_step.source_segment_id,
        first_split.first_step.target_segment_id,
        first_split.intermediate_segment.segment_id,
        first_split.left.segment_id,
        first_split.right.segment_id,
    }
    for segment in (
        first_split.intermediate_segment,
        first_split.left.segment,
        first_split.right.segment,
    ):
        current: RecurrenceSegment | None = segment
        while current is not None:
            ids.add(current.segment_id)
            current = (
                current.source.source_segment if current.source is not None else None
            )
    for b_slot in first_split.first_step.target_slots:
        ids.add(b_slot.origin_segment_id)
        ids.add(b_slot.origin_coordinate.segment_id)
    for removed_a in first_split.first_step.removed_source_slots:
        ids.add(removed_a.origin_coordinate.segment_id)
    for child in first_split.children:
        for live in child.live_slots:
            ids.add(live.origin_segment_id)
            ids.add(live.origin_coordinate.segment_id)
        for dormant in child.dormant_slots:
            ids.add(dormant.origin_segment_id)
            ids.add(dormant.origin_coordinate.segment_id)
    return ids


def _validate_first_split(first_split: DormantAncestrySplitPreview) -> None:
    if not isinstance(first_split, DormantAncestrySplitPreview):
        raise ValueError("first_split must be a DormantAncestrySplitPreview.")
    if first_split.first_step.explicit_anchor_source_index is not None:
        raise ValueError(
            "Explicit anchor remapping is not supported in nested copy clipping."
        )
    left = first_split.left
    right = first_split.right
    if not isinstance(left, SplitChildAncestryScope) or not isinstance(
        right, SplitChildAncestryScope
    ):
        raise ValueError("first_split children must be SplitChildAncestryScope.")
    if left.segment_id == right.segment_id:
        raise ValueError("First-level split children must have distinct segment UUIDs.")

    b_slice = first_split.first_step.target_slice
    if (
        left.slice.start_index != b_slice.start_index
        or left.slice.end_index_exclusive != right.slice.start_index
        or right.slice.end_index_exclusive != b_slice.end_index_exclusive
    ):
        raise ValueError(
            "First-level split child slices must contiguously partition "
            "intermediate_slice."
        )

    a_slice = first_split.first_step.source_slice
    if (
        left.ancestor_slice.start_index != a_slice.start_index
        or left.ancestor_slice.end_index_exclusive != right.ancestor_slice.start_index
        or right.ancestor_slice.end_index_exclusive != a_slice.end_index_exclusive
    ):
        raise ValueError(
            "First-level split child ancestor slices must contiguously partition "
            "source_slice."
        )

    if not isinstance(first_split.source_ancestry_ids, frozenset) or not all(
        isinstance(uid, UUID) for uid in first_split.source_ancestry_ids
    ):
        raise ValueError(
            "first_split.source_ancestry_ids must be a frozenset of UUIDs."
        )
    if first_split.first_step.source_segment_id not in first_split.source_ancestry_ids:
        raise ValueError(
            "first_split.source_ancestry_ids must include the source segment UUID."
        )
    if not left.owned_occurrence_ids.isdisjoint(right.owned_occurrence_ids):
        raise ValueError(
            "First-level split children must have disjoint owned occurrence IDs."
        )


def _validate_scope_contents(scope: SplitChildAncestryScope, label: str) -> None:
    seen_live_dates = set()
    last_live_index: int | None = None
    for live in scope.live_slots:
        if live.slot_index not in scope.slice:
            raise ValueError(f"{label} live slot index lies outside its slice.")
        if last_live_index is not None and live.slot_index <= last_live_index:
            raise ValueError(
                f"{label} live slots must be in strictly increasing order."
            )
        last_live_index = live.slot_index
        if (
            live.ancestor_source_index is not None
            and live.ancestor_source_index not in scope.ancestor_slice
        ):
            raise ValueError(
                f"{label} live slot ancestor index lies outside its ancestry window."
            )
        if live.nominal_date in seen_live_dates:
            raise ValueError(f"Duplicate nominal date in {label} live slots.")
        seen_live_dates.add(live.nominal_date)

    if len(scope.live_slots) != len(scope.slice):
        raise ValueError(f"{label} live slots must cover the complete slice.")

    seen_dormant_dates = set()
    last_dormant_index: int | None = None
    for dormant in scope.dormant_slots:
        if dormant.ancestor_source_index not in scope.ancestor_slice:
            raise ValueError(
                f"{label} dormant slot index lies outside its ancestry window."
            )
        if (
            last_dormant_index is not None
            and dormant.ancestor_source_index <= last_dormant_index
        ):
            raise ValueError(
                f"{label} dormant slots must be in strictly increasing ancestor order."
            )
        last_dormant_index = dormant.ancestor_source_index
        if dormant.nominal_date in seen_live_dates:
            raise ValueError(
                f"{label} dormant slot date collides with a live slot date."
            )
        if dormant.nominal_date in seen_dormant_dates:
            raise ValueError(f"Duplicate nominal date in {label} dormant slots.")
        seen_dormant_dates.add(dormant.nominal_date)


def preview_nested_split_dormant_ancestry(
    first_split: DormantAncestrySplitPreview,
    *,
    selected_parent: SplitChildSide,
    nested_split_index: int,
    nested_left_segment_id: UUID,
    nested_right_segment_id: UUID,
    nested_ancestor_split_index: int | None = None,
) -> NestedDormantAncestrySplitPreview:
    _validate_first_split(first_split)
    resolved_parent = _validate_child_side(selected_parent, "selected_parent")

    if resolved_parent == SplitChildSide.LEFT:
        parent_scope = first_split.left
        unchanged_sibling = first_split.right
    else:
        parent_scope = first_split.right
        unchanged_sibling = first_split.left

    _validate_scope_contents(parent_scope, "Selected parent")
    _validate_scope_contents(unchanged_sibling, "Unchanged sibling")

    resolved_nested_split = _validate_non_bool_int(
        nested_split_index, "nested_split_index"
    )
    if (
        resolved_nested_split <= parent_scope.slice.start_index
        or resolved_nested_split >= parent_scope.slice.end_index_exclusive
    ):
        raise ValueError(
            "nested_split_index must split the selected parent slice into two "
            "nonempty, contiguous descendant slices."
        )

    if not isinstance(nested_left_segment_id, UUID):
        raise ValueError("nested_left_segment_id must be a UUID.")
    if not isinstance(nested_right_segment_id, UUID):
        raise ValueError("nested_right_segment_id must be a UUID.")

    existing_descriptor_ids = _collect_first_split_descriptor_ids(first_split)
    if nested_left_segment_id in existing_descriptor_ids:
        raise ValueError(
            "nested_left_segment_id cannot reuse a historical descriptor UUID."
        )
    if nested_right_segment_id in existing_descriptor_ids:
        raise ValueError(
            "nested_right_segment_id cannot reuse a historical descriptor UUID."
        )
    if nested_left_segment_id == nested_right_segment_id:
        raise ValueError(
            "nested_left_segment_id and nested_right_segment_id must be distinct."
        )

    if nested_ancestor_split_index is None:
        raise ValueError(
            "Explicit nested_ancestor_split_index is required to establish nested "
            "dormant ancestry ownership."
        )
    resolved_nested_a_split = _validate_non_bool_int(
        nested_ancestor_split_index, "nested_ancestor_split_index"
    )

    pa_lo = parent_scope.ancestor_slice.start_index
    pa_hi = parent_scope.ancestor_slice.end_index_exclusive
    if resolved_nested_a_split <= pa_lo or resolved_nested_a_split >= pa_hi:
        raise ValueError(
            "nested_ancestor_split_index must split the selected parent ancestry "
            "window into two nonempty, contiguous descendant ancestry windows."
        )

    nested_left_ancestor_slice = SegmentSlice(pa_lo, resolved_nested_a_split)
    nested_right_ancestor_slice = SegmentSlice(resolved_nested_a_split, pa_hi)

    split_result = split_segment(
        parent_scope.segment,
        resolved_nested_split,
        earlier_segment_id=nested_left_segment_id,
        later_segment_id=nested_right_segment_id,
    )
    if split_result.earlier is None:
        raise ValueError("Nested split must produce two nonempty descendant segments.")

    nested_left_live: list[ChildLiveSlot] = []
    nested_right_live: list[ChildLiveSlot] = []
    for live in parent_scope.live_slots:
        if live.slot_index < resolved_nested_split:
            if (
                live.ancestor_source_index is not None
                and live.ancestor_source_index not in nested_left_ancestor_slice
            ):
                raise ValueError(
                    "Contradictory nested_ancestor_split_index: left descendant "
                    "contains surviving A-born occurrence outside left descendant "
                    "ancestry scope."
                )
            nested_left_live.append(live)
        else:
            if (
                live.ancestor_source_index is not None
                and live.ancestor_source_index not in nested_right_ancestor_slice
            ):
                raise ValueError(
                    "Contradictory nested_ancestor_split_index: right descendant "
                    "contains surviving A-born occurrence outside right descendant "
                    "ancestry scope."
                )
            nested_right_live.append(live)

    nested_left_dormant: list[DormantAncestrySlot] = []
    nested_right_dormant: list[DormantAncestrySlot] = []
    for dormant in parent_scope.dormant_slots:
        if dormant.ancestor_source_index in nested_left_ancestor_slice:
            nested_left_dormant.append(dormant)
        elif dormant.ancestor_source_index in nested_right_ancestor_slice:
            nested_right_dormant.append(dormant)
        else:
            raise ValueError(
                "Dormant ancestor slot lies outside the partitioned parent ancestry "
                "window."
            )

    nested_left_scope = SplitChildAncestryScope(
        segment=split_result.earlier,
        ancestor_slice=nested_left_ancestor_slice,
        live_slots=tuple(nested_left_live),
        dormant_slots=tuple(nested_left_dormant),
    )
    nested_right_scope = SplitChildAncestryScope(
        segment=split_result.later,
        ancestor_slice=nested_right_ancestor_slice,
        live_slots=tuple(nested_right_live),
        dormant_slots=tuple(nested_right_dormant),
    )

    if not nested_left_scope.owned_occurrence_ids.isdisjoint(
        nested_right_scope.owned_occurrence_ids
    ):
        raise ValueError("Duplicate occurrence identity across nested descendants.")
    if not nested_left_scope.owned_occurrence_ids.isdisjoint(
        unchanged_sibling.owned_occurrence_ids
    ) or not nested_right_scope.owned_occurrence_ids.isdisjoint(
        unchanged_sibling.owned_occurrence_ids
    ):
        raise ValueError(
            "Duplicate occurrence identity between nested descendants and unchanged "
            "first-level sibling."
        )

    historical_descriptor_ids = frozenset(
        existing_descriptor_ids | {nested_left_segment_id, nested_right_segment_id}
    )

    return NestedDormantAncestrySplitPreview(
        first_split=first_split,
        selected_parent=resolved_parent,
        parent_scope=parent_scope,
        unchanged_sibling=unchanged_sibling,
        nested_split_index=resolved_nested_split,
        nested_ancestor_split_index=resolved_nested_a_split,
        nested_left=nested_left_scope,
        nested_right=nested_right_scope,
        historical_descriptor_ids=historical_descriptor_ids,
    )


def _validate_nested_split(nested_split: NestedDormantAncestrySplitPreview) -> None:
    if not isinstance(nested_split, NestedDormantAncestrySplitPreview):
        raise ValueError("nested_split must be a NestedDormantAncestrySplitPreview.")
    _validate_first_split(nested_split.first_split)
    resolved_parent = _validate_child_side(
        nested_split.selected_parent, "selected_parent"
    )
    expected_parent = (
        nested_split.first_split.left
        if resolved_parent == SplitChildSide.LEFT
        else nested_split.first_split.right
    )
    expected_sibling = (
        nested_split.first_split.right
        if resolved_parent == SplitChildSide.LEFT
        else nested_split.first_split.left
    )
    if nested_split.parent_scope != expected_parent:
        raise ValueError(
            "nested_split.parent_scope does not match the selected first-level child."
        )
    if nested_split.unchanged_sibling != expected_sibling:
        raise ValueError(
            "nested_split.unchanged_sibling does not match the unselected "
            "first-level sibling."
        )

    left = nested_split.nested_left
    right = nested_split.nested_right
    if not isinstance(left, SplitChildAncestryScope) or not isinstance(
        right, SplitChildAncestryScope
    ):
        raise ValueError("Nested descendants must be SplitChildAncestryScope.")
    if left.segment_id == right.segment_id:
        raise ValueError("Nested descendants must have distinct segment UUIDs.")

    p_slice = nested_split.parent_scope.slice
    if (
        left.slice.start_index != p_slice.start_index
        or left.slice.end_index_exclusive != right.slice.start_index
        or right.slice.end_index_exclusive != p_slice.end_index_exclusive
        or nested_split.nested_split_index != left.slice.end_index_exclusive
    ):
        raise ValueError(
            "Nested descendant slices must contiguously partition parent_scope.slice."
        )

    pa_slice = nested_split.parent_scope.ancestor_slice
    if (
        left.ancestor_slice.start_index != pa_slice.start_index
        or left.ancestor_slice.end_index_exclusive != right.ancestor_slice.start_index
        or right.ancestor_slice.end_index_exclusive != pa_slice.end_index_exclusive
        or nested_split.nested_ancestor_split_index
        != left.ancestor_slice.end_index_exclusive
    ):
        raise ValueError(
            "Nested descendant ancestor slices must contiguously partition "
            "parent_scope.ancestor_slice."
        )

    if not left.owned_occurrence_ids.isdisjoint(right.owned_occurrence_ids):
        raise ValueError("Nested descendants must have disjoint owned occurrence IDs.")
    if not left.owned_occurrence_ids.isdisjoint(
        nested_split.unchanged_sibling.owned_occurrence_ids
    ) or not right.owned_occurrence_ids.isdisjoint(
        nested_split.unchanged_sibling.owned_occurrence_ids
    ):
        raise ValueError(
            "Nested descendants must be disjoint from the unchanged first-level "
            "sibling."
        )

    expected_ids = _collect_first_split_descriptor_ids(nested_split.first_split) | {
        left.segment_id,
        right.segment_id,
    }
    if not isinstance(nested_split.historical_descriptor_ids, frozenset) or not all(
        isinstance(uid, UUID) for uid in nested_split.historical_descriptor_ids
    ):
        raise ValueError(
            "nested_split.historical_descriptor_ids must be a frozenset of UUIDs."
        )
    if not expected_ids.issubset(nested_split.historical_descriptor_ids):
        raise ValueError(
            "nested_split.historical_descriptor_ids is missing historical descriptor "
            "UUIDs."
        )


def preview_nested_child_restoration(
    nested_split: NestedDormantAncestrySplitPreview,
    *,
    selected_descendant: SplitChildSide,
    target_segment_id: UUID,
    target_rule: RecurrenceRule,
    target_slice: SegmentSlice,
) -> NestedChildRestorationPreview:
    _validate_nested_split(nested_split)
    resolved_descendant = _validate_child_side(
        selected_descendant, "selected_descendant"
    )

    if not isinstance(target_segment_id, UUID):
        raise ValueError("target_segment_id must be a UUID.")
    if target_segment_id in nested_split.historical_descriptor_ids:
        raise ValueError("target_segment_id cannot reuse a historical descriptor UUID.")

    parent_scope = nested_split.parent_scope
    parent_step = StructuralMappingPreview(
        source_segment_id=nested_split.first_split.first_step.source_segment_id,
        source_slice=parent_scope.ancestor_slice,
        target_segment_id=parent_scope.segment_id,
        target_rule=parent_scope.segment.rule,
        target_slice=parent_scope.slice,
        target_slots=tuple(
            MappedTargetSlot(
                target_index=live.slot_index,
                nominal_date=live.nominal_date,
                occurrence_id=live.occurrence_id,
                origin_segment_id=live.origin_segment_id,
                origin_nominal_date=live.origin_nominal_date,
                source_index=live.ancestor_source_index,
                origin_coordinate=live.origin_coordinate,
            )
            for live in parent_scope.live_slots
        ),
        removed_source_slots=tuple(
            RemovedSourceSlot(
                source_index=dormant.ancestor_source_index,
                nominal_date=dormant.nominal_date,
                occurrence_id=dormant.occurrence_id,
                origin_coordinate=dormant.origin_coordinate,
            )
            for dormant in parent_scope.dormant_slots
        ),
    )
    parent_split_preview = DormantAncestrySplitPreview(
        first_step=parent_step,
        intermediate_segment=parent_scope.segment,
        intermediate_split_index=nested_split.nested_split_index,
        ancestor_split_index=nested_split.nested_ancestor_split_index,
        left=nested_split.nested_left,
        right=nested_split.nested_right,
        source_ancestry_ids=nested_split.first_split.source_ancestry_ids,
    )

    restoration = preview_child_scoped_restoration(
        parent_split_preview,
        selected_child=resolved_descendant,
        target_segment_id=target_segment_id,
        target_rule=target_rule,
        target_slice=target_slice,
    )

    target_ids = {slot.occurrence_id for slot in restoration.target_slots}
    if not target_ids.isdisjoint(nested_split.unchanged_sibling.owned_occurrence_ids):
        raise ValueError("First-level sibling ancestry leakage detected.")

    return NestedChildRestorationPreview(
        nested_split=nested_split,
        selected_descendant=resolved_descendant,
        selected_scope=restoration.selected_scope,
        nested_sibling_scope=restoration.sibling_scope,
        first_level_sibling_scope=nested_split.unchanged_sibling,
        restoration=restoration,
        target_segment_id=restoration.target_segment_id,
        target_rule=restoration.target_rule,
        target_slice=restoration.target_slice,
        target_slots=restoration.target_slots,
        removed_child_slots=restoration.removed_child_slots,
    )
