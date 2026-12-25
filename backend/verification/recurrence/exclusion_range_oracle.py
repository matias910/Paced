from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID

from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.segment_oracle import (
    OccurrenceCoordinate,
    RecurrenceSegment,
    resolve_occurrence_identity,
    segment_nominal_date_at,
)


class OccurrenceDisposition(StrEnum):
    ACTIVE = "active"
    TEMPORARILY_ABSENT = "temporarily_absent"
    PERMANENTLY_EXCLUDED = "permanently_excluded"


def _validate_non_negative_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    if value < 0:
        raise ValueError(f"{name} must be non-negative.")
    return value


def _validate_calendar_date(value: object, name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{name} must be a calendar date.")
    return value


@dataclass(frozen=True, slots=True)
class ExclusionRange:
    source_segment_id: UUID
    start_index: int
    end_index_exclusive: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.source_segment_id, UUID):
            raise ValueError("source_segment_id must be a UUID.")
        start = _validate_non_negative_int(self.start_index, "start_index")
        if self.end_index_exclusive is not None:
            end = _validate_non_negative_int(
                self.end_index_exclusive, "end_index_exclusive"
            )
            if end <= start:
                raise ValueError(
                    "end_index_exclusive must be greater than start_index."
                )

    @property
    def is_open_ended(self) -> bool:
        return self.end_index_exclusive is None

    def contains_index(self, index: int) -> bool:
        resolved = _validate_non_negative_int(index, "index")
        if resolved < self.start_index:
            return False
        if self.end_index_exclusive is None:
            return True
        return resolved < self.end_index_exclusive

    def contains_coordinate(self, coordinate: OccurrenceCoordinate) -> bool:
        if not isinstance(coordinate, OccurrenceCoordinate):
            raise ValueError("coordinate must be an OccurrenceCoordinate.")
        return coordinate.segment_id == self.source_segment_id and self.contains_index(
            coordinate.index
        )

    def __contains__(self, item: object) -> bool:
        if isinstance(item, OccurrenceCoordinate):
            return self.contains_coordinate(item)
        return False


def _range_sort_key(item: ExclusionRange) -> tuple[str, int, int, int]:
    return (
        str(item.source_segment_id),
        item.start_index,
        1 if item.end_index_exclusive is None else 0,
        -1 if item.end_index_exclusive is None else item.end_index_exclusive,
    )


@dataclass(frozen=True, slots=True)
class ProvenanceStep:
    coordinate: OccurrenceCoordinate
    in_scope: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.coordinate, OccurrenceCoordinate):
            raise ValueError("coordinate must be an OccurrenceCoordinate.")
        if not isinstance(self.in_scope, bool):
            raise ValueError("in_scope must be a boolean.")


@dataclass(frozen=True, slots=True)
class OccurrenceProvenance:
    origin_coordinate: OccurrenceCoordinate
    origin_nominal_date: date
    occurrence_id: UUID
    provenance_steps: tuple[ProvenanceStep, ...]
    current_coordinate: OccurrenceCoordinate | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.origin_coordinate, OccurrenceCoordinate):
            raise ValueError("origin_coordinate must be an OccurrenceCoordinate.")
        _validate_calendar_date(self.origin_nominal_date, "origin_nominal_date")
        if not isinstance(self.occurrence_id, UUID):
            raise ValueError("occurrence_id must be a UUID.")
        if self.current_coordinate is not None and not isinstance(
            self.current_coordinate, OccurrenceCoordinate
        ):
            raise ValueError(
                "current_coordinate must be an OccurrenceCoordinate or None."
            )
        if not isinstance(self.provenance_steps, tuple):
            raise ValueError("provenance_steps must be a tuple of ProvenanceStep.")
        for step in self.provenance_steps:
            if not isinstance(step, ProvenanceStep):
                raise ValueError("provenance_steps must contain ProvenanceStep items.")

    @property
    def is_present(self) -> bool:
        return self.current_coordinate is not None

    @property
    def eligible_coordinates(self) -> tuple[OccurrenceCoordinate, ...]:
        return tuple(step.coordinate for step in self.provenance_steps if step.in_scope)


