from bisect import bisect_right
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from itertools import pairwise
from types import MappingProxyType
from uuid import UUID

from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.rank_select_oracle import (
    monthly_nominal_date_at,
    nominal_date_at,
    weekly_nominal_date_at,
    yearly_nominal_date_at,
)


class Frequency(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    YEARLY = "yearly"


def _validate_non_bool_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    return value


def _validate_uuid(value: object, name: str) -> UUID:
    if not isinstance(value, UUID):
        raise ValueError(f"{name} must be a UUID.")
    return value


@dataclass(frozen=True, slots=True)
class RecurrenceRule:
    frequency: Frequency
    start_date: date
    interval: int = 1
    weekdays: tuple[int, ...] | None = None
    end_date: date | None = None
    max_occurrences: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.frequency, str):
            raise ValueError("frequency must be daily, weekly, monthly, or yearly.")
        try:
            normalized_frequency = Frequency(self.frequency)
        except ValueError as exc:
            raise ValueError(
                "frequency must be daily, weekly, monthly, or yearly."
            ) from exc
        object.__setattr__(self, "frequency", normalized_frequency)

        if normalized_frequency != Frequency.WEEKLY and self.weekdays is not None:
            raise ValueError("weekdays is only supported for weekly recurrence.")

        if normalized_frequency == Frequency.WEEKLY and self.weekdays is not None:
            if isinstance(self.weekdays, (str, bytes)) or not isinstance(
                self.weekdays, Iterable
            ):
                raise ValueError("weekdays must be an iterable of integers 0 to 6.")
            normalized_weekdays = tuple(self.weekdays)
            # Delegate full weekday/rule validation to the weekly rank/select oracle
            weekly_nominal_date_at(
                self.start_date,
                self.interval,
                0,
                weekdays=normalized_weekdays,
                end_date=self.end_date,
                max_occurrences=self.max_occurrences,
            )
            object.__setattr__(
                self, "weekdays", tuple(sorted(set(normalized_weekdays)))
            )
        else:
            # Delegate rule validation to the corresponding rank/select oracle
            self.nominal_date_at(0)

    def nominal_date_at(self, index: int) -> date | None:
        if self.frequency == Frequency.DAILY:
            return nominal_date_at(
                self.start_date,
                self.interval,
                index,
                end_date=self.end_date,
                max_occurrences=self.max_occurrences,
            )
        if self.frequency == Frequency.WEEKLY:
            return weekly_nominal_date_at(
                self.start_date,
                self.interval,
                index,
                weekdays=self.weekdays,
                end_date=self.end_date,
                max_occurrences=self.max_occurrences,
            )
        if self.frequency == Frequency.MONTHLY:
            return monthly_nominal_date_at(
                self.start_date,
                self.interval,
                index,
                end_date=self.end_date,
                max_occurrences=self.max_occurrences,
            )
        return yearly_nominal_date_at(
            self.start_date,
            self.interval,
            index,
            end_date=self.end_date,
            max_occurrences=self.max_occurrences,
        )


@dataclass(frozen=True, slots=True)
class SegmentSlice:
    start_index: int
    end_index_exclusive: int

    def __post_init__(self) -> None:
        start = _validate_non_bool_int(self.start_index, "start_index")
        end = _validate_non_bool_int(self.end_index_exclusive, "end_index_exclusive")
        if start < 0:
            raise ValueError("start_index must be non-negative.")
        if end <= start:
            raise ValueError("end_index_exclusive must be greater than start_index.")

    def __len__(self) -> int:
        return self.end_index_exclusive - self.start_index

    def __contains__(self, index: object) -> bool:
        if isinstance(index, bool) or not isinstance(index, int):
            return False
        return self.start_index <= index < self.end_index_exclusive

    def overlaps(self, other: "SegmentSlice") -> bool:
        if not isinstance(other, SegmentSlice):
            raise ValueError("other must be a SegmentSlice.")
        return (
            self.start_index < other.end_index_exclusive
            and other.start_index < self.end_index_exclusive
        )


@dataclass(frozen=True, slots=True)
class OccurrenceCoordinate:
    segment_id: UUID
    index: int

    def __post_init__(self) -> None:
        _validate_uuid(self.segment_id, "segment_id")
        idx = _validate_non_bool_int(self.index, "index")
        if idx < 0:
            raise ValueError("index must be non-negative.")


