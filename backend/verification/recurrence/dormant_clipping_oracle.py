from dataclasses import dataclass
from datetime import date
from uuid import UUID

from verification.recurrence.segment_oracle import (
    OccurrenceCoordinate,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
    split_segment,
)
from verification.recurrence.structural_mapping_oracle import (
    StructuralMappingPreview,
    preview_structural_date_mapping,
)


@dataclass(frozen=True, slots=True)
class ChildLiveSlot:
    slot_index: int
    nominal_date: date
    occurrence_id: UUID
    origin_segment_id: UUID
    origin_nominal_date: date
    origin_coordinate: OccurrenceCoordinate
    ancestor_source_index: int | None

    @property
    def is_from_ancestor(self) -> bool:
        return self.ancestor_source_index is not None

    @property
    def is_introduced_in_intermediate(self) -> bool:
        return self.ancestor_source_index is None


@dataclass(frozen=True, slots=True)
class DormantAncestrySlot:
    ancestor_source_index: int
    nominal_date: date
    occurrence_id: UUID
    origin_segment_id: UUID
    origin_nominal_date: date
    origin_coordinate: OccurrenceCoordinate


@dataclass(frozen=True, slots=True)
class SplitChildAncestryScope:
    segment: RecurrenceSegment
    ancestor_slice: SegmentSlice
    live_slots: tuple[ChildLiveSlot, ...]
    dormant_slots: tuple[DormantAncestrySlot, ...]

    @property
    def segment_id(self) -> UUID:
        return self.segment.segment_id

    @property
    def slice(self) -> SegmentSlice:
        return self.segment.slice

    @property
    def ancestor_born_live_slots(self) -> tuple[ChildLiveSlot, ...]:
        return tuple(slot for slot in self.live_slots if slot.is_from_ancestor)

    @property
    def intermediate_born_live_slots(self) -> tuple[ChildLiveSlot, ...]:
        return tuple(
            slot for slot in self.live_slots if slot.is_introduced_in_intermediate
        )

    @property
    def live_occurrence_ids(self) -> frozenset[UUID]:
        return frozenset(slot.occurrence_id for slot in self.live_slots)

    @property
    def dormant_occurrence_ids(self) -> frozenset[UUID]:
        return frozenset(slot.occurrence_id for slot in self.dormant_slots)

    @property
    def owned_occurrence_ids(self) -> frozenset[UUID]:
        return self.live_occurrence_ids | self.dormant_occurrence_ids

    def owns_ancestor_index(self, ancestor_source_index: int) -> bool:
        return ancestor_source_index in self.ancestor_slice

    def dormant_slot_for_date(self, nominal_date: date) -> DormantAncestrySlot | None:
        for slot in self.dormant_slots:
            if slot.nominal_date == nominal_date:
                return slot
        return None


@dataclass(frozen=True, slots=True)
class DormantAncestrySplitPreview:
    first_step: StructuralMappingPreview
    intermediate_segment: RecurrenceSegment
    intermediate_split_index: int
    ancestor_split_index: int
    left: SplitChildAncestryScope
    right: SplitChildAncestryScope
    source_ancestry_ids: frozenset[UUID] = frozenset()

    @property
    def children(
        self,
    ) -> tuple[SplitChildAncestryScope, SplitChildAncestryScope]:
        return (self.left, self.right)


def _segment_ancestry_ids(segment: RecurrenceSegment) -> set[UUID]:
    ids: set[UUID] = set()
    current: RecurrenceSegment | None = segment
    while current is not None:
        ids.add(current.segment_id)
        current = current.source.source_segment if current.source is not None else None
    return ids


def _validate_non_bool_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    return value


