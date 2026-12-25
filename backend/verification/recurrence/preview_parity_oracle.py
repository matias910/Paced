from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from uuid import UUID, uuid5

from verification.recurrence.effective_state_oracle import (
    UNSET,
    DetachedTaskSnapshot,
    EffectiveSegmentDefaults,
    EffortLevel,
    LogicalSlotOrder,
    OccurrenceReminderMode,
    OccurrenceSchedule,
    OccurrenceSlotIdentity,
    OccurrenceStateRecord,
    PriorityLevel,
    ReminderSpec,
    ScheduleTemplate,
    SegmentReminderConfig,
    _UnsetType,
    apply_structural_removal,
    edit_occurrence_overrides,
    make_suppression_tombstone,
    resolve_occurrence,
    update_segment_defaults,
)
from verification.recurrence.exclusion_range_oracle import (
    ExclusionRange,
    OccurrenceDisposition,
    build_copy_segment_provenance,
    evaluate_occurrence_exclusion,
)
from verification.recurrence.multipath_restoration_oracle import (
    AncestryPathCandidate,
    preview_multipath_restoration,
)
from verification.recurrence.scoped_deletion_oracle import (
    LifecycleDisposition,
    SlotStatus,
)
from verification.recurrence.segment_oracle import (
    CopySourceEdge,
    OccurrenceCoordinate,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
    map_copied_coordinate,
    resolve_occurrence_identity,
    segment_nominal_date_at,
)
from verification.recurrence.structural_mapping_oracle import (
    SourceSelection,
    preview_multi_source_date_mapping,
)

# Deterministic namespace used ONLY by this pure in-memory verification fixture
# when tests do not explicitly inject replacement segment / detached task IDs.
_VERIFICATION_ALLOC_NS = UUID("6f3c8e7c-4f2d-4c5c-9c8b-1a2b3c4d5e6f")


class PlannedOperation(StrEnum):
    EDIT_NONSTRUCTURAL = "edit_nonstructural"
    EDIT_STRUCTURAL = "edit_structural"
    DELETE = "delete"
    STOP_REPEATING = "stop_repeating"
    MOVE_TO_INBOX = "move_to_inbox"


class PlanScope(StrEnum):
    THIS = "this"
    THIS_AND_FOLLOWING = "this_and_following"
    ALL = "all"


class PlanRejectionReason(StrEnum):
    OWNER_MISMATCH = "owner_mismatch"
    LINEAGE_NOT_FOUND = "lineage_not_found"
    OCCURRENCE_MISMATCH = "occurrence_mismatch"
    OPERATION_MISMATCH = "operation_mismatch"
    SCOPE_MISMATCH = "scope_mismatch"
    PARAMETERS_MISMATCH = "parameters_mismatch"
    TIMEZONE_MISMATCH = "timezone_mismatch"
    STALE_VERSION = "stale_version"
    PLAN_EXPIRED = "plan_expired"
    IMPACT_DRIFT = "impact_drift"
    AMBIGUOUS_PROVENANCE = "ambiguous_provenance"
    INVALID_OPERATION_SCOPE = "invalid_operation_scope"


class FailureStage(StrEnum):
    AFTER_SEGMENT_STAGING = "after_segment_staging"
    AFTER_STATE_RECONCILIATION = "after_state_reconciliation"
    BEFORE_VERSION_BUMP = "before_version_bump"


class PlanValidationError(ValueError):
    def __init__(self, reason: PlanRejectionReason, detail: str) -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"[{reason.value}] {detail}")


class SimulatedCommitFailureError(RuntimeError):
    def __init__(self, stage: FailureStage) -> None:
        self.stage = stage
        super().__init__(f"Simulated commit failure at stage '{stage.value}'.")


def _validate_uuid(value: object, name: str) -> UUID:
    if not isinstance(value, UUID):
        raise ValueError(f"{name} must be a UUID.")
    return value


def _validate_positive_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer.")
    return value


def _validate_aware_utc(value: object, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError(f"{name} must be a timezone-aware datetime.")
    return value.astimezone(timezone.utc)


def _derive_id(prefix: str, *parts: object) -> UUID:
    payload = "|".join([prefix, *(str(p) for p in parts)])
    return uuid5(_VERIFICATION_ALLOC_NS, payload)


@dataclass(frozen=True, slots=True)
class PlannedSegment:
    segment: RecurrenceSegment
    defaults: EffectiveSegmentDefaults
    is_open_ended: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.segment, RecurrenceSegment):
            raise ValueError("segment must be a RecurrenceSegment.")
        if not isinstance(self.defaults, EffectiveSegmentDefaults):
            raise ValueError("defaults must be an EffectiveSegmentDefaults.")
        if not isinstance(self.is_open_ended, bool):
            raise ValueError("is_open_ended must be a boolean.")
        if self.is_open_ended and (
            self.segment.rule.end_date is not None
            or self.segment.rule.max_occurrences is not None
        ):
            raise ValueError(
                "is_open_ended requires a rule with no end_date or max_occurrences."
            )

    @property
    def segment_id(self) -> UUID:
        return self.segment.segment_id

    @property
    def slice(self) -> SegmentSlice:
        return self.segment.slice


@dataclass(frozen=True, slots=True)
class RecurrenceWorkspaceState:
    owner_id: UUID
    series_id: UUID
    version: int
    active_segments: tuple[PlannedSegment, ...]
    retired_segments: tuple[RecurrenceSegment, ...] = ()
    exclusion_ranges: tuple[ExclusionRange, ...] = ()
    states: tuple[OccurrenceStateRecord, ...] = ()
    detached_tasks: tuple[DetachedTaskSnapshot, ...] = ()
    lineage_deleted: bool = False

    def __post_init__(self) -> None:
        _validate_uuid(self.owner_id, "owner_id")
        _validate_uuid(self.series_id, "series_id")
        _validate_positive_int(self.version, "version")
        if not isinstance(self.lineage_deleted, bool):
            raise ValueError("lineage_deleted must be a boolean.")
        if self.lineage_deleted and (
            self.active_segments
            or self.retired_segments
            or self.exclusion_ranges
            or self.states
        ):
            raise ValueError(
                "Deleted lineage must not retain segments, exclusions, or states."
            )
        seen_seg_ids: set[UUID] = set()
        for pos, seg in enumerate(self.active_segments):
            if not isinstance(seg, PlannedSegment):
                raise ValueError("active_segments must contain PlannedSegment items.")
            if seg.segment_id in seen_seg_ids:
                raise ValueError("Duplicate active segment UUID.")
            if seg.is_open_ended and pos != len(self.active_segments) - 1:
                raise ValueError(
                    "Open-ended segment cannot be followed by another active segment."
                )
            seen_seg_ids.add(seg.segment_id)
        for ret in self.retired_segments:
            if not isinstance(ret, RecurrenceSegment):
                raise ValueError("retired_segments must contain RecurrenceSegment.")
            if ret.segment_id in seen_seg_ids:
                raise ValueError("Duplicate or reused segment UUID in lineage.")
            seen_seg_ids.add(ret.segment_id)
        seen_state_ids: set[UUID] = set()
        for st in self.states:
            if not isinstance(st, OccurrenceStateRecord):
                raise ValueError("states must contain OccurrenceStateRecord items.")
            if st.occurrence_id in seen_state_ids:
                raise ValueError("Duplicate state record for occurrence_id.")
            seen_state_ids.add(st.occurrence_id)

    @property
    def states_by_id(self) -> dict[UUID, OccurrenceStateRecord]:
        return {st.occurrence_id: st for st in self.states}

    @property
    def all_descriptor_ids(self) -> frozenset[UUID]:
        ids: set[UUID] = set()
        for planned in self.active_segments:
            curr: RecurrenceSegment | None = planned.segment
            while curr is not None:
                ids.add(curr.segment_id)
                curr = curr.source.source_segment if curr.source is not None else None
        for ret in self.retired_segments:
            curr = ret
            while curr is not None:
                ids.add(curr.segment_id)
                curr = curr.source.source_segment if curr.source is not None else None
        return frozenset(ids)


