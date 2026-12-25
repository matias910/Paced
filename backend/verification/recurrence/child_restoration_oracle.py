from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from uuid import UUID

from verification.recurrence.dormant_ancestry_oracle import MappingResolutionKind
from verification.recurrence.dormant_clipping_oracle import (
    ChildLiveSlot,
    DormantAncestrySlot,
    DormantAncestrySplitPreview,
    SplitChildAncestryScope,
)
from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.segment_oracle import (
    OccurrenceCoordinate,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
)


class SplitChildSide(StrEnum):
    LEFT = "left"
    RIGHT = "right"


@dataclass(frozen=True, slots=True)
class ChildRestorationTargetSlot:
    target_index: int
    nominal_date: date
    occurrence_id: UUID
    origin_segment_id: UUID
    origin_nominal_date: date
    origin_coordinate: OccurrenceCoordinate
    resolution: MappingResolutionKind
    child_slot_index: int | None
    ancestor_source_index: int | None

    @property
    def is_direct(self) -> bool:
        return self.resolution == MappingResolutionKind.DIRECT

    @property
    def is_dormant_restored(self) -> bool:
        return self.resolution == MappingResolutionKind.DORMANT

    @property
    def is_new(self) -> bool:
        return self.resolution == MappingResolutionKind.NEW

    @property
    def is_preserved(self) -> bool:
        return self.resolution != MappingResolutionKind.NEW


@dataclass(frozen=True, slots=True)
class RemovedChildLiveSlot:
    child_slot_index: int
    nominal_date: date
    occurrence_id: UUID
    origin_segment_id: UUID
    origin_nominal_date: date
    origin_coordinate: OccurrenceCoordinate
    ancestor_source_index: int | None


@dataclass(frozen=True, slots=True)
class ChildScopedRestorationPreview:
    split_preview: DormantAncestrySplitPreview
    selected_child: SplitChildSide
    selected_scope: SplitChildAncestryScope
    sibling_scope: SplitChildAncestryScope
    target_segment_id: UUID
    target_rule: RecurrenceRule
    target_slice: SegmentSlice
    target_slots: tuple[ChildRestorationTargetSlot, ...]
    removed_child_slots: tuple[RemovedChildLiveSlot, ...]

    @property
    def direct_slots(self) -> tuple[ChildRestorationTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if slot.is_direct)

    @property
    def dormant_restored_slots(self) -> tuple[ChildRestorationTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if slot.is_dormant_restored)

    @property
    def preserved_slots(self) -> tuple[ChildRestorationTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if slot.is_preserved)

    @property
    def new_slots(self) -> tuple[ChildRestorationTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if slot.is_new)


def _used_descriptor_ids(split_preview: DormantAncestrySplitPreview) -> set[UUID]:
    ids: set[UUID] = set(split_preview.source_ancestry_ids) | {
        split_preview.first_step.source_segment_id,
        split_preview.first_step.target_segment_id,
        split_preview.intermediate_segment.segment_id,
        split_preview.left.segment_id,
        split_preview.right.segment_id,
    }
    for segment in (
        split_preview.intermediate_segment,
        split_preview.left.segment,
        split_preview.right.segment,
    ):
        current: RecurrenceSegment | None = segment
        while current is not None:
            ids.add(current.segment_id)
            current = (
                current.source.source_segment if current.source is not None else None
            )
    for b_slot in split_preview.first_step.target_slots:
        ids.add(b_slot.origin_segment_id)
        ids.add(b_slot.origin_coordinate.segment_id)
    for removed_a in split_preview.first_step.removed_source_slots:
        ids.add(removed_a.origin_coordinate.segment_id)
    for child in split_preview.children:
        for live in child.live_slots:
            ids.add(live.origin_segment_id)
            ids.add(live.origin_coordinate.segment_id)
        for dormant in child.dormant_slots:
            ids.add(dormant.origin_segment_id)
            ids.add(dormant.origin_coordinate.segment_id)
    return ids