def preview_split_dormant_ancestry(
    source_segment: RecurrenceSegment,
    *,
    intermediate_segment_id: UUID,
    intermediate_rule: RecurrenceRule,
    intermediate_slice: SegmentSlice,
    intermediate_split_index: int,
    left_segment_id: UUID,
    right_segment_id: UUID,
    ancestor_split_index: int | None = None,
    source_slice: SegmentSlice | None = None,
) -> DormantAncestrySplitPreview:
    first_step = preview_structural_date_mapping(
        source_segment,
        target_segment_id=intermediate_segment_id,
        target_rule=intermediate_rule,
        target_slice=intermediate_slice,
        source_slice=source_slice,
    )

    resolved_b_split = _validate_non_bool_int(
        intermediate_split_index, "intermediate_split_index"
    )
    if (
        resolved_b_split <= intermediate_slice.start_index
        or resolved_b_split >= intermediate_slice.end_index_exclusive
    ):
        raise ValueError(
            "intermediate_split_index must split intermediate_slice into two "
            "nonempty, contiguous slices."
        )

    if not isinstance(left_segment_id, UUID):
        raise ValueError("left_segment_id must be a UUID.")
    if not isinstance(right_segment_id, UUID):
        raise ValueError("right_segment_id must be a UUID.")

    source_ancestry_ids = frozenset(_segment_ancestry_ids(source_segment))
    used_descriptor_ids = source_ancestry_ids | {intermediate_segment_id}
    if left_segment_id in used_descriptor_ids:
        raise ValueError(
            "left_segment_id cannot reuse a source, ancestor, or intermediate "
            "segment UUID."
        )
    if right_segment_id in used_descriptor_ids:
        raise ValueError(
            "right_segment_id cannot reuse a source, ancestor, or intermediate "
            "segment UUID."
        )
    if left_segment_id == right_segment_id:
        raise ValueError("left_segment_id and right_segment_id must be distinct.")

    if ancestor_split_index is None:
        raise ValueError(
            "Explicit ancestor_split_index is required to establish dormant "
            "ancestry ownership."
        )
    resolved_a_split = _validate_non_bool_int(
        ancestor_split_index, "ancestor_split_index"
    )

    a_lo = first_step.source_slice.start_index
    a_hi = first_step.source_slice.end_index_exclusive
    if resolved_a_split <= a_lo or resolved_a_split >= a_hi:
        raise ValueError(
            "ancestor_split_index must split source_slice into two nonempty, "
            "contiguous ancestry windows."
        )

    left_ancestor_slice = SegmentSlice(a_lo, resolved_a_split)
    right_ancestor_slice = SegmentSlice(resolved_a_split, a_hi)

    intermediate_segment = RecurrenceSegment(
        segment_id=intermediate_segment_id,
        rule=intermediate_rule,
        slice=intermediate_slice,
    )
    split_result = split_segment(
        intermediate_segment,
        resolved_b_split,
        earlier_segment_id=left_segment_id,
        later_segment_id=right_segment_id,
    )
    if split_result.earlier is None:
        raise ValueError("Split must produce two nonempty child segments.")

    left_live_slots: list[ChildLiveSlot] = []
    right_live_slots: list[ChildLiveSlot] = []
    for b_slot in first_step.target_slots:
        live_slot = ChildLiveSlot(
            slot_index=b_slot.target_index,
            nominal_date=b_slot.nominal_date,
            occurrence_id=b_slot.occurrence_id,
            origin_segment_id=b_slot.origin_segment_id,
            origin_nominal_date=b_slot.origin_nominal_date,
            origin_coordinate=b_slot.origin_coordinate,
            ancestor_source_index=b_slot.source_index,
        )
        if b_slot.target_index < resolved_b_split:
            if (
                live_slot.ancestor_source_index is not None
                and live_slot.ancestor_source_index not in left_ancestor_slice
            ):
                raise ValueError(
                    "Contradictory ancestor_split_index: left child contains "
                    "surviving A-born occurrence outside left ancestry scope."
                )
            left_live_slots.append(live_slot)
        else:
            if (
                live_slot.ancestor_source_index is not None
                and live_slot.ancestor_source_index not in right_ancestor_slice
            ):
                raise ValueError(
                    "Contradictory ancestor_split_index: right child contains "
                    "surviving A-born occurrence outside right ancestry scope."
                )
            right_live_slots.append(live_slot)

    left_dormant_slots: list[DormantAncestrySlot] = []
    right_dormant_slots: list[DormantAncestrySlot] = []
    for removed_a in first_step.removed_source_slots:
        a_index = removed_a.source_index
        dormant_slot = DormantAncestrySlot(
            ancestor_source_index=a_index,
            nominal_date=removed_a.nominal_date,
            occurrence_id=removed_a.occurrence_id,
            origin_segment_id=removed_a.origin_coordinate.segment_id,
            origin_nominal_date=removed_a.nominal_date,
            origin_coordinate=removed_a.origin_coordinate,
        )
        if a_index in left_ancestor_slice:
            left_dormant_slots.append(dormant_slot)
        elif a_index in right_ancestor_slice:
            right_dormant_slots.append(dormant_slot)
        else:
            raise ValueError(
                "Dormant ancestor slot lies outside the partitioned source_slice."
            )

    left_scope = SplitChildAncestryScope(
        segment=split_result.earlier,
        ancestor_slice=left_ancestor_slice,
        live_slots=tuple(left_live_slots),
        dormant_slots=tuple(left_dormant_slots),
    )
    right_scope = SplitChildAncestryScope(
        segment=split_result.later,
        ancestor_slice=right_ancestor_slice,
        live_slots=tuple(right_live_slots),
        dormant_slots=tuple(right_dormant_slots),
    )

    if not left_scope.owned_occurrence_ids.isdisjoint(right_scope.owned_occurrence_ids):
        raise ValueError("Duplicate occurrence identity across split children.")

    return DormantAncestrySplitPreview(
        first_step=first_step,
        intermediate_segment=intermediate_segment,
        intermediate_split_index=resolved_b_split,
        ancestor_split_index=resolved_a_split,
        left=left_scope,
        right=right_scope,
        source_ancestry_ids=source_ancestry_ids,
    )