@dataclass(frozen=True, slots=True)
class MutationChanges:
    title: str | _UnsetType = UNSET
    description: str | None | _UnsetType = UNSET
    category_id: UUID | None | _UnsetType = UNSET
    priority: PriorityLevel | None | _UnsetType = UNSET
    effort: EffortLevel | None | _UnsetType = UNSET
    schedule: OccurrenceSchedule | _UnsetType = UNSET
    schedule_template: ScheduleTemplate | _UnsetType = UNSET
    reminder: SegmentReminderConfig | _UnsetType = UNSET
    reminder_mode: OccurrenceReminderMode | _UnsetType = UNSET
    custom_reminder: ReminderSpec | None | _UnsetType = UNSET
    target_rule: RecurrenceRule | None = None
    target_slice: SegmentSlice | None = None
    target_is_open_ended: bool = False
    explicit_anchor_source_coordinate: OccurrenceCoordinate | None = None
    multipath_candidates: tuple[AncestryPathCandidate, ...] = ()


@dataclass(frozen=True, slots=True)
class NormalizedMutationChanges:
    title: str | _UnsetType = UNSET
    description: str | None | _UnsetType = UNSET
    category_id: UUID | None | _UnsetType = UNSET
    priority: PriorityLevel | None | _UnsetType = UNSET
    effort: EffortLevel | None | _UnsetType = UNSET
    schedule: OccurrenceSchedule | _UnsetType = UNSET
    schedule_template: ScheduleTemplate | _UnsetType = UNSET
    reminder: SegmentReminderConfig | _UnsetType = UNSET
    reminder_mode: OccurrenceReminderMode | _UnsetType = UNSET
    custom_reminder: ReminderSpec | None | _UnsetType = UNSET
    target_rule: RecurrenceRule | None = None
    target_slice: SegmentSlice | None = None
    target_is_open_ended: bool = False
    explicit_anchor_source_coordinate: OccurrenceCoordinate | None = None
    multipath_candidates: tuple[AncestryPathCandidate, ...] = ()


def normalize_mutation_changes(
    changes: MutationChanges | NormalizedMutationChanges,
) -> NormalizedMutationChanges:
    if isinstance(changes, NormalizedMutationChanges):
        return changes
    if not isinstance(changes, MutationChanges):
        raise ValueError("changes must be a MutationChanges instance.")

    norm_title: str | _UnsetType = UNSET
    if not isinstance(changes.title, _UnsetType):
        if not isinstance(changes.title, str) or not changes.title.strip():
            raise ValueError("title must be a non-empty string.")
        norm_title = changes.title.strip()

    norm_desc: str | None | _UnsetType = UNSET
    if not isinstance(changes.description, _UnsetType):
        if changes.description is None:
            norm_desc = None
        elif isinstance(changes.description, str):
            norm_desc = changes.description.strip()
        else:
            raise ValueError("description must be a string or None.")

    norm_cat: UUID | None | _UnsetType = UNSET
    if not isinstance(changes.category_id, _UnsetType):
        norm_cat = (
            None
            if changes.category_id is None
            else _validate_uuid(changes.category_id, "category_id")
        )

    norm_prio: PriorityLevel | None | _UnsetType = UNSET
    if not isinstance(changes.priority, _UnsetType):
        norm_prio = (
            None if changes.priority is None else PriorityLevel(changes.priority)
        )

    norm_effort: EffortLevel | None | _UnsetType = UNSET
    if not isinstance(changes.effort, _UnsetType):
        norm_effort = None if changes.effort is None else EffortLevel(changes.effort)

    norm_rm_mode: OccurrenceReminderMode | _UnsetType = UNSET
    if not isinstance(changes.reminder_mode, _UnsetType):
        norm_rm_mode = OccurrenceReminderMode(changes.reminder_mode)

    sorted_cands = tuple(
        sorted(
            changes.multipath_candidates,
            key=lambda c: (
                c.path_id,
                c.channel.value,
                c.nominal_date,
                str(c.occurrence_id),
            ),
        )
    )

    return NormalizedMutationChanges(
        title=norm_title,
        description=norm_desc,
        category_id=norm_cat,
        priority=norm_prio,
        effort=norm_effort,
        schedule=changes.schedule,
        schedule_template=changes.schedule_template,
        reminder=changes.reminder,
        reminder_mode=norm_rm_mode,
        custom_reminder=changes.custom_reminder,
        target_rule=changes.target_rule,
        target_slice=changes.target_slice,
        target_is_open_ended=changes.target_is_open_ended,
        explicit_anchor_source_coordinate=changes.explicit_anchor_source_coordinate,
        multipath_candidates=sorted_cands,
    )


@dataclass(frozen=True, slots=True)
class MutationRequest:
    owner_id: UUID
    series_id: UUID
    selected_occurrence_id: UUID
    selected_coordinate: OccurrenceCoordinate
    operation: PlannedOperation
    scope: PlanScope
    changes: MutationChanges = MutationChanges()

    def __post_init__(self) -> None:
        _validate_uuid(self.owner_id, "owner_id")
        _validate_uuid(self.series_id, "series_id")
        _validate_uuid(self.selected_occurrence_id, "selected_occurrence_id")
        if not isinstance(self.selected_coordinate, OccurrenceCoordinate):
            raise ValueError("selected_coordinate must be an OccurrenceCoordinate.")
        object.__setattr__(self, "operation", PlannedOperation(self.operation))
        object.__setattr__(self, "scope", PlanScope(self.scope))
        if not isinstance(self.changes, MutationChanges):
            raise ValueError("changes must be a MutationChanges.")


@dataclass(frozen=True, slots=True)
class OperationImpactSummary:
    affected_slot_count: int
    is_unbounded_affected: bool
    preserved_occurrence_ids: tuple[UUID, ...]
    modified_occurrence_ids: tuple[UUID, ...]
    protected_detached_ids: tuple[UUID, ...]
    invalidated_future_pending_ids: tuple[UUID, ...]
    removed_overdue_ids: tuple[UUID, ...]
    removed_completed_ids: tuple[UUID, ...]
    excluded_occurrence_ids: tuple[UUID, ...]
    newly_created_slot_count: int
    added_exclusion_ranges: tuple[ExclusionRange, ...]
    deletes_entire_lineage: bool


