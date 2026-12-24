from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from uuid import UUID

from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.segment_oracle import (
    OccurrenceCoordinate,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
)
from verification.recurrence.structural_mapping_oracle import (
    MappedTargetSlot,
    RemovedSourceSlot,
    StructuralMappingPreview,
    preview_structural_date_mapping,
)


class MappingResolutionKind(StrEnum):
    DIRECT = "direct"
    DORMANT = "dormant"
    NEW = "new"


@dataclass(frozen=True, slots=True)
class DormantAncestryTargetSlot:
    target_index: int
    nominal_date: date
    occurrence_id: UUID
    origin_segment_id: UUID
    origin_nominal_date: date
    origin_coordinate: OccurrenceCoordinate
    resolution: MappingResolutionKind
    intermediate_index: int | None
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
class RemovedIntermediateSlot:
    intermediate_index: int
    nominal_date: date
    occurrence_id: UUID
    origin_segment_id: UUID
    origin_nominal_date: date
    origin_coordinate: OccurrenceCoordinate
    ancestor_source_index: int | None


@dataclass(frozen=True, slots=True)
class TwoStepStructuralMappingPreview:
    first_step: StructuralMappingPreview
    intermediate_source_slice: SegmentSlice
    target_segment_id: UUID
    target_rule: RecurrenceRule
    target_slice: SegmentSlice
    target_slots: tuple[DormantAncestryTargetSlot, ...]
    removed_intermediate_slots: tuple[RemovedIntermediateSlot, ...]

    @property
    def direct_slots(self) -> tuple[DormantAncestryTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if slot.is_direct)

    @property
    def dormant_restored_slots(self) -> tuple[DormantAncestryTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if slot.is_dormant_restored)

    @property
    def preserved_slots(self) -> tuple[DormantAncestryTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if slot.is_preserved)

    @property
    def new_slots(self) -> tuple[DormantAncestryTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if slot.is_new)


def _segment_ancestry_ids(segment: RecurrenceSegment) -> set[UUID]:
    ids: set[UUID] = set()
    current: RecurrenceSegment | None = segment
    while current is not None:
        ids.add(current.segment_id)
        current = current.source.source_segment if current.source is not None else None
    return ids


