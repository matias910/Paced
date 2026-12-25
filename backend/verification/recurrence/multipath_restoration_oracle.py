from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID

from verification.recurrence.dormant_ancestry_oracle import MappingResolutionKind
from verification.recurrence.exclusion_range_oracle import ProvenanceStep
from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.segment_oracle import (
    OccurrenceCoordinate,
    RecurrenceRule,
    SegmentSlice,
)


class CandidateChannel(StrEnum):
    DIRECT = "direct"
    DORMANT = "dormant"


def _validate_calendar_date(value: object, name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{name} must be a calendar date.")
    return value


def _validate_non_negative_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    if value < 0:
        raise ValueError(f"{name} must be non-negative.")
    return value


@dataclass(frozen=True, slots=True, order=True)
class LogicalOrderKey:
    source_order: int
    source_index: int

    def __post_init__(self) -> None:
        _validate_non_negative_int(self.source_order, "source_order")
        _validate_non_negative_int(self.source_index, "source_index")


@dataclass(frozen=True, slots=True)
class AncestryPathCandidate:
    path_id: str
    channel: CandidateChannel
    nominal_date: date
    origin_coordinate: OccurrenceCoordinate
    origin_nominal_date: date
    occurrence_id: UUID
    logical_order: LogicalOrderKey
    in_scope: bool = True
    descriptor_ids: frozenset[UUID] = frozenset()
    provenance_steps: tuple[ProvenanceStep, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.path_id, str) or not self.path_id.strip():
            raise ValueError("path_id must be a non-empty string.")
        if not isinstance(self.channel, str):
            raise ValueError("channel must be 'direct' or 'dormant'.")
        try:
            normalized_channel = CandidateChannel(self.channel)
        except ValueError as exc:
            raise ValueError("channel must be 'direct' or 'dormant'.") from exc
        object.__setattr__(self, "channel", normalized_channel)

        _validate_calendar_date(self.nominal_date, "nominal_date")
        if not isinstance(self.origin_coordinate, OccurrenceCoordinate):
            raise ValueError("origin_coordinate must be an OccurrenceCoordinate.")
        _validate_calendar_date(self.origin_nominal_date, "origin_nominal_date")
        if not isinstance(self.occurrence_id, UUID):
            raise ValueError("occurrence_id must be a UUID.")
        if not isinstance(self.logical_order, LogicalOrderKey):
            raise ValueError("logical_order must be a LogicalOrderKey.")
        if not isinstance(self.in_scope, bool):
            raise ValueError("in_scope must be a boolean.")
        if not isinstance(self.descriptor_ids, frozenset) or not all(
            isinstance(uid, UUID) for uid in self.descriptor_ids
        ):
            raise ValueError("descriptor_ids must be a frozenset of UUIDs.")
        if not isinstance(self.provenance_steps, tuple) or not all(
            isinstance(step, ProvenanceStep) for step in self.provenance_steps
        ):
            raise ValueError("provenance_steps must be a tuple of ProvenanceStep.")


@dataclass(frozen=True, slots=True)
class MultipathTargetSlot:
    target_index: int
    nominal_date: date
    occurrence_id: UUID
    origin_segment_id: UUID
    origin_nominal_date: date
    origin_coordinate: OccurrenceCoordinate
    resolution: MappingResolutionKind
    logical_order: LogicalOrderKey | None
    matched_path_ids: tuple[str, ...]
    is_explicit_anchor: bool = False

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
class MultipathRestorationPreview:
    target_segment_id: UUID
    target_rule: RecurrenceRule
    target_slice: SegmentSlice
    target_slots: tuple[MultipathTargetSlot, ...]
    explicit_anchor_occurrence_id: UUID | None = None
    historical_descriptor_ids: frozenset[UUID] = frozenset()

    @property
    def direct_slots(self) -> tuple[MultipathTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if slot.is_direct)

    @property
    def dormant_restored_slots(self) -> tuple[MultipathTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if slot.is_dormant_restored)

    @property
    def preserved_slots(self) -> tuple[MultipathTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if slot.is_preserved)

    @property
    def new_slots(self) -> tuple[MultipathTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if slot.is_new)


def _deduplicate_channel_candidates(
    group: list[AncestryPathCandidate],
    *,
    channel_label: str,
) -> tuple[AncestryPathCandidate, tuple[str, ...]]:
    distinct_ids = {cand.occurrence_id for cand in group}
    if len(distinct_ids) > 1:
        raise ValueError(
            f"Ambiguous target date: multiple distinct eligible {channel_label} "
            "birth identities."
        )
    canonical_paths = tuple(sorted({cand.path_id for cand in group}))
    return group[0], canonical_paths


def preview_multipath_restoration(
    candidates: Iterable[AncestryPathCandidate],
    *,
    target_segment_id: UUID,
    target_rule: RecurrenceRule,
    target_slice: SegmentSlice,
    historical_descriptor_ids: Iterable[UUID] = (),
    explicit_anchor_occurrence_id: UUID | None = None,
) -> MultipathRestorationPreview:
    if isinstance(candidates, (str, bytes)):
        raise ValueError("candidates must be an iterable of AncestryPathCandidate.")
    try:
        candidate_tuple = tuple(candidates)
    except TypeError as exc:
        raise ValueError(
            "candidates must be an iterable of AncestryPathCandidate."
        ) from exc

    for cand in candidate_tuple:
        if not isinstance(cand, AncestryPathCandidate):
            raise ValueError("candidates must contain AncestryPathCandidate instances.")

    if isinstance(historical_descriptor_ids, (str, bytes)):
        raise ValueError("historical_descriptor_ids must be an iterable of UUIDs.")
    try:
        explicit_history = tuple(historical_descriptor_ids)
    except TypeError as exc:
        raise ValueError(
            "historical_descriptor_ids must be an iterable of UUIDs."
        ) from exc
    for uid in explicit_history:
        if not isinstance(uid, UUID):
            raise ValueError("historical_descriptor_ids must contain UUID instances.")

    all_historical_ids: set[UUID] = set(explicit_history)
    for cand in candidate_tuple:
        all_historical_ids.add(cand.origin_coordinate.segment_id)
        all_historical_ids.update(cand.descriptor_ids)
        for step in cand.provenance_steps:
            all_historical_ids.add(step.coordinate.segment_id)
    frozen_historical_ids = frozenset(all_historical_ids)

    if not isinstance(target_segment_id, UUID):
        raise ValueError("target_segment_id must be a UUID.")
    if target_segment_id in frozen_historical_ids:
        raise ValueError("target_segment_id cannot reuse a historical descriptor UUID.")
    if not isinstance(target_rule, RecurrenceRule):
        raise ValueError("target_rule must be a RecurrenceRule.")
    if not isinstance(target_slice, SegmentSlice):
        raise ValueError("target_slice must be a SegmentSlice.")
    if target_rule.nominal_date_at(target_slice.end_index_exclusive - 1) is None:
        raise ValueError("target_slice exceeds target_rule bounds.")
    if explicit_anchor_occurrence_id is not None and not isinstance(
        explicit_anchor_occurrence_id, UUID
    ):
        raise ValueError("explicit_anchor_occurrence_id must be a UUID.")

    eligible_candidates = [cand for cand in candidate_tuple if cand.in_scope]

    # Validate birth-metadata and survivor-order consistency across all eligible paths
    identity_registry: dict[
        UUID, tuple[OccurrenceCoordinate, date, LogicalOrderKey, date]
    ] = {}
    coordinate_registry: dict[OccurrenceCoordinate, UUID] = {}
    direct_by_date: dict[date, list[AncestryPathCandidate]] = {}
    dormant_by_date: dict[date, list[AncestryPathCandidate]] = {}

    for cand in eligible_candidates:
        expected_id = derive_occurrence_identity(
            cand.origin_coordinate.segment_id, cand.origin_nominal_date
        )
        if cand.occurrence_id != expected_id:
            raise ValueError(
                "Contradictory birth metadata: candidate occurrence_id does not "
                "match canonical UUIDv5."
            )
        if (
            cand.channel == CandidateChannel.DORMANT
            and cand.origin_nominal_date != cand.nominal_date
        ):
            raise ValueError(
                "Unsupported combination: dormant ancestry candidate cannot carry "
                "a shifted origin_nominal_date."
            )

        existing_meta = identity_registry.get(cand.occurrence_id)
        if existing_meta is not None:
            prev_coord, prev_origin_date, prev_order, prev_nom_date = existing_meta
            if prev_coord != cand.origin_coordinate:
                raise ValueError(
                    "Contradictory birth metadata: same occurrence_id has differing "
                    "origin_coordinate."
                )
            if prev_origin_date != cand.origin_nominal_date:
                raise ValueError(
                    "Contradictory birth metadata: same occurrence_id has differing "
                    "origin_nominal_date."
                )
            if prev_order != cand.logical_order:
                raise ValueError(
                    "Contradictory survivor-order evidence: same occurrence_id has "
                    "differing logical_order."
                )
            if prev_nom_date != cand.nominal_date:
                raise ValueError(
                    "Contradictory candidate evidence: same occurrence_id appears "
                    "on differing nominal dates."
                )
        else:
            identity_registry[cand.occurrence_id] = (
                cand.origin_coordinate,
                cand.origin_nominal_date,
                cand.logical_order,
                cand.nominal_date,
            )

        existing_coord_id = coordinate_registry.get(cand.origin_coordinate)
        if existing_coord_id is not None and existing_coord_id != cand.occurrence_id:
            raise ValueError(
                "Contradictory birth metadata: same origin_coordinate has differing "
                "occurrence_id."
            )
        coordinate_registry[cand.origin_coordinate] = cand.occurrence_id

        if cand.channel == CandidateChannel.DIRECT:
            direct_by_date.setdefault(cand.nominal_date, []).append(cand)
        else:
            dormant_by_date.setdefault(cand.nominal_date, []).append(cand)

    # Validate explicit anchor binding and reject unsupported anchor + dormant combos
    anchor_rep: AncestryPathCandidate | None = None
    anchor_path_ids: tuple[str, ...] = ()
    if explicit_anchor_occurrence_id is not None:
        if dormant_by_date:
            raise ValueError(
                "Unsupported combination: explicit anchor mapping cannot be "
                "combined with eligible dormant ancestry candidates."
            )
        anchor_matches = [
            cand
            for cand in eligible_candidates
            if cand.occurrence_id == explicit_anchor_occurrence_id
        ]
        if not anchor_matches:
            raise ValueError(
                "explicit_anchor_occurrence_id does not match any in-scope direct "
                "candidate."
            )
        anchor_rep, anchor_path_ids = _deduplicate_channel_candidates(
            anchor_matches, channel_label="direct"
        )

    target_slots: list[MultipathTargetSlot] = []
    seen_target_occurrence_ids: set[UUID] = set()
    last_matched_logical_order: LogicalOrderKey | None = None

    for target_index in range(
        target_slice.start_index, target_slice.end_index_exclusive
    ):
        nominal_date = target_rule.nominal_date_at(target_index)
        if nominal_date is None:
            raise ValueError("No nominal date exists at target_index.")

        if (
            explicit_anchor_occurrence_id is not None
            and anchor_rep is not None
            and target_index == target_slice.start_index
        ):
            competing_direct = [
                cand
                for cand in direct_by_date.get(nominal_date, ())
                if cand.occurrence_id != explicit_anchor_occurrence_id
            ]
            if competing_direct:
                raise ValueError(
                    "Explicit anchor target date collides with another eligible "
                    "candidate."
                )
            last_matched_logical_order = anchor_rep.logical_order
            slot = MultipathTargetSlot(
                target_index=target_index,
                nominal_date=nominal_date,
                occurrence_id=anchor_rep.occurrence_id,
                origin_segment_id=anchor_rep.origin_coordinate.segment_id,
                origin_nominal_date=anchor_rep.origin_nominal_date,
                origin_coordinate=anchor_rep.origin_coordinate,
                resolution=MappingResolutionKind.DIRECT,
                logical_order=anchor_rep.logical_order,
                matched_path_ids=anchor_path_ids,
                is_explicit_anchor=True,
            )
        else:
            eligible_direct = [
                cand
                for cand in direct_by_date.get(nominal_date, ())
                if cand.occurrence_id != explicit_anchor_occurrence_id
            ]
            eligible_dormant = [
                cand
                for cand in dormant_by_date.get(nominal_date, ())
                if cand.occurrence_id != explicit_anchor_occurrence_id
            ]

            if eligible_direct:
                rep, path_ids = _deduplicate_channel_candidates(
                    eligible_direct, channel_label="direct"
                )
                if (
                    last_matched_logical_order is not None
                    and rep.logical_order <= last_matched_logical_order
                ):
                    raise ValueError("Survivor ordering conflict detected.")
                last_matched_logical_order = rep.logical_order
                slot = MultipathTargetSlot(
                    target_index=target_index,
                    nominal_date=nominal_date,
                    occurrence_id=rep.occurrence_id,
                    origin_segment_id=rep.origin_coordinate.segment_id,
                    origin_nominal_date=rep.origin_nominal_date,
                    origin_coordinate=rep.origin_coordinate,
                    resolution=MappingResolutionKind.DIRECT,
                    logical_order=rep.logical_order,
                    matched_path_ids=path_ids,
                    is_explicit_anchor=False,
                )
            elif eligible_dormant:
                rep, path_ids = _deduplicate_channel_candidates(
                    eligible_dormant, channel_label="dormant"
                )
                if (
                    last_matched_logical_order is not None
                    and rep.logical_order <= last_matched_logical_order
                ):
                    raise ValueError("Survivor ordering conflict detected.")
                last_matched_logical_order = rep.logical_order
                slot = MultipathTargetSlot(
                    target_index=target_index,
                    nominal_date=nominal_date,
                    occurrence_id=rep.occurrence_id,
                    origin_segment_id=rep.origin_coordinate.segment_id,
                    origin_nominal_date=rep.origin_nominal_date,
                    origin_coordinate=rep.origin_coordinate,
                    resolution=MappingResolutionKind.DORMANT,
                    logical_order=rep.logical_order,
                    matched_path_ids=path_ids,
                    is_explicit_anchor=False,
                )
            else:
                occ_id = derive_occurrence_identity(target_segment_id, nominal_date)
                origin_coord = OccurrenceCoordinate(target_segment_id, target_index)
                slot = MultipathTargetSlot(
                    target_index=target_index,
                    nominal_date=nominal_date,
                    occurrence_id=occ_id,
                    origin_segment_id=target_segment_id,
                    origin_nominal_date=nominal_date,
                    origin_coordinate=origin_coord,
                    resolution=MappingResolutionKind.NEW,
                    logical_order=None,
                    matched_path_ids=(),
                    is_explicit_anchor=False,
                )

        if slot.occurrence_id in seen_target_occurrence_ids:
            raise ValueError("Duplicate occurrence identity in target mapping.")
        seen_target_occurrence_ids.add(slot.occurrence_id)
        target_slots.append(slot)

    return MultipathRestorationPreview(
        target_segment_id=target_segment_id,
        target_rule=target_rule,
        target_slice=target_slice,
        target_slots=tuple(target_slots),
        explicit_anchor_occurrence_id=explicit_anchor_occurrence_id,
        historical_descriptor_ids=frozen_historical_ids,
    )