@dataclass(frozen=True, slots=True)
class CopySourceEdge:
    source_segment: "RecurrenceSegment"
    source_slice: SegmentSlice

    def __post_init__(self) -> None:
        if not isinstance(self.source_segment, RecurrenceSegment):
            raise ValueError("source_segment must be a RecurrenceSegment.")
        if not isinstance(self.source_slice, SegmentSlice):
            raise ValueError("source_slice must be a SegmentSlice.")
        parent_slice = self.source_segment.slice
        if (
            self.source_slice.start_index < parent_slice.start_index
            or self.source_slice.end_index_exclusive > parent_slice.end_index_exclusive
        ):
            raise ValueError("source_slice must be contained within source_segment.")


@dataclass(frozen=True, slots=True)
class RecurrenceSegment:
    segment_id: UUID
    rule: RecurrenceRule
    slice: SegmentSlice
    source: CopySourceEdge | None = None

    def __post_init__(self) -> None:
        _validate_uuid(self.segment_id, "segment_id")
        if not isinstance(self.rule, RecurrenceRule):
            raise ValueError("rule must be a RecurrenceRule.")
        if not isinstance(self.slice, SegmentSlice):
            raise ValueError("slice must be a SegmentSlice.")
        if self.rule.nominal_date_at(self.slice.end_index_exclusive - 1) is None:
            raise ValueError("Segment slice exceeds recurrence rule bounds.")

        if self.source is not None:
            if not isinstance(self.source, CopySourceEdge):
                raise ValueError("source must be a CopySourceEdge.")
            if self.source.source_slice != self.slice:
                raise ValueError("Copied segment slice must match its source slice.")
            if self.rule != self.source.source_segment.rule:
                raise ValueError(
                    "Copied segment must preserve the source recurrence rule."
                )
            if self.segment_id in _lineage_segment_ids(self.source.source_segment):
                raise ValueError("segment_id cannot reuse an ancestor segment UUID.")


@dataclass(frozen=True, slots=True)
class SegmentSplitResult:
    earlier: RecurrenceSegment | None
    later: RecurrenceSegment

    @property
    def children(self) -> tuple[RecurrenceSegment, ...]:
        if self.earlier is None:
            return (self.later,)
        return (self.earlier, self.later)


def _lineage_segment_ids(segment: RecurrenceSegment) -> set[UUID]:
    ids: set[UUID] = set()
    current: RecurrenceSegment | None = segment
    while current is not None:
        ids.add(current.segment_id)
        current = current.source.source_segment if current.source is not None else None
    return ids


def split_segment(
    source: RecurrenceSegment,
    split_index: int,
    *,
    earlier_segment_id: UUID | None = None,
    later_segment_id: UUID,
) -> SegmentSplitResult:
    if not isinstance(source, RecurrenceSegment):
        raise ValueError("source must be a RecurrenceSegment.")

    resolved_split = _validate_non_bool_int(split_index, "split_index")
    if resolved_split not in source.slice:
        raise ValueError("split_index must lie within the source segment slice.")

    resolved_later_id = _validate_uuid(later_segment_id, "later_segment_id")
    existing_ids = _lineage_segment_ids(source)
    if resolved_later_id in existing_ids:
        raise ValueError("later_segment_id cannot reuse an existing segment UUID.")

    if earlier_segment_id is not None:
        resolved_earlier_id = _validate_uuid(earlier_segment_id, "earlier_segment_id")
        if resolved_earlier_id in existing_ids:
            raise ValueError(
                "earlier_segment_id cannot reuse an existing segment UUID."
            )
        if resolved_earlier_id == resolved_later_id:
            raise ValueError(
                "earlier_segment_id and later_segment_id must be distinct."
            )
    else:
        resolved_earlier_id = None

    lo = source.slice.start_index
    hi = source.slice.end_index_exclusive

    later_slice = SegmentSlice(resolved_split, hi)
    later_segment = RecurrenceSegment(
        segment_id=resolved_later_id,
        rule=source.rule,
        slice=later_slice,
        source=CopySourceEdge(source_segment=source, source_slice=later_slice),
    )

    if resolved_split == lo:
        return SegmentSplitResult(earlier=None, later=later_segment)

    if resolved_earlier_id is None:
        raise ValueError(
            "earlier_segment_id is required when an earlier segment is created."
        )

    earlier_slice = SegmentSlice(lo, resolved_split)
    earlier_segment = RecurrenceSegment(
        segment_id=resolved_earlier_id,
        rule=source.rule,
        slice=earlier_slice,
        source=CopySourceEdge(source_segment=source, source_slice=earlier_slice),
    )
    return SegmentSplitResult(earlier=earlier_segment, later=later_segment)