@dataclass(frozen=True, slots=True)
class MutationPlan:
    """Pure verification binding for preview/commit parity (no token signing)."""

    owner_id: UUID
    series_id: UUID
    selected_occurrence_id: UUID
    selected_coordinate: OccurrenceCoordinate
    operation: PlannedOperation
    scope: PlanScope
    normalized_changes: NormalizedMutationChanges
    expected_version: int
    preview_as_of: datetime
    display_timezone: str
    impact: OperationImpactSummary
    expires_at: datetime

    def __post_init__(self) -> None:
        _validate_uuid(self.owner_id, "owner_id")
        _validate_uuid(self.series_id, "series_id")
        _validate_uuid(self.selected_occurrence_id, "selected_occurrence_id")
        _validate_positive_int(self.expected_version, "expected_version")
        p_utc = _validate_aware_utc(self.preview_as_of, "preview_as_of")
        e_utc = _validate_aware_utc(self.expires_at, "expires_at")
        if e_utc <= p_utc:
            raise ValueError("expires_at must be strictly after preview_as_of.")
        object.__setattr__(self, "preview_as_of", p_utc)
        object.__setattr__(self, "expires_at", e_utc)


@dataclass(frozen=True, slots=True)
class CommitResult:
    state: RecurrenceWorkspaceState
    applied_impact: OperationImpactSummary
    previous_version: int
    new_version: int


def _range_sort_key(item: ExclusionRange) -> tuple[str, int, int, int]:
    return (
        str(item.source_segment_id),
        item.start_index,
        1 if item.end_index_exclusive is None else 0,
        -1 if item.end_index_exclusive is None else item.end_index_exclusive,
    )


def _merge_ranges(
    existing: tuple[ExclusionRange, ...],
    added: tuple[ExclusionRange, ...],
) -> tuple[ExclusionRange, ...]:
    return tuple(sorted(set(existing) | set(added), key=_range_sort_key))


def _sort_states(
    states_map: Mapping[UUID, OccurrenceStateRecord],
) -> tuple[OccurrenceStateRecord, ...]:
    return tuple(
        states_map[k] for k in sorted(states_map.keys(), key=lambda uid: str(uid))
    )


def _build_slot_identity(
    planned: PlannedSegment,
    seg_pos: int,
    idx: int,
) -> OccurrenceSlotIdentity:
    origin_coord = map_copied_coordinate(planned.segment, idx)
    nom_date = segment_nominal_date_at(planned.segment, idx)
    occ_id = resolve_occurrence_identity(planned.segment, idx)
    return OccurrenceSlotIdentity(
        occurrence_id=occ_id,
        origin_coordinate=origin_coord,
        origin_nominal_date=nom_date,
        current_coordinate=OccurrenceCoordinate(planned.segment_id, idx),
        logical_order=LogicalSlotOrder(segment_order=seg_pos, slot_index=idx),
    )


def _is_active_slot(
    state: RecurrenceWorkspaceState,
    planned: PlannedSegment,
    idx: int,
    states_map: Mapping[UUID, OccurrenceStateRecord],
) -> bool:
    prov = build_copy_segment_provenance(planned.segment, idx, is_present=True)
    exc = evaluate_occurrence_exclusion(prov, state.exclusion_ranges)
    if exc.disposition != OccurrenceDisposition.ACTIVE:
        return False
    existing = states_map.get(prov.occurrence_id)
    if existing is not None and existing.disposition != LifecycleDisposition.ACTIVE:
        return False
    return True


def _validate_operation_scope_and_changes(
    operation: PlannedOperation,
    scope: PlanScope,
    norm: NormalizedMutationChanges,
) -> None:
    if operation == PlannedOperation.MOVE_TO_INBOX and scope != PlanScope.THIS:
        raise PlanValidationError(
            PlanRejectionReason.INVALID_OPERATION_SCOPE,
            "move_to_inbox requires 'this' scope.",
        )
    if (
        operation == PlannedOperation.STOP_REPEATING
        and scope != PlanScope.THIS_AND_FOLLOWING
    ):
        raise PlanValidationError(
            PlanRejectionReason.INVALID_OPERATION_SCOPE,
            "stop_repeating requires 'this_and_following' scope.",
        )
    if operation == PlannedOperation.EDIT_STRUCTURAL:
        if scope == PlanScope.THIS:
            raise PlanValidationError(
                PlanRejectionReason.INVALID_OPERATION_SCOPE,
                "Structural edits cannot use 'this' scope.",
            )
        if norm.target_rule is None or norm.target_slice is None:
            raise PlanValidationError(
                PlanRejectionReason.INVALID_OPERATION_SCOPE,
                "Structural edits require target_rule and target_slice.",
            )
    if operation == PlannedOperation.EDIT_NONSTRUCTURAL:
        if norm.target_rule is not None or norm.target_slice is not None:
            raise PlanValidationError(
                PlanRejectionReason.INVALID_OPERATION_SCOPE,
                "Nonstructural edits cannot provide target_rule or target_slice.",
            )
        if scope == PlanScope.THIS and not isinstance(
            norm.schedule_template, _UnsetType
        ):
            raise PlanValidationError(
                PlanRejectionReason.INVALID_OPERATION_SCOPE,
                "Single-occurrence edits must use schedule, not schedule_template.",
            )
        if scope != PlanScope.THIS and not isinstance(norm.schedule, _UnsetType):
            raise PlanValidationError(
                PlanRejectionReason.INVALID_OPERATION_SCOPE,
                "Series-scope edits must use schedule_template, not schedule.",
            )


def _locate_and_verify_selected(
    state: RecurrenceWorkspaceState,
    request: MutationRequest,
) -> tuple[int, PlannedSegment, OccurrenceSlotIdentity]:
    if request.owner_id != state.owner_id:
        raise PlanValidationError(
            PlanRejectionReason.OWNER_MISMATCH,
            "Request owner_id does not match workspace owner.",
        )
    if request.series_id != state.series_id or state.lineage_deleted:
        raise PlanValidationError(
            PlanRejectionReason.LINEAGE_NOT_FOUND,
            "Target recurring series was not found or has been deleted.",
        )

    coord = request.selected_coordinate
    seg_pos: int | None = None
    planned: PlannedSegment | None = None
    for pos, item in enumerate(state.active_segments):
        if item.segment_id == coord.segment_id:
            if coord.index not in item.slice:
                raise PlanValidationError(
                    PlanRejectionReason.OCCURRENCE_MISMATCH,
                    "selected_coordinate index lies outside active segment slice.",
                )
            seg_pos = pos
            planned = item
            break

    if seg_pos is None or planned is None:
        raise PlanValidationError(
            PlanRejectionReason.OCCURRENCE_MISMATCH,
            "selected_coordinate does not reference an active segment.",
        )

    slot = _build_slot_identity(planned, seg_pos, coord.index)
    if slot.occurrence_id != request.selected_occurrence_id:
        raise PlanValidationError(
            PlanRejectionReason.OCCURRENCE_MISMATCH,
            "selected_occurrence_id does not match canonical slot identity.",
        )

    states_map = state.states_by_id
    if not _is_active_slot(state, planned, coord.index, states_map):
        raise PlanValidationError(
            PlanRejectionReason.OCCURRENCE_MISMATCH,
            "Selected occurrence is no longer active.",
        )

    return seg_pos, planned, slot


