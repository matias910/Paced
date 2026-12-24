from dataclasses import dataclass
from datetime import date
from uuid import UUID

from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.rank_select_oracle import (
    index_for_exact_date,
    monthly_index_for_exact_date,
    weekly_index_for_exact_date,
    yearly_index_for_exact_date,
)
from verification.recurrence.segment_oracle import (
    Frequency,
    OccurrenceCoordinate,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
    map_copied_coordinate,
    resolve_occurrence_identity,
    segment_nominal_date_at,
)


@dataclass(frozen=True, slots=True)
class MappedTargetSlot:
    target_index: int
    nominal_date: date
    occurrence_id: UUID
    origin_segment_id: UUID
    origin_nominal_date: date
    source_index: int | None
    origin_coordinate: OccurrenceCoordinate
    is_explicit_anchor: bool = False

    @property
    def is_preserved(self) -> bool:
        return self.source_index is not None


@dataclass(frozen=True, slots=True)
class RemovedSourceSlot:
    source_index: int
    nominal_date: date
    occurrence_id: UUID
    origin_coordinate: OccurrenceCoordinate


@dataclass(frozen=True, slots=True)
class StructuralMappingPreview:
    source_segment_id: UUID
    source_slice: SegmentSlice
    target_segment_id: UUID
    target_rule: RecurrenceRule
    target_slice: SegmentSlice
    target_slots: tuple[MappedTargetSlot, ...]
    removed_source_slots: tuple[RemovedSourceSlot, ...]
    explicit_anchor_source_index: int | None = None

    @property
    def preserved_slots(self) -> tuple[MappedTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if slot.is_preserved)

    @property
    def new_slots(self) -> tuple[MappedTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if not slot.is_preserved)