def map_copied_coordinate(
    segment: RecurrenceSegment,
    index: int,
) -> OccurrenceCoordinate:
    if not isinstance(segment, RecurrenceSegment):
        raise ValueError("segment must be a RecurrenceSegment.")

    resolved_index = _validate_non_bool_int(index, "index")
    if resolved_index not in segment.slice:
        raise ValueError("index must lie within the segment slice.")

    current = segment
    while current.source is not None:
        if resolved_index not in current.source.source_slice:
            raise ValueError("index must lie within the copied source slice.")
        current = current.source.source_segment
        if resolved_index not in current.slice:
            raise ValueError("index must lie within the source segment slice.")

    return OccurrenceCoordinate(segment_id=current.segment_id, index=resolved_index)


def segment_nominal_date_at(
    segment: RecurrenceSegment,
    index: int,
) -> date:
    if not isinstance(segment, RecurrenceSegment):
        raise ValueError("segment must be a RecurrenceSegment.")

    resolved_index = _validate_non_bool_int(index, "index")
    if resolved_index not in segment.slice:
        raise ValueError("index must lie within the segment slice.")

    nominal_date = segment.rule.nominal_date_at(resolved_index)
    if nominal_date is None:
        raise ValueError("No nominal date exists at the requested index.")
    return nominal_date


def resolve_occurrence_identity(
    segment: RecurrenceSegment,
    index: int,
) -> UUID:
    origin = map_copied_coordinate(segment, index)
    nominal_date = segment_nominal_date_at(segment, index)
    return derive_occurrence_identity(origin.segment_id, nominal_date)


@dataclass(frozen=True, slots=True)
class RecurrenceLineage:
    root: RecurrenceSegment
    active_segments: tuple[RecurrenceSegment, ...]
    retired_segments: tuple[RecurrenceSegment, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.root, RecurrenceSegment):
            raise ValueError("root must be a RecurrenceSegment.")
        if self.root.source is not None:
            raise ValueError("root must be an original segment without a source edge.")

        if not isinstance(self.active_segments, tuple) or not self.active_segments:
            raise ValueError(
                "active_segments must be a non-empty tuple of RecurrenceSegment."
            )
        if not isinstance(self.retired_segments, tuple):
            raise ValueError("retired_segments must be a tuple of RecurrenceSegment.")

        retired_by_id: dict[UUID, RecurrenceSegment] = {}
        for seg in self.retired_segments:
            if not isinstance(seg, RecurrenceSegment):
                raise ValueError(
                    "retired_segments must contain RecurrenceSegment instances."
                )
            if seg.segment_id in retired_by_id:
                raise ValueError("Duplicate segment UUID in retired_segments.")
            if seg.rule != self.root.rule:
                raise ValueError("All lineage segments must preserve the root rule.")
            retired_by_id[seg.segment_id] = seg

        registry: dict[UUID, RecurrenceSegment] = dict(retired_by_id)
        for seg in self.active_segments:
            if not isinstance(seg, RecurrenceSegment):
                raise ValueError(
                    "active_segments must contain RecurrenceSegment instances."
                )
            if seg.segment_id in registry:
                raise ValueError(
                    "Duplicate or reused segment UUID across lineage descriptors."
                )
            if seg.rule != self.root.rule:
                raise ValueError("All lineage segments must preserve the root rule.")
            registry[seg.segment_id] = seg

        if (
            self.root.segment_id not in registry
            or registry[self.root.segment_id] != self.root
        ):
            raise ValueError("root descriptor must be registered in the lineage.")

        children_by_parent: dict[UUID, list[RecurrenceSegment]] = {
            seg_id: [] for seg_id in retired_by_id
        }
        for seg in self.active_segments + self.retired_segments:
            if seg.source is None:
                if seg != self.root:
                    raise ValueError(
                        "Only the lineage root may omit a copy source edge."
                    )
                continue

            parent = seg.source.source_segment
            if (
                parent.segment_id not in retired_by_id
                or retired_by_id[parent.segment_id] != parent
            ):
                raise ValueError(
                    "Every copied segment's source must be a retired lineage segment."
                )
            children_by_parent[parent.segment_id].append(seg)

        for parent_id, parent in retired_by_id.items():
            children = children_by_parent[parent_id]
            if len(children) == 1:
                if children[0].slice != parent.slice:
                    raise ValueError(
                        "Single child of a retired segment must preserve the entire "
                        "parent slice."
                    )
            elif len(children) == 2:
                first, second = (
                    (children[0], children[1])
                    if children[0].slice.start_index <= children[1].slice.start_index
                    else (children[1], children[0])
                )
                if (
                    first.slice.start_index != parent.slice.start_index
                    or first.slice.end_index_exclusive != second.slice.start_index
                    or second.slice.end_index_exclusive
                    != parent.slice.end_index_exclusive
                ):
                    raise ValueError(
                        "Two children of a retired segment must form an exact, "
                        "contiguous, non-overlapping partition of the parent slice."
                    )
            else:
                raise ValueError(
                    "Every retired segment must have either one or two immediate "
                    "children."
                )

        if self.active_segments[0].slice.start_index != self.root.slice.start_index:
            raise ValueError(
                "Active segments must start at the root slice start_index."
            )
        for prev_seg, next_seg in pairwise(self.active_segments):
            if prev_seg.slice.end_index_exclusive != next_seg.slice.start_index:
                raise ValueError(
                    "Active segments must be ordered, contiguous, and non-overlapping."
                )
        if (
            self.active_segments[-1].slice.end_index_exclusive
            != self.root.slice.end_index_exclusive
        ):
            raise ValueError(
                "Active segments must cover the complete original root slice."
            )

    @classmethod
    def from_root(cls, root: RecurrenceSegment) -> "RecurrenceLineage":
        return cls(root=root, active_segments=(root,), retired_segments=())

    @property
    def descriptors(self) -> Mapping[UUID, RecurrenceSegment]:
        mapping: dict[UUID, RecurrenceSegment] = {
            seg.segment_id: seg for seg in self.retired_segments
        }
        for seg in self.active_segments:
            mapping[seg.segment_id] = seg
        return MappingProxyType(mapping)

    @property
    def descriptor_ids(self) -> frozenset[UUID]:
        return frozenset(
            seg.segment_id for seg in self.active_segments + self.retired_segments
        )

    def active_segment_for_index(self, index: int) -> RecurrenceSegment:
        resolved_index = _validate_non_bool_int(index, "index")
        if resolved_index not in self.root.slice:
            raise ValueError("index must lie within the lineage root slice.")

        pos = (
            bisect_right(
                self.active_segments,
                resolved_index,
                key=lambda seg: seg.slice.start_index,
            )
            - 1
        )
        return self.active_segments[pos]

    def nominal_date_at(self, index: int) -> date:
        segment = self.active_segment_for_index(index)
        return segment_nominal_date_at(segment, index)

    def origin_coordinate_at(self, index: int) -> OccurrenceCoordinate:
        segment = self.active_segment_for_index(index)
        return map_copied_coordinate(segment, index)

    def occurrence_identity_at(self, index: int) -> UUID:
        segment = self.active_segment_for_index(index)
        return resolve_occurrence_identity(segment, index)

    def split_segment(
        self,
        segment_id: UUID,
        split_index: int,
        *,
        earlier_segment_id: UUID | None = None,
        later_segment_id: UUID,
    ) -> "RecurrenceLineage":
        return split_lineage_segment(
            self,
            segment_id,
            split_index,
            earlier_segment_id=earlier_segment_id,
            later_segment_id=later_segment_id,
        )