def _compute_mutation_transition(
    state: RecurrenceWorkspaceState,
    request: MutationRequest,
    norm: NormalizedMutationChanges,
    *,
    as_of: datetime,
    display_timezone: str,
    failure_stage: FailureStage | None = None,
) -> tuple[OperationImpactSummary, RecurrenceWorkspaceState]:
    _validate_operation_scope_and_changes(request.operation, request.scope, norm)
    seg_pos, target_planned, selected_slot = _locate_and_verify_selected(state, request)
    states_map = state.states_by_id
    sel_idx = request.selected_coordinate.index
    next_version = state.version + 1

    # ------------------------------------------------------------------
    # 1. DELETE (THIS / THIS_AND_FOLLOWING / ALL)
    # ------------------------------------------------------------------
    if request.operation == PlannedOperation.DELETE:
        if request.scope == PlanScope.THIS:
            new_range = ExclusionRange(target_planned.segment_id, sel_idx, sel_idx + 1)
            new_states = dict(states_map)
            existing_sel = new_states.get(selected_slot.occurrence_id)
            res_sel = resolve_occurrence(
                selected_slot,
                target_planned.defaults,
                existing_sel,
                as_of=as_of,
                display_timezone=display_timezone,
            )
            new_states[selected_slot.occurrence_id] = make_suppression_tombstone(
                selected_slot, LifecycleDisposition.PERMANENTLY_EXCLUDED
            )
            if failure_stage == FailureStage.AFTER_STATE_RECONCILIATION:
                raise SimulatedCommitFailureError(failure_stage)

            preserved: list[UUID] = []
            for p_idx, seg in enumerate(state.active_segments):
                for i in range(seg.slice.start_index, seg.slice.end_index_exclusive):
                    if (p_idx, i) == (seg_pos, sel_idx):
                        continue
                    if _is_active_slot(state, seg, i, states_map):
                        preserved.append(resolve_occurrence_identity(seg.segment, i))

            if failure_stage == FailureStage.BEFORE_VERSION_BUMP:
                raise SimulatedCommitFailureError(failure_stage)

            impact = OperationImpactSummary(
                affected_slot_count=1,
                is_unbounded_affected=False,
                preserved_occurrence_ids=tuple(preserved),
                modified_occurrence_ids=(),
                protected_detached_ids=(),
                invalidated_future_pending_ids=(),
                removed_overdue_ids=(
                    (selected_slot.occurrence_id,) if res_sel.is_overdue else ()
                ),
                removed_completed_ids=(
                    (selected_slot.occurrence_id,)
                    if res_sel.status == SlotStatus.COMPLETED
                    else ()
                ),
                excluded_occurrence_ids=(selected_slot.occurrence_id,),
                newly_created_slot_count=0,
                added_exclusion_ranges=(new_range,),
                deletes_entire_lineage=False,
            )
            next_state = RecurrenceWorkspaceState(
                owner_id=state.owner_id,
                series_id=state.series_id,
                version=next_version,
                active_segments=state.active_segments,
                retired_segments=state.retired_segments,
                exclusion_ranges=_merge_ranges(state.exclusion_ranges, (new_range,)),
                states=_sort_states(new_states),
                detached_tasks=state.detached_tasks,
            )
            return impact, next_state

        if request.scope == PlanScope.THIS_AND_FOLLOWING:
            new_active: list[PlannedSegment] = list(state.active_segments[:seg_pos])
            new_retired: list[RecurrenceSegment] = list(state.retired_segments)
            added_ranges: list[ExclusionRange] = []
            unbounded = False

            sel_seg = target_planned.segment
            if sel_idx > sel_seg.slice.start_index:
                ret_id = _derive_id("ret", sel_seg.segment_id, sel_idx, state.version)
                earlier_slice = SegmentSlice(sel_seg.slice.start_index, sel_idx)
                retained = RecurrenceSegment(
                    segment_id=ret_id,
                    rule=sel_seg.rule,
                    slice=earlier_slice,
                    source=CopySourceEdge(sel_seg, earlier_slice),
                )
                new_active.append(
                    PlannedSegment(retained, target_planned.defaults, False)
                )
            new_retired.append(sel_seg)
            if target_planned.is_open_ended:
                unbounded = True
            added_ranges.append(
                ExclusionRange(
                    sel_seg.segment_id,
                    sel_idx,
                    None
                    if target_planned.is_open_ended
                    else sel_seg.slice.end_index_exclusive,
                )
            )
            for f_seg in state.active_segments[seg_pos + 1 :]:
                new_retired.append(f_seg.segment)
                if f_seg.is_open_ended:
                    unbounded = True
                added_ranges.append(
                    ExclusionRange(
                        f_seg.segment_id,
                        f_seg.slice.start_index,
                        None
                        if f_seg.is_open_ended
                        else f_seg.slice.end_index_exclusive,
                    )
                )

            if failure_stage == FailureStage.AFTER_SEGMENT_STAGING:
                raise SimulatedCommitFailureError(failure_stage)

            new_states = dict(states_map)
            preserved = []
            excluded: list[UUID] = []
            removed_completed: list[UUID] = []
            removed_overdue: list[UUID] = []

            for p_idx, seg in enumerate(state.active_segments):
                for i in range(seg.slice.start_index, seg.slice.end_index_exclusive):
                    if not _is_active_slot(state, seg, i, states_map):
                        continue
                    slot = _build_slot_identity(seg, p_idx, i)
                    if (p_idx, i) < (seg_pos, sel_idx):
                        preserved.append(slot.occurrence_id)
                    else:
                        res = resolve_occurrence(
                            slot,
                            seg.defaults,
                            states_map.get(slot.occurrence_id),
                            as_of=as_of,
                            display_timezone=display_timezone,
                        )
                        excluded.append(slot.occurrence_id)
                        if res.status == SlotStatus.COMPLETED:
                            removed_completed.append(slot.occurrence_id)
                        elif res.is_overdue:
                            removed_overdue.append(slot.occurrence_id)
                        new_states.pop(slot.occurrence_id, None)

            if failure_stage == FailureStage.AFTER_STATE_RECONCILIATION:
                raise SimulatedCommitFailureError(failure_stage)
            if failure_stage == FailureStage.BEFORE_VERSION_BUMP:
                raise SimulatedCommitFailureError(failure_stage)

            added_tuple = tuple(added_ranges)
            impact = OperationImpactSummary(
                affected_slot_count=len(excluded),
                is_unbounded_affected=unbounded,
                preserved_occurrence_ids=tuple(preserved),
                modified_occurrence_ids=(),
                protected_detached_ids=(),
                invalidated_future_pending_ids=(),
                removed_overdue_ids=tuple(removed_overdue),
                removed_completed_ids=tuple(removed_completed),
                excluded_occurrence_ids=tuple(excluded),
                newly_created_slot_count=0,
                added_exclusion_ranges=added_tuple,
                deletes_entire_lineage=False,
            )
            next_state = RecurrenceWorkspaceState(
                owner_id=state.owner_id,
                series_id=state.series_id,
                version=next_version,
                active_segments=tuple(new_active),
                retired_segments=tuple(new_retired),
                exclusion_ranges=_merge_ranges(state.exclusion_ranges, added_tuple),
                states=_sort_states(new_states),
                detached_tasks=state.detached_tasks,
            )
            return impact, next_state

        # PlanScope.ALL: hard-delete entire lineage; detached tasks survive
        unbounded = any(seg.is_open_ended for seg in state.active_segments)
        removed_completed = []
        removed_overdue = []
        affected_all = 0
        for p_idx, seg in enumerate(state.active_segments):
            for i in range(seg.slice.start_index, seg.slice.end_index_exclusive):
                if not _is_active_slot(state, seg, i, states_map):
                    continue
                affected_all += 1
                slot = _build_slot_identity(seg, p_idx, i)
                res = resolve_occurrence(
                    slot,
                    seg.defaults,
                    states_map.get(slot.occurrence_id),
                    as_of=as_of,
                    display_timezone=display_timezone,
                )
                if res.status == SlotStatus.COMPLETED:
                    removed_completed.append(slot.occurrence_id)
                elif res.is_overdue:
                    removed_overdue.append(slot.occurrence_id)

        if failure_stage is not None:
            raise SimulatedCommitFailureError(failure_stage)

        impact = OperationImpactSummary(
            affected_slot_count=affected_all,
            is_unbounded_affected=unbounded,
            preserved_occurrence_ids=(),
            modified_occurrence_ids=(),
            protected_detached_ids=(),
            invalidated_future_pending_ids=(),
            removed_overdue_ids=tuple(removed_overdue),
            removed_completed_ids=tuple(removed_completed),
            excluded_occurrence_ids=(),
            newly_created_slot_count=0,
            added_exclusion_ranges=(),
            deletes_entire_lineage=True,
        )
        next_state = RecurrenceWorkspaceState(
            owner_id=state.owner_id,
            series_id=state.series_id,
            version=next_version,
            active_segments=(),
            retired_segments=(),
            exclusion_ranges=(),
            states=(),
            detached_tasks=state.detached_tasks,
            lineage_deleted=True,
        )
        return impact, next_state

    # ------------------------------------------------------------------
    # 2. MOVE_TO_INBOX (single-occurrence detach)
    # ------------------------------------------------------------------
    if request.operation == PlannedOperation.MOVE_TO_INBOX:
        res_sel = resolve_occurrence(
            selected_slot,
            target_planned.defaults,
            states_map.get(selected_slot.occurrence_id),
            as_of=as_of,
            display_timezone=display_timezone,
        )
        assert res_sel.status is not None and res_sel.title is not None
        detached = DetachedTaskSnapshot(
            task_id=_derive_id("inbox", selected_slot.occurrence_id, state.version),
            origin_occurrence_id=selected_slot.occurrence_id,
            origin_nominal_date=selected_slot.origin_nominal_date,
            status=res_sel.status,
            completed_at=res_sel.completed_at,
            title=(res_sel.title if isinstance(norm.title, _UnsetType) else norm.title),
            description=(
                res_sel.description
                if isinstance(norm.description, _UnsetType)
                else norm.description
            ),
            category_id=(
                res_sel.category_id
                if isinstance(norm.category_id, _UnsetType)
                else norm.category_id
            ),
            priority=(
                res_sel.priority
                if isinstance(norm.priority, _UnsetType)
                else norm.priority
            ),
            effort=(
                res_sel.effort if isinstance(norm.effort, _UnsetType) else norm.effort
            ),
            effective_schedule=None,
            effective_reminder=None,
        )
        new_states = dict(states_map)
        new_states[selected_slot.occurrence_id] = make_suppression_tombstone(
            selected_slot, LifecycleDisposition.DETACHED
        )
        if failure_stage is not None:
            raise SimulatedCommitFailureError(failure_stage)

        preserved = []
        for p_idx, seg in enumerate(state.active_segments):
            for i in range(seg.slice.start_index, seg.slice.end_index_exclusive):
                if (p_idx, i) == (seg_pos, sel_idx):
                    continue
                if _is_active_slot(state, seg, i, states_map):
                    preserved.append(resolve_occurrence_identity(seg.segment, i))

        impact = OperationImpactSummary(
            affected_slot_count=1,
            is_unbounded_affected=False,
            preserved_occurrence_ids=tuple(preserved),
            modified_occurrence_ids=(),
            protected_detached_ids=(selected_slot.occurrence_id,),
            invalidated_future_pending_ids=(),
            removed_overdue_ids=(),
            removed_completed_ids=(),
            excluded_occurrence_ids=(),
            newly_created_slot_count=0,
            added_exclusion_ranges=(),
            deletes_entire_lineage=False,
        )
        next_state = RecurrenceWorkspaceState(
            owner_id=state.owner_id,
            series_id=state.series_id,
            version=next_version,
            active_segments=state.active_segments,
            retired_segments=state.retired_segments,
            exclusion_ranges=state.exclusion_ranges,
            states=_sort_states(new_states),
            detached_tasks=state.detached_tasks + (detached,),
        )
        return impact, next_state

    # ------------------------------------------------------------------
    # 3. STOP_REPEATING (selected + earlier preserved, later completed detached,
    #    later pending removed with overdue disclosure)
    # ------------------------------------------------------------------
    if request.operation == PlannedOperation.STOP_REPEATING:
        new_active = list(state.active_segments[:seg_pos])
        new_retired = list(state.retired_segments)
        sel_seg = target_planned.segment
        keep_end = sel_idx + 1
        unbounded = target_planned.is_open_ended or any(
            s.is_open_ended for s in state.active_segments[seg_pos + 1 :]
        )
        if keep_end < sel_seg.slice.end_index_exclusive or target_planned.is_open_ended:
            ret_id = _derive_id("stop", sel_seg.segment_id, keep_end, state.version)
            ret_slice = SegmentSlice(sel_seg.slice.start_index, keep_end)
            retained = RecurrenceSegment(
                segment_id=ret_id,
                rule=sel_seg.rule,
                slice=ret_slice,
                source=CopySourceEdge(sel_seg, ret_slice),
            )
            new_active.append(PlannedSegment(retained, target_planned.defaults, False))
            new_retired.append(sel_seg)
        else:
            new_active.append(target_planned)
        for f_seg in state.active_segments[seg_pos + 1 :]:
            new_retired.append(f_seg.segment)

        if failure_stage == FailureStage.AFTER_SEGMENT_STAGING:
            raise SimulatedCommitFailureError(failure_stage)

        new_states = dict(states_map)
        new_detached = list(state.detached_tasks)
        preserved = []
        detached_ids: list[UUID] = []
        removed_pending: list[UUID] = []
        removed_overdue: list[UUID] = []

        for p_idx, seg in enumerate(state.active_segments):
            for i in range(seg.slice.start_index, seg.slice.end_index_exclusive):
                if not _is_active_slot(state, seg, i, states_map):
                    continue
                slot = _build_slot_identity(seg, p_idx, i)
                if (p_idx, i) <= (seg_pos, sel_idx):
                    preserved.append(slot.occurrence_id)
                else:
                    res = resolve_occurrence(
                        slot,
                        seg.defaults,
                        states_map.get(slot.occurrence_id),
                        as_of=as_of,
                        display_timezone=display_timezone,
                    )
                    assert res.status is not None and res.title is not None
                    if res.status == SlotStatus.COMPLETED:
                        detached_ids.append(slot.occurrence_id)
                        new_detached.append(
                            DetachedTaskSnapshot(
                                task_id=_derive_id(
                                    "stop-detach", slot.occurrence_id, state.version
                                ),
                                origin_occurrence_id=slot.occurrence_id,
                                origin_nominal_date=slot.origin_nominal_date,
                                status=SlotStatus.COMPLETED,
                                completed_at=res.completed_at,
                                title=res.title,
                                description=res.description,
                                category_id=res.category_id,
                                priority=res.priority,
                                effort=res.effort,
                                effective_schedule=res.effective_schedule,
                                effective_reminder=None,
                            )
                        )
                        new_states[slot.occurrence_id] = make_suppression_tombstone(
                            slot, LifecycleDisposition.DETACHED
                        )
                    else:
                        removed_pending.append(slot.occurrence_id)
                        if res.is_overdue:
                            removed_overdue.append(slot.occurrence_id)
                        new_states.pop(slot.occurrence_id, None)

        if failure_stage in {
            FailureStage.AFTER_STATE_RECONCILIATION,
            FailureStage.BEFORE_VERSION_BUMP,
        }:
            raise SimulatedCommitFailureError(failure_stage)

        impact = OperationImpactSummary(
            affected_slot_count=len(detached_ids) + len(removed_pending),
            is_unbounded_affected=unbounded,
            preserved_occurrence_ids=tuple(preserved),
            modified_occurrence_ids=(),
            protected_detached_ids=tuple(detached_ids),
            invalidated_future_pending_ids=tuple(removed_pending),
            removed_overdue_ids=tuple(removed_overdue),
            removed_completed_ids=(),
            excluded_occurrence_ids=(),
            newly_created_slot_count=0,
            added_exclusion_ranges=(),
            deletes_entire_lineage=False,
        )
        next_state = RecurrenceWorkspaceState(
            owner_id=state.owner_id,
            series_id=state.series_id,
            version=next_version,
            active_segments=tuple(new_active),
            retired_segments=tuple(new_retired),
            exclusion_ranges=state.exclusion_ranges,
            states=_sort_states(new_states),
            detached_tasks=tuple(new_detached),
        )
        return impact, next_state

    # ------------------------------------------------------------------
    # 4. EDIT_NONSTRUCTURAL (THIS / THIS_AND_FOLLOWING / ALL)
    # ------------------------------------------------------------------
    if request.operation == PlannedOperation.EDIT_NONSTRUCTURAL:
        if request.scope == PlanScope.THIS:
            updated_rec = edit_occurrence_overrides(
                selected_slot,
                target_planned.defaults,
                states_map.get(selected_slot.occurrence_id),
                title=norm.title,
                description=norm.description,
                category_id=norm.category_id,
                priority=norm.priority,
                effort=norm.effort,
                schedule=norm.schedule,
                reminder_mode=norm.reminder_mode,
                custom_reminder=norm.custom_reminder,
            )
            new_states = dict(states_map)
            if updated_rec is None:
                new_states.pop(selected_slot.occurrence_id, None)
            else:
                new_states[selected_slot.occurrence_id] = updated_rec

            if failure_stage is not None:
                raise SimulatedCommitFailureError(failure_stage)

            preserved = []
            for p_idx, seg in enumerate(state.active_segments):
                for i in range(seg.slice.start_index, seg.slice.end_index_exclusive):
                    if _is_active_slot(state, seg, i, states_map):
                        preserved.append(resolve_occurrence_identity(seg.segment, i))

            impact = OperationImpactSummary(
                affected_slot_count=1,
                is_unbounded_affected=False,
                preserved_occurrence_ids=tuple(preserved),
                modified_occurrence_ids=(selected_slot.occurrence_id,),
                protected_detached_ids=(),
                invalidated_future_pending_ids=(),
                removed_overdue_ids=(),
                removed_completed_ids=(),
                excluded_occurrence_ids=(),
                newly_created_slot_count=0,
                added_exclusion_ranges=(),
                deletes_entire_lineage=False,
            )
            next_state = RecurrenceWorkspaceState(
                owner_id=state.owner_id,
                series_id=state.series_id,
                version=next_version,
                active_segments=state.active_segments,
                retired_segments=state.retired_segments,
                exclusion_ranges=state.exclusion_ranges,
                states=_sort_states(new_states),
                detached_tasks=state.detached_tasks,
            )
            return impact, next_state

        # THIS_AND_FOLLOWING or ALL nonstructural default update
        new_active = []
        new_retired = list(state.retired_segments)
        modified_ids: list[UUID] = []
        preserved = []
        unbounded = False

        for p_idx, seg in enumerate(state.active_segments):
            patched_defaults = update_segment_defaults(
                seg.defaults,
                title=norm.title,
                description=norm.description,
                category_id=norm.category_id,
                priority=norm.priority,
                effort=norm.effort,
                schedule_template=norm.schedule_template,
                reminder=norm.reminder,
            )
            if request.scope == PlanScope.ALL or p_idx > seg_pos:
                new_active.append(
                    PlannedSegment(seg.segment, patched_defaults, seg.is_open_ended)
                )
                if seg.is_open_ended:
                    unbounded = True
                for i in range(seg.slice.start_index, seg.slice.end_index_exclusive):
                    if _is_active_slot(state, seg, i, states_map):
                        occ_id = resolve_occurrence_identity(seg.segment, i)
                        preserved.append(occ_id)
                        modified_ids.append(occ_id)
            elif p_idx < seg_pos:
                new_active.append(seg)
                for i in range(seg.slice.start_index, seg.slice.end_index_exclusive):
                    if _is_active_slot(state, seg, i, states_map):
                        preserved.append(resolve_occurrence_identity(seg.segment, i))
            else:
                # Split selected segment at sel_idx if earlier slots remain
                if sel_idx > seg.slice.start_index:
                    early_id = _derive_id(
                        "split-early", seg.segment_id, sel_idx, state.version
                    )
                    late_id = _derive_id(
                        "split-late", seg.segment_id, sel_idx, state.version
                    )
                    early_slice = SegmentSlice(seg.slice.start_index, sel_idx)
                    late_slice = SegmentSlice(sel_idx, seg.slice.end_index_exclusive)
                    early_seg = RecurrenceSegment(
                        early_id,
                        seg.segment.rule,
                        early_slice,
                        CopySourceEdge(seg.segment, early_slice),
                    )
                    late_seg = RecurrenceSegment(
                        late_id,
                        seg.segment.rule,
                        late_slice,
                        CopySourceEdge(seg.segment, late_slice),
                    )
                    new_active.append(PlannedSegment(early_seg, seg.defaults, False))
                    new_active.append(
                        PlannedSegment(late_seg, patched_defaults, seg.is_open_ended)
                    )
                    new_retired.append(seg.segment)
                else:
                    new_active.append(
                        PlannedSegment(seg.segment, patched_defaults, seg.is_open_ended)
                    )
                if seg.is_open_ended:
                    unbounded = True
                for i in range(seg.slice.start_index, seg.slice.end_index_exclusive):
                    if _is_active_slot(state, seg, i, states_map):
                        occ_id = resolve_occurrence_identity(seg.segment, i)
                        preserved.append(occ_id)
                        if i >= sel_idx:
                            modified_ids.append(occ_id)

        if failure_stage is not None:
            raise SimulatedCommitFailureError(failure_stage)

        impact = OperationImpactSummary(
            affected_slot_count=len(modified_ids),
            is_unbounded_affected=unbounded,
            preserved_occurrence_ids=tuple(preserved),
            modified_occurrence_ids=tuple(modified_ids),
            protected_detached_ids=(),
            invalidated_future_pending_ids=(),
            removed_overdue_ids=(),
            removed_completed_ids=(),
            excluded_occurrence_ids=(),
            newly_created_slot_count=0,
            added_exclusion_ranges=(),
            deletes_entire_lineage=False,
        )
        next_state = RecurrenceWorkspaceState(
            owner_id=state.owner_id,
            series_id=state.series_id,
            version=next_version,
            active_segments=tuple(new_active),
            retired_segments=tuple(new_retired),
            exclusion_ranges=state.exclusion_ranges,
            states=state.states,
            detached_tasks=state.detached_tasks,
        )
        return impact, next_state

    # ------------------------------------------------------------------
    # 5. EDIT_STRUCTURAL (THIS_AND_FOLLOWING / ALL with fail-closed provenance)
    # ------------------------------------------------------------------
    assert norm.target_rule is not None and norm.target_slice is not None
    target_seg_id = _derive_id(
        "struct",
        state.series_id,
        state.version,
        norm.target_rule.frequency.value,
        norm.target_rule.start_date,
        norm.target_slice.start_index,
        norm.target_slice.end_index_exclusive,
    )

    # Collect selected source slices in logical order
    source_selections: list[SourceSelection] = []
    unaffected_active: list[PlannedSegment] = []
    selected_planned_slices: list[tuple[int, PlannedSegment, SegmentSlice]] = []

    for p_idx, seg in enumerate(state.active_segments):
        if request.scope == PlanScope.ALL or p_idx > seg_pos:
            source_selections.append(SourceSelection(seg.segment, seg.slice))
            selected_planned_slices.append((p_idx, seg, seg.slice))
        elif p_idx < seg_pos:
            unaffected_active.append(seg)
        else:
            if sel_idx > seg.slice.start_index:
                early_id = _derive_id(
                    "struct-early", seg.segment_id, sel_idx, state.version
                )
                early_slice = SegmentSlice(seg.slice.start_index, sel_idx)
                early_seg = RecurrenceSegment(
                    early_id,
                    seg.segment.rule,
                    early_slice,
                    CopySourceEdge(seg.segment, early_slice),
                )
                unaffected_active.append(PlannedSegment(early_seg, seg.defaults, False))
            tail_slice = SegmentSlice(sel_idx, seg.slice.end_index_exclusive)
            source_selections.append(SourceSelection(seg.segment, tail_slice))
            selected_planned_slices.append((p_idx, seg, tail_slice))

    # Fail-closed provenance validation via V03/V04 structural & multipath oracles
    try:
        mapping = preview_multi_source_date_mapping(
            source_selections,
            target_segment_id=target_seg_id,
            target_rule=norm.target_rule,
            target_slice=norm.target_slice,
            explicit_anchor_source_coordinate=norm.explicit_anchor_source_coordinate,
        )
        if norm.multipath_candidates:
            preview_multipath_restoration(
                norm.multipath_candidates,
                target_segment_id=target_seg_id,
                target_rule=norm.target_rule,
                target_slice=norm.target_slice,
            )
    except ValueError as exc:
        raise PlanValidationError(
            PlanRejectionReason.AMBIGUOUS_PROVENANCE, str(exc)
        ) from exc

    patched_target_defaults = update_segment_defaults(
        target_planned.defaults,
        title=norm.title,
        description=norm.description,
        category_id=norm.category_id,
        priority=norm.priority,
        effort=norm.effort,
        schedule_template=norm.schedule_template,
        reminder=norm.reminder,
    )
    target_segment = RecurrenceSegment(
        segment_id=target_seg_id,
        rule=norm.target_rule,
        slice=norm.target_slice,
        source=None,
    )
    new_active_segments = tuple(unaffected_active) + (
        PlannedSegment(
            target_segment, patched_target_defaults, norm.target_is_open_ended
        ),
    )
    new_retired_segments = state.retired_segments + tuple(
        seg.segment for _, seg, _ in selected_planned_slices
    )

    if failure_stage == FailureStage.AFTER_SEGMENT_STAGING:
        raise SimulatedCommitFailureError(failure_stage)

    # Identify removed active slots and apply V07's time-dependent preservation matrix
    surviving_ids = {slot.occurrence_id for slot in mapping.preserved_slots}
    removed_slots_by_seg: list[
        tuple[EffectiveSegmentDefaults, list[OccurrenceSlotIdentity]]
    ] = []
    for p_idx, seg, sl in selected_planned_slices:
        seg_removed: list[OccurrenceSlotIdentity] = []
        for i in range(sl.start_index, sl.end_index_exclusive):
            if not _is_active_slot(state, seg, i, states_map):
                continue
            slot = _build_slot_identity(seg, p_idx, i)
            if slot.occurrence_id not in surviving_ids:
                seg_removed.append(slot)
        if seg_removed:
            removed_slots_by_seg.append((seg.defaults, seg_removed))

    working_states = dict(states_map)
    detached_tasks_acc = list(state.detached_tasks)
    protected_detached_ids: list[UUID] = []
    invalidated_future_ids: list[UUID] = []

    for seg_defaults, seg_removed in removed_slots_by_seg:
        task_id_map = {
            sl.occurrence_id: _derive_id(
                "struct-detach", sl.occurrence_id, state.version
            )
            for sl in seg_removed
        }
        outcome = apply_structural_removal(
            seg_removed,
            seg_defaults,
            working_states,
            as_of=as_of,
            display_timezone=display_timezone,
            detached_task_ids=task_id_map,
        )
        working_states = dict(outcome.updated_states)
        detached_tasks_acc.extend(outcome.detached_tasks)
        protected_detached_ids.extend(outcome.detached_occurrence_ids)
        invalidated_future_ids.extend(outcome.discarded_future_pending_ids)

    if failure_stage == FailureStage.AFTER_STATE_RECONCILIATION:
        raise SimulatedCommitFailureError(failure_stage)
    if failure_stage == FailureStage.BEFORE_VERSION_BUMP:
        raise SimulatedCommitFailureError(failure_stage)

    preserved_unaffected: list[UUID] = []
    for seg in unaffected_active:
        for i in range(seg.slice.start_index, seg.slice.end_index_exclusive):
            if _is_active_slot(state, seg, i, states_map):
                preserved_unaffected.append(resolve_occurrence_identity(seg.segment, i))

    preserved_survivors = tuple(slot.occurrence_id for slot in mapping.preserved_slots)
    unbounded = norm.target_is_open_ended or any(
        seg.is_open_ended for _, seg, _ in selected_planned_slices
    )

    impact = OperationImpactSummary(
        affected_slot_count=(
            len(preserved_survivors)
            + len(protected_detached_ids)
            + len(invalidated_future_ids)
            + len(mapping.new_slots)
        ),
        is_unbounded_affected=unbounded,
        preserved_occurrence_ids=tuple(preserved_unaffected) + preserved_survivors,
        modified_occurrence_ids=preserved_survivors,
        protected_detached_ids=tuple(protected_detached_ids),
        invalidated_future_pending_ids=tuple(invalidated_future_ids),
        removed_overdue_ids=(),
        removed_completed_ids=(),
        excluded_occurrence_ids=(),
        newly_created_slot_count=len(mapping.new_slots),
        added_exclusion_ranges=(),
        deletes_entire_lineage=False,
    )
    next_state = RecurrenceWorkspaceState(
        owner_id=state.owner_id,
        series_id=state.series_id,
        version=next_version,
        active_segments=new_active_segments,
        retired_segments=new_retired_segments,
        exclusion_ranges=state.exclusion_ranges,
        states=_sort_states(working_states),
        detached_tasks=tuple(detached_tasks_acc),
    )
    return impact, next_state