def _validate_split_preview(split_preview: DormantAncestrySplitPreview) -> None:
    if not isinstance(split_preview, DormantAncestrySplitPreview):
        raise ValueError("split_preview must be a DormantAncestrySplitPreview.")
    if split_preview.first_step.explicit_anchor_source_index is not None:
        raise ValueError(
            "Explicit anchor remapping is not supported in child-scoped restoration."
        )
    left = split_preview.left
    right = split_preview.right
    if not isinstance(left, SplitChildAncestryScope) or not isinstance(
        right, SplitChildAncestryScope
    ):
        raise ValueError("split_preview children must be SplitChildAncestryScope.")
    if left.segment_id == right.segment_id:
        raise ValueError("Split children must have distinct segment UUIDs.")

    b_slice = split_preview.first_step.target_slice
    if (
        left.slice.start_index != b_slice.start_index
        or left.slice.end_index_exclusive != right.slice.start_index
        or right.slice.end_index_exclusive != b_slice.end_index_exclusive
    ):
        raise ValueError(
            "Split child slices must form a contiguous partition of intermediate_slice."
        )

    a_slice = split_preview.first_step.source_slice
    if (
        left.ancestor_slice.start_index != a_slice.start_index
        or left.ancestor_slice.end_index_exclusive != right.ancestor_slice.start_index
        or right.ancestor_slice.end_index_exclusive != a_slice.end_index_exclusive
    ):
        raise ValueError(
            "Split child ancestor slices must form a contiguous partition of "
            "source_slice."
        )

    if not isinstance(split_preview.source_ancestry_ids, frozenset) or not all(
        isinstance(uid, UUID) for uid in split_preview.source_ancestry_ids
    ):
        raise ValueError(
            "split_preview.source_ancestry_ids must be a frozenset of UUIDs."
        )
    if split_preview.first_step.source_segment_id not in (
        split_preview.source_ancestry_ids
    ):
        raise ValueError(
            "split_preview.source_ancestry_ids must include the source segment UUID."
        )
    if not left.owned_occurrence_ids.isdisjoint(right.owned_occurrence_ids):
        raise ValueError("Split children must have disjoint owned occurrence IDs.")


