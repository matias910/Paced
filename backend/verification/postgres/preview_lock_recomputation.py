"""PostgreSQL lock-time recurrence preview recomputation verification (PF-01).

Closes the V15/G1/G4 evidence gap recorded in V23 (#147):
- Persists recurrence lineage, segments, occurrence states, and detached tasks
  in disposable isolated PostgreSQL schemas via `PostgresVerificationHarness`.
- Generates read-only previews at `T1` using the canonical V08 oracle
  (`build_mutation_plan`), capturing aggregate root version and impact summary.
- At commit time `T2`, acquires a real PostgreSQL `recurring_series FOR UPDATE`
  row lock, rehydrates live relational state while holding the lock, and
  recomputes time-dependent impact via V08 `commit_mutation_plan`.
- Rejects drifted time-dependent impact with `PlanStaleError(code='PLAN_STALE')`
  even when `recurring_series.version` is unchanged, with zero partial writes,
  zero version increments, and zero post-commit external effects.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql

from verification.recurrence.effective_state_oracle import (
    AllDaySchedule,
    AllDayScheduleTemplate,
    DetachedTaskSnapshot,
    EffectiveSegmentDefaults,
    LifecycleDisposition,
    OccurrenceReminderMode,
    OccurrenceStateRecord,
    TimedSchedule,
    TimedScheduleTemplate,
)
from verification.recurrence.preview_parity_oracle import (
    MutationPlan,
    MutationRequest,
    OperationImpactSummary,
    PlannedSegment,
    PlanRejectionReason,
    PlanValidationError,
    RecurrenceWorkspaceState,
    build_mutation_plan,
    commit_mutation_plan,
)
from verification.recurrence.scoped_deletion_oracle import SlotStatus
from verification.recurrence.segment_oracle import (
    Frequency,
    OccurrenceCoordinate,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
)


class PreviewLockRecomputationError(RuntimeError):
    """Base error for PF-01 lock-time preview recomputation verification."""


class PlanStaleError(PreviewLockRecomputationError):
    """Raised when lock-time recomputation detects PLAN_STALE (drift/expiry)."""

    def __init__(
        self,
        *,
        reason: PlanRejectionReason,
        detail: str,
        preview_impact: OperationImpactSummary,
    ) -> None:
        self.code = "PLAN_STALE"
        self.reason = reason
        self.detail = detail
        self.preview_impact = preview_impact
        super().__init__(f"[{self.code}:{reason.value}] {detail}")


class PlanVersionConflictError(PreviewLockRecomputationError):
    """Raised when recurring_series.version changed before lock acquisition."""

    def __init__(self, *, expected_version: int, actual_version: int) -> None:
        self.code = "VERSION_CONFLICT"
        self.expected_version = expected_version
        self.actual_version = actual_version
        super().__init__(
            f"[{self.code}] expected version {expected_version}, "
            f"found {actual_version}."
        )


class PlanOwnershipError(PreviewLockRecomputationError):
    """Raised when commit actor does not own the locked series or plan."""


class InjectedPreviewCommitFailureError(PreviewLockRecomputationError):
    """Raised intentionally after DB writes and before COMMIT to prove rollback."""


@dataclass(frozen=True, slots=True)
class PreviewPostCommitEffect:
    user_id: UUID
    series_id: UUID
    previous_version: int
    new_version: int
    detached_count: int
    surviving_count: int


@dataclass(frozen=True, slots=True)
class CommittedPreviewMutation:
    series_id: UUID
    previous_version: int
    new_version: int
    applied_impact: OperationImpactSummary
    created_detached_task_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class PreviewSchemaSnapshot:
    recurring_series: tuple[tuple[Any, ...], ...]
    recurrence_segments: tuple[tuple[Any, ...], ...]
    occurrence_states: tuple[tuple[Any, ...], ...]
    tasks: tuple[tuple[Any, ...], ...]


def create_preview_lock_schema_objects(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> None:
    """Create disposable PF-01 relational tables inside `verify_<hex>`."""
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE {s}.recurring_series (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    version BIGINT NOT NULL CHECK (version >= 1),
                    UNIQUE (user_id, id)
                );

                CREATE TABLE {s}.recurrence_segments (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    active_order INT NULL CHECK (
                        active_order IS NULL OR active_order >= 0
                    ),
                    title TEXT NOT NULL CHECK (
                        char_length(btrim(title)) BETWEEN 1 AND 200
                    ),
                    frequency TEXT NOT NULL CHECK (
                        frequency IN ('daily', 'weekly', 'monthly', 'yearly')
                    ),
                    interval_step INT NOT NULL CHECK (interval_step BETWEEN 1 AND 99),
                    anchor_date DATE NOT NULL,
                    weekdays INT[] NULL,
                    end_date DATE NULL,
                    max_occurrences INT NULL CHECK (
                        max_occurrences IS NULL OR max_occurrences BETWEEN 1 AND 999
                    ),
                    start_index INT NOT NULL CHECK (start_index >= 0),
                    end_index_exclusive INT NOT NULL CHECK (
                        end_index_exclusive > start_index
                    ),
                    is_open_ended BOOLEAN NOT NULL DEFAULT FALSE,
                    local_start_time TIME NULL,
                    duration_minutes INT NULL CHECK (
                        duration_minutes IS NULL
                        OR duration_minutes BETWEEN 1 AND 1439
                    ),
                    origin_timezone TEXT NULL,
                    UNIQUE (user_id, series_id, id),
                    FOREIGN KEY (user_id, series_id)
                        REFERENCES {s}.recurring_series (user_id, id)
                        ON DELETE CASCADE
                );

                CREATE UNIQUE INDEX pf01_live_segment_order_uq
                    ON {s}.recurrence_segments (series_id, active_order)
                    WHERE active_order IS NOT NULL;

                CREATE TABLE {s}.occurrence_states (
                    occurrence_id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    origin_segment_id UUID NOT NULL,
                    origin_slot_index INT NOT NULL CHECK (origin_slot_index >= 0),
                    original_slot_date DATE NOT NULL,
                    last_segment_id UUID NOT NULL,
                    last_slot_index INT NOT NULL CHECK (last_slot_index >= 0),
                    disposition TEXT NOT NULL CHECK (
                        disposition IN ('active', 'excluded', 'detached', 'stopped')
                    ),
                    status TEXT NULL CHECK (status IN ('pending', 'completed')),
                    completed_at TIMESTAMPTZ NULL,
                    snapshot_start_at TIMESTAMPTZ NULL,
                    snapshot_due_at TIMESTAMPTZ NULL,
                    snapshot_all_day_date DATE NULL,
                    FOREIGN KEY (user_id, series_id)
                        REFERENCES {s}.recurring_series (user_id, id)
                        ON DELETE CASCADE
                );

                CREATE TABLE {s}.tasks (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    title TEXT NOT NULL CHECK (
                        char_length(btrim(title)) BETWEEN 1 AND 200
                    ),
                    detached_from_occurrence_id UUID NULL,
                    origin_nominal_date DATE NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'completed')),
                    start_at TIMESTAMPTZ NULL,
                    due_at TIMESTAMPTZ NULL,
                    all_day_date DATE NULL,
                    completed_at TIMESTAMPTZ NULL,
                    version BIGINT NOT NULL CHECK (version >= 1)
                );
                """
            ).format(s=s)
        )
    conn.commit()