def build_mutation_plan(
    state: RecurrenceWorkspaceState,
    request: MutationRequest,
    *,
    as_of: datetime,
    display_timezone: str = "UTC",
    ttl: timedelta = timedelta(minutes=15),
) -> MutationPlan:
    """Read-only preview that validates provenance and binds all plan invariants."""
    if not isinstance(state, RecurrenceWorkspaceState):
        raise ValueError("state must be a RecurrenceWorkspaceState.")
    if not isinstance(request, MutationRequest):
        raise ValueError("request must be a MutationRequest.")
    now_utc = _validate_aware_utc(as_of, "as_of")
    if not isinstance(ttl, timedelta) or ttl <= timedelta(0):
        raise ValueError("ttl must be a positive timedelta.")

    norm = normalize_mutation_changes(request.changes)
    impact, _candidate_next_state = _compute_mutation_transition(
        state,
        request,
        norm,
        as_of=now_utc,
        display_timezone=display_timezone,
    )
    # _candidate_next_state is discarded; preview NEVER modifies state.
    return MutationPlan(
        owner_id=request.owner_id,
        series_id=request.series_id,
        selected_occurrence_id=request.selected_occurrence_id,
        selected_coordinate=request.selected_coordinate,
        operation=request.operation,
        scope=request.scope,
        normalized_changes=norm,
        expected_version=state.version,
        preview_as_of=now_utc,
        display_timezone=display_timezone,
        impact=impact,
        expires_at=now_utc + ttl,
    )