def split_lineage_segment(
    lineage: RecurrenceLineage,
    segment_id: UUID,
    split_index: int,
    *,
    earlier_segment_id: UUID | None = None,
    later_segment_id: UUID,
) -> RecurrenceLineage:
    if not isinstance(lineage, RecurrenceLineage):
        raise ValueError("lineage must be a RecurrenceLineage.")

    target_id = _validate_uuid(segment_id, "segment_id")

    active_pos: int | None = None
    for idx, seg in enumerate(lineage.active_segments):
        if seg.segment_id == target_id:
            active_pos = idx
            break

    if active_pos is None:
        if target_id in lineage.descriptor_ids:
            raise ValueError("Cannot split a retired segment.")
        raise ValueError("Unknown segment_id; segment is not active in this lineage.")

    used_ids = lineage.descriptor_ids
    resolved_later_id = _validate_uuid(later_segment_id, "later_segment_id")
    if resolved_later_id in used_ids:
        raise ValueError("later_segment_id cannot reuse a UUID already in the lineage.")

    if earlier_segment_id is not None:
        resolved_earlier_id = _validate_uuid(earlier_segment_id, "earlier_segment_id")
        if resolved_earlier_id in used_ids:
            raise ValueError(
                "earlier_segment_id cannot reuse a UUID already in the lineage."
            )
    else:
        resolved_earlier_id = None

    target = lineage.active_segments[active_pos]
    split_result = split_segment(
        target,
        split_index,
        earlier_segment_id=resolved_earlier_id,
        later_segment_id=resolved_later_id,
    )

    new_active = (
        lineage.active_segments[:active_pos]
        + split_result.children
        + lineage.active_segments[active_pos + 1 :]
    )
    new_retired = lineage.retired_segments + (target,)

    return RecurrenceLineage(
        root=lineage.root,
        active_segments=new_active,
        retired_segments=new_retired,
    )
