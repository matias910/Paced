from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Final
from uuid import UUID

from verification.recurrence.segment_oracle import (
    OccurrenceCoordinate,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
    map_copied_coordinate,
    resolve_occurrence_identity,
    segment_nominal_date_at,
)
from verification.recurrence.structural_mapping_oracle import (
    MultiSourceMappedTargetSlot,
    MultiSourceMappingPreview,
    SourceSelection,
    preview_multi_source_date_mapping,
)


class _UnsetType:
    """Sentinel distinguishing an omitted patch property from explicit None."""

    def __repr__(self) -> str:
        return "UNSET"


UNSET: Final = _UnsetType()


class EditScope(StrEnum):
    THIS = "this"
    THIS_AND_FOLLOWING = "this_and_following"
    ALL = "all"


def _validate_non_bool_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    return value


def _validate_calendar_date(value: object, name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{name} must be a calendar date.")
    return value


@dataclass(frozen=True, slots=True)
class SegmentDefaults:
    title: str
    category: str | None = None
    time_of_day: str | None = None
    reminder_minutes: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValueError("title must be a non-empty string.")
        if self.category is not None and (
            not isinstance(self.category, str) or not self.category.strip()
        ):
            raise ValueError("category must be a non-empty string or None.")
        if self.time_of_day is not None and (
            not isinstance(self.time_of_day, str) or not self.time_of_day.strip()
        ):
            raise ValueError("time_of_day must be a non-empty string or None.")
        if self.reminder_minutes is not None:
            resolved = _validate_non_bool_int(self.reminder_minutes, "reminder_minutes")
            if resolved < 0:
                raise ValueError("reminder_minutes must be non-negative.")


@dataclass(frozen=True, slots=True)
class DefaultsPatch:
    title: str | _UnsetType = UNSET
    category: str | None | _UnsetType = UNSET
    time_of_day: str | None | _UnsetType = UNSET
    reminder_minutes: int | None | _UnsetType = UNSET

    def __post_init__(self) -> None:
        if not isinstance(self.title, _UnsetType):
            if not isinstance(self.title, str) or not self.title.strip():
                raise ValueError("Patched title must be a non-empty string.")
        if not isinstance(self.category, _UnsetType) and self.category is not None:
            if not isinstance(self.category, str) or not self.category.strip():
                raise ValueError("Patched category must be a non-empty string or None.")
        if (
            not isinstance(self.time_of_day, _UnsetType)
            and self.time_of_day is not None
        ):
            if not isinstance(self.time_of_day, str) or not self.time_of_day.strip():
                raise ValueError(
                    "Patched time_of_day must be a non-empty string or None."
                )
        if (
            not isinstance(self.reminder_minutes, _UnsetType)
            and self.reminder_minutes is not None
        ):
            resolved = _validate_non_bool_int(
                self.reminder_minutes, "Patched reminder_minutes"
            )
            if resolved < 0:
                raise ValueError("Patched reminder_minutes must be non-negative.")

    def apply(self, base: SegmentDefaults) -> SegmentDefaults:
        if not isinstance(base, SegmentDefaults):
            raise ValueError("base must be a SegmentDefaults.")
        return SegmentDefaults(
            title=base.title if isinstance(self.title, _UnsetType) else self.title,
            category=(
                base.category
                if isinstance(self.category, _UnsetType)
                else self.category
            ),
            time_of_day=(
                base.time_of_day
                if isinstance(self.time_of_day, _UnsetType)
                else self.time_of_day
            ),
            reminder_minutes=(
                base.reminder_minutes
                if isinstance(self.reminder_minutes, _UnsetType)
                else self.reminder_minutes
            ),
        )


@dataclass(frozen=True, slots=True)
class ConfiguredSourceSegment:
    segment: RecurrenceSegment
    defaults: SegmentDefaults
    effective_date_overrides: tuple[tuple[int, date], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.segment, RecurrenceSegment):
            raise ValueError("segment must be a RecurrenceSegment.")
        if not isinstance(self.defaults, SegmentDefaults):
            raise ValueError("defaults must be a SegmentDefaults.")
        if not isinstance(self.effective_date_overrides, tuple):
            raise ValueError(
                "effective_date_overrides must be a tuple of (index, date) pairs."
            )
        seen_indices: set[int] = set()
        for entry in self.effective_date_overrides:
            if not isinstance(entry, tuple) or len(entry) != 2:
                raise ValueError(
                    "Each effective_date_overrides entry must be an (index, date) pair."
                )
            idx, eff_date = entry
            resolved_idx = _validate_non_bool_int(idx, "override index")
            if resolved_idx not in self.segment.slice:
                raise ValueError("Override index must lie within segment.slice.")
            if resolved_idx in seen_indices:
                raise ValueError("Duplicate override index in segment.")
            seen_indices.add(resolved_idx)
            _validate_calendar_date(eff_date, "effective_date")

    def effective_date_at(self, index: int) -> date:
        resolved_idx = _validate_non_bool_int(index, "index")
        if resolved_idx not in self.segment.slice:
            raise ValueError("index must lie within segment.slice.")
        for override_idx, eff_date in self.effective_date_overrides:
            if override_idx == resolved_idx:
                return eff_date
        return segment_nominal_date_at(self.segment, resolved_idx)


@dataclass(frozen=True, slots=True)
class ScopedSegmentSlice:
    configured_segment: ConfiguredSourceSegment
    slice: SegmentSlice

    def __post_init__(self) -> None:
        if not isinstance(self.configured_segment, ConfiguredSourceSegment):
            raise ValueError("configured_segment must be a ConfiguredSourceSegment.")
        if not isinstance(self.slice, SegmentSlice):
            raise ValueError("slice must be a SegmentSlice.")
        seg_slice = self.configured_segment.segment.slice
        if (
            self.slice.start_index < seg_slice.start_index
            or self.slice.end_index_exclusive > seg_slice.end_index_exclusive
        ):
            raise ValueError("slice must be contained within segment.slice.")

    @property
    def segment(self) -> RecurrenceSegment:
        return self.configured_segment.segment

    @property
    def defaults(self) -> SegmentDefaults:
        return self.configured_segment.defaults

    @property
    def occurrence_ids(self) -> tuple[UUID, ...]:
        return tuple(
            resolve_occurrence_identity(self.segment, idx)
            for idx in range(self.slice.start_index, self.slice.end_index_exclusive)
        )


@dataclass(frozen=True, slots=True)
class LogicalScopeSelection:
    scope: EditScope
    selected_coordinate: OccurrenceCoordinate | None
    unaffected_before: tuple[ScopedSegmentSlice, ...]
    selected: tuple[ScopedSegmentSlice, ...]
    unaffected_after: tuple[ScopedSegmentSlice, ...]

    @property
    def unaffected(self) -> tuple[ScopedSegmentSlice, ...]:
        return self.unaffected_before + self.unaffected_after


@dataclass(frozen=True, slots=True)
class SingleOccurrenceDefaultOverride:
    coordinate: OccurrenceCoordinate
    nominal_date: date
    occurrence_id: UUID
    origin_coordinate: OccurrenceCoordinate
    segment_defaults: SegmentDefaults
    effective_defaults: SegmentDefaults


@dataclass(frozen=True, slots=True)
class NonstructuralSegmentResult:
    segment: RecurrenceSegment
    slice: SegmentSlice
    defaults: SegmentDefaults
    is_modified: bool

    @property
    def occurrence_ids(self) -> tuple[UUID, ...]:
        return tuple(
            resolve_occurrence_identity(self.segment, idx)
            for idx in range(self.slice.start_index, self.slice.end_index_exclusive)
        )


@dataclass(frozen=True, slots=True)
class ResolvedNonstructuralOccurrence:
    coordinate: OccurrenceCoordinate
    nominal_date: date
    occurrence_id: UUID
    origin_coordinate: OccurrenceCoordinate
    defaults: SegmentDefaults
    is_modified: bool
    is_single_occurrence_override: bool


@dataclass(frozen=True, slots=True)
class NonstructuralEditPreview:
    scope_selection: LogicalScopeSelection
    patch: DefaultsPatch
    segment_results: tuple[NonstructuralSegmentResult, ...]
    occurrences: tuple[ResolvedNonstructuralOccurrence, ...]
    single_occurrence_override: SingleOccurrenceDefaultOverride | None = None

    @property
    def unaffected_occurrences(
        self,
    ) -> tuple[ResolvedNonstructuralOccurrence, ...]:
        return tuple(occ for occ in self.occurrences if not occ.is_modified)

    @property
    def modified_occurrences(
        self,
    ) -> tuple[ResolvedNonstructuralOccurrence, ...]:
        return tuple(occ for occ in self.occurrences if occ.is_modified)


@dataclass(frozen=True, slots=True)
class DefaultTransitionPartition:
    target_slice: SegmentSlice
    defaults: SegmentDefaults
    source_orders: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class ResolvedDefaultTargetSlot:
    mapped_slot: MultiSourceMappedTargetSlot
    defaults: SegmentDefaults
    partition_index: int

    @property
    def target_index(self) -> int:
        return self.mapped_slot.target_index

    @property
    def nominal_date(self) -> date:
        return self.mapped_slot.nominal_date

    @property
    def occurrence_id(self) -> UUID:
        return self.mapped_slot.occurrence_id

    @property
    def origin_segment_id(self) -> UUID:
        return self.mapped_slot.origin_segment_id

    @property
    def origin_nominal_date(self) -> date:
        return self.mapped_slot.origin_nominal_date

    @property
    def origin_coordinate(self) -> OccurrenceCoordinate:
        return self.mapped_slot.origin_coordinate

    @property
    def is_preserved(self) -> bool:
        return self.mapped_slot.is_preserved


@dataclass(frozen=True, slots=True)
class DefaultTransitionPreview:
    scope_selection: LogicalScopeSelection
    patch: DefaultsPatch
    mapping: MultiSourceMappingPreview
    partitions: tuple[DefaultTransitionPartition, ...]
    target_slots: tuple[ResolvedDefaultTargetSlot, ...]
    transition_target_indices: tuple[int, ...]

    @property
    def unaffected_segments(self) -> tuple[ScopedSegmentSlice, ...]:
        return self.scope_selection.unaffected

    @property
    def preserved_slots(self) -> tuple[ResolvedDefaultTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if slot.is_preserved)

    @property
    def new_slots(self) -> tuple[ResolvedDefaultTargetSlot, ...]:
        return tuple(slot for slot in self.target_slots if not slot.is_preserved)


def _validate_configured_segments(
    configured_segments: Iterable[ConfiguredSourceSegment],
) -> tuple[tuple[ConfiguredSourceSegment, ...], dict[UUID, RecurrenceSegment]]:
    if isinstance(configured_segments, (str, bytes)):
        raise ValueError(
            "configured_segments must be a non-empty iterable of "
            "ConfiguredSourceSegment."
        )
    try:
        segments_tuple = tuple(configured_segments)
    except TypeError as exc:
        raise ValueError(
            "configured_segments must be a non-empty iterable of "
            "ConfiguredSourceSegment."
        ) from exc
    if not segments_tuple:
        raise ValueError("configured_segments must not be empty.")

    seen_segment_ids: set[UUID] = set()
    descriptor_registry: dict[UUID, RecurrenceSegment] = {}
    for cfg in segments_tuple:
        if not isinstance(cfg, ConfiguredSourceSegment):
            raise ValueError(
                "configured_segments must contain ConfiguredSourceSegment instances."
            )
        seg_id = cfg.segment.segment_id
        if seg_id in seen_segment_ids:
            raise ValueError("Duplicate segment UUID in configured_segments.")
        seen_segment_ids.add(seg_id)

        current: RecurrenceSegment | None = cfg.segment
        while current is not None:
            existing = descriptor_registry.get(current.segment_id)
            if existing is not None and existing != current:
                raise ValueError(
                    "Conflicting descriptor definitions share the same segment UUID."
                )
            descriptor_registry[current.segment_id] = current
            current = (
                current.source.source_segment if current.source is not None else None
            )

    return segments_tuple, descriptor_registry


def select_logical_edit_scope(
    configured_segments: Iterable[ConfiguredSourceSegment],
    *,
    scope: EditScope,
    selected_coordinate: OccurrenceCoordinate | None = None,
) -> LogicalScopeSelection:
    segments_tuple, _ = _validate_configured_segments(configured_segments)

    if not isinstance(scope, str):
        raise ValueError("scope must be 'this', 'this_and_following', or 'all'.")
    try:
        resolved_scope = EditScope(scope)
    except ValueError as exc:
        raise ValueError(
            "scope must be 'this', 'this_and_following', or 'all'."
        ) from exc

    selected_seg_pos: int | None = None
    if selected_coordinate is not None:
        if not isinstance(selected_coordinate, OccurrenceCoordinate):
            raise ValueError("selected_coordinate must be an OccurrenceCoordinate.")
        for pos, cfg in enumerate(segments_tuple):
            if cfg.segment.segment_id == selected_coordinate.segment_id:
                selected_seg_pos = pos
                break
        if selected_seg_pos is None:
            raise ValueError(
                "selected_coordinate segment is not in configured_segments."
            )
        if (
            selected_coordinate.index
            not in segments_tuple[selected_seg_pos].segment.slice
        ):
            raise ValueError(
                "selected_coordinate index must lie within the selected segment slice."
            )

    if resolved_scope == EditScope.ALL:
        selected = tuple(
            ScopedSegmentSlice(cfg, cfg.segment.slice) for cfg in segments_tuple
        )
        return LogicalScopeSelection(
            scope=resolved_scope,
            selected_coordinate=selected_coordinate,
            unaffected_before=(),
            selected=selected,
            unaffected_after=(),
        )

    if selected_coordinate is None or selected_seg_pos is None:
        raise ValueError(
            f"selected_coordinate is required for '{resolved_scope.value}' scope."
        )

    target_cfg = segments_tuple[selected_seg_pos]
    lo = target_cfg.segment.slice.start_index
    hi = target_cfg.segment.slice.end_index_exclusive
    idx = selected_coordinate.index

    unaffected_before: list[ScopedSegmentSlice] = [
        ScopedSegmentSlice(cfg, cfg.segment.slice)
        for cfg in segments_tuple[:selected_seg_pos]
    ]
    if idx > lo:
        unaffected_before.append(ScopedSegmentSlice(target_cfg, SegmentSlice(lo, idx)))

    if resolved_scope == EditScope.THIS:
        selected_slices = (ScopedSegmentSlice(target_cfg, SegmentSlice(idx, idx + 1)),)
        unaffected_after: list[ScopedSegmentSlice] = []
        if idx + 1 < hi:
            unaffected_after.append(
                ScopedSegmentSlice(target_cfg, SegmentSlice(idx + 1, hi))
            )
        unaffected_after.extend(
            ScopedSegmentSlice(cfg, cfg.segment.slice)
            for cfg in segments_tuple[selected_seg_pos + 1 :]
        )
        return LogicalScopeSelection(
            scope=resolved_scope,
            selected_coordinate=selected_coordinate,
            unaffected_before=tuple(unaffected_before),
            selected=selected_slices,
            unaffected_after=tuple(unaffected_after),
        )

    # EditScope.THIS_AND_FOLLOWING: logical slice [idx, hi) plus all following segments
    selected_following: list[ScopedSegmentSlice] = [
        ScopedSegmentSlice(target_cfg, SegmentSlice(idx, hi))
    ]
    selected_following.extend(
        ScopedSegmentSlice(cfg, cfg.segment.slice)
        for cfg in segments_tuple[selected_seg_pos + 1 :]
    )
    return LogicalScopeSelection(
        scope=resolved_scope,
        selected_coordinate=selected_coordinate,
        unaffected_before=tuple(unaffected_before),
        selected=tuple(selected_following),
        unaffected_after=(),
    )


def preview_nonstructural_default_edit(
    configured_segments: Iterable[ConfiguredSourceSegment],
    *,
    scope: EditScope,
    patch: DefaultsPatch,
    selected_coordinate: OccurrenceCoordinate | None = None,
) -> NonstructuralEditPreview:
    segments_tuple, _ = _validate_configured_segments(configured_segments)
    if not isinstance(patch, DefaultsPatch):
        raise ValueError("patch must be a DefaultsPatch.")

    scope_selection = select_logical_edit_scope(
        segments_tuple,
        scope=scope,
        selected_coordinate=selected_coordinate,
    )

    if scope_selection.scope == EditScope.THIS:
        assert scope_selection.selected_coordinate is not None
        target_coord = scope_selection.selected_coordinate
        target_scoped = scope_selection.selected[0]
        target_seg = target_scoped.segment
        effective_override_defaults = patch.apply(target_scoped.defaults)

        override = SingleOccurrenceDefaultOverride(
            coordinate=target_coord,
            nominal_date=segment_nominal_date_at(target_seg, target_coord.index),
            occurrence_id=resolve_occurrence_identity(target_seg, target_coord.index),
            origin_coordinate=map_copied_coordinate(target_seg, target_coord.index),
            segment_defaults=target_scoped.defaults,
            effective_defaults=effective_override_defaults,
        )

        # Single-occurrence edits never mutate or split shared segment defaults
        segment_results = tuple(
            NonstructuralSegmentResult(
                segment=cfg.segment,
                slice=cfg.segment.slice,
                defaults=cfg.defaults,
                is_modified=False,
            )
            for cfg in segments_tuple
        )

        occurrences: list[ResolvedNonstructuralOccurrence] = []
        for cfg in segments_tuple:
            seg = cfg.segment
            for idx in range(seg.slice.start_index, seg.slice.end_index_exclusive):
                coord = OccurrenceCoordinate(seg.segment_id, idx)
                is_target = coord == target_coord
                occurrences.append(
                    ResolvedNonstructuralOccurrence(
                        coordinate=coord,
                        nominal_date=segment_nominal_date_at(seg, idx),
                        occurrence_id=resolve_occurrence_identity(seg, idx),
                        origin_coordinate=map_copied_coordinate(seg, idx),
                        defaults=(
                            effective_override_defaults if is_target else cfg.defaults
                        ),
                        is_modified=is_target,
                        is_single_occurrence_override=is_target,
                    )
                )

        return NonstructuralEditPreview(
            scope_selection=scope_selection,
            patch=patch,
            segment_results=segment_results,
            occurrences=tuple(occurrences),
            single_occurrence_override=override,
        )

    # EditScope.THIS_AND_FOLLOWING and EditScope.ALL: apply patch only to selected
    # segment slices while preserving unedited defaults, rules, coordinates, and UUIDs.
    built_segment_results: list[NonstructuralSegmentResult] = []
    for scoped in scope_selection.unaffected_before:
        built_segment_results.append(
            NonstructuralSegmentResult(
                segment=scoped.segment,
                slice=scoped.slice,
                defaults=scoped.defaults,
                is_modified=False,
            )
        )
    for scoped in scope_selection.selected:
        built_segment_results.append(
            NonstructuralSegmentResult(
                segment=scoped.segment,
                slice=scoped.slice,
                defaults=patch.apply(scoped.defaults),
                is_modified=True,
            )
        )
    for scoped in scope_selection.unaffected_after:
        built_segment_results.append(
            NonstructuralSegmentResult(
                segment=scoped.segment,
                slice=scoped.slice,
                defaults=scoped.defaults,
                is_modified=False,
            )
        )

    occurrences = []
    for seg_result in built_segment_results:
        seg = seg_result.segment
        for idx in range(
            seg_result.slice.start_index, seg_result.slice.end_index_exclusive
        ):
            occurrences.append(
                ResolvedNonstructuralOccurrence(
                    coordinate=OccurrenceCoordinate(seg.segment_id, idx),
                    nominal_date=segment_nominal_date_at(seg, idx),
                    occurrence_id=resolve_occurrence_identity(seg, idx),
                    origin_coordinate=map_copied_coordinate(seg, idx),
                    defaults=seg_result.defaults,
                    is_modified=seg_result.is_modified,
                    is_single_occurrence_override=False,
                )
            )

    return NonstructuralEditPreview(
        scope_selection=scope_selection,
        patch=patch,
        segment_results=tuple(built_segment_results),
        occurrences=tuple(occurrences),
        single_occurrence_override=None,
    )


@dataclass(frozen=True, slots=True)
class _DefaultRun:
    defaults: SegmentDefaults
    source_orders: tuple[int, ...]


def preview_structural_default_transition(
    configured_segments: Iterable[ConfiguredSourceSegment],
    *,
    scope: EditScope,
    patch: DefaultsPatch,
    target_segment_id: UUID,
    target_rule: RecurrenceRule,
    target_slice: SegmentSlice,
    selected_coordinate: OccurrenceCoordinate | None = None,
    transition_target_indices: Iterable[int] | None = None,
) -> DefaultTransitionPreview:
    segments_tuple, all_descriptor_registry = _validate_configured_segments(
        configured_segments
    )

    if not isinstance(patch, DefaultsPatch):
        raise ValueError("patch must be a DefaultsPatch.")

    scope_selection = select_logical_edit_scope(
        segments_tuple,
        scope=scope,
        selected_coordinate=selected_coordinate,
    )
    if scope_selection.scope == EditScope.THIS:
        raise ValueError(
            "Structural recurrence edits cannot use 'this' scope; use "
            "'this_and_following' or 'all'."
        )

    if not isinstance(target_segment_id, UUID):
        raise ValueError("target_segment_id must be a UUID.")
    if target_segment_id in all_descriptor_registry:
        raise ValueError(
            "target_segment_id cannot reuse any configured or ancestor segment UUID."
        )

    source_selections = tuple(
        SourceSelection(scoped.segment, scoped.slice)
        for scoped in scope_selection.selected
    )
    mapping = preview_multi_source_date_mapping(
        source_selections,
        target_segment_id=target_segment_id,
        target_rule=target_rule,
        target_slice=target_slice,
    )

    # Collapse consecutive selected sources with identical post-patch defaults into runs
    runs: list[_DefaultRun] = []
    run_of_source_order: dict[int, int] = {}
    for source_order, scoped in enumerate(scope_selection.selected):
        patched = patch.apply(scoped.defaults)
        if runs and runs[-1].defaults == patched:
            prev = runs[-1]
            runs[-1] = _DefaultRun(
                defaults=prev.defaults,
                source_orders=prev.source_orders + (source_order,),
            )
        else:
            runs.append(_DefaultRun(defaults=patched, source_orders=(source_order,)))
        run_of_source_order[source_order] = len(runs) - 1

    # Validate explicit transition_target_indices
    resolved_transitions: tuple[int, ...] = ()
    if transition_target_indices is not None:
        if isinstance(transition_target_indices, (str, bytes)):
            raise ValueError(
                "transition_target_indices must be an iterable of integers."
            )
        try:
            raw_transitions = tuple(transition_target_indices)
        except TypeError as exc:
            raise ValueError(
                "transition_target_indices must be an iterable of integers."
            ) from exc
        resolved_transitions = tuple(
            _validate_non_bool_int(idx, "transition_target_index")
            for idx in raw_transitions
        )

    num_runs = len(runs)
    t_lo = target_slice.start_index
    t_hi = target_slice.end_index_exclusive

    if num_runs == 1:
        if resolved_transitions:
            raise ValueError(
                "Transition boundaries are not allowed when all selected segments "
                "share identical post-patch defaults."
            )
        partitions = (
            DefaultTransitionPartition(
                target_slice=target_slice,
                defaults=runs[0].defaults,
                source_orders=runs[0].source_orders,
            ),
        )
    else:
        if not resolved_transitions:
            raise ValueError(
                "Explicit transition_target_indices are required when post-patch "
                "defaults differ across selected segments."
            )
        if len(resolved_transitions) != num_runs - 1:
            raise ValueError(
                f"Expected exactly {num_runs - 1} explicit transition boundaries "
                f"for {num_runs} differing default runs."
            )

        # Reject disappearing transitions: every differing default run must have at
        # least one surviving occurrence anchoring its side of the transition.
        survivor_counts_by_run: dict[int, int] = {r: 0 for r in range(num_runs)}
        for mapped_slot in mapping.preserved_slots:
            assert mapped_slot.source_order is not None
            run_idx = run_of_source_order[mapped_slot.source_order]
            survivor_counts_by_run[run_idx] += 1
        for run_idx, count in survivor_counts_by_run.items():
            if count == 0:
                raise ValueError(
                    f"Disappearing default transition: default run {run_idx} has "
                    "no surviving occurrences in target mapping."
                )

        # Boundaries must strictly partition target_slice into nonempty slices
        prev_bound = t_lo
        for bound in resolved_transitions:
            if bound <= prev_bound or bound >= t_hi:
                raise ValueError(
                    "transition_target_indices must strictly increase inside "
                    "target_slice to form nonempty partitions."
                )
            prev_bound = bound

        bounds = (t_lo, *resolved_transitions, t_hi)
        built_partitions: list[DefaultTransitionPartition] = []
        for run_idx, run in enumerate(runs):
            part_slice = SegmentSlice(bounds[run_idx], bounds[run_idx + 1])
            built_partitions.append(
                DefaultTransitionPartition(
                    target_slice=part_slice,
                    defaults=run.defaults,
                    source_orders=run.source_orders,
                )
            )
        partitions = tuple(built_partitions)

        # Verify every surviving occurrence falls inside its owning default partition
        for mapped_slot in mapping.preserved_slots:
            assert mapped_slot.source_order is not None
            expected_run = run_of_source_order[mapped_slot.source_order]
            if mapped_slot.target_index not in partitions[expected_run].target_slice:
                raise ValueError(
                    "Contradictory transition boundary: surviving occurrence falls "
                    "outside its default run's target partition."
                )

    # Assign resolved defaults to every target slot from its partition
    resolved_slots: list[ResolvedDefaultTargetSlot] = []
    part_cursor = 0
    for mapped_slot in mapping.target_slots:
        while mapped_slot.target_index >= (
            partitions[part_cursor].target_slice.end_index_exclusive
        ):
            part_cursor += 1
        part = partitions[part_cursor]
        resolved_slots.append(
            ResolvedDefaultTargetSlot(
                mapped_slot=mapped_slot,
                defaults=part.defaults,
                partition_index=part_cursor,
            )
        )

    return DefaultTransitionPreview(
        scope_selection=scope_selection,
        patch=patch,
        mapping=mapping,
        partitions=partitions,
        target_slots=tuple(resolved_slots),
        transition_target_indices=resolved_transitions,
    )