def commit_mutation_plan(
    state: RecurrenceWorkspaceState,
    plan: MutationPlan,
    request: MutationRequest,
    *,
    commit_as_of: datetime,
    display_timezone: str = "UTC",
    failure_stage: FailureStage | None = None,
) -> CommitResult:
    """Validate every plan binding, enforce exact impact parity, and commit."""
    if not isinstance(state, RecurrenceWorkspaceState):
        raise ValueError("state must be a RecurrenceWorkspaceState.")
    if not isinstance(plan, MutationPlan):
        raise ValueError("plan must be a MutationPlan.")
    if not isinstance(request, MutationRequest):
        raise ValueError("request must be a MutationRequest.")
    now_utc = _validate_aware_utc(commit_as_of, "commit_as_of")

    # 1. Verify owner binding
    if request.owner_id != plan.owner_id or request.owner_id != state.owner_id:
        raise PlanValidationError(
            PlanRejectionReason.OWNER_MISMATCH,
            "Commit owner does not match plan or workspace owner.",
        )

    # 2. Verify selected occurrence binding
    if (
        request.series_id != plan.series_id
        or request.selected_occurrence_id != plan.selected_occurrence_id
        or request.selected_coordinate != plan.selected_coordinate
    ):
        raise PlanValidationError(
            PlanRejectionReason.OCCURRENCE_MISMATCH,
            "Commit target series or occurrence differs from bound plan.",
        )

    # 3. Verify operation, scope, normalized parameters, and display timezone
    if request.operation != plan.operation:
        raise PlanValidationError(
            PlanRejectionReason.OPERATION_MISMATCH,
            "Commit operation differs from bound plan.",
        )
    if request.scope != plan.scope:
        raise PlanValidationError(
            PlanRejectionReason.SCOPE_MISMATCH,
            "Commit scope differs from bound plan.",
        )
    norm = normalize_mutation_changes(request.changes)
    if norm != plan.normalized_changes:
        raise PlanValidationError(
            PlanRejectionReason.PARAMETERS_MISMATCH,
            "Commit parameters differ from bound normalized changes.",
        )
    if display_timezone != plan.display_timezone:
        raise PlanValidationError(
            PlanRejectionReason.TIMEZONE_MISMATCH,
            "Commit display_timezone differs from bound plan.",
        )

    # 4. Verify live lineage & optimistic version binding
    if state.lineage_deleted or state.series_id != plan.series_id:
        raise PlanValidationError(
            PlanRejectionReason.LINEAGE_NOT_FOUND,
            "Target lineage no longer exists.",
        )
    if state.version != plan.expected_version:
        raise PlanValidationError(
            PlanRejectionReason.STALE_VERSION,
            f"Expected lineage version {plan.expected_version}, found {state.version}.",
        )

    # 5. Verify expiration binding
    if now_utc < plan.preview_as_of or now_utc >= plan.expires_at:
        raise PlanValidationError(
            PlanRejectionReason.PLAN_EXPIRED,
            "Confirmation plan has expired or commit timestamp precedes preview.",
        )

    # 6. Recompute impact & candidate next state at commit_as_of; enforce exact parity
    recomputed_impact, next_state = _compute_mutation_transition(
        state,
        request,
        norm,
        as_of=now_utc,
        display_timezone=display_timezone,
        failure_stage=failure_stage,
    )
    if recomputed_impact != plan.impact:
        raise PlanValidationError(
            PlanRejectionReason.IMPACT_DRIFT,
            "Time-dependent or live impact drifted since preview; a fresh "
            "plan is required.",
        )

    return CommitResult(
        state=next_state,
        applied_impact=recomputed_impact,
        previous_version=state.version,
        new_version=next_state.version,
    )