def preview_child_scoped_restoration(
    split_preview: DormantAncestrySplitPreview,
    *,
    selected_child: SplitChildSide,
    target_segment_id: UUID,
    target_rule: RecurrenceRule,
    target_slice: SegmentSlice,
) -> ChildScopedRestorationPreview:
    _validate_split_preview(split_preview)

    if not isinstance(selected_child, str):
        raise ValueError("selected_child must be 'left' or 'right'.")
    try:
        resolved_child = SplitChildSide(selected_child)
    except ValueError as exc:
        raise ValueError("selected_child must be 'left' or 'right'.") from exc

    if not isinstance(target_segment_id, UUID):
        raise ValueError("target_segment_id must be a UUID.")
    if target_segment_id in _used_descriptor_ids(split_preview):
        raise ValueError(
            "target_segment_id cannot reuse a source, ancestor, intermediate, "
            "or split-child segment UUID."
        )
    if not isinstance(target_rule, RecurrenceRule):
        raise ValueError("target_rule must be a RecurrenceRule.")
    if not isinstance(target_slice, SegmentSlice):
        raise ValueError("target_slice must be a SegmentSlice.")
    if target_rule.nominal_date_at(target_slice.end_index_exclusive - 1) is None:
        raise ValueError("target_slice exceeds target_rule bounds.")

    if resolved_child == SplitChildSide.LEFT:
        selected_scope = split_preview.left
        sibling_scope = split_preview.right
    else:
        selected_scope = split_preview.right
        sibling_scope = split_preview.left

    selected_live_by_date: dict[date, ChildLiveSlot] = {}
    last_live_index: int | None = None
    for live_slot in selected_scope.live_slots:
        if live_slot.slot_index not in selected_scope.slice:
            raise ValueError("Child live slot index lies outside selected child slice.")
        if last_live_index is not None and live_slot.slot_index <= last_live_index:
            raise ValueError("Child live slots must be in strictly increasing order.")
        last_live_index = live_slot.slot_index
        if (
            live_slot.ancestor_source_index is not None
            and live_slot.ancestor_source_index not in selected_scope.ancestor_slice
        ):
            raise ValueError(
                "Child live slot ancestor index lies outside selected child ancestry."
            )
        if live_slot.nominal_date in selected_live_by_date:
            raise ValueError("Duplicate nominal date in selected child live slots.")
        selected_live_by_date[live_slot.nominal_date] = live_slot

    if len(selected_live_by_date) != len(selected_scope.slice):
        raise ValueError("Selected child live slots must cover the complete child.")

    selected_dormant_by_date: dict[date, DormantAncestrySlot] = {}
    last_dormant_a_index: int | None = None
    for dormant_slot in selected_scope.dormant_slots:
        if dormant_slot.ancestor_source_index not in selected_scope.ancestor_slice:
            raise ValueError(
                "Child dormant slot index lies outside selected child ancestry."
            )
        if (
            last_dormant_a_index is not None
            and dormant_slot.ancestor_source_index <= last_dormant_a_index
        ):
            raise ValueError(
                "Child dormant slots must be in strictly increasing ancestor order."
            )
        last_dormant_a_index = dormant_slot.ancestor_source_index
        if dormant_slot.nominal_date in selected_live_by_date:
            raise ValueError(
                "Dormant slot nominal date collides with a live slot in selected child."
            )
        if dormant_slot.nominal_date in selected_dormant_by_date:
            raise ValueError("Duplicate nominal date in selected child dormant slots.")
        selected_dormant_by_date[dormant_slot.nominal_date] = dormant_slot

    sibling_owned_ids = sibling_scope.owned_occurrence_ids

    target_slots: list[ChildRestorationTargetSlot] = []
    matched_child_indices: set[int] = set()
    last_matched_child_index: int | None = None
    matched_ancestor_indices: set[int] = set()
    last_matched_ancestor_index: int | None = None
    seen_target_occurrence_ids: set[UUID] = set()

    for target_index in range(
        target_slice.start_index, target_slice.end_index_exclusive
    ):
        nominal_date = target_rule.nominal_date_at(target_index)
        if nominal_date is None:
            raise ValueError("No nominal date exists at target_index.")

        direct_live_slot = selected_live_by_date.get(nominal_date)
        if direct_live_slot is not None:
            c_idx = direct_live_slot.slot_index
            if c_idx in matched_child_indices:
                raise ValueError("Duplicate child match violates one-to-one mapping.")
            if (
                last_matched_child_index is not None
                and c_idx <= last_matched_child_index
            ):
                raise ValueError(
                    "Survivor ordering conflict detected for direct child matches."
                )
            matched_child_indices.add(c_idx)
            last_matched_child_index = c_idx

            if direct_live_slot.ancestor_source_index is not None:
                a_idx = direct_live_slot.ancestor_source_index
                if a_idx in matched_ancestor_indices:
                    raise ValueError(
                        "Duplicate ancestor match violates one-to-one mapping."
                    )
                if (
                    last_matched_ancestor_index is not None
                    and a_idx <= last_matched_ancestor_index
                ):
                    raise ValueError(
                        "Survivor ordering conflict detected across child ancestry."
                    )
                matched_ancestor_indices.add(a_idx)
                last_matched_ancestor_index = a_idx

            slot = ChildRestorationTargetSlot(
                target_index=target_index,
                nominal_date=nominal_date,
                occurrence_id=direct_live_slot.occurrence_id,
                origin_segment_id=direct_live_slot.origin_segment_id,
                origin_nominal_date=direct_live_slot.origin_nominal_date,
                origin_coordinate=direct_live_slot.origin_coordinate,
                resolution=MappingResolutionKind.DIRECT,
                child_slot_index=c_idx,
                ancestor_source_index=direct_live_slot.ancestor_source_index,
            )
        elif nominal_date in selected_dormant_by_date:
            dormant_slot = selected_dormant_by_date[nominal_date]
            a_idx = dormant_slot.ancestor_source_index
            if a_idx in matched_ancestor_indices:
                raise ValueError(
                    "Duplicate ancestor match violates one-to-one mapping."
                )
            if (
                last_matched_ancestor_index is not None
                and a_idx <= last_matched_ancestor_index
            ):
                raise ValueError(
                    "Survivor ordering conflict detected across child ancestry."
                )
            matched_ancestor_indices.add(a_idx)
            last_matched_ancestor_index = a_idx

            slot = ChildRestorationTargetSlot(
                target_index=target_index,
                nominal_date=nominal_date,
                occurrence_id=dormant_slot.occurrence_id,
                origin_segment_id=dormant_slot.origin_segment_id,
                origin_nominal_date=dormant_slot.origin_nominal_date,
                origin_coordinate=dormant_slot.origin_coordinate,
                resolution=MappingResolutionKind.DORMANT,
                child_slot_index=None,
                ancestor_source_index=a_idx,
            )
        else:
            occurrence_id = derive_occurrence_identity(target_segment_id, nominal_date)
            origin_coordinate = OccurrenceCoordinate(target_segment_id, target_index)
            slot = ChildRestorationTargetSlot(
                target_index=target_index,
                nominal_date=nominal_date,
                occurrence_id=occurrence_id,
                origin_segment_id=target_segment_id,
                origin_nominal_date=nominal_date,
                origin_coordinate=origin_coordinate,
                resolution=MappingResolutionKind.NEW,
                child_slot_index=None,
                ancestor_source_index=None,
            )

        if slot.occurrence_id in seen_target_occurrence_ids:
            raise ValueError("Duplicate occurrence identity in target mapping.")
        if slot.occurrence_id in sibling_owned_ids:
            raise ValueError("Sibling ancestry leakage detected in target mapping.")
        seen_target_occurrence_ids.add(slot.occurrence_id)
        target_slots.append(slot)

    removed_child_slots: list[RemovedChildLiveSlot] = []
    for live_slot in selected_scope.live_slots:
        if live_slot.slot_index in matched_child_indices:
            continue
        removed_child_slots.append(
            RemovedChildLiveSlot(
                child_slot_index=live_slot.slot_index,
                nominal_date=live_slot.nominal_date,
                occurrence_id=live_slot.occurrence_id,
                origin_segment_id=live_slot.origin_segment_id,
                origin_nominal_date=live_slot.origin_nominal_date,
                origin_coordinate=live_slot.origin_coordinate,
                ancestor_source_index=live_slot.ancestor_source_index,
            )
        )

    return ChildScopedRestorationPreview(
        split_preview=split_preview,
        selected_child=resolved_child,
        selected_scope=selected_scope,
        sibling_scope=sibling_scope,
        target_segment_id=target_segment_id,
        target_rule=target_rule,
        target_slice=target_slice,
        target_slots=tuple(target_slots),
        removed_child_slots=tuple(removed_child_slots),
    )