def snapshot_preview_schema(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> PreviewSchemaSnapshot:
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT id, user_id, version FROM {s}.recurring_series ORDER BY id ASC"
            ).format(s=s)
        )
        series = tuple(cur.fetchall())

        cur.execute(
            sql.SQL(
                """
                SELECT id, user_id, series_id, active_order, title, frequency,
                       interval_step, anchor_date, weekdays, end_date,
                       max_occurrences, start_index, end_index_exclusive,
                       is_open_ended, local_start_time, duration_minutes,
                       origin_timezone
                FROM {s}.recurrence_segments
                ORDER BY id ASC
                """
            ).format(s=s)
        )
        segments = tuple(
            (*r[:8], tuple(r[8]) if r[8] is not None else None, *r[9:])
            for r in cur.fetchall()
        )

        cur.execute(
            sql.SQL(
                """
                SELECT occurrence_id, user_id, series_id, origin_segment_id,
                       origin_slot_index, original_slot_date, last_segment_id,
                       last_slot_index, disposition, status, completed_at,
                       snapshot_start_at, snapshot_due_at, snapshot_all_day_date
                FROM {s}.occurrence_states
                ORDER BY occurrence_id ASC
                """
            ).format(s=s)
        )
        states = tuple(cur.fetchall())

        cur.execute(
            sql.SQL(
                """
                SELECT id, user_id, title, detached_from_occurrence_id,
                       origin_nominal_date, status, start_at, due_at,
                       all_day_date, completed_at, version
                FROM {s}.tasks
                ORDER BY id ASC
                """
            ).format(s=s)
        )
        tasks = tuple(cur.fetchall())
    conn.commit()
    return PreviewSchemaSnapshot(
        recurring_series=series,
        recurrence_segments=segments,
        occurrence_states=states,
        tasks=tasks,
    )