class AtomicWorkspaceCell:
    """In-memory verification harness proving preview immutability and rollback."""

    def __init__(self, initial_state: RecurrenceWorkspaceState) -> None:
        if not isinstance(initial_state, RecurrenceWorkspaceState):
            raise ValueError("initial_state must be a RecurrenceWorkspaceState.")
        self._state = initial_state

    @property
    def current(self) -> RecurrenceWorkspaceState:
        return self._state

    def preview(
        self,
        request: MutationRequest,
        *,
        as_of: datetime,
        display_timezone: str = "UTC",
        ttl: timedelta = timedelta(minutes=15),
    ) -> MutationPlan:
        return build_mutation_plan(
            self._state,
            request,
            as_of=as_of,
            display_timezone=display_timezone,
            ttl=ttl,
        )

    def commit(
        self,
        plan: MutationPlan,
        request: MutationRequest,
        *,
        commit_as_of: datetime,
        display_timezone: str = "UTC",
        failure_stage: FailureStage | None = None,
    ) -> CommitResult:
        result = commit_mutation_plan(
            self._state,
            plan,
            request,
            commit_as_of=commit_as_of,
            display_timezone=display_timezone,
            failure_stage=failure_stage,
        )
        # Atomic swap occurs only after full validation and zero injected failures.
        self._state = result.state
        return result
