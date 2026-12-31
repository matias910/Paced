"""Production canonical bounded occurrence resolver, identity & provenance (R03).

Resolves individual recurring occurrences without materializing future rows:
- Original-slot ordering (`active_order ASC`, `slot_index ASC`).
- Immutable provenance DAG traversal (`copy`, `date`, `explicit_anchor`).
- Dormant ancestry lookup with copy-slice clipping.
- Durable scoped-deletion suppression via `recurrence_exclusion_ranges`.
- Sparse `occurrence_states` overrides, tombstones, and protected snapshots.
- Effective schedule (DST-safe), reminder resolution, and opaque owner-bound
  locators (`occurrence_ref`).
- Fails closed on ambiguous multi-origin collisions, cycles, or excessive depth.

Never imports from `verification`.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.utils import timezone

from apps.accounts.sessions import authorized_session
from apps.categories.models import Category
from apps.categories.services import CategoryRecord
from apps.reminders.models import Reminder
from apps.tasks.models import (
    OccurrenceState,
    RecurrenceExclusionRange,
    RecurrenceSegment,
    RecurrenceSegmentSource,
    RecurringSeries,
)
from apps.tasks.recurrence.calendar import (
    ResolvedRecurrenceRule,
    derive_occurrence_id,
    index_for_exact_date,
    nominal_date_at,
    resolve_rule,
    resolve_timed_occurrence,
)
from apps.tasks.recurrence.locators import (
    OccurrenceLocator,
    OccurrenceLocatorError,
    OccurrenceLocatorExpiredError,
    mint_occurrence_ref,
    verify_occurrence_ref,
)
from apps.tasks.recurrence.services import (
    _serialize_pattern_wire,
    _serialize_rule_wire,
)
from apps.tasks.services import _format_utc_z

MAX_PROVENANCE_DEPTH = 32
MAX_REPRESENTATIVE_SCAN_SLOTS = 512


class OccurrenceResolutionError(Exception):
    """Base error for occurrence resolution."""


class OccurrenceNotFoundError(OccurrenceResolutionError):
    """Raised when an occurrence does not exist, is excluded, or is cross-owner."""


class OccurrenceRefRequiredError(OccurrenceResolutionError):
    """Raised when occurrence_ref is missing or syntactically malformed."""


class OccurrenceRefStaleError(OccurrenceResolutionError):
    """Raised when occurrence_ref is expired or no longer maps to a live slot."""


class AmbiguousProvenanceError(OccurrenceResolutionError):
    """Fail-closed error for collisions, cycles, or unsupported provenance depth."""


@dataclass(frozen=True, slots=True)
class ProvenanceTrace:
    """Resolved birth identity and range-exclusion status for a (segment, index)."""

    origin_segment_id: UUID
    original_slot_date: date
    occurrence_id: UUID
    is_range_excluded: bool


@dataclass(frozen=True, slots=True)
class ResolvedOccurrence:
    """Authoritative resolved occurrence ready for API serialization or mutation."""

    occurrence_id: UUID
    series: RecurringSeries
    live_segment: RecurrenceSegment
    slot_index: int
    nominal_date: date
    origin_segment_id: UUID
    original_slot_date: date
    is_first_original_slot: bool
    state: OccurrenceState | None
    title: str
    description: str | None
    category: Category | None
    priority: str | None
    effort: str | None
    status: str  # "pending" | "completed"
    completed_at: datetime | None
    schedule_kind: str  # "all_day" | "timed"
    effective_all_day_date: date | None
    effective_start_at: datetime | None
    effective_due_at: datetime | None
    is_overdue: bool
    reminder_mode: str  # "inherit" | "off" | "custom"
    effective_reminder_timing: dict[str, Any] | None
    occurrence_ref: str

    def to_wire(self) -> dict[str, Any]:
        if self.schedule_kind == "timed":
            assert self.effective_start_at is not None
            assert self.effective_due_at is not None
            schedule_wire: dict[str, Any] = {
                "kind": "timed",
                "start_at": _format_utc_z(self.effective_start_at),
                "due_at": _format_utc_z(self.effective_due_at),
            }
        else:
            assert self.effective_all_day_date is not None
            schedule_wire = {
                "kind": "all_day",
                "date": self.effective_all_day_date.isoformat(),
            }

        cat_wire = (
            CategoryRecord(
                id=self.category.id,
                name=self.category.name,
                version=self.category.version,
            ).to_wire()
            if self.category is not None
            else None
        )

        return {
            "id": str(self.occurrence_id),
            "type": "recurring_occurrence",
            "title": self.title,
            "description": self.description,
            "category": cat_wire,
            "priority": self.priority,
            "effort": self.effort,
            "status": self.status,
            "completed_at": (
                _format_utc_z(self.completed_at)
                if self.completed_at is not None
                else None
            ),
            "is_overdue": self.is_overdue,
            "reminder": {
                "mode": self.reminder_mode,
                "effective_timing": self.effective_reminder_timing,
            },
            "version": str(self.series.version),
            "series_id": str(self.series.id),
            "occurrence_ref": self.occurrence_ref,
            "recurrence": {
                "pattern": _serialize_pattern_wire(self.live_segment),
                "rule": _serialize_rule_wire(self.live_segment),
                "is_first_original_slot": self.is_first_original_slot,
            },
            "schedule": schedule_wire,
        }

    def to_duplicate_draft_wire(self) -> dict[str, Any]:
        """Serialize as an unsaved standalone DuplicateDraft (pending, no repeat)."""
        if self.schedule_kind == "timed":
            assert self.effective_start_at is not None
            assert self.effective_due_at is not None
            schedule_wire: dict[str, Any] = {
                "kind": "timed",
                "start_at": _format_utc_z(self.effective_start_at),
                "due_at": _format_utc_z(self.effective_due_at),
            }
        else:
            assert self.effective_all_day_date is not None
            schedule_wire = {
                "kind": "all_day",
                "date": self.effective_all_day_date.isoformat(),
            }

        if (
            self.effective_reminder_timing is not None
            and self.effective_reminder_timing.get("kind") == self.schedule_kind
        ):
            reminder_wire: dict[str, Any] = {
                "mode": "custom",
                "timing": self.effective_reminder_timing,
            }
        else:
            reminder_wire = {"mode": "off"}

        return {
            "task": {
                "title": self.title,
                "description": self.description,
                "category_id": str(self.category.id) if self.category else None,
                "priority": self.priority,
                "effort": self.effort,
                "schedule": schedule_wire,
                "reminder": reminder_wire,
            }
        }


def _reminder_to_timing_wire(rem: Reminder | None) -> dict[str, Any] | None:
    if rem is None:
        return None
    if rem.offset_minutes is not None:
        return {"kind": "timed", "offset_minutes": int(rem.offset_minutes)}
    if rem.local_reminder_time is not None:
        return {
            "kind": "all_day",
            "local_time": rem.local_reminder_time.strftime("%H:%M"),
        }
    return None


def _in_slice(index: int, start_index: int, end_index_exclusive: int | None) -> bool:
    if index < start_index:
        return False
    if end_index_exclusive is not None and index >= end_index_exclusive:
        return False
    return True


class SeriesResolver:
    """Bounded, memoized provenance & effective-state resolver for one series."""

    def __init__(
        self,
        *,
        series: RecurringSeries,
        segments: list[RecurrenceSegment],
        sources: list[RecurrenceSegmentSource],
        exclusions: list[RecurrenceExclusionRange],
        states: list[OccurrenceState],
        segment_reminders: dict[UUID, Reminder],
        occurrence_reminders: dict[UUID, Reminder],
        categories_by_id: dict[UUID, Category],
    ) -> None:
        self.series = series
        self.segments_by_id: dict[UUID, RecurrenceSegment] = {s.id: s for s in segments}
        self.live_segments: list[RecurrenceSegment] = sorted(
            [s for s in segments if s.active_order is not None],
            key=lambda s: int(s.active_order or 0),
        )
        self.rules_by_segment: dict[UUID, ResolvedRecurrenceRule] = {
            s.id: resolve_rule(
                frequency=s.frequency,
                interval=s.interval_step,
                anchor_date=s.anchor_date,
                weekdays=s.weekdays,
                end_type=s.end_type,
                end_date=s.end_date,
                end_count=s.end_count,
            )
            for s in segments
        }
        self.sources_by_target: dict[UUID, list[RecurrenceSegmentSource]] = defaultdict(
            list
        )
        for edge in sorted(sources, key=lambda e: e.source_order):
            self.sources_by_target[edge.target_segment_id].append(edge)

        self.exclusions_by_segment: dict[UUID, list[RecurrenceExclusionRange]] = (
            defaultdict(list)
        )
        for ex in exclusions:
            self.exclusions_by_segment[ex.source_segment_id].append(ex)

        self.states_by_id: dict[UUID, OccurrenceState] = {
            st.occurrence_id: st for st in states
        }
        self.segment_reminders = segment_reminders
        self.occurrence_reminders = occurrence_reminders
        self.categories_by_id = categories_by_id
        self._provenance_memo: dict[tuple[UUID, int], ProvenanceTrace] = {}
        self._reserved_origins_memo: dict[UUID, set[tuple[UUID, date]]] = {}

    def _is_directly_excluded(self, segment_id: UUID, index: int) -> bool:
        for ex in self.exclusions_by_segment.get(segment_id, ()):
            if _in_slice(index, ex.start_index, ex.end_index_exclusive):
                return True
        return False

    def _reserved_explicit_origins(
        self,
        target_segment_id: UUID,
        *,
        depth: int,
        visiting: frozenset[tuple[UUID, int]],
    ) -> set[tuple[UUID, date]]:
        """Origins reserved by explicit_anchor edges on `target_segment_id`."""
        cached = self._reserved_origins_memo.get(target_segment_id)
        if cached is not None:
            return cached

        reserved: set[tuple[UUID, date]] = set()
        for edge in self.sources_by_target.get(target_segment_id, ()):
            if edge.match_mode != "explicit_anchor":
                continue
            src_trace = self._trace_provenance(
                edge.source_segment_id,
                edge.source_start_index,
                depth=depth + 1,
                visiting=visiting,
            )
            reserved.add((src_trace.origin_segment_id, src_trace.original_slot_date))

        self._reserved_origins_memo[target_segment_id] = reserved
        return reserved

    def _search_dormant_ancestry(
        self,
        source_segment_id: UUID,
        source_start: int,
        source_end_excl: int | None,
        target_date: date,
        *,
        depth: int,
        visiting: frozenset[tuple[UUID, int]],
    ) -> list[ProvenanceTrace]:
        """Search retired ancestor slices when intermediate rule skipped a date."""
        if depth > MAX_PROVENANCE_DEPTH:
            raise AmbiguousProvenanceError(
                "Provenance ancestry depth exceeded maximum allowed bound."
            )

        matches: list[ProvenanceTrace] = []
        for edge in self.sources_by_target.get(source_segment_id, ()):
            # Clip ancestry to edges overlapping the allowed source slice
            if (
                source_end_excl is not None
                and edge.target_start_index >= source_end_excl
            ):
                continue
            if (
                edge.target_end_index_exclusive is not None
                and edge.target_end_index_exclusive <= source_start
            ):
                continue

            if edge.match_mode == "copy":
                # Copy edge preserves exact index coordinates; clip to overlap
                eff_lo = max(source_start, edge.source_start_index)
                eff_hi_candidates = [
                    x
                    for x in (source_end_excl, edge.source_end_index_exclusive)
                    if x is not None
                ]
                eff_hi = min(eff_hi_candidates) if eff_hi_candidates else None
                if eff_hi is not None and eff_hi <= eff_lo:
                    continue
                src_rule = self.rules_by_segment[edge.source_segment_id]
                src_idx = index_for_exact_date(src_rule, target_date)
                if src_idx is not None and _in_slice(src_idx, eff_lo, eff_hi):
                    matches.append(
                        self._trace_provenance(
                            edge.source_segment_id,
                            src_idx,
                            depth=depth + 1,
                            visiting=visiting,
                        )
                    )
                else:
                    matches.extend(
                        self._search_dormant_ancestry(
                            edge.source_segment_id,
                            eff_lo,
                            eff_hi,
                            target_date,
                            depth=depth + 1,
                            visiting=visiting,
                        )
                    )
            elif edge.match_mode == "date":
                src_rule = self.rules_by_segment[edge.source_segment_id]
                src_idx = index_for_exact_date(src_rule, target_date)
                if src_idx is not None and _in_slice(
                    src_idx, edge.source_start_index, edge.source_end_index_exclusive
                ):
                    matches.append(
                        self._trace_provenance(
                            edge.source_segment_id,
                            src_idx,
                            depth=depth + 1,
                            visiting=visiting,
                        )
                    )
                else:
                    matches.extend(
                        self._search_dormant_ancestry(
                            edge.source_segment_id,
                            edge.source_start_index,
                            edge.source_end_index_exclusive,
                            target_date,
                            depth=depth + 1,
                            visiting=visiting,
                        )
                    )
        return matches

    def _trace_provenance(
        self,
        segment_id: UUID,
        slot_index: int,
        *,
        depth: int = 0,
        visiting: frozenset[tuple[UUID, int]] = frozenset(),
    ) -> ProvenanceTrace:
        if depth > MAX_PROVENANCE_DEPTH:
            raise AmbiguousProvenanceError(
                "Provenance depth exceeded maximum allowed bound."
            )
        coord = (segment_id, slot_index)
        if coord in visiting:
            raise AmbiguousProvenanceError(
                "Cycle detected in recurrence provenance graph."
            )
        cached = self._provenance_memo.get(coord)
        if cached is not None:
            return cached

        seg = self.segments_by_id.get(segment_id)
        if seg is None:
            raise OccurrenceNotFoundError("Segment not found in series.")
        rule = self.rules_by_segment[segment_id]
        nom_date = nominal_date_at(rule, slot_index)
        if nom_date is None:
            raise OccurrenceNotFoundError("Slot index out of rule bounds.")

        next_visiting = visiting | {coord}
        directly_excluded = self._is_directly_excluded(segment_id, slot_index)
        edges = self.sources_by_target.get(segment_id, ())

        # 1. Explicit anchor match takes precedence for its target coordinate
        explicit_matches: list[ProvenanceTrace] = []
        for edge in edges:
            if edge.match_mode != "explicit_anchor":
                continue
            if _in_slice(
                slot_index, edge.target_start_index, edge.target_end_index_exclusive
            ):
                src_idx = edge.source_start_index + (
                    slot_index - edge.target_start_index
                )
                if not _in_slice(
                    src_idx, edge.source_start_index, edge.source_end_index_exclusive
                ):
                    raise AmbiguousProvenanceError(
                        "Explicit anchor edge maps outside its source slice."
                    )
                explicit_matches.append(
                    self._trace_provenance(
                        edge.source_segment_id,
                        src_idx,
                        depth=depth + 1,
                        visiting=next_visiting,
                    )
                )

        if explicit_matches:
            unique_origins = {
                (m.origin_segment_id, m.original_slot_date) for m in explicit_matches
            }
            if len(unique_origins) > 1:
                raise AmbiguousProvenanceError(
                    "Multiple distinct explicit-anchor origins collided."
                )
            chosen = explicit_matches[0]
            result = ProvenanceTrace(
                origin_segment_id=chosen.origin_segment_id,
                original_slot_date=chosen.original_slot_date,
                occurrence_id=chosen.occurrence_id,
                is_range_excluded=(
                    directly_excluded
                    or any(m.is_range_excluded for m in explicit_matches)
                ),
            )
            self._provenance_memo[coord] = result
            return result

        # 2. Evaluate copy and date edges (skip origins reserved by explicit_anchor)
        reserved = self._reserved_explicit_origins(
            segment_id, depth=depth, visiting=next_visiting
        )
        candidate_traces: list[ProvenanceTrace] = []

        for edge in edges:
            if not _in_slice(
                slot_index, edge.target_start_index, edge.target_end_index_exclusive
            ):
                continue

            if edge.match_mode == "copy":
                if _in_slice(
                    slot_index, edge.source_start_index, edge.source_end_index_exclusive
                ):
                    trace = self._trace_provenance(
                        edge.source_segment_id,
                        slot_index,
                        depth=depth + 1,
                        visiting=next_visiting,
                    )
                    if (
                        trace.origin_segment_id,
                        trace.original_slot_date,
                    ) not in reserved:
                        candidate_traces.append(trace)
            elif edge.match_mode == "date":
                src_rule = self.rules_by_segment[edge.source_segment_id]
                src_idx = index_for_exact_date(src_rule, nom_date)
                if src_idx is not None and _in_slice(
                    src_idx, edge.source_start_index, edge.source_end_index_exclusive
                ):
                    trace = self._trace_provenance(
                        edge.source_segment_id,
                        src_idx,
                        depth=depth + 1,
                        visiting=next_visiting,
                    )
                    if (
                        trace.origin_segment_id,
                        trace.original_slot_date,
                    ) not in reserved:
                        candidate_traces.append(trace)
                else:
                    # Dormant ancestry search within the source edge's slice
                    dormant = self._search_dormant_ancestry(
                        edge.source_segment_id,
                        edge.source_start_index,
                        edge.source_end_index_exclusive,
                        nom_date,
                        depth=depth + 1,
                        visiting=next_visiting,
                    )
                    for d_trace in dormant:
                        if (
                            d_trace.origin_segment_id,
                            d_trace.original_slot_date,
                        ) not in reserved:
                            candidate_traces.append(d_trace)

        if candidate_traces:
            unique_origins = {
                (m.origin_segment_id, m.original_slot_date) for m in candidate_traces
            }
            if len(unique_origins) > 1:
                raise AmbiguousProvenanceError(
                    "Multiple distinct provenance origins collided for slot."
                )
            chosen = candidate_traces[0]
            result = ProvenanceTrace(
                origin_segment_id=chosen.origin_segment_id,
                original_slot_date=chosen.original_slot_date,
                occurrence_id=chosen.occurrence_id,
                is_range_excluded=(
                    directly_excluded
                    or any(m.is_range_excluded for m in candidate_traces)
                ),
            )
            self._provenance_memo[coord] = result
            return result

        # 3. Newly born slot in this segment (still check series exclusion ranges
        # so deleted suffixes NEVER resurrect when a series is later extended)
        series_excluded = self._is_date_excluded_by_series_range(nom_date)
        result = ProvenanceTrace(
            origin_segment_id=segment_id,
            original_slot_date=nom_date,
            occurrence_id=derive_occurrence_id(segment_id, nom_date),
            is_range_excluded=directly_excluded or series_excluded,
        )
        self._provenance_memo[coord] = result
        return result

    def _is_date_excluded_by_series_range(self, nom_date: date) -> bool:
        for excl_seg_id, ranges in self.exclusions_by_segment.items():
            excl_rule = self.rules_by_segment.get(excl_seg_id)
            if excl_rule is None:
                continue
            excl_idx = index_for_exact_date(excl_rule, nom_date)
            if excl_idx is None:
                continue
            for rng in ranges:
                if _in_slice(excl_idx, rng.start_index, rng.end_index_exclusive):
                    return True
        return False

    def resolve_provenance(self, segment_id: UUID, slot_index: int) -> ProvenanceTrace:
        """Public entrypoint to trace birth identity & range exclusion."""
        return self._trace_provenance(segment_id, slot_index)

    def resolve_live_slot(
        self,
        segment: RecurrenceSegment,
        slot_index: int,
        *,
        now: datetime,
        display_tz: ZoneInfo,
    ) -> ResolvedOccurrence | None:
        """Resolve live (segment, slot_index) to effective occurrence or None."""
        if segment.active_order is None:
            return None
        if not _in_slice(slot_index, segment.start_index, segment.end_index_exclusive):
            return None
        rule = self.rules_by_segment[segment.id]
        nom_date = nominal_date_at(rule, slot_index)
        if nom_date is None:
            return None

        trace = self.resolve_provenance(segment.id, slot_index)
        if trace.is_range_excluded:
            return None

        state = self.states_by_id.get(trace.occurrence_id)
        if state is not None and state.disposition != "active":
            return None

        mask = set(state.override_mask) if state is not None else set()

        title = (
            state.override_title
            if (state is not None and "title" in mask and state.override_title)
            else segment.title
        )
        description = (
            state.override_description
            if (state is not None and "description" in mask)
            else segment.description
        )
        if state is not None and "category" in mask:
            cat_id = state.override_category_id
        else:
            cat_id = segment.category_id
        category = self.categories_by_id.get(cat_id) if cat_id is not None else None

        priority = (
            state.override_priority
            if (state is not None and "priority" in mask)
            else segment.priority
        )
        effort = (
            state.override_effort
            if (state is not None and "effort" in mask)
            else segment.effort
        )

        status_val = state.status if (state is not None and state.status) else "pending"
        completed_at = state.completed_at if state is not None else None

        # Effective schedule precedence:
        # 1. Completed protected snapshot
        # 2. Explicit 'schedule' override
        # 3. Inherited segment pattern
        eff_all_day: date | None = None
        eff_start: datetime | None = None
        eff_due: datetime | None = None

        if status_val == "completed" and state is not None:
            if state.snapshot_all_day_date is not None:
                sched_kind = "all_day"
                eff_all_day = state.snapshot_all_day_date
            else:
                sched_kind = "timed"
                eff_start = state.snapshot_start_at
                eff_due = state.snapshot_due_at
        elif state is not None and "schedule" in mask:
            if state.override_all_day_date is not None:
                sched_kind = "all_day"
                eff_all_day = state.override_all_day_date
            else:
                sched_kind = "timed"
                eff_start = state.override_start_at
                eff_due = state.override_due_at
        elif segment.local_start_time is not None:
            assert segment.duration_minutes is not None
            assert segment.origin_timezone is not None
            sched_kind = "timed"
            win = resolve_timed_occurrence(
                nominal_date=nom_date,
                local_start_time=segment.local_start_time,
                duration_minutes=segment.duration_minutes,
                origin_timezone=segment.origin_timezone,
            )
            eff_start = win.start_at
            eff_due = win.due_at
        else:
            sched_kind = "all_day"
            eff_all_day = nom_date

        if status_val == "completed":
            is_overdue = False
        elif sched_kind == "timed":
            assert eff_due is not None
            is_overdue = eff_due < now
        else:
            assert eff_all_day is not None
            today_local = now.astimezone(display_tz).date()
            is_overdue = eff_all_day < today_local

        # Effective reminder resolution
        seg_rem = self.segment_reminders.get(segment.id)
        if state is None or state.reminder_mode == "inherit":
            rem_mode = "inherit"
            seg_timing = _reminder_to_timing_wire(seg_rem)
            eff_rem_timing = (
                seg_timing
                if (seg_timing is not None and seg_timing["kind"] == sched_kind)
                else None
            )
        elif state.reminder_mode == "off":
            rem_mode = "off"
            eff_rem_timing = None
        else:
            rem_mode = "custom"
            occ_rem = self.occurrence_reminders.get(trace.occurrence_id)
            eff_rem_timing = _reminder_to_timing_wire(occ_rem)

        first_live = self.live_segments[0] if self.live_segments else None
        is_first = (
            first_live is not None
            and segment.id == first_live.id
            and slot_index == first_live.start_index
        )

        occ_ref = mint_occurrence_ref(
            user_id=self.series.user_id,
            series_id=self.series.id,
            occurrence_id=trace.occurrence_id,
            segment_id=segment.id,
            slot_index=slot_index,
            original_slot_date=trace.original_slot_date,
            now=now,
        )

        return ResolvedOccurrence(
            occurrence_id=trace.occurrence_id,
            series=self.series,
            live_segment=segment,
            slot_index=slot_index,
            nominal_date=nom_date,
            origin_segment_id=trace.origin_segment_id,
            original_slot_date=trace.original_slot_date,
            is_first_original_slot=is_first,
            state=state,
            title=title,
            description=description,
            category=category,
            priority=priority,
            effort=effort,
            status=status_val,
            completed_at=completed_at,
            schedule_kind=sched_kind,
            effective_all_day_date=eff_all_day,
            effective_start_at=eff_start,
            effective_due_at=eff_due,
            is_overdue=is_overdue,
            reminder_mode=rem_mode,
            effective_reminder_timing=eff_rem_timing,
            occurrence_ref=occ_ref,
        )

    def resolve_representatives(
        self,
        *,
        now: datetime,
        display_tz: ZoneInfo,
    ) -> list[ResolvedOccurrence]:
        """Bounded representative collection for Tasks view (zero unbounded scans)."""
        by_id: dict[UUID, ResolvedOccurrence] = {}
        today_local = now.astimezone(display_tz).date()

        # 1. Resolve all active persisted states (completed, overridden, moved-in)
        for st in self.states_by_id.values():
            if st.disposition != "active":
                continue
            seg = self.segments_by_id.get(st.last_segment_id)
            if seg is None or seg.active_order is None:
                continue
            resolved = self.resolve_live_slot(
                seg, st.last_slot_index, now=now, display_tz=display_tz
            )
            if resolved is not None:
                by_id[resolved.occurrence_id] = resolved

        # 2. Find overdue, active-today, and earliest upcoming pending slot per series
        found_upcoming = False
        scanned = 0
        for seg in self.live_segments:
            if found_upcoming or scanned >= MAX_REPRESENTATIVE_SCAN_SLOTS:
                break
            rule = self.rules_by_segment[seg.id]
            hi = (
                min(seg.end_index_exclusive, rule.last_index + 1)
                if seg.end_index_exclusive is not None
                else rule.last_index + 1
            )
            if hi <= seg.start_index:
                continue

            # Start from segment start_index; for very old series, jump near today
            # while still checking overdue slots in bounded batches.
            idx = seg.start_index
            while idx < hi and scanned < MAX_REPRESENTATIVE_SCAN_SLOTS:
                scanned += 1
                resolved = self.resolve_live_slot(
                    seg, idx, now=now, display_tz=display_tz
                )
                idx += 1
                if resolved is None:
                    continue
                if resolved.status == "completed":
                    by_id[resolved.occurrence_id] = resolved
                    continue
                by_id[resolved.occurrence_id] = resolved
                # Stop once we have the first non-overdue future/today pending slot
                if not resolved.is_overdue:
                    if (
                        resolved.schedule_kind == "all_day"
                        and resolved.effective_all_day_date is not None
                        and resolved.effective_all_day_date >= today_local
                    ) or (
                        resolved.schedule_kind == "timed"
                        and resolved.effective_due_at is not None
                        and resolved.effective_due_at >= now
                    ):
                        found_upcoming = True
                        break

        return list(by_id.values())


def load_series_resolver(*, user_id: UUID, series_id: UUID) -> SeriesResolver:
    """Load one series graph in 6 fixed bounded queries (zero N+1)."""
    try:
        series = RecurringSeries.objects.get(id=series_id, user_id=user_id)
    except RecurringSeries.DoesNotExist as exc:
        raise OccurrenceNotFoundError("Series not found.") from exc

    segments = list(
        RecurrenceSegment.objects.filter(user_id=user_id, series_id=series_id)
    )
    sources = list(
        RecurrenceSegmentSource.objects.filter(user_id=user_id, series_id=series_id)
    )
    exclusions = list(
        RecurrenceExclusionRange.objects.filter(user_id=user_id, series_id=series_id)
    )
    states = list(OccurrenceState.objects.filter(user_id=user_id, series_id=series_id))

    seg_ids = [s.id for s in segments]
    occ_ids = [st.occurrence_id for st in states]
    cat_ids = {s.category_id for s in segments if s.category_id is not None} | {
        st.override_category_id for st in states if st.override_category_id is not None
    }

    seg_reminders: dict[UUID, Reminder] = {}
    if seg_ids:
        for rem in Reminder.objects.filter(user_id=user_id, segment_id__in=seg_ids):
            if rem.segment_id is not None:
                seg_reminders[rem.segment_id] = rem

    occ_reminders: dict[UUID, Reminder] = {}
    if occ_ids:
        for rem in Reminder.objects.filter(user_id=user_id, occurrence_id__in=occ_ids):
            if rem.occurrence_id is not None:
                occ_reminders[rem.occurrence_id] = rem

    categories_by_id: dict[UUID, Category] = {}
    if cat_ids:
        for cat in Category.objects.filter(user_id=user_id, id__in=cat_ids):
            categories_by_id[cat.id] = cat

    return SeriesResolver(
        series=series,
        segments=segments,
        sources=sources,
        exclusions=exclusions,
        states=states,
        segment_reminders=seg_reminders,
        occurrence_reminders=occ_reminders,
        categories_by_id=categories_by_id,
    )


def resolve_occurrence_from_locator(
    *,
    user_id: UUID,
    occurrence_id: UUID,
    raw_occurrence_ref: str | None,
    now: datetime,
    display_tz: ZoneInfo,
) -> tuple[SeriesResolver, OccurrenceLocator, ResolvedOccurrence]:
    """Verify opaque locator and resolve live canonical occurrence (fail-closed)."""
    if not raw_occurrence_ref or not isinstance(raw_occurrence_ref, str):
        raise OccurrenceRefRequiredError("occurrence_ref query parameter is required.")

    try:
        locator = verify_occurrence_ref(
            raw_occurrence_ref,
            expected_user_id=user_id,
            expected_occurrence_id=occurrence_id,
            now=now,
        )
    except OccurrenceLocatorExpiredError as exc:
        raise OccurrenceRefStaleError("Occurrence reference has expired.") from exc
    except OccurrenceLocatorError as exc:
        # Owner mismatch / forged token fails closed without leaking cross-owner data
        raise OccurrenceNotFoundError("Occurrence not found.") from exc

    resolver = load_series_resolver(user_id=user_id, series_id=locator.series_id)
    seg = resolver.segments_by_id.get(locator.segment_id)
    if seg is None or seg.active_order is None:
        raise OccurrenceRefStaleError(
            "Occurrence reference points to a retired or removed segment."
        )

    resolved = resolver.resolve_live_slot(
        seg, locator.slot_index, now=now, display_tz=display_tz
    )
    if resolved is None:
        raise OccurrenceRefStaleError(
            "Occurrence is no longer live or has been excluded."
        )
    if resolved.occurrence_id != occurrence_id:
        raise OccurrenceRefStaleError(
            "Occurrence reference no longer matches canonical identity."
        )

    return resolver, locator, resolved


def get_resolved_occurrence(
    *,
    session_key: str,
    occurrence_id: UUID,
    occurrence_ref: str | None,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = timezone.now,
) -> dict[str, Any]:
    """Read authoritative resolved occurrence (`GET /api/v1/occurrences/{id}/`)."""
    with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
        now = now_fn()
        _, _, resolved = resolve_occurrence_from_locator(
            user_id=auth_ctx.user_id,
            occurrence_id=occurrence_id,
            raw_occurrence_ref=occurrence_ref,
            now=now,
            display_tz=display_tz,
        )
        return resolved.to_wire()


def duplicate_occurrence_draft(
    *,
    session_key: str,
    occurrence_id: UUID,
    occurrence_ref: str | None,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = timezone.now,
) -> dict[str, Any]:
    """Read unsaved independent duplicate draft (`GET .../duplicate-draft/`).

    Performs ZERO database writes. Copies effective saved properties and
    compatible reminder; recurrence off, implicit pending.
    """
    with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
        now = now_fn()
        _, _, resolved = resolve_occurrence_from_locator(
            user_id=auth_ctx.user_id,
            occurrence_id=occurrence_id,
            raw_occurrence_ref=occurrence_ref,
            now=now,
            display_tz=display_tz,
        )
        return resolved.to_duplicate_draft_wire()


def list_resolved_series_activities(
    *,
    user_id: UUID,
    now: datetime,
    display_tz: ZoneInfo,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Batch-load owned series in constant queries (no N+1) and resolve items."""
    series_list = list(
        RecurringSeries.objects.filter(user_id=user_id).order_by("-created_at", "id")
    )
    if not series_list:
        return [], []

    series_ids = [s.id for s in series_list]
    all_segments = list(
        RecurrenceSegment.objects.filter(user_id=user_id, series_id__in=series_ids)
    )
    all_sources = list(
        RecurrenceSegmentSource.objects.filter(
            user_id=user_id, series_id__in=series_ids
        )
    )
    all_exclusions = list(
        RecurrenceExclusionRange.objects.filter(
            user_id=user_id, series_id__in=series_ids
        )
    )
    all_states = list(
        OccurrenceState.objects.filter(user_id=user_id, series_id__in=series_ids)
    )

    seg_ids = [s.id for s in all_segments]
    occ_ids = [st.occurrence_id for st in all_states]
    cat_ids = {s.category_id for s in all_segments if s.category_id is not None} | {
        st.override_category_id
        for st in all_states
        if st.override_category_id is not None
    }

    seg_reminders: dict[UUID, Reminder] = {}
    if seg_ids:
        for rem in Reminder.objects.filter(user_id=user_id, segment_id__in=seg_ids):
            if rem.segment_id is not None:
                seg_reminders[rem.segment_id] = rem

    occ_reminders: dict[UUID, Reminder] = {}
    if occ_ids:
        for rem in Reminder.objects.filter(user_id=user_id, occurrence_id__in=occ_ids):
            if rem.occurrence_id is not None:
                occ_reminders[rem.occurrence_id] = rem

    categories_by_id: dict[UUID, Category] = {}
    if cat_ids:
        for cat in Category.objects.filter(user_id=user_id, id__in=cat_ids):
            categories_by_id[cat.id] = cat

    segs_by_series: dict[UUID, list[RecurrenceSegment]] = defaultdict(list)
    for seg in all_segments:
        segs_by_series[seg.series_id].append(seg)

    srcs_by_series: dict[UUID, list[RecurrenceSegmentSource]] = defaultdict(list)
    for src in all_sources:
        srcs_by_series[src.series_id].append(src)

    ex_by_series: dict[UUID, list[RecurrenceExclusionRange]] = defaultdict(list)
    for ex in all_exclusions:
        ex_by_series[ex.series_id].append(ex)

    states_by_series: dict[UUID, list[OccurrenceState]] = defaultdict(list)
    for st in all_states:
        states_by_series[st.series_id].append(st)

    wire_items: list[dict[str, Any]] = []
    snapshot_parts: list[str] = []
    for series in series_list:
        resolver = SeriesResolver(
            series=series,
            segments=segs_by_series.get(series.id, []),
            sources=srcs_by_series.get(series.id, []),
            exclusions=ex_by_series.get(series.id, []),
            states=states_by_series.get(series.id, []),
            segment_reminders=seg_reminders,
            occurrence_reminders=occ_reminders,
            categories_by_id=categories_by_id,
        )
        reps = resolver.resolve_representatives(now=now, display_tz=display_tz)
        for rep in reps:
            wire_items.append(rep.to_wire())
        snapshot_parts.append(f"s:{series.id}:{series.version}")

    return wire_items, snapshot_parts
