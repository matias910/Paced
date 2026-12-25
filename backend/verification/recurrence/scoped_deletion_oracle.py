from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID

from verification.recurrence.exclusion_range_oracle import (
    ExclusionRange,
    OccurrenceDisposition,
    OccurrenceProvenance,
    ProvenanceStep,
    build_copy_segment_provenance,
    evaluate_exclusion_batch,
    evaluate_occurrence_exclusion,
)
from verification.recurrence.segment_oracle import (
    CopySourceEdge,
    OccurrenceCoordinate,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
    resolve_occurrence_identity,
    segment_nominal_date_at,
)

STOP_EXTENSION_POLICY_ID = "G2-STOP-EXTENSION"
STOP_EXTENSION_POLICY_SUMMARY = (
    "Unresolved G2 policy: extending or re-enabling a stopped series across "
    "formerly removed pending slots has no approved regeneration or permanent-"
    "exclusion rule; fail closed and require explicit product/architecture "
    "resolution."
)


class LifecycleDisposition(StrEnum):
    ACTIVE = "active"
    TEMPORARILY_ABSENT = "temporarily_absent"
    PERMANENTLY_EXCLUDED = "permanently_excluded"
    DETACHED = "detached"
    STOPPED_PENDING_REMOVED = "stopped_pending_removed"
    LINEAGE_DELETED = "lineage_deleted"


class SlotStatus(StrEnum):
    PENDING = "pending"
    COMPLETED = "completed"


class DeletionOperation(StrEnum):
    DELETE_THIS = "delete_this"
    DELETE_THIS_AND_FOLLOWING = "delete_this_and_following"
    DELETE_ALL = "delete_all"
    STOP_REPEATING = "stop_repeating"
    MOVE_TO_INBOX = "move_to_inbox"
    STRUCTURAL_RULE_CHANGE = "structural_rule_change"


def _validate_non_negative_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    if value < 0:
        raise ValueError(f"{name} must be non-negative.")
    return value


def _validate_uuid(value: object, name: str) -> UUID:
    if not isinstance(value, UUID):
        raise ValueError(f"{name} must be a UUID.")
    return value