def preview_two_step_structural_mapping(
    source_segment: RecurrenceSegment,
    *,
    intermediate_segment_id: UUID,
    intermediate_rule: RecurrenceRule,
    intermediate_slice: SegmentSlice,
    target_segment_id: UUID,
    target_rule: RecurrenceRule,
    target_slice: SegmentSlice,
    source_slice: SegmentSlice | None = None,
    intermediate_source_slice: SegmentSlice | None = None,
) -> TwoStepStructuralMappingPreview:
    first_step = preview_structural_date_mapping(
        source_segment,
        target_segment_id=intermediate_segment_id,
        target_rule=intermediate_rule,
        target_slice=intermediate_slice,
        source_slice=source_slice,
    )

    if not isinstance(target_segment_id, UUID):
        raise ValueError("target_segment_id must be a UUID.")
    used_descriptor_ids = _segment_ancestry_ids(source_segment) | {
        intermediate_segment_id
    }
    if target_segment_id in used_descriptor_ids:
        raise ValueError(
            "target_segment_id cannot reuse a source, ancestor, or intermediate "
            "segment UUID."
        )
    if not isinstance(target_rule, RecurrenceRule):
        raise ValueError("target_rule must be a RecurrenceRule.")
    if not isinstance(target_slice, SegmentSlice):
        raise ValueError("target_slice must be a SegmentSlice.")
    if target_rule.nominal_date_at(target_slice.end_index_exclusive - 1) is None:
        raise ValueError("target_slice exceeds target_rule bounds.")

    if intermediate_source_slice is None:
        selected_intermediate_slice = intermediate_slice
    else:
        if not isinstance(intermediate_source_slice, SegmentSlice):
            raise ValueError("intermediate_source_slice must be a SegmentSlice.")
        if (
            intermediate_source_slice.start_index < intermediate_slice.start_index
            or intermediate_source_slice.end_index_exclusive
            > intermediate_slice.end_index_exclusive
        ):
            raise ValueError(
                "intermediate_source_slice must be contained within intermediate_slice."
            )
        if intermediate_source_slice != intermediate_slice:
            raise ValueError(
                "Partial intermediate_source_slice is not supported; the second "
                "structural edit must cover the entire intermediate_slice."
            )
        selected_intermediate_slice = intermediate_source_slice

    intermediate_slots_by_index: dict[int, MappedTargetSlot] = {
        slot.target_index: slot for slot in first_step.target_slots
    }
    in_scope_intermediate_by_date: dict[date, MappedTargetSlot] = {}
    for b_index in range(
        selected_intermediate_slice.start_index,
        selected_intermediate_slice.end_index_exclusive,
    ):
        b_slot = intermediate_slots_by_index[b_index]
        if b_slot.nominal_date in in_scope_intermediate_by_date:
            raise ValueError("Duplicate nominal date in intermediate segment slice.")
        in_scope_intermediate_by_date[b_slot.nominal_date] = b_slot

    dormant_by_date: dict[date, RemovedSourceSlot] = {}
    for removed_a in first_step.removed_source_slots:
        if removed_a.nominal_date in dormant_by_date:
            raise ValueError("Duplicate dormant ancestor nominal date.")
        dormant_by_date[removed_a.nominal_date] = removed_a

    target_slots: list[DormantAncestryTargetSlot] = []
    matched_b_indices: set[int] = set()
    last_matched_b_index: int | None = None
    matched_ancestor_indices: set[int] = set()
    last_matched_ancestor_index: int | None = None
    seen_target_occurrence_ids: set[UUID] = set()

    for target_index in range(
        target_slice.start_index, target_slice.end_index_exclusive
    ):
        nominal_date = target_rule.nominal_date_at(target_index)
        if nominal_date is None:
            raise ValueError("No nominal date exists at target_index.")

        direct_b_slot = in_scope_intermediate_by_date.get(nominal_date)
        if direct_b_slot is not None:
            b_index = direct_b_slot.target_index
            if b_index in matched_b_indices:
                raise ValueError(
                    "Duplicate intermediate match violates one-to-one mapping."
                )
            if last_matched_b_index is not None and b_index <= last_matched_b_index:
                raise ValueError(
                    "Survivor ordering conflict detected for intermediate matches."
                )
            matched_b_indices.add(b_index)
            last_matched_b_index = b_index

            if direct_b_slot.source_index is not None:
                if direct_b_slot.source_index in matched_ancestor_indices:
                    raise ValueError(
                        "Duplicate ancestor match violates one-to-one mapping."
                    )
                if (
                    last_matched_ancestor_index is not None
                    and direct_b_slot.source_index <= last_matched_ancestor_index
                ):
                    raise ValueError(
                        "Survivor ordering conflict detected across ancestor lineage."
                    )
                matched_ancestor_indices.add(direct_b_slot.source_index)
                last_matched_ancestor_index = direct_b_slot.source_index

            slot = DormantAncestryTargetSlot(
                target_index=target_index,
                nominal_date=nominal_date,
                occurrence_id=direct_b_slot.occurrence_id,
                origin_segment_id=direct_b_slot.origin_segment_id,
                origin_nominal_date=direct_b_slot.origin_nominal_date,
                origin_coordinate=direct_b_slot.origin_coordinate,
                resolution=MappingResolutionKind.DIRECT,
                intermediate_index=b_index,
                ancestor_source_index=direct_b_slot.source_index,
            )
        elif nominal_date in dormant_by_date:
            dormant_slot = dormant_by_date[nominal_date]
            if dormant_slot.source_index in matched_ancestor_indices:
                raise ValueError(
                    "Duplicate ancestor match violates one-to-one mapping."
                )
            if (
                last_matched_ancestor_index is not None
                and dormant_slot.source_index <= last_matched_ancestor_index
            ):
                raise ValueError(
                    "Survivor ordering conflict detected across ancestor lineage."
                )
            matched_ancestor_indices.add(dormant_slot.source_index)
            last_matched_ancestor_index = dormant_slot.source_index

            slot = DormantAncestryTargetSlot(
                target_index=target_index,
                nominal_date=nominal_date,
                occurrence_id=dormant_slot.occurrence_id,
                origin_segment_id=dormant_slot.origin_coordinate.segment_id,
                origin_nominal_date=dormant_slot.nominal_date,
                origin_coordinate=dormant_slot.origin_coordinate,
                resolution=MappingResolutionKind.DORMANT,
                intermediate_index=None,
                ancestor_source_index=dormant_slot.source_index,
            )
        else:
            occurrence_id = derive_occurrence_identity(target_segment_id, nominal_date)
            origin_coordinate = OccurrenceCoordinate(target_segment_id, target_index)
            slot = DormantAncestryTargetSlot(
                target_index=target_index,
                nominal_date=nominal_date,
                occurrence_id=occurrence_id,
                origin_segment_id=target_segment_id,
                origin_nominal_date=nominal_date,
                origin_coordinate=origin_coordinate,
                resolution=MappingResolutionKind.NEW,
                intermediate_index=None,
                ancestor_source_index=None,
            )

        if slot.occurrence_id in seen_target_occurrence_ids:
            raise ValueError("Duplicate occurrence identity in target mapping.")
        seen_target_occurrence_ids.add(slot.occurrence_id)
        target_slots.append(slot)

    removed_intermediate_slots: list[RemovedIntermediateSlot] = []
    for b_index in range(
        selected_intermediate_slice.start_index,
        selected_intermediate_slice.end_index_exclusive,
    ):
        if b_index in matched_b_indices:
            continue
        b_slot = intermediate_slots_by_index[b_index]
        removed_intermediate_slots.append(
            RemovedIntermediateSlot(
                intermediate_index=b_index,
                nominal_date=b_slot.nominal_date,
                occurrence_id=b_slot.occurrence_id,
                origin_segment_id=b_slot.origin_segment_id,
                origin_nominal_date=b_slot.origin_nominal_date,
                origin_coordinate=b_slot.origin_coordinate,
                ancestor_source_index=b_slot.source_index,
            )
        )

    return TwoStepStructuralMappingPreview(
        first_step=first_step,
        intermediate_source_slice=selected_intermediate_slice,
        target_segment_id=target_segment_id,
        target_rule=target_rule,
        target_slice=target_slice,
        target_slots=tuple(target_slots),
        removed_intermediate_slots=tuple(removed_intermediate_slots),
    )