@dataclass(frozen=True, slots=True)
class OccurrenceExclusionResult:
    provenance: OccurrenceProvenance
    disposition: OccurrenceDisposition
    matching_ranges: tuple[ExclusionRange, ...]

    @property
    def occurrence_id(self) -> UUID:
        return self.provenance.occurrence_id

    @property
    def origin_coordinate(self) -> OccurrenceCoordinate:
        return self.provenance.origin_coordinate

    @property
    def origin_nominal_date(self) -> date:
        return self.provenance.origin_nominal_date

    @property
    def is_excluded(self) -> bool:
        return self.disposition == OccurrenceDisposition.PERMANENTLY_EXCLUDED

    @property
    def is_temporarily_absent(self) -> bool:
        return self.disposition == OccurrenceDisposition.TEMPORARILY_ABSENT

    @property
    def is_active(self) -> bool:
        return self.disposition == OccurrenceDisposition.ACTIVE


@dataclass(frozen=True, slots=True)
class ExclusionBatchResult:
    exclusion_ranges: tuple[ExclusionRange, ...]
    results: tuple[OccurrenceExclusionResult, ...]

    @property
    def active_results(self) -> tuple[OccurrenceExclusionResult, ...]:
        return tuple(res for res in self.results if res.is_active)

    @property
    def temporarily_absent_results(self) -> tuple[OccurrenceExclusionResult, ...]:
        return tuple(res for res in self.results if res.is_temporarily_absent)

    @property
    def excluded_results(self) -> tuple[OccurrenceExclusionResult, ...]:
        return tuple(res for res in self.results if res.is_excluded)

    @property
    def excluded_occurrence_ids(self) -> frozenset[UUID]:
        return frozenset(res.occurrence_id for res in self.excluded_results)


def build_copy_segment_provenance(
    segment: RecurrenceSegment,
    index: int,
    *,
    is_present: bool = True,
) -> OccurrenceProvenance:
    if not isinstance(segment, RecurrenceSegment):
        raise ValueError("segment must be a RecurrenceSegment.")
    resolved_index = _validate_non_negative_int(index, "index")
    if resolved_index not in segment.slice:
        raise ValueError("index must lie within segment.slice.")
    if not isinstance(is_present, bool):
        raise ValueError("is_present must be a boolean.")

    steps: list[ProvenanceStep] = []
    current = segment
    while True:
        steps.append(
            ProvenanceStep(
                coordinate=OccurrenceCoordinate(current.segment_id, resolved_index),
                in_scope=True,
            )
        )
        if current.source is None:
            break
        if resolved_index not in current.source.source_slice:
            raise ValueError("index must lie within the copied source slice.")
        current = current.source.source_segment
        if resolved_index not in current.slice:
            raise ValueError("index must lie within the source segment slice.")

    origin_coord = OccurrenceCoordinate(current.segment_id, resolved_index)
    nominal_date = segment_nominal_date_at(segment, resolved_index)
    occ_id = resolve_occurrence_identity(segment, resolved_index)
    current_coord = (
        OccurrenceCoordinate(segment.segment_id, resolved_index) if is_present else None
    )

    return OccurrenceProvenance(
        origin_coordinate=origin_coord,
        origin_nominal_date=nominal_date,
        occurrence_id=occ_id,
        provenance_steps=tuple(steps),
        current_coordinate=current_coord,
    )