def _validate_calendar_date(value: object, name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{name} must be a calendar date.")
    return value


def _validate_non_empty_str(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string.")
    return value


@dataclass(frozen=True, slots=True)
class UnresolvedPolicyGap:
    policy_id: str
    summary: str
    affected_coordinates: tuple[OccurrenceCoordinate, ...] = ()
    affected_occurrence_ids: tuple[UUID, ...] = ()

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.policy_id, "policy_id")
        _validate_non_empty_str(self.summary, "summary")
        if not isinstance(self.affected_coordinates, tuple) or not all(
            isinstance(coord, OccurrenceCoordinate)
            for coord in self.affected_coordinates
        ):
            raise ValueError(
                "affected_coordinates must be a tuple of OccurrenceCoordinate."
            )
        if not isinstance(self.affected_occurrence_ids, tuple) or not all(
            isinstance(uid, UUID) for uid in self.affected_occurrence_ids
        ):
            raise ValueError("affected_occurrence_ids must be a tuple of UUID.")


@dataclass(frozen=True, slots=True)
class StoppedCoordinateRange:
    """Non-permanent suffix range removed by Stop repeating (distinct from V05)."""

    source_segment_id: UUID
    start_index: int
    end_index_exclusive: int | None = None

    def __post_init__(self) -> None:
        _validate_uuid(self.source_segment_id, "source_segment_id")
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

    def contains_coordinate(self, coordinate: OccurrenceCoordinate) -> bool:
        if not isinstance(coordinate, OccurrenceCoordinate):
            raise ValueError("coordinate must be an OccurrenceCoordinate.")
        if coordinate.segment_id != self.source_segment_id:
            return False
        if coordinate.index < self.start_index:
            return False
        if self.end_index_exclusive is None:
            return True
        return coordinate.index < self.end_index_exclusive


@dataclass(frozen=True, slots=True)
class TrackedSegment:
    segment: RecurrenceSegment
    is_open_ended: bool = False
    slot_provenances: tuple[OccurrenceProvenance, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.segment, RecurrenceSegment):
            raise ValueError("segment must be a RecurrenceSegment.")
        if not isinstance(self.is_open_ended, bool):
            raise ValueError("is_open_ended must be a boolean.")
        if self.is_open_ended and (
            self.segment.rule.end_date is not None
            or self.segment.rule.max_occurrences is not None
        ):
            raise ValueError(
                "is_open_ended may only be True when the segment rule has no "
                "end_date or max_occurrences."
            )
        if not isinstance(self.slot_provenances, tuple) or not all(
            isinstance(prov, OccurrenceProvenance) for prov in self.slot_provenances
        ):
            raise ValueError(
                "slot_provenances must be a tuple of OccurrenceProvenance."
            )
        if self.slot_provenances:
            if len(self.slot_provenances) != len(self.segment.slice):
                raise ValueError(
                    "slot_provenances must provide exactly one provenance entry "
                    "per index in segment.slice."
                )
            seen_ids: set[UUID] = set()
            for expected_idx, prov in zip(
                range(
                    self.segment.slice.start_index,
                    self.segment.slice.end_index_exclusive,
                ),
                self.slot_provenances,
                strict=True,
            ):
                if prov.current_coordinate != OccurrenceCoordinate(
                    self.segment.segment_id, expected_idx
                ):
                    raise ValueError(
                        "Each slot_provenances entry must match its "
                        "(segment_id, index) coordinate."
                    )
                # Validate canonical UUIDv5 and non-contradictory provenance steps
                evaluate_occurrence_exclusion(prov, ())
                if prov.occurrence_id in seen_ids:
                    raise ValueError(
                        "Duplicate occurrence_id in segment slot_provenances."
                    )
                seen_ids.add(prov.occurrence_id)

    @property
    def segment_id(self) -> UUID:
        return self.segment.segment_id

    @property
    def slice(self) -> SegmentSlice:
        return self.segment.slice

    def provenance_at(self, index: int) -> OccurrenceProvenance:
        resolved_index = _validate_non_negative_int(index, "index")
        if resolved_index not in self.slice:
            raise ValueError("index must lie within segment.slice.")
        if self.slot_provenances:
            return self.slot_provenances[resolved_index - self.slice.start_index]
        return build_copy_segment_provenance(
            self.segment, resolved_index, is_present=True
        )


@dataclass(frozen=True, slots=True)
class TrackedSlotMetadata:
    occurrence_id: UUID
    status: SlotStatus = SlotStatus.PENDING
    effective_date: date | None = None
    is_overdue: bool = False
    is_currently_active: bool = False
    title: str | None = None

    def __post_init__(self) -> None:
        _validate_uuid(self.occurrence_id, "occurrence_id")
        if not isinstance(self.status, str):
            raise ValueError("status must be 'pending' or 'completed'.")
        try:
            normalized = SlotStatus(self.status)
        except ValueError as exc:
            raise ValueError("status must be 'pending' or 'completed'.") from exc
        object.__setattr__(self, "status", normalized)

        if self.effective_date is not None:
            _validate_calendar_date(self.effective_date, "effective_date")
        if not isinstance(self.is_overdue, bool):
            raise ValueError("is_overdue must be a boolean.")
        if not isinstance(self.is_currently_active, bool):
            raise ValueError("is_currently_active must be a boolean.")
        if normalized == SlotStatus.COMPLETED and (
            self.is_overdue or self.is_currently_active
        ):
            raise ValueError(
                "Completed occurrences cannot be marked overdue or currently active."
            )
        if self.title is not None:
            _validate_non_empty_str(self.title, "title")

    @property
    def is_protected(self) -> bool:
        return (
            self.status == SlotStatus.COMPLETED
            or self.is_overdue
            or self.is_currently_active
        )


@dataclass(frozen=True, slots=True)
class DetachedTask:
    task_id: UUID
    origin_lineage_id: UUID
    origin_occurrence_id: UUID
    origin_nominal_date: date
    effective_date: date | None
    status: SlotStatus
    reason: DeletionOperation
    title: str

    def __post_init__(self) -> None:
        _validate_uuid(self.task_id, "task_id")
        _validate_uuid(self.origin_lineage_id, "origin_lineage_id")
        _validate_uuid(self.origin_occurrence_id, "origin_occurrence_id")
        if self.task_id == self.origin_occurrence_id:
            raise ValueError(
                "Detached standalone task_id must be distinct from "
                "origin_occurrence_id."
            )
        _validate_calendar_date(self.origin_nominal_date, "origin_nominal_date")
        if self.effective_date is not None:
            _validate_calendar_date(self.effective_date, "effective_date")
        if not isinstance(self.status, str):
            raise ValueError("status must be 'pending' or 'completed'.")
        object.__setattr__(self, "status", SlotStatus(self.status))
        if not isinstance(self.reason, str):
            raise ValueError("reason must be a valid DeletionOperation.")
        resolved_reason = DeletionOperation(self.reason)
        if resolved_reason not in {
            DeletionOperation.STOP_REPEATING,
            DeletionOperation.MOVE_TO_INBOX,
            DeletionOperation.STRUCTURAL_RULE_CHANGE,
        }:
            raise ValueError(
                "DetachedTask reason must be stop_repeating, move_to_inbox, or "
                "structural_rule_change."
            )
        object.__setattr__(self, "reason", resolved_reason)
        _validate_non_empty_str(self.title, "title")


@dataclass(frozen=True, slots=True)
class EvaluatedOccurrence:
    provenance: OccurrenceProvenance
    disposition: LifecycleDisposition
    status: SlotStatus | None
    effective_date: date | None
    matching_exclusion_ranges: tuple[ExclusionRange, ...] = ()
    is_protected: bool = False
    unresolved_policy: UnresolvedPolicyGap | None = None

    @property
    def occurrence_id(self) -> UUID:
        return self.provenance.occurrence_id

    @property
    def origin_coordinate(self) -> OccurrenceCoordinate:
        return self.provenance.origin_coordinate

    @property
    def origin_nominal_date(self) -> date:
        return self.provenance.origin_nominal_date


@dataclass(frozen=True, slots=True)
class ScopedLineageState:
    lineage_id: UUID
    active_segments: tuple[TrackedSegment, ...]
    retired_segments: tuple[RecurrenceSegment, ...] = ()
    exclusion_ranges: tuple[ExclusionRange, ...] = ()
    detached_occurrence_ids: frozenset[UUID] = frozenset()
    slot_metadata: tuple[TrackedSlotMetadata, ...] = ()
    stopped_pending_ranges: tuple[StoppedCoordinateRange, ...] = ()
    unresolved_policies: tuple[UnresolvedPolicyGap, ...] = ()
    default_title: str = "Recurring task"

    def __post_init__(self) -> None:
        _validate_uuid(self.lineage_id, "lineage_id")
        if not isinstance(self.active_segments, tuple) or not all(
            isinstance(seg, TrackedSegment) for seg in self.active_segments
        ):
            raise ValueError("active_segments must be a tuple of TrackedSegment.")
        if not isinstance(self.retired_segments, tuple) or not all(
            isinstance(seg, RecurrenceSegment) for seg in self.retired_segments
        ):
            raise ValueError("retired_segments must be a tuple of RecurrenceSegment.")
        if not isinstance(self.exclusion_ranges, tuple) or not all(
            isinstance(rng, ExclusionRange) for rng in self.exclusion_ranges
        ):
            raise ValueError("exclusion_ranges must be a tuple of ExclusionRange.")
        if not isinstance(self.detached_occurrence_ids, frozenset) or not all(
            isinstance(uid, UUID) for uid in self.detached_occurrence_ids
        ):
            raise ValueError("detached_occurrence_ids must be a frozenset of UUID.")
        if not isinstance(self.slot_metadata, tuple) or not all(
            isinstance(meta, TrackedSlotMetadata) for meta in self.slot_metadata
        ):
            raise ValueError("slot_metadata must be a tuple of TrackedSlotMetadata.")
        if not isinstance(self.stopped_pending_ranges, tuple) or not all(
            isinstance(rng, StoppedCoordinateRange)
            for rng in self.stopped_pending_ranges
        ):
            raise ValueError(
                "stopped_pending_ranges must be a tuple of StoppedCoordinateRange."
            )
        if not isinstance(self.unresolved_policies, tuple) or not all(
            isinstance(gap, UnresolvedPolicyGap) for gap in self.unresolved_policies
        ):
            raise ValueError(
                "unresolved_policies must be a tuple of UnresolvedPolicyGap."
            )
        _validate_non_empty_str(self.default_title, "default_title")

        seen_seg_ids: set[UUID] = set()
        for pos, tracked in enumerate(self.active_segments):
            if tracked.segment_id in seen_seg_ids:
                raise ValueError("Duplicate active segment UUID in lineage.")
            seen_seg_ids.add(tracked.segment_id)
            if tracked.is_open_ended and pos != len(self.active_segments) - 1:
                raise ValueError(
                    "An open-ended active segment cannot be followed by another "
                    "active segment."
                )

        for seg in self.retired_segments:
            if seg.segment_id in seen_seg_ids:
                raise ValueError("Duplicate or reused segment UUID in lineage.")
            seen_seg_ids.add(seg.segment_id)

        seen_meta_ids: set[UUID] = set()
        for meta in self.slot_metadata:
            if meta.occurrence_id in seen_meta_ids:
                raise ValueError("Duplicate slot_metadata for the same occurrence_id.")
            if meta.occurrence_id in self.detached_occurrence_ids:
                raise ValueError(
                    "Detached occurrence cannot retain active slot_metadata."
                )
            seen_meta_ids.add(meta.occurrence_id)

    @property
    def all_descriptor_ids(self) -> frozenset[UUID]:
        ids: set[UUID] = set()
        for tracked in self.active_segments:
            current: RecurrenceSegment | None = tracked.segment
            while current is not None:
                ids.add(current.segment_id)
                current = (
                    current.source.source_segment
                    if current.source is not None
                    else None
                )
        for seg in self.retired_segments:
            current = seg
            while current is not None:
                ids.add(current.segment_id)
                current = (
                    current.source.source_segment
                    if current.source is not None
                    else None
                )
        return frozenset(ids)

    @property
    def metadata_by_id(self) -> dict[UUID, TrackedSlotMetadata]:
        return {meta.occurrence_id: meta for meta in self.slot_metadata}


@dataclass(frozen=True, slots=True)
class DeletionWorkspace:
    lineage: ScopedLineageState | None
    detached_tasks: tuple[DetachedTask, ...] = ()

    def __post_init__(self) -> None:
        if self.lineage is not None and not isinstance(
            self.lineage, ScopedLineageState
        ):
            raise ValueError("lineage must be a ScopedLineageState or None.")
        if not isinstance(self.detached_tasks, tuple) or not all(
            isinstance(task, DetachedTask) for task in self.detached_tasks
        ):
            raise ValueError("detached_tasks must be a tuple of DetachedTask.")
        seen_task_ids: set[UUID] = set()
        for task in self.detached_tasks:
            if task.task_id in seen_task_ids:
                raise ValueError("Duplicate detached task_id in workspace.")
            seen_task_ids.add(task.task_id)


@dataclass(frozen=True, slots=True)
class ScopedOperationResult:
    operation: DeletionOperation
    workspace: DeletionWorkspace
    preserved_occurrence_ids: tuple[UUID, ...]
    excluded_occurrence_ids: tuple[UUID, ...]
    removed_completed_ids: tuple[UUID, ...]
    removed_pending_ids: tuple[UUID, ...]
    removed_overdue_ids: tuple[UUID, ...]
    newly_detached_tasks: tuple[DetachedTask, ...]
    added_exclusion_ranges: tuple[ExclusionRange, ...]
    unresolved_policies: tuple[UnresolvedPolicyGap, ...] = ()


@dataclass(frozen=True, slots=True)
class StructuralRuleChangeResult:
    workspace: DeletionWorkspace
    evaluated_target_slots: tuple[EvaluatedOccurrence, ...]
    temporarily_absent_ids: tuple[UUID, ...]
    permanently_excluded_ids: tuple[UUID, ...]
    newly_detached_tasks: tuple[DetachedTask, ...]

    @property
    def active_target_slots(self) -> tuple[EvaluatedOccurrence, ...]:
        return tuple(
            slot
            for slot in self.evaluated_target_slots
            if slot.disposition == LifecycleDisposition.ACTIVE
        )


@dataclass(frozen=True, slots=True)
class ExtensionEvaluationResult:
    evaluated_candidates: tuple[EvaluatedOccurrence, ...]
    unresolved_policies: tuple[UnresolvedPolicyGap, ...]

    @property
    def has_unresolved_policy(self) -> bool:
        return bool(self.unresolved_policies)

    @property
    def active_candidates(self) -> tuple[EvaluatedOccurrence, ...]:
        return tuple(
            item
            for item in self.evaluated_candidates
            if item.disposition == LifecycleDisposition.ACTIVE
        )

    @property
    def suppressed_candidates(self) -> tuple[EvaluatedOccurrence, ...]:
        return tuple(
            item
            for item in self.evaluated_candidates
            if item.disposition
            in {
                LifecycleDisposition.PERMANENTLY_EXCLUDED,
                LifecycleDisposition.DETACHED,
            }
        )

    @property
    def unresolved_candidates(self) -> tuple[EvaluatedOccurrence, ...]:
        return tuple(
            item
            for item in self.evaluated_candidates
            if item.unresolved_policy is not None
        )


def _range_sort_key(item: ExclusionRange) -> tuple[str, int, int, int]:
    return (
        str(item.source_segment_id),
        item.start_index,
        1 if item.end_index_exclusive is None else 0,
        -1 if item.end_index_exclusive is None else item.end_index_exclusive,
    )


def _merge_exclusion_ranges(
    existing: tuple[ExclusionRange, ...],
    added: Iterable[ExclusionRange],
) -> tuple[ExclusionRange, ...]:
    combined = set(existing)
    combined.update(added)
    return tuple(sorted(combined, key=_range_sort_key))


def _locate_active_coordinate(
    lineage: ScopedLineageState,
    selected_coordinate: OccurrenceCoordinate,
) -> tuple[int, TrackedSegment]:
    if not isinstance(selected_coordinate, OccurrenceCoordinate):
        raise ValueError("selected_coordinate must be an OccurrenceCoordinate.")
    for pos, tracked in enumerate(lineage.active_segments):
        if tracked.segment_id == selected_coordinate.segment_id:
            if selected_coordinate.index not in tracked.slice:
                raise ValueError(
                    "selected_coordinate index must lie within the active segment "
                    "slice."
                )
            return pos, tracked
    raise ValueError("selected_coordinate does not reference an active segment.")


def _slice_tracked_segment_for_copy(
    parent: TrackedSegment,
    child_segment: RecurrenceSegment,
    *,
    is_open_ended: bool = False,
) -> TrackedSegment:
    """Carry preserved structural provenance onto a copied child segment slice."""
    if not parent.slot_provenances:
        return TrackedSegment(segment=child_segment, is_open_ended=is_open_ended)

    child_provs: list[OccurrenceProvenance] = []
    for idx in range(
        child_segment.slice.start_index, child_segment.slice.end_index_exclusive
    ):
        parent_prov = parent.provenance_at(idx)
        child_coord = OccurrenceCoordinate(child_segment.segment_id, idx)
        child_provs.append(
            OccurrenceProvenance(
                origin_coordinate=parent_prov.origin_coordinate,
                origin_nominal_date=parent_prov.origin_nominal_date,
                occurrence_id=parent_prov.occurrence_id,
                provenance_steps=(
                    ProvenanceStep(child_coord, in_scope=True),
                    *parent_prov.provenance_steps,
                ),
                current_coordinate=child_coord,
            )
        )
    return TrackedSegment(
        segment=child_segment,
        is_open_ended=is_open_ended,
        slot_provenances=tuple(child_provs),
    )


def _active_entries(
    lineage: ScopedLineageState,
) -> tuple[tuple[int, TrackedSegment, int, OccurrenceProvenance], ...]:
    entries: list[tuple[int, TrackedSegment, int, OccurrenceProvenance]] = []
    for seg_pos, tracked in enumerate(lineage.active_segments):
        for idx in range(tracked.slice.start_index, tracked.slice.end_index_exclusive):
            prov = tracked.provenance_at(idx)
            entries.append((seg_pos, tracked, idx, prov))
    return tuple(entries)


def evaluate_occurrence_lifecycle(
    workspace: DeletionWorkspace,
    provenance: OccurrenceProvenance,
) -> EvaluatedOccurrence:
    if not isinstance(workspace, DeletionWorkspace):
        raise ValueError("workspace must be a DeletionWorkspace.")
    if not isinstance(provenance, OccurrenceProvenance):
        raise ValueError("provenance must be an OccurrenceProvenance.")

    if workspace.lineage is None:
        return EvaluatedOccurrence(
            provenance=provenance,
            disposition=LifecycleDisposition.LINEAGE_DELETED,
            status=None,
            effective_date=None,
            matching_exclusion_ranges=(),
            is_protected=False,
        )

    lineage = workspace.lineage
    exc_result = evaluate_occurrence_exclusion(provenance, lineage.exclusion_ranges)
    occ_id = provenance.occurrence_id

    if occ_id in lineage.detached_occurrence_ids:
        return EvaluatedOccurrence(
            provenance=provenance,
            disposition=LifecycleDisposition.DETACHED,
            status=None,
            effective_date=None,
            matching_exclusion_ranges=exc_result.matching_ranges,
            is_protected=False,
        )

    if exc_result.disposition == OccurrenceDisposition.PERMANENTLY_EXCLUDED:
        return EvaluatedOccurrence(
            provenance=provenance,
            disposition=LifecycleDisposition.PERMANENTLY_EXCLUDED,
            status=None,
            effective_date=None,
            matching_exclusion_ranges=exc_result.matching_ranges,
            is_protected=False,
        )

    if exc_result.disposition == OccurrenceDisposition.TEMPORARILY_ABSENT:
        in_stopped_range = any(
            stopped.contains_coordinate(coord)
            for stopped in lineage.stopped_pending_ranges
            for coord in provenance.eligible_coordinates
        )
        disposition = (
            LifecycleDisposition.STOPPED_PENDING_REMOVED
            if in_stopped_range
            else LifecycleDisposition.TEMPORARILY_ABSENT
        )
        return EvaluatedOccurrence(
            provenance=provenance,
            disposition=disposition,
            status=None,
            effective_date=None,
            matching_exclusion_ranges=(),
            is_protected=False,
        )

    meta = lineage.metadata_by_id.get(occ_id)
    status = meta.status if meta is not None else SlotStatus.PENDING
    effective_date = (
        meta.effective_date
        if meta is not None and meta.effective_date is not None
        else provenance.origin_nominal_date
    )
    return EvaluatedOccurrence(
        provenance=provenance,
        disposition=LifecycleDisposition.ACTIVE,
        status=status,
        effective_date=effective_date,
        matching_exclusion_ranges=(),
        is_protected=meta.is_protected if meta is not None else False,
    )


def evaluate_active_occurrences(
    workspace: DeletionWorkspace,
) -> tuple[EvaluatedOccurrence, ...]:
    if not isinstance(workspace, DeletionWorkspace):
        raise ValueError("workspace must be a DeletionWorkspace.")
    if workspace.lineage is None:
        return ()

    lineage = workspace.lineage
    entries = _active_entries(lineage)
    provs = tuple(entry[3] for entry in entries)
    batch = evaluate_exclusion_batch(provs, lineage.exclusion_ranges)
    meta_by_id = lineage.metadata_by_id

    results: list[EvaluatedOccurrence] = []
    for exc_res in batch.results:
        occ_id = exc_res.occurrence_id
        if occ_id in lineage.detached_occurrence_ids:
            results.append(
                EvaluatedOccurrence(
                    provenance=exc_res.provenance,
                    disposition=LifecycleDisposition.DETACHED,
                    status=None,
                    effective_date=None,
                    matching_exclusion_ranges=exc_res.matching_ranges,
                    is_protected=False,
                )
            )
        elif exc_res.disposition == OccurrenceDisposition.PERMANENTLY_EXCLUDED:
            results.append(
                EvaluatedOccurrence(
                    provenance=exc_res.provenance,
                    disposition=LifecycleDisposition.PERMANENTLY_EXCLUDED,
                    status=None,
                    effective_date=None,
                    matching_exclusion_ranges=exc_res.matching_ranges,
                    is_protected=False,
                )
            )
        else:
            meta = meta_by_id.get(occ_id)
            status = meta.status if meta is not None else SlotStatus.PENDING
            eff_date = (
                meta.effective_date
                if meta is not None and meta.effective_date is not None
                else exc_res.origin_nominal_date
            )
            results.append(
                EvaluatedOccurrence(
                    provenance=exc_res.provenance,
                    disposition=LifecycleDisposition.ACTIVE,
                    status=status,
                    effective_date=eff_date,
                    matching_exclusion_ranges=(),
                    is_protected=meta.is_protected if meta is not None else False,
                )
            )
    return tuple(results)


def delete_this(
    workspace: DeletionWorkspace,
    selected_coordinate: OccurrenceCoordinate,
) -> ScopedOperationResult:
    if not isinstance(workspace, DeletionWorkspace):
        raise ValueError("workspace must be a DeletionWorkspace.")
    if workspace.lineage is None:
        raise ValueError("Cannot delete from a deleted lineage.")

    lineage = workspace.lineage
    _, tracked = _locate_active_coordinate(lineage, selected_coordinate)
    selected_prov = tracked.provenance_at(selected_coordinate.index)
    selected_eval = evaluate_occurrence_lifecycle(workspace, selected_prov)
    if selected_eval.disposition != LifecycleDisposition.ACTIVE:
        raise ValueError(
            "Selected occurrence is not active and cannot be deleted with "
            "'delete_this'."
        )

    selected_id = selected_prov.occurrence_id
    new_range = ExclusionRange(
        source_segment_id=selected_coordinate.segment_id,
        start_index=selected_coordinate.index,
        end_index_exclusive=selected_coordinate.index + 1,
    )
    new_exclusion_ranges = _merge_exclusion_ranges(
        lineage.exclusion_ranges, (new_range,)
    )
    meta = lineage.metadata_by_id.get(selected_id)
    new_metadata = tuple(
        item for item in lineage.slot_metadata if item.occurrence_id != selected_id
    )

    new_lineage = ScopedLineageState(
        lineage_id=lineage.lineage_id,
        active_segments=lineage.active_segments,
        retired_segments=lineage.retired_segments,
        exclusion_ranges=new_exclusion_ranges,
        detached_occurrence_ids=lineage.detached_occurrence_ids,
        slot_metadata=new_metadata,
        stopped_pending_ranges=lineage.stopped_pending_ranges,
        unresolved_policies=lineage.unresolved_policies,
        default_title=lineage.default_title,
    )
    new_workspace = DeletionWorkspace(
        lineage=new_lineage,
        detached_tasks=workspace.detached_tasks,
    )

    preserved_ids = tuple(
        item.occurrence_id
        for item in evaluate_active_occurrences(new_workspace)
        if item.disposition == LifecycleDisposition.ACTIVE
    )
    removed_completed = (
        (selected_id,)
        if meta is not None and meta.status == SlotStatus.COMPLETED
        else ()
    )
    removed_pending = () if removed_completed else (selected_id,)
    removed_overdue = (selected_id,) if meta is not None and meta.is_overdue else ()

    return ScopedOperationResult(
        operation=DeletionOperation.DELETE_THIS,
        workspace=new_workspace,
        preserved_occurrence_ids=preserved_ids,
        excluded_occurrence_ids=(selected_id,),
        removed_completed_ids=removed_completed,
        removed_pending_ids=removed_pending,
        removed_overdue_ids=removed_overdue,
        newly_detached_tasks=(),
        added_exclusion_ranges=(new_range,),
    )


def delete_this_and_following(
    workspace: DeletionWorkspace,
    selected_coordinate: OccurrenceCoordinate,
    *,
    retained_segment_id: UUID | None = None,
) -> ScopedOperationResult:
    if not isinstance(workspace, DeletionWorkspace):
        raise ValueError("workspace must be a DeletionWorkspace.")
    if workspace.lineage is None:
        raise ValueError("Cannot delete from a deleted lineage.")

    lineage = workspace.lineage
    seg_pos, target_tracked = _locate_active_coordinate(lineage, selected_coordinate)
    sel_idx = selected_coordinate.index
    sel_seg = target_tracked.segment

    selected_prov = target_tracked.provenance_at(sel_idx)
    selected_eval = evaluate_occurrence_lifecycle(workspace, selected_prov)
    if selected_eval.disposition != LifecycleDisposition.ACTIVE:
        raise ValueError(
            "Selected occurrence is not active and cannot anchor "
            "'delete_this_and_following'."
        )

    # Evaluate active occurrences strictly by original slot order (seg_pos, index).
    pre_evals = evaluate_active_occurrences(workspace)
    eval_by_id = {ev.occurrence_id: ev for ev in pre_evals}
    meta_by_id = lineage.metadata_by_id

    affected_ids: list[UUID] = []
    removed_completed: list[UUID] = []
    removed_pending: list[UUID] = []
    removed_overdue: list[UUID] = []

    for pos, tracked, idx, prov in _active_entries(lineage):
        if (pos, idx) < (seg_pos, sel_idx):
            continue
        occ_id = prov.occurrence_id
        ev = eval_by_id[occ_id]
        if ev.disposition == LifecycleDisposition.ACTIVE:
            affected_ids.append(occ_id)
            meta = meta_by_id.get(occ_id)
            if meta is not None and meta.status == SlotStatus.COMPLETED:
                removed_completed.append(occ_id)
            else:
                removed_pending.append(occ_id)
                if meta is not None and meta.is_overdue:
                    removed_overdue.append(occ_id)

    new_active: list[TrackedSegment] = list(lineage.active_segments[:seg_pos])
    new_retired: list[RecurrenceSegment] = list(lineage.retired_segments)
    added_ranges: list[ExclusionRange] = []

    if sel_idx > sel_seg.slice.start_index:
        if retained_segment_id is None:
            raise ValueError(
                "retained_segment_id is required when earlier slots remain in "
                "the selected segment."
            )
        _validate_uuid(retained_segment_id, "retained_segment_id")
        if retained_segment_id in lineage.all_descriptor_ids:
            raise ValueError(
                "retained_segment_id cannot reuse a UUID already in the lineage."
            )
        earlier_slice = SegmentSlice(sel_seg.slice.start_index, sel_idx)
        retained_seg = RecurrenceSegment(
            segment_id=retained_segment_id,
            rule=sel_seg.rule,
            slice=earlier_slice,
            source=CopySourceEdge(source_segment=sel_seg, source_slice=earlier_slice),
        )
        new_active.append(
            _slice_tracked_segment_for_copy(
                target_tracked, retained_seg, is_open_ended=False
            )
        )

    new_retired.append(sel_seg)
    added_ranges.append(
        ExclusionRange(
            source_segment_id=sel_seg.segment_id,
            start_index=sel_idx,
            end_index_exclusive=(
                None
                if target_tracked.is_open_ended
                else sel_seg.slice.end_index_exclusive
            ),
        )
    )

    for following_tracked in lineage.active_segments[seg_pos + 1 :]:
        f_seg = following_tracked.segment
        new_retired.append(f_seg)
        added_ranges.append(
            ExclusionRange(
                source_segment_id=f_seg.segment_id,
                start_index=f_seg.slice.start_index,
                end_index_exclusive=(
                    None
                    if following_tracked.is_open_ended
                    else f_seg.slice.end_index_exclusive
                ),
            )
        )

    affected_id_set = set(affected_ids)
    new_metadata = tuple(
        item
        for item in lineage.slot_metadata
        if item.occurrence_id not in affected_id_set
    )
    new_exclusion_ranges = _merge_exclusion_ranges(
        lineage.exclusion_ranges, added_ranges
    )

    new_lineage = ScopedLineageState(
        lineage_id=lineage.lineage_id,
        active_segments=tuple(new_active),
        retired_segments=tuple(new_retired),
        exclusion_ranges=new_exclusion_ranges,
        detached_occurrence_ids=lineage.detached_occurrence_ids,
        slot_metadata=new_metadata,
        stopped_pending_ranges=lineage.stopped_pending_ranges,
        unresolved_policies=lineage.unresolved_policies,
        default_title=lineage.default_title,
    )
    new_workspace = DeletionWorkspace(
        lineage=new_lineage,
        detached_tasks=workspace.detached_tasks,
    )

    preserved_ids = tuple(
        item.occurrence_id
        for item in evaluate_active_occurrences(new_workspace)
        if item.disposition == LifecycleDisposition.ACTIVE
    )

    return ScopedOperationResult(
        operation=DeletionOperation.DELETE_THIS_AND_FOLLOWING,
        workspace=new_workspace,
        preserved_occurrence_ids=preserved_ids,
        excluded_occurrence_ids=tuple(affected_ids),
        removed_completed_ids=tuple(removed_completed),
        removed_pending_ids=tuple(removed_pending),
        removed_overdue_ids=tuple(removed_overdue),
        newly_detached_tasks=(),
        added_exclusion_ranges=tuple(added_ranges),
    )


def delete_all(workspace: DeletionWorkspace) -> ScopedOperationResult:
    if not isinstance(workspace, DeletionWorkspace):
        raise ValueError("workspace must be a DeletionWorkspace.")
    if workspace.lineage is None:
        raise ValueError("Lineage is already deleted.")

    pre_evals = evaluate_active_occurrences(workspace)
    meta_by_id = workspace.lineage.metadata_by_id

    removed_completed: list[UUID] = []
    removed_pending: list[UUID] = []
    removed_overdue: list[UUID] = []
    for ev in pre_evals:
        if ev.disposition != LifecycleDisposition.ACTIVE:
            continue
        meta = meta_by_id.get(ev.occurrence_id)
        if meta is not None and meta.status == SlotStatus.COMPLETED:
            removed_completed.append(ev.occurrence_id)
        else:
            removed_pending.append(ev.occurrence_id)
            if meta is not None and meta.is_overdue:
                removed_overdue.append(ev.occurrence_id)

    # Entire lineage and all lineage records are hard-deleted; detached tasks survive.
    new_workspace = DeletionWorkspace(
        lineage=None,
        detached_tasks=workspace.detached_tasks,
    )
    return ScopedOperationResult(
        operation=DeletionOperation.DELETE_ALL,
        workspace=new_workspace,
        preserved_occurrence_ids=(),
        excluded_occurrence_ids=(),
        removed_completed_ids=tuple(removed_completed),
        removed_pending_ids=tuple(removed_pending),
        removed_overdue_ids=tuple(removed_overdue),
        newly_detached_tasks=(),
        added_exclusion_ranges=(),
    )


def stop_repeating(
    workspace: DeletionWorkspace,
    selected_coordinate: OccurrenceCoordinate,
    *,
    retained_segment_id: UUID | None = None,
    detached_task_ids: Mapping[UUID, UUID] | None = None,
) -> ScopedOperationResult:
    if not isinstance(workspace, DeletionWorkspace):
        raise ValueError("workspace must be a DeletionWorkspace.")
    if workspace.lineage is None:
        raise ValueError("Cannot stop repeating on a deleted lineage.")

    lineage = workspace.lineage
    seg_pos, target_tracked = _locate_active_coordinate(lineage, selected_coordinate)
    sel_idx = selected_coordinate.index
    sel_seg = target_tracked.segment

    selected_prov = target_tracked.provenance_at(sel_idx)
    selected_eval = evaluate_occurrence_lifecycle(workspace, selected_prov)
    if selected_eval.disposition != LifecycleDisposition.ACTIVE:
        raise ValueError(
            "Selected occurrence is not active and cannot anchor 'stop_repeating'."
        )

    pre_evals = evaluate_active_occurrences(workspace)
    eval_by_id = {ev.occurrence_id: ev for ev in pre_evals}
    meta_by_id = lineage.metadata_by_id
    existing_detached_task_ids = {task.task_id for task in workspace.detached_tasks}
    task_id_map = detached_task_ids or {}

    newly_detached: list[DetachedTask] = []
    new_detached_occ_ids: set[UUID] = set(lineage.detached_occurrence_ids)
    removed_pending: list[UUID] = []
    removed_overdue: list[UUID] = []
    stopped_pending_coords: list[OccurrenceCoordinate] = []
    stopped_pending_occ_ids: list[UUID] = []

    # Strictly subsequent occurrences (> original slot order) are affected;
    # selected and earlier occurrences are preserved.
    for pos, tracked, idx, prov in _active_entries(lineage):
        if (pos, idx) <= (seg_pos, sel_idx):
            continue
        occ_id = prov.occurrence_id
        ev = eval_by_id[occ_id]
        if ev.disposition != LifecycleDisposition.ACTIVE:
            continue
        meta = meta_by_id.get(occ_id)
        if meta is not None and meta.status == SlotStatus.COMPLETED:
            if occ_id not in task_id_map:
                raise ValueError(
                    "detached_task_ids must supply an independent task UUID for "
                    f"subsequent completed occurrence {occ_id}."
                )
            new_task_id = _validate_uuid(task_id_map[occ_id], "detached task_id")
            if new_task_id in existing_detached_task_ids:
                raise ValueError("Detached task_id must be unique across workspace.")
            existing_detached_task_ids.add(new_task_id)
            eff_date = (
                meta.effective_date
                if meta.effective_date is not None
                else prov.origin_nominal_date
            )
            newly_detached.append(
                DetachedTask(
                    task_id=new_task_id,
                    origin_lineage_id=lineage.lineage_id,
                    origin_occurrence_id=occ_id,
                    origin_nominal_date=prov.origin_nominal_date,
                    effective_date=eff_date,
                    status=SlotStatus.COMPLETED,
                    reason=DeletionOperation.STOP_REPEATING,
                    title=meta.title or lineage.default_title,
                )
            )
            new_detached_occ_ids.add(occ_id)
        else:
            removed_pending.append(occ_id)
            if meta is not None and meta.is_overdue:
                removed_overdue.append(occ_id)
            stopped_pending_coords.append(OccurrenceCoordinate(tracked.segment_id, idx))
            stopped_pending_occ_ids.append(occ_id)

    new_active: list[TrackedSegment] = list(lineage.active_segments[:seg_pos])
    new_retired: list[RecurrenceSegment] = list(lineage.retired_segments)
    new_stopped_ranges: list[StoppedCoordinateRange] = list(
        lineage.stopped_pending_ranges
    )

    keep_end_exclusive = sel_idx + 1
    needs_truncation = (
        keep_end_exclusive < sel_seg.slice.end_index_exclusive
        or target_tracked.is_open_ended
    )
    if needs_truncation:
        if retained_segment_id is None:
            raise ValueError(
                "retained_segment_id is required when truncating the selected "
                "segment on stop_repeating."
            )
        _validate_uuid(retained_segment_id, "retained_segment_id")
        if retained_segment_id in lineage.all_descriptor_ids:
            raise ValueError(
                "retained_segment_id cannot reuse a UUID already in the lineage."
            )
        retained_slice = SegmentSlice(sel_seg.slice.start_index, keep_end_exclusive)
        retained_seg = RecurrenceSegment(
            segment_id=retained_segment_id,
            rule=sel_seg.rule,
            slice=retained_slice,
            source=CopySourceEdge(source_segment=sel_seg, source_slice=retained_slice),
        )
        new_active.append(
            _slice_tracked_segment_for_copy(
                target_tracked, retained_seg, is_open_ended=False
            )
        )
        new_retired.append(sel_seg)
        new_stopped_ranges.append(
            StoppedCoordinateRange(
                source_segment_id=sel_seg.segment_id,
                start_index=keep_end_exclusive,
                end_index_exclusive=(
                    None
                    if target_tracked.is_open_ended
                    else sel_seg.slice.end_index_exclusive
                ),
            )
        )
    else:
        new_active.append(target_tracked)

    for following_tracked in lineage.active_segments[seg_pos + 1 :]:
        f_seg = following_tracked.segment
        new_retired.append(f_seg)
        new_stopped_ranges.append(
            StoppedCoordinateRange(
                source_segment_id=f_seg.segment_id,
                start_index=f_seg.slice.start_index,
                end_index_exclusive=(
                    None
                    if following_tracked.is_open_ended
                    else f_seg.slice.end_index_exclusive
                ),
            )
        )

    cleared_ids = set(removed_pending) | {
        task.origin_occurrence_id for task in newly_detached
    }
    new_metadata = tuple(
        item for item in lineage.slot_metadata if item.occurrence_id not in cleared_ids
    )

    stop_policy_gap = UnresolvedPolicyGap(
        policy_id=STOP_EXTENSION_POLICY_ID,
        summary=STOP_EXTENSION_POLICY_SUMMARY,
        affected_coordinates=tuple(stopped_pending_coords),
        affected_occurrence_ids=tuple(stopped_pending_occ_ids),
    )
    new_unresolved = lineage.unresolved_policies + (stop_policy_gap,)

    # Notice: NO permanent ExclusionRange is added by Stop repeating!
    new_lineage = ScopedLineageState(
        lineage_id=lineage.lineage_id,
        active_segments=tuple(new_active),
        retired_segments=tuple(new_retired),
        exclusion_ranges=lineage.exclusion_ranges,
        detached_occurrence_ids=frozenset(new_detached_occ_ids),
        slot_metadata=new_metadata,
        stopped_pending_ranges=tuple(new_stopped_ranges),
        unresolved_policies=new_unresolved,
        default_title=lineage.default_title,
    )
    new_workspace = DeletionWorkspace(
        lineage=new_lineage,
        detached_tasks=workspace.detached_tasks + tuple(newly_detached),
    )

    preserved_ids = tuple(
        item.occurrence_id
        for item in evaluate_active_occurrences(new_workspace)
        if item.disposition == LifecycleDisposition.ACTIVE
    )

    return ScopedOperationResult(
        operation=DeletionOperation.STOP_REPEATING,
        workspace=new_workspace,
        preserved_occurrence_ids=preserved_ids,
        excluded_occurrence_ids=(),
        removed_completed_ids=(),
        removed_pending_ids=tuple(removed_pending),
        removed_overdue_ids=tuple(removed_overdue),
        newly_detached_tasks=tuple(newly_detached),
        added_exclusion_ranges=(),
        unresolved_policies=(stop_policy_gap,),
    )


def move_to_inbox(
    workspace: DeletionWorkspace,
    selected_coordinate: OccurrenceCoordinate,
    *,
    detached_task_id: UUID,
) -> ScopedOperationResult:
    if not isinstance(workspace, DeletionWorkspace):
        raise ValueError("workspace must be a DeletionWorkspace.")
    if workspace.lineage is None:
        raise ValueError("Cannot detach occurrence from a deleted lineage.")

    lineage = workspace.lineage
    _, tracked = _locate_active_coordinate(lineage, selected_coordinate)
    selected_prov = tracked.provenance_at(selected_coordinate.index)
    selected_eval = evaluate_occurrence_lifecycle(workspace, selected_prov)
    if selected_eval.disposition != LifecycleDisposition.ACTIVE:
        raise ValueError("Selected occurrence is not active and cannot move to Inbox.")

    new_task_id = _validate_uuid(detached_task_id, "detached_task_id")
    if any(task.task_id == new_task_id for task in workspace.detached_tasks):
        raise ValueError("detached_task_id must be unique across workspace.")

    occ_id = selected_prov.occurrence_id
    meta = lineage.metadata_by_id.get(occ_id)
    detached_task = DetachedTask(
        task_id=new_task_id,
        origin_lineage_id=lineage.lineage_id,
        origin_occurrence_id=occ_id,
        origin_nominal_date=selected_prov.origin_nominal_date,
        effective_date=None,
        status=meta.status if meta is not None else SlotStatus.PENDING,
        reason=DeletionOperation.MOVE_TO_INBOX,
        title=(
            meta.title if meta is not None and meta.title else lineage.default_title
        ),
    )

    new_metadata = tuple(
        item for item in lineage.slot_metadata if item.occurrence_id != occ_id
    )
    new_lineage = ScopedLineageState(
        lineage_id=lineage.lineage_id,
        active_segments=lineage.active_segments,
        retired_segments=lineage.retired_segments,
        exclusion_ranges=lineage.exclusion_ranges,
        detached_occurrence_ids=lineage.detached_occurrence_ids | {occ_id},
        slot_metadata=new_metadata,
        stopped_pending_ranges=lineage.stopped_pending_ranges,
        unresolved_policies=lineage.unresolved_policies,
        default_title=lineage.default_title,
    )
    new_workspace = DeletionWorkspace(
        lineage=new_lineage,
        detached_tasks=workspace.detached_tasks + (detached_task,),
    )
    preserved_ids = tuple(
        item.occurrence_id
        for item in evaluate_active_occurrences(new_workspace)
        if item.disposition == LifecycleDisposition.ACTIVE
    )
    return ScopedOperationResult(
        operation=DeletionOperation.MOVE_TO_INBOX,
        workspace=new_workspace,
        preserved_occurrence_ids=preserved_ids,
        excluded_occurrence_ids=(),
        removed_completed_ids=(),
        removed_pending_ids=(),
        removed_overdue_ids=(),
        newly_detached_tasks=(detached_task,),
        added_exclusion_ranges=(),
    )


def delete_detached_task(
    workspace: DeletionWorkspace,
    task_id: UUID,
) -> DeletionWorkspace:
    if not isinstance(workspace, DeletionWorkspace):
        raise ValueError("workspace must be a DeletionWorkspace.")
    target_id = _validate_uuid(task_id, "task_id")

    remaining = tuple(
        task for task in workspace.detached_tasks if task.task_id != target_id
    )
    if len(remaining) == len(workspace.detached_tasks):
        raise ValueError("Unknown detached task_id.")

    # Lineage suppression markers remain completely intact.
    return DeletionWorkspace(
        lineage=workspace.lineage,
        detached_tasks=remaining,
    )


def apply_structural_rule_change(
    workspace: DeletionWorkspace,
    *,
    target_segment_id: UUID,
    target_rule: RecurrenceRule,
    target_slice: SegmentSlice,
    target_provenances: Iterable[OccurrenceProvenance],
    target_is_open_ended: bool = False,
    detached_task_ids: Mapping[UUID, UUID] | None = None,
) -> StructuralRuleChangeResult:
    if not isinstance(workspace, DeletionWorkspace):
        raise ValueError("workspace must be a DeletionWorkspace.")
    if workspace.lineage is None:
        raise ValueError("Cannot apply structural rule change to a deleted lineage.")

    lineage = workspace.lineage
    _validate_uuid(target_segment_id, "target_segment_id")
    if target_segment_id in lineage.all_descriptor_ids:
        raise ValueError(
            "target_segment_id cannot reuse a UUID already in the lineage."
        )

    if isinstance(target_provenances, (str, bytes)):
        raise ValueError("target_provenances must be an iterable.")
    target_provs = tuple(target_provenances)
    if len(target_provs) != len(target_slice):
        raise ValueError(
            "target_provenances must provide one provenance entry per target slot."
        )

    pre_evals = evaluate_active_occurrences(workspace)
    prior_prov_by_id = {ev.occurrence_id: ev.provenance for ev in pre_evals}

    seen_target_ids: set[UUID] = set()
    for expected_idx, prov in zip(
        range(target_slice.start_index, target_slice.end_index_exclusive),
        target_provs,
        strict=True,
    ):
        if prov.current_coordinate != OccurrenceCoordinate(
            target_segment_id, expected_idx
        ):
            raise ValueError(
                "Each target provenance must match its target_segment_id and index."
            )
        evaluate_occurrence_exclusion(prov, ())
        if prov.occurrence_id in seen_target_ids:
            raise ValueError(
                "Ambiguous target_provenances: duplicate occurrence_id across slots."
            )
        seen_target_ids.add(prov.occurrence_id)

        prior_prov = prior_prov_by_id.get(prov.occurrence_id)
        if prior_prov is not None:
            if (
                prov.origin_coordinate != prior_prov.origin_coordinate
                or prov.origin_nominal_date != prior_prov.origin_nominal_date
            ):
                raise ValueError(
                    "Contradictory target provenance: preserved occurrence_id "
                    "does not match prior birth coordinate or nominal date."
                )
            target_eligible = set(prov.eligible_coordinates)
            if not set(prior_prov.eligible_coordinates).issubset(target_eligible):
                raise ValueError(
                    "Missing ancestor provenance evidence: surviving target slot "
                    "must retain prior eligible provenance coordinates."
                )

    target_segment = RecurrenceSegment(
        segment_id=target_segment_id,
        rule=target_rule,
        slice=target_slice,
        source=None,
    )
    tracked_target = TrackedSegment(
        segment=target_segment,
        is_open_ended=target_is_open_ended,
        slot_provenances=target_provs,
    )

    surviving_ids = seen_target_ids
    meta_by_id = lineage.metadata_by_id
    task_id_map = detached_task_ids or {}
    existing_task_ids = {task.task_id for task in workspace.detached_tasks}

    temporarily_absent_ids: list[UUID] = []
    newly_detached: list[DetachedTask] = []
    new_detached_occ_ids: set[UUID] = set(lineage.detached_occurrence_ids)
    kept_metadata: list[TrackedSlotMetadata] = []

    for ev in pre_evals:
        occ_id = ev.occurrence_id
        if ev.disposition != LifecycleDisposition.ACTIVE:
            continue
        meta = meta_by_id.get(occ_id)
        if occ_id in surviving_ids:
            if meta is not None:
                kept_metadata.append(meta)
            continue

        # Active occurrence removed by structural rule change:
        # protected slots detach; unprotected future pending become temporarily absent.
        if meta is not None and meta.is_protected:
            if occ_id not in task_id_map:
                raise ValueError(
                    "detached_task_ids must supply an independent task UUID for "
                    f"protected removed occurrence {occ_id}."
                )
            new_task_id = _validate_uuid(task_id_map[occ_id], "detached task_id")
            if new_task_id in existing_task_ids:
                raise ValueError("Detached task_id must be unique across workspace.")
            existing_task_ids.add(new_task_id)
            eff_date = (
                meta.effective_date
                if meta.effective_date is not None
                else ev.origin_nominal_date
            )
            newly_detached.append(
                DetachedTask(
                    task_id=new_task_id,
                    origin_lineage_id=lineage.lineage_id,
                    origin_occurrence_id=occ_id,
                    origin_nominal_date=ev.origin_nominal_date,
                    effective_date=eff_date,
                    status=meta.status,
                    reason=DeletionOperation.STRUCTURAL_RULE_CHANGE,
                    title=meta.title or lineage.default_title,
                )
            )
            new_detached_occ_ids.add(occ_id)
        else:
            temporarily_absent_ids.append(occ_id)

    new_retired = lineage.retired_segments + tuple(
        tracked.segment for tracked in lineage.active_segments
    )
    new_lineage = ScopedLineageState(
        lineage_id=lineage.lineage_id,
        active_segments=(tracked_target,),
        retired_segments=new_retired,
        exclusion_ranges=lineage.exclusion_ranges,
        detached_occurrence_ids=frozenset(new_detached_occ_ids),
        slot_metadata=tuple(kept_metadata),
        stopped_pending_ranges=lineage.stopped_pending_ranges,
        unresolved_policies=lineage.unresolved_policies,
        default_title=lineage.default_title,
    )
    new_workspace = DeletionWorkspace(
        lineage=new_lineage,
        detached_tasks=workspace.detached_tasks + tuple(newly_detached),
    )

    # Evaluate every target slot against V05 exclusion ranges and detached markers.
    batch = evaluate_exclusion_batch(target_provs, new_lineage.exclusion_ranges)
    new_meta_by_id = new_lineage.metadata_by_id
    evaluated_slots: list[EvaluatedOccurrence] = []
    permanently_excluded_ids: list[UUID] = []

    for exc_res in batch.results:
        occ_id = exc_res.occurrence_id
        if occ_id in new_lineage.detached_occurrence_ids:
            evaluated_slots.append(
                EvaluatedOccurrence(
                    provenance=exc_res.provenance,
                    disposition=LifecycleDisposition.DETACHED,
                    status=None,
                    effective_date=None,
                    matching_exclusion_ranges=exc_res.matching_ranges,
                    is_protected=False,
                )
            )
        elif exc_res.disposition == OccurrenceDisposition.PERMANENTLY_EXCLUDED:
            permanently_excluded_ids.append(occ_id)
            evaluated_slots.append(
                EvaluatedOccurrence(
                    provenance=exc_res.provenance,
                    disposition=LifecycleDisposition.PERMANENTLY_EXCLUDED,
                    status=None,
                    effective_date=None,
                    matching_exclusion_ranges=exc_res.matching_ranges,
                    is_protected=False,
                )
            )
        else:
            meta = new_meta_by_id.get(occ_id)
            eff_date = (
                meta.effective_date
                if meta is not None and meta.effective_date is not None
                else segment_nominal_date_at(
                    target_segment,
                    exc_res.provenance.current_coordinate.index,  # type: ignore[union-attr]
                )
            )
            evaluated_slots.append(
                EvaluatedOccurrence(
                    provenance=exc_res.provenance,
                    disposition=LifecycleDisposition.ACTIVE,
                    status=meta.status if meta is not None else SlotStatus.PENDING,
                    effective_date=eff_date,
                    matching_exclusion_ranges=(),
                    is_protected=meta.is_protected if meta is not None else False,
                )
            )

    return StructuralRuleChangeResult(
        workspace=new_workspace,
        evaluated_target_slots=tuple(evaluated_slots),
        temporarily_absent_ids=tuple(temporarily_absent_ids),
        permanently_excluded_ids=tuple(permanently_excluded_ids),
        newly_detached_tasks=tuple(newly_detached),
    )


def evaluate_lineage_extension(
    workspace: DeletionWorkspace,
    candidate_provenances: Iterable[OccurrenceProvenance],
) -> ExtensionEvaluationResult:
    """Evaluate candidate occurrences introduced when extending a lineage.

    - Reuses V05's exclusion batch oracle to keep permanently excluded slots
      suppressed while leaving newly introduced independent identities active.
    - Keeps previously detached slots permanently suppressed.
    - Explicitly surfaces the unresolved G2 stop/extension policy when a
      candidate crosses a stopped-removed pending suffix rather than inventing
      either active regeneration or permanent exclusion.
    """
    if not isinstance(workspace, DeletionWorkspace):
        raise ValueError("workspace must be a DeletionWorkspace.")
    if workspace.lineage is None:
        raise ValueError("Cannot extend a deleted lineage.")

    lineage = workspace.lineage
    batch = evaluate_exclusion_batch(candidate_provenances, lineage.exclusion_ranges)
    meta_by_id = lineage.metadata_by_id

    evaluated: list[EvaluatedOccurrence] = []
    unresolved_coords: list[OccurrenceCoordinate] = []
    unresolved_occ_ids: list[UUID] = []

    for exc_res in batch.results:
        prov = exc_res.provenance
        occ_id = prov.occurrence_id

        if occ_id in lineage.detached_occurrence_ids:
            evaluated.append(
                EvaluatedOccurrence(
                    provenance=prov,
                    disposition=LifecycleDisposition.DETACHED,
                    status=None,
                    effective_date=None,
                    matching_exclusion_ranges=exc_res.matching_ranges,
                    is_protected=False,
                )
            )
            continue

        if exc_res.disposition == OccurrenceDisposition.PERMANENTLY_EXCLUDED:
            evaluated.append(
                EvaluatedOccurrence(
                    provenance=prov,
                    disposition=LifecycleDisposition.PERMANENTLY_EXCLUDED,
                    status=None,
                    effective_date=None,
                    matching_exclusion_ranges=exc_res.matching_ranges,
                    is_protected=False,
                )
            )
            continue

        # Check whether an in-scope provenance coordinate crosses a stopped-pending
        # suffix. Do NOT invent active or permanently_excluded semantics; surface G2.
        matched_stopped_coords = tuple(
            coord
            for coord in prov.eligible_coordinates
            if any(
                stopped.contains_coordinate(coord)
                for stopped in lineage.stopped_pending_ranges
            )
        )
        if matched_stopped_coords:
            gap = UnresolvedPolicyGap(
                policy_id=STOP_EXTENSION_POLICY_ID,
                summary=STOP_EXTENSION_POLICY_SUMMARY,
                affected_coordinates=matched_stopped_coords,
                affected_occurrence_ids=(occ_id,),
            )
            unresolved_coords.extend(matched_stopped_coords)
            unresolved_occ_ids.append(occ_id)
            evaluated.append(
                EvaluatedOccurrence(
                    provenance=prov,
                    disposition=LifecycleDisposition.STOPPED_PENDING_REMOVED,
                    status=None,
                    effective_date=None,
                    matching_exclusion_ranges=(),
                    is_protected=False,
                    unresolved_policy=gap,
                )
            )
            continue

        if exc_res.disposition == OccurrenceDisposition.TEMPORARILY_ABSENT:
            evaluated.append(
                EvaluatedOccurrence(
                    provenance=prov,
                    disposition=LifecycleDisposition.TEMPORARILY_ABSENT,
                    status=None,
                    effective_date=None,
                    matching_exclusion_ranges=(),
                    is_protected=False,
                )
            )
            continue

        meta = meta_by_id.get(occ_id)
        eff_date = (
            meta.effective_date
            if meta is not None and meta.effective_date is not None
            else prov.origin_nominal_date
        )
        evaluated.append(
            EvaluatedOccurrence(
                provenance=prov,
                disposition=LifecycleDisposition.ACTIVE,
                status=meta.status if meta is not None else SlotStatus.PENDING,
                effective_date=eff_date,
                matching_exclusion_ranges=(),
                is_protected=meta.is_protected if meta is not None else False,
            )
        )

    unresolved_policies: tuple[UnresolvedPolicyGap, ...] = ()
    if unresolved_occ_ids:
        unresolved_policies = (
            UnresolvedPolicyGap(
                policy_id=STOP_EXTENSION_POLICY_ID,
                summary=STOP_EXTENSION_POLICY_SUMMARY,
                affected_coordinates=tuple(dict.fromkeys(unresolved_coords)),
                affected_occurrence_ids=tuple(unresolved_occ_ids),
            ),
        )

    return ExtensionEvaluationResult(
        evaluated_candidates=tuple(evaluated),
        unresolved_policies=unresolved_policies,
    )


def build_independent_slot_provenance(
    segment: RecurrenceSegment,
    index: int,
    *,
    is_present: bool = True,
) -> OccurrenceProvenance:
    """Convenience helper for independent newly introduced segment slots."""
    if not isinstance(segment, RecurrenceSegment):
        raise ValueError("segment must be a RecurrenceSegment.")
    if segment.source is not None:
        raise ValueError(
            "Independent segment must not carry a copy source edge to an older "
            "descriptor."
        )
    # Delegates canonical UUIDv5 and provenance construction to V05.
    return build_copy_segment_provenance(segment, index, is_present=is_present)


def occurrence_identity_for_slot(segment: RecurrenceSegment, index: int) -> UUID:
    return resolve_occurrence_identity(segment, index)