def seed_timed_daily_series(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    series_id: UUID,
    segment_id: UUID,
    title: str,
    anchor_date: date,
    max_occurrences: int,
    local_start_time: time,
    duration_minutes: int,
    origin_timezone: str = "UTC",
    version: int = 5,
) -> None:
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.recurring_series (id, user_id, version) "
                "VALUES (%s, %s, %s)"
            ).format(s=s),
            (series_id, user_id, version),
        )
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {s}.recurrence_segments (
                    id, user_id, series_id, active_order, title, frequency,
                    interval_step, anchor_date, weekdays, end_date,
                    max_occurrences, start_index, end_index_exclusive,
                    is_open_ended, local_start_time, duration_minutes,
                    origin_timezone
                ) VALUES (
                    %s, %s, %s, 0, %s, 'daily', 1, %s, NULL, NULL,
                    %s, 0, %s, FALSE, %s, %s, %s
                )
                """
            ).format(s=s),
            (
                segment_id,
                user_id,
                series_id,
                title,
                anchor_date,
                max_occurrences,
                max_occurrences,
                local_start_time,
                duration_minutes,
                origin_timezone,
            ),
        )
    conn.commit()


def _hydrate_workspace_state(
    cur: psycopg.Cursor[Any],
    schema_name: str,
    *,
    user_id: UUID,
    series_id: UUID,
    lock_root: bool,
    after_root_lock_hook: Callable[[int], None] | None = None,
) -> RecurrenceWorkspaceState:
    s = sql.Identifier(schema_name)
    lock_sql = sql.SQL(" FOR UPDATE") if lock_root else sql.SQL("")
    cur.execute(
        sql.SQL(
            "SELECT user_id, version FROM {s}.recurring_series WHERE id = %s"
        ).format(s=s)
        + lock_sql,
        (series_id,),
    )
    root_row = cur.fetchone()
    if root_row is None:
        raise PlanValidationError(
            PlanRejectionReason.LINEAGE_NOT_FOUND,
            f"Series {series_id} does not exist.",
        )
    owner_id, version = root_row[0], int(root_row[1])
    if owner_id != user_id:
        raise PlanOwnershipError("Actor does not own target recurring series.")
    if lock_root and after_root_lock_hook is not None:
        after_root_lock_hook(version)

    cur.execute(
        sql.SQL(
            """
            SELECT id, active_order, title, frequency, interval_step,
                   anchor_date, weekdays, end_date, max_occurrences,
                   start_index, end_index_exclusive, is_open_ended,
                   local_start_time, duration_minutes, origin_timezone
            FROM {s}.recurrence_segments
            WHERE user_id = %s AND series_id = %s
            ORDER BY active_order NULLS LAST, id ASC
            """
        ).format(s=s),
        (user_id, series_id),
    )
    active_segments: list[PlannedSegment] = []
    retired_segments: list[RecurrenceSegment] = []
    for row in cur.fetchall():
        (
            seg_id,
            active_order,
            title,
            freq,
            step,
            anchor_d,
            wd_arr,
            end_d,
            max_occ,
            s_idx,
            e_idx,
            is_open,
            l_time,
            dur_min,
            o_tz,
        ) = row
        rule = RecurrenceRule(
            frequency=Frequency(freq),
            start_date=anchor_d,
            interval=int(step),
            weekdays=tuple(int(w) for w in wd_arr) if wd_arr is not None else None,
            end_date=end_d,
            max_occurrences=int(max_occ) if max_occ is not None else None,
        )
        seg = RecurrenceSegment(
            segment_id=seg_id,
            rule=rule,
            slice=SegmentSlice(int(s_idx), int(e_idx)),
        )
        if active_order is None:
            retired_segments.append(seg)
        else:
            sched_tpl = (
                TimedScheduleTemplate(l_time, int(dur_min), str(o_tz))
                if l_time is not None
                else AllDayScheduleTemplate()
            )
            defaults = EffectiveSegmentDefaults(
                title=str(title),
                schedule_template=sched_tpl,
            )
            active_segments.append(
                PlannedSegment(
                    segment=seg,
                    defaults=defaults,
                    is_open_ended=bool(is_open),
                )
            )

    cur.execute(
        sql.SQL(
            """
            SELECT occurrence_id, origin_segment_id, origin_slot_index,
                   original_slot_date, last_segment_id, last_slot_index,
                   disposition, status, completed_at, snapshot_start_at,
                   snapshot_due_at, snapshot_all_day_date
            FROM {s}.occurrence_states
            WHERE user_id = %s AND series_id = %s
            ORDER BY occurrence_id ASC
            """
        ).format(s=s),
        (user_id, series_id),
    )
    states: list[OccurrenceStateRecord] = []
    for row in cur.fetchall():
        (
            occ_id,
            orig_seg,
            orig_idx,
            orig_d,
            last_seg,
            last_idx,
            disp,
            st,
            comp_at,
            snap_s,
            snap_d,
            snap_ad,
        ) = row
        disp_enum = LifecycleDisposition(disp)
        snap_sched = None
        if snap_ad is not None:
            snap_sched = AllDaySchedule(snap_ad)
        elif snap_s is not None and snap_d is not None:
            snap_sched = TimedSchedule(snap_s, snap_d)
        states.append(
            OccurrenceStateRecord(
                occurrence_id=occ_id,
                origin_coordinate=OccurrenceCoordinate(orig_seg, int(orig_idx)),
                origin_nominal_date=orig_d,
                last_coordinate=OccurrenceCoordinate(last_seg, int(last_idx)),
                disposition=disp_enum,
                status=SlotStatus(st) if st is not None else None,
                completed_at=comp_at,
                completion_snapshot=snap_sched,
                reminder_mode=(
                    OccurrenceReminderMode.INHERIT
                    if disp_enum is LifecycleDisposition.ACTIVE
                    else None
                ),
            )
        )

    cur.execute(
        sql.SQL(
            """
            SELECT id, detached_from_occurrence_id, origin_nominal_date, title,
                   status, start_at, due_at, all_day_date, completed_at
            FROM {s}.tasks
            WHERE user_id = %s AND detached_from_occurrence_id IS NOT NULL
            ORDER BY id ASC
            """
        ).format(s=s),
        (user_id,),
    )
    detached: list[DetachedTaskSnapshot] = []
    for row in cur.fetchall():
        tid, src_occ, orig_nom_d, t_title, t_st, st_at, d_at, ad_d, c_at = row
        t_sched = None
        if ad_d is not None:
            t_sched = AllDaySchedule(ad_d)
        elif st_at is not None and d_at is not None:
            t_sched = TimedSchedule(st_at, d_at)
        detached.append(
            DetachedTaskSnapshot(
                task_id=tid,
                origin_occurrence_id=src_occ,
                origin_nominal_date=orig_nom_d,
                status=SlotStatus(t_st),
                completed_at=c_at,
                title=str(t_title),
                description=None,
                category_id=None,
                priority=None,
                effort=None,
                effective_schedule=t_sched,
                effective_reminder=None,
            )
        )

    return RecurrenceWorkspaceState(
        owner_id=owner_id,
        series_id=series_id,
        version=version,
        active_segments=tuple(active_segments),
        retired_segments=tuple(retired_segments),
        states=tuple(states),
        detached_tasks=tuple(detached),
    )


def preview_series_mutation_pg(
    conn: psycopg.Connection[Any],
    schema_name: str,
    request: MutationRequest,
    *,
    preview_as_of: datetime,
    display_timezone: str = "UTC",
    ttl: timedelta = timedelta(minutes=15),
) -> MutationPlan:
    """Read-only preview from PostgreSQL using canonical V08 `build_mutation_plan`."""
    try:
        with conn.cursor() as cur:
            state = _hydrate_workspace_state(
                cur,
                schema_name,
                user_id=request.owner_id,
                series_id=request.series_id,
                lock_root=False,
            )
        # Explicitly rollback read transaction to prove preview never writes.
        conn.rollback()
    except Exception:
        conn.rollback()
        raise

    return build_mutation_plan(
        state,
        request,
        as_of=preview_as_of,
        display_timezone=display_timezone,
        ttl=ttl,
    )


def commit_series_mutation_under_root_lock_pg(
    conn: psycopg.Connection[Any],
    schema_name: str,
    plan: MutationPlan,
    request: MutationRequest,
    *,
    commit_as_of: datetime,
    display_timezone: str = "UTC",
    after_root_lock_hook: Callable[[int], None] | None = None,
    fail_before_commit: bool = False,
    on_commit_effect: Callable[[PreviewPostCommitEffect], None] | None = None,
) -> CommittedPreviewMutation:
    """Acquire `recurring_series FOR UPDATE`, recompute canonical V08 impact
    against live PostgreSQL state at `commit_as_of`, reject `PLAN_STALE` on any
    time-dependent drift even when version is unchanged, or persist atomically.
    """
    s = sql.Identifier(schema_name)
    post_effect: PreviewPostCommitEffect | None = None
    committed: CommittedPreviewMutation | None = None

    try:
        with conn.cursor() as cur:
            live_state = _hydrate_workspace_state(
                cur,
                schema_name,
                user_id=request.owner_id,
                series_id=request.series_id,
                lock_root=True,
                after_root_lock_hook=after_root_lock_hook,
            )
            existing_detached_ids = {t.task_id for t in live_state.detached_tasks}

            try:
                result = commit_mutation_plan(
                    live_state,
                    plan,
                    request,
                    commit_as_of=commit_as_of,
                    display_timezone=display_timezone,
                )
            except PlanValidationError as exc:
                if exc.reason in {
                    PlanRejectionReason.IMPACT_DRIFT,
                    PlanRejectionReason.PLAN_EXPIRED,
                }:
                    raise PlanStaleError(
                        reason=exc.reason,
                        detail=exc.detail,
                        preview_impact=plan.impact,
                    ) from exc
                if exc.reason is PlanRejectionReason.STALE_VERSION:
                    raise PlanVersionConflictError(
                        expected_version=plan.expected_version,
                        actual_version=live_state.version,
                    ) from exc
                if exc.reason is PlanRejectionReason.OWNER_MISMATCH:
                    raise PlanOwnershipError(exc.detail) from exc
                raise

            next_state = result.state

            # 1. Retire previously active segments & persist new active segments
            cur.execute(
                sql.SQL(
                    "UPDATE {s}.recurrence_segments SET active_order = NULL "
                    "WHERE user_id = %s AND series_id = %s"
                ).format(s=s),
                (request.owner_id, request.series_id),
            )
            for order_idx, pseg in enumerate(next_state.active_segments):
                rule = pseg.segment.rule
                tpl = pseg.defaults.schedule_template
                l_time = (
                    tpl.local_start_time
                    if isinstance(tpl, TimedScheduleTemplate)
                    else None
                )
                dur_min = (
                    tpl.duration_minutes
                    if isinstance(tpl, TimedScheduleTemplate)
                    else None
                )
                o_tz = (
                    tpl.origin_timezone
                    if isinstance(tpl, TimedScheduleTemplate)
                    else None
                )
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {s}.recurrence_segments (
                            id, user_id, series_id, active_order, title,
                            frequency, interval_step, anchor_date, weekdays,
                            end_date, max_occurrences, start_index,
                            end_index_exclusive, is_open_ended,
                            local_start_time, duration_minutes, origin_timezone
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        ON CONFLICT (id) DO UPDATE
                        SET active_order = EXCLUDED.active_order,
                            title = EXCLUDED.title
                        """
                    ).format(s=s),
                    (
                        pseg.segment_id,
                        request.owner_id,
                        request.series_id,
                        order_idx,
                        pseg.defaults.title,
                        rule.frequency.value,
                        rule.interval,
                        rule.start_date,
                        list(rule.weekdays) if rule.weekdays is not None else None,
                        rule.end_date,
                        rule.max_occurrences,
                        pseg.slice.start_index,
                        pseg.slice.end_index_exclusive,
                        pseg.is_open_ended,
                        l_time,
                        dur_min,
                        o_tz,
                    ),
                )

            # 2. Upsert occurrence_states from next_state
            for st in next_state.states:
                snap = st.completion_snapshot
                snap_s = snap.start_at if isinstance(snap, TimedSchedule) else None
                snap_d = snap.due_at if isinstance(snap, TimedSchedule) else None
                snap_ad = snap.day if isinstance(snap, AllDaySchedule) else None
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {s}.occurrence_states (
                            occurrence_id, user_id, series_id,
                            origin_segment_id, origin_slot_index,
                            original_slot_date, last_segment_id,
                            last_slot_index, disposition, status,
                            completed_at, snapshot_start_at,
                            snapshot_due_at, snapshot_all_day_date
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        ON CONFLICT (occurrence_id) DO UPDATE
                        SET last_segment_id = EXCLUDED.last_segment_id,
                            last_slot_index = EXCLUDED.last_slot_index,
                            disposition = EXCLUDED.disposition,
                            status = EXCLUDED.status,
                            completed_at = EXCLUDED.completed_at,
                            snapshot_start_at = EXCLUDED.snapshot_start_at,
                            snapshot_due_at = EXCLUDED.snapshot_due_at,
                            snapshot_all_day_date = EXCLUDED.snapshot_all_day_date
                        """
                    ).format(s=s),
                    (
                        st.occurrence_id,
                        request.owner_id,
                        request.series_id,
                        st.origin_coordinate.segment_id,
                        st.origin_coordinate.index,
                        st.origin_nominal_date,
                        st.last_coordinate.segment_id,
                        st.last_coordinate.index,
                        st.disposition.value,
                        st.status.value if st.status is not None else None,
                        st.completed_at,
                        snap_s,
                        snap_d,
                        snap_ad,
                    ),
                )

            # 3. Insert newly created detached standalone tasks
            new_detached_ids: list[UUID] = []
            for dtask in next_state.detached_tasks:
                if dtask.task_id in existing_detached_ids:
                    continue
                new_detached_ids.append(dtask.task_id)
                ds = dtask.effective_schedule
                st_at = ds.start_at if isinstance(ds, TimedSchedule) else None
                du_at = ds.due_at if isinstance(ds, TimedSchedule) else None
                ad_d = ds.day if isinstance(ds, AllDaySchedule) else None
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {s}.tasks (
                            id, user_id, title, detached_from_occurrence_id,
                            origin_nominal_date, status, start_at, due_at,
                            all_day_date, completed_at, version
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1)
                        """
                    ).format(s=s),
                    (
                        dtask.task_id,
                        request.owner_id,
                        dtask.title,
                        dtask.origin_occurrence_id,
                        dtask.origin_nominal_date,
                        dtask.status.value,
                        st_at,
                        du_at,
                        ad_d,
                        dtask.completed_at,
                    ),
                )

            # 4. Guarded aggregate version increment (strictly once!)
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.recurring_series
                    SET version = version + 1
                    WHERE id = %s AND user_id = %s AND version = %s
                    RETURNING version
                    """
                ).format(s=s),
                (request.series_id, request.owner_id, plan.expected_version),
            )
            v_row = cur.fetchone()
            if v_row is None:
                raise PlanVersionConflictError(
                    expected_version=plan.expected_version,
                    actual_version=live_state.version,
                )
            new_version = int(v_row[0])

            if fail_before_commit:
                raise InjectedPreviewCommitFailureError(
                    "Injected pre-commit failure after segment/task/version writes."
                )

        conn.commit()
        committed = CommittedPreviewMutation(
            series_id=request.series_id,
            previous_version=plan.expected_version,
            new_version=new_version,
            applied_impact=result.applied_impact,
            created_detached_task_ids=tuple(new_detached_ids),
        )
        post_effect = PreviewPostCommitEffect(
            user_id=request.owner_id,
            series_id=request.series_id,
            previous_version=plan.expected_version,
            new_version=new_version,
            detached_count=len(new_detached_ids),
            surviving_count=len(result.applied_impact.preserved_occurrence_ids),
        )
    except Exception:
        conn.rollback()
        raise

    if on_commit_effect is not None and post_effect is not None:
        on_commit_effect(post_effect)

    assert committed is not None
    return committed