def _validate_provenance(
    provenance: OccurrenceProvenance,
) -> list[OccurrenceCoordinate]:
    if not isinstance(provenance, OccurrenceProvenance):
        raise ValueError("provenance must be an OccurrenceProvenance.")

    expected_id = derive_occurrence_identity(
        provenance.origin_coordinate.segment_id,
        provenance.origin_nominal_date,
    )
    if provenance.occurrence_id != expected_id:
        raise ValueError(
            "Contradictory provenance: occurrence_id does not match canonical UUIDv5."
        )

    if not provenance.provenance_steps:
        raise ValueError("Missing required provenance_steps.")

    scope_by_coord: dict[OccurrenceCoordinate, bool] = {}
    eligible_index_by_segment: dict[UUID, int] = {}
    eligible_coords: list[OccurrenceCoordinate] = []

    for step in provenance.provenance_steps:
        prev_scope = scope_by_coord.get(step.coordinate)
        if prev_scope is not None and prev_scope != step.in_scope:
            raise ValueError(
                "Contradictory provenance: coordinate marked both in-scope and "
                "out-of-scope."
            )
        scope_by_coord[step.coordinate] = step.in_scope

        if step.in_scope:
            prev_idx = eligible_index_by_segment.get(step.coordinate.segment_id)
            if prev_idx is not None and prev_idx != step.coordinate.index:
                raise ValueError(
                    "Contradictory provenance: same segment_id appears at multiple "
                    "indexes."
                )
            if prev_idx is None:
                eligible_index_by_segment[step.coordinate.segment_id] = (
                    step.coordinate.index
                )
                eligible_coords.append(step.coordinate)

    if not eligible_coords:
        raise ValueError("Missing eligible in-scope provenance coordinates.")

    if scope_by_coord.get(provenance.origin_coordinate) is not True:
        raise ValueError(
            "Missing or out-of-scope origin_coordinate in provenance_steps."
        )

    if provenance.current_coordinate is not None:
        if (
            provenance.current_coordinate.segment_id
            == provenance.origin_coordinate.segment_id
            and provenance.current_coordinate.index
            != provenance.origin_coordinate.index
        ):
            raise ValueError(
                "Contradictory provenance: current_coordinate and origin_coordinate "
                "share segment_id with differing index."
            )
        if scope_by_coord.get(provenance.current_coordinate) is not True:
            raise ValueError(
                "Missing or out-of-scope current_coordinate in provenance_steps."
            )

    return eligible_coords


def _normalize_ranges(
    exclusion_ranges: Iterable[ExclusionRange],
) -> tuple[ExclusionRange, ...]:
    if isinstance(exclusion_ranges, (str, bytes)):
        raise ValueError("exclusion_ranges must be an iterable of ExclusionRange.")
    try:
        raw_ranges = tuple(exclusion_ranges)
    except TypeError as exc:
        raise ValueError(
            "exclusion_ranges must be an iterable of ExclusionRange."
        ) from exc

    for item in raw_ranges:
        if not isinstance(item, ExclusionRange):
            raise ValueError("exclusion_ranges must contain ExclusionRange instances.")

    return tuple(sorted(set(raw_ranges), key=_range_sort_key))


def evaluate_occurrence_exclusion(
    provenance: OccurrenceProvenance,
    exclusion_ranges: Iterable[ExclusionRange],
) -> OccurrenceExclusionResult:
    eligible_coords = _validate_provenance(provenance)
    normalized_ranges = _normalize_ranges(exclusion_ranges)

    matching = tuple(
        exc_range
        for exc_range in normalized_ranges
        if any(exc_range.contains_coordinate(coord) for coord in eligible_coords)
    )

    if matching:
        disposition = OccurrenceDisposition.PERMANENTLY_EXCLUDED
    elif provenance.current_coordinate is None:
        disposition = OccurrenceDisposition.TEMPORARILY_ABSENT
    else:
        disposition = OccurrenceDisposition.ACTIVE

    return OccurrenceExclusionResult(
        provenance=provenance,
        disposition=disposition,
        matching_ranges=matching,
    )


def evaluate_exclusion_batch(
    provenances: Iterable[OccurrenceProvenance],
    exclusion_ranges: Iterable[ExclusionRange],
) -> ExclusionBatchResult:
    if isinstance(provenances, (str, bytes)):
        raise ValueError("provenances must be an iterable of OccurrenceProvenance.")
    try:
        raw_provenances = tuple(provenances)
    except TypeError as exc:
        raise ValueError(
            "provenances must be an iterable of OccurrenceProvenance."
        ) from exc

    normalized_ranges = _normalize_ranges(exclusion_ranges)

    seen_by_id: dict[UUID, OccurrenceExclusionResult] = {}
    ordered_results: list[OccurrenceExclusionResult] = []
    for prov in raw_provenances:
        result = evaluate_occurrence_exclusion(prov, normalized_ranges)
        existing = seen_by_id.get(result.occurrence_id)
        if existing is not None:
            if existing.provenance != result.provenance:
                raise ValueError(
                    "Contradictory batch: duplicate occurrence_id with differing "
                    "provenance."
                )
            continue
        seen_by_id[result.occurrence_id] = result
        ordered_results.append(result)

    return ExclusionBatchResult(
        exclusion_ranges=normalized_ranges,
        results=tuple(ordered_results),
    )