def _rule_index_for_exact_date(rule: RecurrenceRule, target_date: date) -> int | None:
    if rule.frequency == Frequency.DAILY:
        return index_for_exact_date(
            rule.start_date,
            rule.interval,
            target_date,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    if rule.frequency == Frequency.WEEKLY:
        return weekly_index_for_exact_date(
            rule.start_date,
            rule.interval,
            target_date,
            weekdays=rule.weekdays,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    if rule.frequency == Frequency.MONTHLY:
        return monthly_index_for_exact_date(
            rule.start_date,
            rule.interval,
            target_date,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    return yearly_index_for_exact_date(
        rule.start_date,
        rule.interval,
        target_date,
        end_date=rule.end_date,
        max_occurrences=rule.max_occurrences,
    )


def _source_ancestry_ids(segment: RecurrenceSegment) -> set[UUID]:
    ids: set[UUID] = set()
    current: RecurrenceSegment | None = segment
    while current is not None:
        ids.add(current.segment_id)
        current = current.source.source_segment if current.source is not None else None
    return ids


def preview_structural_date_mapping(
    source_segment: RecurrenceSegment,
    *,
    target_segment_id: UUID,
    target_rule: RecurrenceRule,
    target_slice: SegmentSlice,
    source_slice: SegmentSlice | None = None,
    explicit_anchor_source_index: int | None = None,
) -> StructuralMappingPreview:
    if not isinstance(source_segment, RecurrenceSegment):
        raise ValueError("source_segment must be a RecurrenceSegment.")
    if not isinstance(target_segment_id, UUID):
        raise ValueError("target_segment_id must be a UUID.")
    if target_segment_id in _source_ancestry_ids(source_segment):
        raise ValueError(
            "target_segment_id cannot reuse a source or ancestor segment UUID."
        )
    if not isinstance(target_rule, RecurrenceRule):
        raise ValueError("target_rule must be a RecurrenceRule.")
    if not isinstance(target_slice, SegmentSlice):
        raise ValueError("target_slice must be a SegmentSlice.")
    if target_rule.nominal_date_at(target_slice.end_index_exclusive - 1) is None:
        raise ValueError("target_slice exceeds target_rule bounds.")

    if source_slice is None:
        selected_source_slice = source_segment.slice
    else:
        if not isinstance(source_slice, SegmentSlice):
            raise ValueError("source_slice must be a SegmentSlice.")
        if (
            source_slice.start_index < source_segment.slice.start_index
            or source_slice.end_index_exclusive
            > source_segment.slice.end_index_exclusive
        ):
            raise ValueError("source_slice must be contained within source_segment.")
        selected_source_slice = source_slice

    reserved_anchor_index: int | None = None
    if explicit_anchor_source_index is not None:
        if isinstance(explicit_anchor_source_index, bool) or not isinstance(
            explicit_anchor_source_index, int
        ):
            raise ValueError("explicit_anchor_source_index must be an integer.")
        if explicit_anchor_source_index not in selected_source_slice:
            raise ValueError(
                "explicit_anchor_source_index must lie within source_slice."
            )
        reserved_anchor_index = explicit_anchor_source_index

    target_slots: list[MappedTargetSlot] = []
    matched_source_indices: set[int] = set()
    seen_occurrence_ids: set[UUID] = set()
    last_matched_source_index: int | None = None

    for target_index in range(
        target_slice.start_index, target_slice.end_index_exclusive
    ):
        nominal_date = target_rule.nominal_date_at(target_index)
        if nominal_date is None:
            raise ValueError("No nominal date exists at target_index.")

        matched_index = _rule_index_for_exact_date(source_segment.rule, nominal_date)
        in_scope_exact_match = (
            matched_index
            if matched_index is not None and matched_index in selected_source_slice
            else None
        )

        if (
            reserved_anchor_index is not None
            and target_index == target_slice.start_index
        ):
            if (
                in_scope_exact_match is not None
                and in_scope_exact_match != reserved_anchor_index
            ):
                raise ValueError(
                    "Explicit anchor target date collides with another source "
                    "occurrence."
                )

            last_matched_source_index = reserved_anchor_index
            matched_source_indices.add(reserved_anchor_index)

            origin_coordinate = map_copied_coordinate(
                source_segment, reserved_anchor_index
            )
            origin_nominal_date = segment_nominal_date_at(
                source_segment, reserved_anchor_index
            )
            occurrence_id = resolve_occurrence_identity(
                source_segment, reserved_anchor_index
            )
            slot = MappedTargetSlot(
                target_index=target_index,
                nominal_date=nominal_date,
                occurrence_id=occurrence_id,
                origin_segment_id=origin_coordinate.segment_id,
                origin_nominal_date=origin_nominal_date,
                source_index=reserved_anchor_index,
                origin_coordinate=origin_coordinate,
                is_explicit_anchor=True,
            )
        elif (
            in_scope_exact_match is not None
            and in_scope_exact_match != reserved_anchor_index
        ):
            if in_scope_exact_match in matched_source_indices:
                raise ValueError("Duplicate source match violates one-to-one mapping.")
            if (
                last_matched_source_index is not None
                and in_scope_exact_match <= last_matched_source_index
            ):
                raise ValueError("Survivor ordering conflict detected.")

            last_matched_source_index = in_scope_exact_match
            matched_source_indices.add(in_scope_exact_match)

            origin_coordinate = map_copied_coordinate(
                source_segment, in_scope_exact_match
            )
            occurrence_id = resolve_occurrence_identity(
                source_segment, in_scope_exact_match
            )
            slot = MappedTargetSlot(
                target_index=target_index,
                nominal_date=nominal_date,
                occurrence_id=occurrence_id,
                origin_segment_id=origin_coordinate.segment_id,
                origin_nominal_date=nominal_date,
                source_index=in_scope_exact_match,
                origin_coordinate=origin_coordinate,
                is_explicit_anchor=False,
            )
        else:
            occurrence_id = derive_occurrence_identity(target_segment_id, nominal_date)
            origin_coordinate = OccurrenceCoordinate(target_segment_id, target_index)
            slot = MappedTargetSlot(
                target_index=target_index,
                nominal_date=nominal_date,
                occurrence_id=occurrence_id,
                origin_segment_id=target_segment_id,
                origin_nominal_date=nominal_date,
                source_index=None,
                origin_coordinate=origin_coordinate,
                is_explicit_anchor=False,
            )

        if occurrence_id in seen_occurrence_ids:
            raise ValueError("Duplicate occurrence identity in target mapping.")
        seen_occurrence_ids.add(occurrence_id)
        target_slots.append(slot)

    removed_source_slots: list[RemovedSourceSlot] = []
    for source_index in range(
        selected_source_slice.start_index, selected_source_slice.end_index_exclusive
    ):
        if source_index in matched_source_indices:
            continue
        source_date = segment_nominal_date_at(source_segment, source_index)
        origin_coordinate = map_copied_coordinate(source_segment, source_index)
        occurrence_id = resolve_occurrence_identity(source_segment, source_index)
        removed_source_slots.append(
            RemovedSourceSlot(
                source_index=source_index,
                nominal_date=source_date,
                occurrence_id=occurrence_id,
                origin_coordinate=origin_coordinate,
            )
        )

    return StructuralMappingPreview(
        source_segment_id=source_segment.segment_id,
        source_slice=selected_source_slice,
        target_segment_id=target_segment_id,
        target_rule=target_rule,
        target_slice=target_slice,
        target_slots=tuple(target_slots),
        removed_source_slots=tuple(removed_source_slots),
        explicit_anchor_source_index=reserved_anchor_index,
    )
