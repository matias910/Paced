"""PostgreSQL effective workspace query verification (V14).

Verifies Paced's hybrid PostgreSQL + Python resolver workspace queries across
Timeline overlap, moved-in overrides, completed snapshots, cross-midnight
tasks, DST & floating all-day dates, exact sidebar counters, effective
search/filter/sort/pagination, and EXPLAIN (ANALYZE, BUFFERS) measurements
across fixture sizes.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from enum import StrEnum
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql

from verification.postgres.provenance_queries import (
    BatchProvenanceQueryCandidate,
    IncompleteProvenanceError,
    PostgresProvenanceResolution,
    create_provenance_support_objects,
    resolve_provenance_and_exclusions_batch_pg,
)
from verification.recurrence.effective_state_oracle import (
    AllDaySchedule,
    AllDayScheduleTemplate,
    OccurrenceSchedule,
    TimedSchedule,
    TimedScheduleTemplate,
    is_schedule_currently_active,
    is_schedule_overdue,
)
from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.rank_select_oracle import (
    _resolve_daily_rule,
    _resolve_monthly_rule,
    _resolve_weekly_rule,
    _resolve_yearly_rule,
    lower_bound,
    monthly_lower_bound,
    monthly_nominal_date_at,
    nominal_date_at,
    weekly_lower_bound,
    weekly_nominal_date_at,
    yearly_lower_bound,
    yearly_nominal_date_at,
)


class ActivityType(StrEnum):
    TASK = "task"
    RECURRING_OCCURRENCE = "recurring_occurrence"


class WorkspaceSortField(StrEnum):
    NAME = "name"
    DUE_DATE = "due_date"
    PRIORITY = "priority"
    EFFORT = "effort"


_LEVEL_RANK = {"low": 1, "medium": 2, "high": 3}


@dataclass(frozen=True, slots=True)
class EffectiveActivity:
    activity_id: UUID
    activity_type: ActivityType
    series_id: UUID | None
    title: str
    description: str | None
    category_id: UUID | None
    category_name: str | None
    priority: str | None
    effort: str | None
    status: str
    completed_at: datetime | None
    schedule: OccurrenceSchedule | None
    is_overdue: bool
    is_currently_active: bool
    origin_nominal_date: date | None = None
    is_from_snapshot: bool = False


@dataclass(frozen=True, slots=True)
class WorkspaceCounters:
    overdue: int
    pending_not_overdue: int
    completed: int


@dataclass(frozen=True, slots=True)
class TasksPageResult:
    items: tuple[EffectiveActivity, ...]
    page: int
    page_size: int
    total_completed_recurring: int
    has_next_page: bool


@dataclass(frozen=True, slots=True)
class WorkspaceExplainMetrics:
    fixture_label: str
    tasks_query_ms: float
    states_query_ms: float
    segments_query_ms: float
    total_shared_hits: int
    total_shared_reads: int


def create_workspace_schema_objects(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> None:
    """Create disposable V14 workspace tables & candidate indexes in verify_<hex>."""
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE {s}.categories (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    name TEXT NOT NULL CHECK (
                        name = btrim(name)
                        AND char_length(name) BETWEEN 1 AND 50
                        AND lower(name) <> 'uncategorized'
                    ),
                    UNIQUE (user_id, id)
                );

                CREATE UNIQUE INDEX categories_user_name_ci_uq
                    ON {s}.categories (user_id, lower(name));

                CREATE TABLE {s}.tasks (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    category_id UUID NULL,
                    title TEXT NOT NULL CHECK (
                        char_length(btrim(title)) BETWEEN 1 AND 200
                    ),
                    description TEXT NULL,
                    priority TEXT NULL CHECK (priority IN ('low', 'medium', 'high')),
                    effort TEXT NULL CHECK (effort IN ('low', 'medium', 'high')),
                    status TEXT NOT NULL CHECK (status IN ('pending', 'completed')),
                    completed_at TIMESTAMPTZ NULL,
                    start_at TIMESTAMPTZ NULL,
                    due_at TIMESTAMPTZ NULL,
                    all_day_date DATE NULL,
                    CHECK (
                        (status = 'pending' AND completed_at IS NULL)
                        OR (status = 'completed' AND completed_at IS NOT NULL)
                    ),
                    CHECK (
                        (start_at IS NULL AND due_at IS NULL AND all_day_date IS NULL)
                        OR (
                            start_at IS NULL
                            AND due_at IS NULL
                            AND all_day_date IS NOT NULL
                        )
                        OR (
                            start_at IS NOT NULL
                            AND due_at IS NOT NULL
                            AND all_day_date IS NULL
                            AND due_at > start_at
                            AND due_at - start_at <= INTERVAL '23 hours 59 minutes'
                        )
                    ),
                    FOREIGN KEY (user_id, category_id)
                        REFERENCES {s}.categories (user_id, id)
                );

                CREATE INDEX tasks_user_start_idx
                    ON {s}.tasks (user_id, start_at) WHERE start_at IS NOT NULL;
                CREATE INDEX tasks_user_due_idx
                    ON {s}.tasks (user_id, due_at) WHERE due_at IS NOT NULL;
                CREATE INDEX tasks_user_all_day_idx
                    ON {s}.tasks (user_id, all_day_date) WHERE all_day_date IS NOT NULL;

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
                    description TEXT NULL,
                    category_id UUID NULL,
                    priority TEXT NULL CHECK (priority IN ('low', 'medium', 'high')),
                    effort TEXT NULL CHECK (effort IN ('low', 'medium', 'high')),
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
                    end_index_exclusive INT NULL CHECK (
                        end_index_exclusive IS NULL
                        OR end_index_exclusive > start_index
                    ),
                    local_start_time TIME NULL,
                    duration_minutes INT NULL CHECK (
                        duration_minutes IS NULL OR duration_minutes BETWEEN 1 AND 1439
                    ),
                    origin_timezone TEXT NULL,
                    CHECK (
                        (
                            local_start_time IS NULL
                            AND duration_minutes IS NULL
                            AND origin_timezone IS NULL
                        )
                        OR (
                            local_start_time IS NOT NULL
                            AND duration_minutes IS NOT NULL
                            AND origin_timezone IS NOT NULL
                        )
                    ),
                    UNIQUE (user_id, series_id, id),
                    FOREIGN KEY (user_id, series_id)
                        REFERENCES {s}.recurring_series (user_id, id),
                    FOREIGN KEY (user_id, category_id)
                        REFERENCES {s}.categories (user_id, id)
                );

                CREATE UNIQUE INDEX segments_live_order_uq
                    ON {s}.recurrence_segments (series_id, active_order)
                    WHERE active_order IS NOT NULL;
                CREATE INDEX segments_user_live_idx
                    ON {s}.recurrence_segments (user_id, series_id, active_order)
                    WHERE active_order IS NOT NULL;

                CREATE TABLE {s}.recurrence_exclusion_ranges (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    source_segment_id UUID NOT NULL,
                    start_index INT NOT NULL CHECK (start_index >= 0),
                    end_index_exclusive INT NULL CHECK (
                        end_index_exclusive IS NULL
                        OR end_index_exclusive > start_index
                    ),
                    FOREIGN KEY (user_id, series_id, source_segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, series_id, id)
                );

                CREATE INDEX excl_ranges_seg_idx
                    ON {s}.recurrence_exclusion_ranges (
                        user_id, source_segment_id, start_index
                    );

                CREATE TABLE {s}.occurrence_states (
                    occurrence_id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    origin_segment_id UUID NOT NULL,
                    original_slot_date DATE NOT NULL,
                    last_segment_id UUID NOT NULL,
                    last_slot_index INT NOT NULL CHECK (last_slot_index >= 0),
                    disposition TEXT NOT NULL CHECK (
                        disposition IN ('active', 'excluded', 'detached')
                    ),
                    status TEXT NULL CHECK (status IN ('pending', 'completed')),
                    completed_at TIMESTAMPTZ NULL,
                    snapshot_start_at TIMESTAMPTZ NULL,
                    snapshot_due_at TIMESTAMPTZ NULL,
                    snapshot_all_day_date DATE NULL,
                    override_mask TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
                    override_title TEXT NULL,
                    override_description TEXT NULL,
                    override_category_id UUID NULL,
                    override_priority TEXT NULL CHECK (
                        override_priority IN ('low', 'medium', 'high')
                    ),
                    override_effort TEXT NULL CHECK (
                        override_effort IN ('low', 'medium', 'high')
                    ),
                    override_start_at TIMESTAMPTZ NULL,
                    override_due_at TIMESTAMPTZ NULL,
                    override_all_day_date DATE NULL,
                    UNIQUE (origin_segment_id, original_slot_date),
                    UNIQUE (last_segment_id, last_slot_index),
                    FOREIGN KEY (user_id, series_id)
                        REFERENCES {s}.recurring_series (user_id, id),
                    FOREIGN KEY (user_id, series_id, origin_segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, series_id, id),
                    FOREIGN KEY (user_id, series_id, last_segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, series_id, id),
                    FOREIGN KEY (user_id, override_category_id)
                        REFERENCES {s}.categories (user_id, id)
                );

                CREATE INDEX occ_states_user_override_start_idx
                    ON {s}.occurrence_states (user_id, override_start_at)
                    WHERE override_start_at IS NOT NULL;
                CREATE INDEX occ_states_user_override_all_day_idx
                    ON {s}.occurrence_states (user_id, override_all_day_date)
                    WHERE override_all_day_date IS NOT NULL;
                CREATE INDEX occ_states_user_snapshot_start_idx
                    ON {s}.occurrence_states (user_id, snapshot_start_at)
                    WHERE snapshot_start_at IS NOT NULL;
                CREATE INDEX occ_states_user_snapshot_all_day_idx
                    ON {s}.occurrence_states (user_id, snapshot_all_day_date)
                    WHERE snapshot_all_day_date IS NOT NULL;
                CREATE INDEX occ_states_user_status_idx
                    ON {s}.occurrence_states (user_id, disposition, status);
                """
            ).format(s=s)
        )
    create_provenance_support_objects(conn, schema_name, commit=False)
    conn.commit()


def _schedule_overlaps_window(
    schedule: OccurrenceSchedule | None,
    *,
    window_start_utc: datetime,
    window_end_utc: datetime,
    local_start_date: date,
    local_end_date_exclusive: date,
) -> bool:
    if schedule is None:
        return False
    if isinstance(schedule, TimedSchedule):
        return schedule.start_at < window_end_utc and schedule.due_at > window_start_utc
    return local_start_date <= schedule.day < local_end_date_exclusive


def _segment_nominal_date_at(seg: dict[str, Any], idx: int) -> date | None:
    freq = seg["frequency"]
    anchor = seg["anchor_date"]
    step = seg["interval_step"]
    end_date = seg["end_date"]
    max_occ = seg["max_occurrences"]
    if freq == "daily":
        return nominal_date_at(
            anchor, step, idx, end_date=end_date, max_occurrences=max_occ
        )
    if freq == "weekly":
        return weekly_nominal_date_at(
            anchor,
            step,
            idx,
            weekdays=seg["weekdays"],
            end_date=end_date,
            max_occurrences=max_occ,
        )
    if freq == "monthly":
        return monthly_nominal_date_at(
            anchor, step, idx, end_date=end_date, max_occurrences=max_occ
        )
    return yearly_nominal_date_at(
        anchor, step, idx, end_date=end_date, max_occurrences=max_occ
    )


def _segment_lower_bound(seg: dict[str, Any], target_date: date) -> int | None:
    freq = seg["frequency"]
    anchor = seg["anchor_date"]
    step = seg["interval_step"]
    end_date = seg["end_date"]
    max_occ = seg["max_occurrences"]
    if freq == "daily":
        return lower_bound(
            anchor, step, target_date, end_date=end_date, max_occurrences=max_occ
        )
    if freq == "weekly":
        return weekly_lower_bound(
            anchor,
            step,
            target_date,
            weekdays=seg["weekdays"],
            end_date=end_date,
            max_occurrences=max_occ,
        )
    if freq == "monthly":
        return monthly_lower_bound(
            anchor, step, target_date, end_date=end_date, max_occurrences=max_occ
        )
    return yearly_lower_bound(
        anchor, step, target_date, end_date=end_date, max_occurrences=max_occ
    )


def _segment_last_index(seg: dict[str, Any]) -> int | None:
    freq = seg["frequency"]
    anchor = seg["anchor_date"]
    step = seg["interval_step"]
    end_date = seg["end_date"]
    max_occ = seg["max_occurrences"]
    if freq == "daily":
        _, _, last_idx = _resolve_daily_rule(
            anchor, step, end_date=end_date, max_occurrences=max_occ
        )
    elif freq == "weekly":
        res_w = _resolve_weekly_rule(
            anchor,
            step,
            weekdays=seg["weekdays"],
            end_date=end_date,
            max_occurrences=max_occ,
        )
        if res_w is None:
            return None
        last_idx = res_w.last_index
    elif freq == "monthly":
        last_idx = _resolve_monthly_rule(
            anchor, step, end_date=end_date, max_occurrences=max_occ
        ).last_index
    else:
        last_idx = _resolve_yearly_rule(
            anchor, step, end_date=end_date, max_occurrences=max_occ
        ).last_index

    hi_exc = seg["end_index_exclusive"]
    if hi_exc is not None:
        last_idx = min(last_idx, hi_exc - 1)
    if last_idx < seg["start_index"]:
        return None
    return last_idx


def _segment_template(
    seg: dict[str, Any],
) -> AllDayScheduleTemplate | TimedScheduleTemplate:
    if seg["local_start_time"] is None:
        return AllDayScheduleTemplate()
    return TimedScheduleTemplate(
        local_start_time=seg["local_start_time"],
        duration_minutes=seg["duration_minutes"],
        origin_timezone=seg["origin_timezone"],
    )


def _fetch_categories(
    conn: psycopg.Connection[Any],
    schema_name: str,
    user_id: UUID,
) -> dict[UUID, str]:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT id, name FROM {}.categories WHERE user_id = %s").format(
                sql.Identifier(schema_name)
            ),
            (user_id,),
        )
        return {row[0]: str(row[1]) for row in cur.fetchall()}


def _fetch_segments(
    conn: psycopg.Connection[Any],
    schema_name: str,
    user_id: UUID,
) -> dict[UUID, dict[str, Any]]:
    cols = (
        "id",
        "series_id",
        "active_order",
        "title",
        "description",
        "category_id",
        "priority",
        "effort",
        "frequency",
        "interval_step",
        "anchor_date",
        "weekdays",
        "end_date",
        "max_occurrences",
        "start_index",
        "end_index_exclusive",
        "local_start_time",
        "duration_minutes",
        "origin_timezone",
    )
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT "
                + ", ".join(cols)
                + " FROM {}.recurrence_segments WHERE user_id = %s "
                "ORDER BY series_id, active_order NULLS LAST, id"
            ).format(sql.Identifier(schema_name)),
            (user_id,),
        )
        return {row[0]: dict(zip(cols, row, strict=True)) for row in cur.fetchall()}


def _validate_and_prepare_state_candidates(
    states: dict[UUID, dict[str, Any]],
    segments: dict[UUID, dict[str, Any]],
) -> tuple[
    list[BatchProvenanceQueryCandidate],
    dict[UUID, tuple[dict[str, Any], date]],
]:
    """Validate persisted state birth identities and prepare batch provenance
    candidates so state rows are resolved and exclusion-checked through the
    shared PostgreSQL provenance resolver in O(1) queries.
    """
    candidates: list[BatchProvenanceQueryCandidate] = []
    state_meta: dict[UUID, tuple[dict[str, Any], date]] = {}
    for occ_id, st in states.items():
        if st["disposition"] != "active":
            continue
        expected_id = derive_occurrence_identity(
            st["origin_segment_id"], st["original_slot_date"]
        )
        if occ_id != expected_id:
            raise IncompleteProvenanceError(
                f"Persisted occurrence_state {occ_id} disagrees with birth "
                f"identity ({st['origin_segment_id']}, "
                f"{st['original_slot_date'].isoformat()})."
            )
        seg = segments.get(st["last_segment_id"])
        if seg is None or seg["series_id"] != st["series_id"]:
            raise IncompleteProvenanceError(
                f"Persisted occurrence_state {occ_id} references missing "
                f"segment {st['last_segment_id']}."
            )
        last_nom_date = _segment_nominal_date_at(seg, int(st["last_slot_index"]))
        if last_nom_date is None:
            raise IncompleteProvenanceError(
                f"Persisted occurrence_state {occ_id} references invalid "
                f"slot index {st['last_slot_index']} on segment {seg['id']}."
            )
        state_meta[occ_id] = (seg, last_nom_date)
        candidates.append(
            BatchProvenanceQueryCandidate(
                series_id=st["series_id"],
                segment_id=st["last_segment_id"],
                slot_index=int(st["last_slot_index"]),
                nominal_date=last_nom_date,
            )
        )
    return candidates, state_meta


def _verify_state_resolution(
    occ_id: UUID,
    st: dict[str, Any],
    res: PostgresProvenanceResolution | None,
) -> PostgresProvenanceResolution:
    if res is None or res.occurrence_id is None:
        raise IncompleteProvenanceError(
            f"Incomplete provenance for persisted occurrence_state {occ_id}."
        )
    if (
        res.occurrence_id != occ_id
        or res.origin_segment_id != st["origin_segment_id"]
        or res.origin_nominal_date != st["original_slot_date"]
    ):
        raise IncompleteProvenanceError(
            f"Provenance mismatch for persisted occurrence_state {occ_id}: "
            f"resolved {res.occurrence_id} "
            f"({res.origin_segment_id}, {res.origin_nominal_date}), "
            f"stored ({st['origin_segment_id']}, {st['original_slot_date']})."
        )
    return res


_STATE_COLS = (
    "occurrence_id",
    "series_id",
    "origin_segment_id",
    "original_slot_date",
    "last_segment_id",
    "last_slot_index",
    "disposition",
    "status",
    "completed_at",
    "snapshot_start_at",
    "snapshot_due_at",
    "snapshot_all_day_date",
    "override_mask",
    "override_title",
    "override_description",
    "override_category_id",
    "override_priority",
    "override_effort",
    "override_start_at",
    "override_due_at",
    "override_all_day_date",
)


def _fetch_states_by_ids(
    conn: psycopg.Connection[Any],
    schema_name: str,
    user_id: UUID,
    occurrence_ids: list[UUID],
) -> dict[UUID, dict[str, Any]]:
    if not occurrence_ids:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT " + ", ".join(_STATE_COLS) + " FROM {}.occurrence_states "
                "WHERE user_id = %s AND occurrence_id = ANY(%s::UUID[])"
            ).format(sql.Identifier(schema_name)),
            (user_id, occurrence_ids),
        )
        return {
            row[0]: dict(zip(_STATE_COLS, row, strict=True)) for row in cur.fetchall()
        }


def _resolve_occurrence_row(
    *,
    occ_id: UUID,
    seg: dict[str, Any],
    nominal_date: date,
    origin_nominal_date: date | None = None,
    state: dict[str, Any] | None,
    categories: dict[UUID, str],
    as_of: datetime,
    display_timezone: str,
) -> EffectiveActivity | None:
    if state is not None and state["disposition"] != "active":
        return None

    mask = set(state["override_mask"]) if state is not None else set()
    status = state["status"] if state is not None else "pending"
    completed_at = state["completed_at"] if state is not None else None

    title = state["override_title"] if "title" in mask else seg["title"]
    desc = (
        state["override_description"] if "description" in mask else seg["description"]
    )
    cat_id = state["override_category_id"] if "category" in mask else seg["category_id"]
    priority = state["override_priority"] if "priority" in mask else seg["priority"]
    effort = state["override_effort"] if "effort" in mask else seg["effort"]

    is_from_snapshot = False
    if status == "completed" and state is not None:
        is_from_snapshot = True
        if state["snapshot_all_day_date"] is not None:
            schedule: OccurrenceSchedule = AllDaySchedule(
                state["snapshot_all_day_date"]
            )
        else:
            schedule = TimedSchedule(
                state["snapshot_start_at"], state["snapshot_due_at"]
            )
    elif "schedule" in mask and state is not None:
        if state["override_all_day_date"] is not None:
            schedule = AllDaySchedule(state["override_all_day_date"])
        else:
            schedule = TimedSchedule(
                state["override_start_at"], state["override_due_at"]
            )
    else:
        schedule = _segment_template(seg).resolve(nominal_date)

    overdue = (
        is_schedule_overdue(schedule, as_of=as_of, display_timezone=display_timezone)
        if status == "pending"
        else False
    )
    currently_active = (
        is_schedule_currently_active(
            schedule, as_of=as_of, display_timezone=display_timezone
        )
        if status == "pending"
        else False
    )

    return EffectiveActivity(
        activity_id=occ_id,
        activity_type=ActivityType.RECURRING_OCCURRENCE,
        series_id=seg["series_id"],
        title=title,
        description=desc,
        category_id=cat_id,
        category_name=categories.get(cat_id) if cat_id is not None else None,
        priority=priority,
        effort=effort,
        status=status,
        completed_at=completed_at,
        schedule=schedule,
        is_overdue=overdue,
        is_currently_active=currently_active,
        origin_nominal_date=(
            origin_nominal_date if origin_nominal_date is not None else nominal_date
        ),
        is_from_snapshot=is_from_snapshot,
    )


def _row_to_standalone_activity(
    row: tuple[Any, ...],
    categories: dict[UUID, str],
    *,
    as_of: datetime,
    display_timezone: str,
) -> EffectiveActivity:
    (
        task_id,
        cat_id,
        title,
        desc,
        priority,
        effort,
        status,
        completed_at,
        start_at,
        due_at,
        all_day_date,
    ) = row
    if all_day_date is not None:
        sched: OccurrenceSchedule | None = AllDaySchedule(all_day_date)
    elif start_at is not None and due_at is not None:
        sched = TimedSchedule(start_at, due_at)
    else:
        sched = None

    overdue = (
        is_schedule_overdue(sched, as_of=as_of, display_timezone=display_timezone)
        if status == "pending" and sched is not None
        else False
    )
    active = (
        is_schedule_currently_active(
            sched, as_of=as_of, display_timezone=display_timezone
        )
        if status == "pending" and sched is not None
        else False
    )
    return EffectiveActivity(
        activity_id=task_id,
        activity_type=ActivityType.TASK,
        series_id=None,
        title=title,
        description=desc,
        category_id=cat_id,
        category_name=categories.get(cat_id) if cat_id is not None else None,
        priority=priority,
        effort=effort,
        status=status,
        completed_at=completed_at,
        schedule=sched,
        is_overdue=overdue,
        is_currently_active=active,
    )


def query_timeline_window(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    local_start_date: date,
    num_days: int,
    display_timezone: str,
    as_of: datetime,
) -> tuple[EffectiveActivity, ...]:
    """Query Timeline (1-day or 7-day) half-open window using hybrid PostgreSQL
    candidate retrieval + Python DST/effective resolver, deduplicated by UUID.
    """
    if num_days not in {1, 7}:
        raise ValueError("Timeline num_days must be 1 or 7.")
    tz = ZoneInfo(display_timezone)
    local_end_date = local_start_date + timedelta(days=num_days)
    window_start_utc = datetime.combine(
        local_start_date, time(0, 0), tzinfo=tz
    ).astimezone(timezone.utc)
    window_end_utc = datetime.combine(local_end_date, time(0, 0), tzinfo=tz).astimezone(
        timezone.utc
    )

    s = sql.Identifier(schema_name)
    categories = _fetch_categories(conn, schema_name, user_id)
    segments = _fetch_segments(conn, schema_name, user_id)

    activities_by_id: dict[UUID, EffectiveActivity] = {}

    # 1. PostgreSQL indexed standalone tasks overlapping the window
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                SELECT id, category_id, title, description, priority, effort,
                       status, completed_at, start_at, due_at, all_day_date
                FROM {s}.tasks
                WHERE user_id = %s
                  AND (
                      (start_at < %s AND due_at > %s)
                      OR (all_day_date >= %s AND all_day_date < %s)
                  )
                """
            ).format(s=s),
            (
                user_id,
                window_end_utc,
                window_start_utc,
                local_start_date,
                local_end_date,
            ),
        )
        for row in cur.fetchall():
            act = _row_to_standalone_activity(
                row, categories, as_of=as_of, display_timezone=display_timezone
            )
            activities_by_id[act.activity_id] = act

    # 2. PostgreSQL indexed moved-in overrides & completed snapshots overlapping window
    #    (even from ended/retired segments!)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT "
                + ", ".join(_STATE_COLS)
                + """
                FROM {s}.occurrence_states
                WHERE user_id = %s
                  AND disposition = 'active'
                  AND (
                      (override_start_at < %s AND override_due_at > %s)
                      OR (override_all_day_date >= %s AND override_all_day_date < %s)
                      OR (snapshot_start_at < %s AND snapshot_due_at > %s)
                      OR (snapshot_all_day_date >= %s AND snapshot_all_day_date < %s)
                  )
                """
            ).format(s=s),
            (
                user_id,
                window_end_utc,
                window_start_utc,
                local_start_date,
                local_end_date,
                window_end_utc,
                window_start_utc,
                local_start_date,
                local_end_date,
            ),
        )
        moved_or_snap_states = {
            row[0]: dict(zip(_STATE_COLS, row, strict=True)) for row in cur.fetchall()
        }

    # 3. Nominal candidate expansion over conservative padded date bounds (+/- 2 days
    #    covers cross-midnight <= 23h59m, DST shifts, and display timezone offsets).
    #    Collect raw coordinates first, then resolve ALL canonical identities and
    #    ancestry exclusions in ONE single batch PostgreSQL query (no N+1!).
    pad_start = local_start_date - timedelta(days=2)
    pad_end = local_end_date + timedelta(days=2)

    raw_nominal: list[tuple[dict[str, Any], int, date]] = []
    batch_candidates: list[BatchProvenanceQueryCandidate] = []
    seen_coords: set[tuple[UUID, int]] = set()

    for seg in segments.values():
        if seg["active_order"] is None:
            continue
        last_idx = _segment_last_index(seg)
        if last_idx is None:
            continue
        lb = _segment_lower_bound(seg, pad_start)
        if lb is None:
            continue
        idx = max(seg["start_index"], lb)
        while idx <= last_idx:
            nom_date = _segment_nominal_date_at(seg, idx)
            if nom_date is None or nom_date > pad_end:
                break
            raw_nominal.append((seg, idx, nom_date))
            coord_key = (seg["id"], idx)
            if coord_key not in seen_coords:
                seen_coords.add(coord_key)
                batch_candidates.append(
                    BatchProvenanceQueryCandidate(
                        series_id=seg["series_id"],
                        segment_id=seg["id"],
                        slot_index=idx,
                        nominal_date=nom_date,
                    )
                )
            idx += 1

    state_candidates, state_meta = _validate_and_prepare_state_candidates(
        moved_or_snap_states, segments
    )
    for sc in state_candidates:
        coord_key = (sc.segment_id, sc.slot_index)
        if coord_key not in seen_coords:
            seen_coords.add(coord_key)
            batch_candidates.append(sc)

    resolved_list = resolve_provenance_and_exclusions_batch_pg(
        conn,
        schema_name,
        user_id=user_id,
        candidates=batch_candidates,
        raise_on_ambiguity=True,
        raise_on_incomplete=True,
    )
    provenance_by_coord: dict[tuple[UUID, int], PostgresProvenanceResolution] = {
        (res.segment_id, res.slot_index): res for res in resolved_list
    }

    nominal_resolved: list[tuple[UUID, dict[str, Any], date, date]] = []
    for seg, idx, nom_date in raw_nominal:
        res = provenance_by_coord.get((seg["id"], idx))
        if res is None or res.occurrence_id is None:
            raise IncompleteProvenanceError(
                f"Incomplete provenance for ({seg['id']}, {idx})."
            )
        if res.is_excluded:
            continue
        nominal_resolved.append(
            (
                res.occurrence_id,
                seg,
                nom_date,
                res.origin_nominal_date or nom_date,
            )
        )

    missing_state_ids = list(
        dict.fromkeys(
            occ_id
            for occ_id, _, _, _ in nominal_resolved
            if occ_id not in moved_or_snap_states
        )
    )
    fetched_states = _fetch_states_by_ids(conn, schema_name, user_id, missing_state_ids)
    all_states = {**fetched_states, **moved_or_snap_states}

    # Resolve nominal candidates using canonical birth UUIDs & effective overlap
    for occ_id, seg, nom_date, origin_nom_date in nominal_resolved:
        st = all_states.get(occ_id)
        if st is not None and st["disposition"] == "active":
            expected_id = derive_occurrence_identity(
                st["origin_segment_id"], st["original_slot_date"]
            )
            if expected_id != occ_id:
                raise IncompleteProvenanceError(
                    f"Persisted occurrence_state {occ_id} has inconsistent "
                    "origin identity."
                )
        act = _resolve_occurrence_row(
            occ_id=occ_id,
            seg=seg,
            nominal_date=nom_date,
            origin_nominal_date=origin_nom_date,
            state=st,
            categories=categories,
            as_of=as_of,
            display_timezone=display_timezone,
        )
        if act is not None and _schedule_overlaps_window(
            act.schedule,
            window_start_utc=window_start_utc,
            window_end_utc=window_end_utc,
            local_start_date=local_start_date,
            local_end_date_exclusive=local_end_date,
        ):
            activities_by_id[act.activity_id] = act

    # Resolve moved-in / snapshot candidates (including from ended segments!)
    for occ_id, st in moved_or_snap_states.items():
        seg, last_nom_date = state_meta[occ_id]
        st_res = _verify_state_resolution(
            occ_id,
            st,
            provenance_by_coord.get(
                (st["last_segment_id"], int(st["last_slot_index"]))
            ),
        )
        if st_res.is_excluded:
            activities_by_id.pop(occ_id, None)
            continue
        if occ_id in activities_by_id:
            continue
        act = _resolve_occurrence_row(
            occ_id=occ_id,
            seg=seg,
            nominal_date=last_nom_date,
            origin_nominal_date=st_res.origin_nominal_date,
            state=st,
            categories=categories,
            as_of=as_of,
            display_timezone=display_timezone,
        )
        if act is not None and _schedule_overlaps_window(
            act.schedule,
            window_start_utc=window_start_utc,
            window_end_utc=window_end_utc,
            local_start_date=local_start_date,
            local_end_date_exclusive=local_end_date,
        ):
            activities_by_id[act.activity_id] = act

    return tuple(
        sorted(
            activities_by_id.values(),
            key=lambda a: (a.title.lower(), str(a.activity_id)),
        )
    )


def collect_tasks_representative_collection(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    as_of: datetime,
    display_timezone: str,
) -> tuple[EffectiveActivity, ...]:
    """Collect the authoritative bounded Tasks representative collection:
    - All standalone tasks
    - All overdue + currently active recurring pending occurrences
    - Earliest next upcoming pending occurrence per retained lineage
    - All explicitly overridden future pending occurrences
    - All retained completed recurring occurrences
    Deduplicated strictly by stable UUID.
    """
    s = sql.Identifier(schema_name)
    tz = ZoneInfo(display_timezone)
    local_today = as_of.astimezone(tz).date()

    categories = _fetch_categories(conn, schema_name, user_id)
    segments = _fetch_segments(conn, schema_name, user_id)

    activities: dict[UUID, EffectiveActivity] = {}

    # 1. All standalone tasks
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                SELECT id, category_id, title, description, priority, effort,
                       status, completed_at, start_at, due_at, all_day_date
                FROM {s}.tasks
                WHERE user_id = %s
                """
            ).format(s=s),
            (user_id,),
        )
        for row in cur.fetchall():
            act = _row_to_standalone_activity(
                row, categories, as_of=as_of, display_timezone=display_timezone
            )
            activities[act.activity_id] = act

    # 2. All persisted occurrence_states (completed, overridden, suppressed)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT " + ", ".join(_STATE_COLS) + " FROM {s}.occurrence_states "
                "WHERE user_id = %s"
            ).format(s=s),
            (user_id,),
        )
        all_states = {
            row[0]: dict(zip(_STATE_COLS, row, strict=True)) for row in cur.fetchall()
        }

    state_candidates, state_meta = _validate_and_prepare_state_candidates(
        all_states, segments
    )

    # 3. Collect ALL historical slots (<= hist_cutoff) plus an initial bounded
    #    batch of future slots across ALL active series, then resolve provenance
    #    and ancestor exclusions in ONE single batch PostgreSQL query (no N+1!).
    segments_by_series: dict[UUID, list[dict[str, Any]]] = {}
    for seg in segments.values():
        if seg["active_order"] is not None:
            segments_by_series.setdefault(seg["series_id"], []).append(seg)

    hist_cutoff = local_today + timedelta(days=2)
    initial_future_batch = 16

    batch_candidates: list[BatchProvenanceQueryCandidate] = []
    seen_coords: set[tuple[UUID, int]] = set()
    for sc in state_candidates:
        coord_key = (sc.segment_id, sc.slot_index)
        if coord_key not in seen_coords:
            seen_coords.add(coord_key)
            batch_candidates.append(sc)

    hist_slots_by_seg: dict[UUID, list[tuple[int, date]]] = {}
    future_slots_by_seg: dict[UUID, list[tuple[int, date]]] = {}
    future_cursor_by_seg: dict[UUID, tuple[int, int]] = {}

    for series_segs in segments_by_series.values():
        for seg in series_segs:
            seg_id = seg["id"]
            last_idx = _segment_last_index(seg)
            if last_idx is None:
                continue

            hist_slots: list[tuple[int, date]] = []
            idx = seg["start_index"]
            while idx <= last_idx:
                nom_date = _segment_nominal_date_at(seg, idx)
                if nom_date is None or nom_date > hist_cutoff:
                    break
                hist_slots.append((idx, nom_date))
                coord_key = (seg_id, idx)
                if coord_key not in seen_coords:
                    seen_coords.add(coord_key)
                    batch_candidates.append(
                        BatchProvenanceQueryCandidate(
                            series_id=seg["series_id"],
                            segment_id=seg_id,
                            slot_index=idx,
                            nominal_date=nom_date,
                        )
                    )
                idx += 1
            hist_slots_by_seg[seg_id] = hist_slots

            lb = _segment_lower_bound(seg, hist_cutoff + timedelta(days=1))
            if lb is not None:
                f_idx = max(seg["start_index"], lb)
                fut_slots: list[tuple[int, date]] = []
                while f_idx <= last_idx and len(fut_slots) < initial_future_batch:
                    nom_date = _segment_nominal_date_at(seg, f_idx)
                    if nom_date is None:
                        break
                    fut_slots.append((f_idx, nom_date))
                    coord_key = (seg_id, f_idx)
                    if coord_key not in seen_coords:
                        seen_coords.add(coord_key)
                        batch_candidates.append(
                            BatchProvenanceQueryCandidate(
                                series_id=seg["series_id"],
                                segment_id=seg_id,
                                slot_index=f_idx,
                                nominal_date=nom_date,
                            )
                        )
                    f_idx += 1
                future_slots_by_seg[seg_id] = fut_slots
                if f_idx <= last_idx:
                    future_cursor_by_seg[seg_id] = (f_idx, last_idx)

    resolved_initial = resolve_provenance_and_exclusions_batch_pg(
        conn,
        schema_name,
        user_id=user_id,
        candidates=batch_candidates,
        raise_on_ambiguity=True,
        raise_on_incomplete=True,
    )
    provenance_by_coord: dict[tuple[UUID, int], PostgresProvenanceResolution] = {
        (res.segment_id, res.slot_index): res for res in resolved_initial
    }

    # Include all active completed + explicitly overridden/moved persisted states
    # after validating canonical provenance & ancestor exclusions!
    for occ_id, st in all_states.items():
        if st["disposition"] != "active":
            continue
        seg, last_nom_date = state_meta[occ_id]
        st_res = _verify_state_resolution(
            occ_id,
            st,
            provenance_by_coord.get(
                (st["last_segment_id"], int(st["last_slot_index"]))
            ),
        )
        if st_res.is_excluded:
            continue
        act = _resolve_occurrence_row(
            occ_id=occ_id,
            seg=seg,
            nominal_date=last_nom_date,
            origin_nominal_date=st_res.origin_nominal_date,
            state=st,
            categories=categories,
            as_of=as_of,
            display_timezone=display_timezone,
        )
        if act is not None and (
            act.status == "completed"
            or act.is_overdue
            or act.is_currently_active
            or bool(st["override_mask"])
        ):
            activities[occ_id] = act

    # Evaluate historical + initial future slots per series; if a segment still
    # needs an upcoming slot past a finite exclusion block, batch-resolve across
    # all remaining segments together (bounded rounds, no per-series N+1!).
    earliest_by_series: dict[UUID, tuple[datetime, UUID, EffectiveActivity] | None] = {
        sid: None for sid in segments_by_series
    }
    segs_needing_more: list[dict[str, Any]] = []

    def _consume_slots(
        seg: dict[str, Any],
        slots: list[tuple[int, date]],
        *,
        stop_on_upcoming: bool,
    ) -> tuple[bool, bool]:
        found_upcoming = False
        hit_unbounded_tail = False
        series_id = seg["series_id"]
        for idx, nom_date in slots:
            res = provenance_by_coord[(seg["id"], idx)]
            if res.is_excluded:
                if res.excluded_by_unbounded_tail:
                    hit_unbounded_tail = True
                    break
                continue
            assert res.occurrence_id is not None
            occ_id = res.occurrence_id
            act = _resolve_occurrence_row(
                occ_id=occ_id,
                seg=seg,
                nominal_date=nom_date,
                origin_nominal_date=res.origin_nominal_date,
                state=all_states.get(occ_id),
                categories=categories,
                as_of=as_of,
                display_timezone=display_timezone,
            )
            if act is not None and act.status == "pending":
                if act.is_overdue or act.is_currently_active:
                    activities[occ_id] = act
                else:
                    sort_dt = _schedule_sort_instant(act.schedule, tz)
                    cur_best = earliest_by_series[series_id]
                    if cur_best is None or (sort_dt, str(occ_id)) < (
                        cur_best[0],
                        str(cur_best[1]),
                    ):
                        earliest_by_series[series_id] = (sort_dt, occ_id, act)
                    found_upcoming = True
                    if stop_on_upcoming:
                        break
        return found_upcoming, hit_unbounded_tail

    for series_segs in segments_by_series.values():
        for seg in series_segs:
            seg_id = seg["id"]
            _consume_slots(
                seg, hist_slots_by_seg.get(seg_id, []), stop_on_upcoming=False
            )
            found_up, hit_unb = _consume_slots(
                seg, future_slots_by_seg.get(seg_id, []), stop_on_upcoming=True
            )
            if not found_up and not hit_unb and seg_id in future_cursor_by_seg:
                segs_needing_more.append(seg)

    # Bounded batched spillover rounds for series with >16 consecutive excluded/
    # completed future slots (all needing segments batched into 1 query/round).
    round_batch_size = 32
    max_spillover_rounds = 8
    for _ in range(max_spillover_rounds):
        if not segs_needing_more:
            break
        extra_candidates: list[BatchProvenanceQueryCandidate] = []
        extra_slots_by_seg: dict[UUID, list[tuple[int, date]]] = {}
        next_round_segs: list[dict[str, Any]] = []
        for seg in segs_needing_more:
            seg_id = seg["id"]
            cursor = future_cursor_by_seg.get(seg_id)
            if cursor is None:
                continue
            f_idx, last_idx = cursor
            slots: list[tuple[int, date]] = []
            while f_idx <= last_idx and len(slots) < round_batch_size:
                nom_date = _segment_nominal_date_at(seg, f_idx)
                if nom_date is None:
                    break
                slots.append((f_idx, nom_date))
                coord_key = (seg_id, f_idx)
                if coord_key not in provenance_by_coord:
                    extra_candidates.append(
                        BatchProvenanceQueryCandidate(
                            series_id=seg["series_id"],
                            segment_id=seg_id,
                            slot_index=f_idx,
                            nominal_date=nom_date,
                        )
                    )
                f_idx += 1
            extra_slots_by_seg[seg_id] = slots
            if f_idx <= last_idx:
                future_cursor_by_seg[seg_id] = (f_idx, last_idx)
            else:
                future_cursor_by_seg.pop(seg_id, None)

        if extra_candidates:
            extra_resolved = resolve_provenance_and_exclusions_batch_pg(
                conn,
                schema_name,
                user_id=user_id,
                candidates=extra_candidates,
                raise_on_ambiguity=True,
                raise_on_incomplete=True,
            )
            for res in extra_resolved:
                provenance_by_coord[(res.segment_id, res.slot_index)] = res

        for seg in segs_needing_more:
            seg_id = seg["id"]
            found_up, hit_unb = _consume_slots(
                seg, extra_slots_by_seg.get(seg_id, []), stop_on_upcoming=True
            )
            if not found_up and not hit_unb and seg_id in future_cursor_by_seg:
                next_round_segs.append(seg)
        segs_needing_more = next_round_segs
        round_batch_size *= 2

    for earliest_upcoming in earliest_by_series.values():
        if earliest_upcoming is not None:
            activities[earliest_upcoming[1]] = earliest_upcoming[2]

    return tuple(activities.values())


def _schedule_sort_instant(
    schedule: OccurrenceSchedule | None,
    tz: ZoneInfo,
) -> datetime:
    assert schedule is not None
    if isinstance(schedule, TimedSchedule):
        return schedule.due_at
    # FR03: all-day due dates compare at the next display-local midnight boundary
    next_day = schedule.day + timedelta(days=1)
    return datetime.combine(next_day, time(0, 0), tzinfo=tz).astimezone(timezone.utc)


def query_workspace_counters(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    as_of: datetime,
    display_timezone: str,
) -> WorkspaceCounters:
    """Compute exact workspace-wide sidebar counters independent of views/filters."""
    rep = collect_tasks_representative_collection(
        conn,
        schema_name,
        user_id=user_id,
        as_of=as_of,
        display_timezone=display_timezone,
    )
    overdue = sum(1 for a in rep if a.status == "pending" and a.is_overdue)
    pending_not_overdue = sum(
        1 for a in rep if a.status == "pending" and not a.is_overdue
    )
    completed = sum(1 for a in rep if a.status == "completed")
    return WorkspaceCounters(
        overdue=overdue,
        pending_not_overdue=pending_not_overdue,
        completed=completed,
    )


def query_tasks_view(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    as_of: datetime,
    display_timezone: str,
    search: str | None = None,
    category_id: UUID | None = None,
    uncategorized_only: bool = False,
    status: str | None = None,
    priority: str | None = None,
    effort: str | None = None,
    date_range: tuple[date, date] | None = None,
    sort_by: WorkspaceSortField = WorkspaceSortField.NAME,
    descending: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> TasksPageResult:
    """Filter, group by category (Uncategorized last), deterministically sort
    (missing values last + UUID tie-break), and paginate completed recurring
    items AFTER filtering and sorting (FR03 / RA-20).
    """
    if page < 1 or not (1 <= page_size <= 100):
        raise ValueError("Invalid page or page_size.")

    tz = ZoneInfo(display_timezone)
    rep = collect_tasks_representative_collection(
        conn,
        schema_name,
        user_id=user_id,
        as_of=as_of,
        display_timezone=display_timezone,
    )

    needle = search.strip().lower() if search else None
    win_bounds: tuple[datetime, datetime, date, date] | None = None
    if date_range is not None:
        d_start, d_end_inc = date_range
        d_end_exc = d_end_inc + timedelta(days=1)
        win_bounds = (
            datetime.combine(d_start, time(0, 0), tzinfo=tz).astimezone(timezone.utc),
            datetime.combine(d_end_exc, time(0, 0), tzinfo=tz).astimezone(timezone.utc),
            d_start,
            d_end_exc,
        )

    filtered: list[EffectiveActivity] = []
    for act in rep:
        if needle is not None:
            haystack_title = act.title.lower()
            haystack_desc = (act.description or "").lower()
            if needle not in haystack_title and needle not in haystack_desc:
                continue
        if uncategorized_only and act.category_id is not None:
            continue
        if category_id is not None and act.category_id != category_id:
            continue
        if status is not None and act.status != status:
            continue
        if priority is not None and act.priority != priority:
            continue
        if effort is not None and act.effort != effort:
            continue
        if win_bounds is not None:
            if not _schedule_overlaps_window(
                act.schedule,
                window_start_utc=win_bounds[0],
                window_end_utc=win_bounds[1],
                local_start_date=win_bounds[2],
                local_end_date_exclusive=win_bounds[3],
            ):
                continue
        filtered.append(act)

    def _category_group_key(act: EffectiveActivity) -> tuple[int, str]:
        if act.category_name is None:
            return (1, "")
        return (0, act.category_name.lower())

    def _item_sort_key(act: EffectiveActivity) -> tuple[Any, ...]:
        cat_key = _category_group_key(act)
        uid_key = str(act.activity_id)
        if sort_by == WorkspaceSortField.NAME:
            # Invert character ordinals for descending string sort so missing/cat
            # order stays exact without double-sorting.
            name_val = act.title.lower()
            if descending:
                return (cat_key, tuple(-ord(ch) for ch in name_val), 0, uid_key)
            return (cat_key, name_val, uid_key)
        if sort_by == WorkspaceSortField.DUE_DATE:
            if act.schedule is None:
                return (cat_key, 1, 0.0, uid_key)
            ts = _schedule_sort_instant(act.schedule, tz).timestamp()
            return (cat_key, 0, -ts if descending else ts, uid_key)
        if sort_by == WorkspaceSortField.PRIORITY:
            if act.priority is None:
                return (cat_key, 1, 0, uid_key)
            rank = _LEVEL_RANK[act.priority]
            return (cat_key, 0, -rank if descending else rank, uid_key)
        if act.effort is None:
            return (cat_key, 1, 0, uid_key)
        rank = _LEVEL_RANK[act.effort]
        return (cat_key, 0, -rank if descending else rank, uid_key)

    ordered = sorted(filtered, key=_item_sort_key)

    # Paginate ONLY completed recurring activities AFTER filtering and sorting
    completed_recurring_positions = [
        pos
        for pos, act in enumerate(ordered)
        if act.activity_type == ActivityType.RECURRING_OCCURRENCE
        and act.status == "completed"
    ]
    total_comp_rec = len(completed_recurring_positions)
    start_slice = (page - 1) * page_size
    end_slice = start_slice + page_size
    allowed_comp_positions = set(completed_recurring_positions[start_slice:end_slice])

    page_items: list[EffectiveActivity] = []
    for pos, act in enumerate(ordered):
        is_comp_rec = (
            act.activity_type == ActivityType.RECURRING_OCCURRENCE
            and act.status == "completed"
        )
        if is_comp_rec:
            if pos in allowed_comp_positions:
                page_items.append(act)
        elif page == 1:
            page_items.append(act)

    return TasksPageResult(
        items=tuple(page_items),
        page=page,
        page_size=page_size,
        total_completed_recurring=total_comp_rec,
        has_next_page=end_slice < total_comp_rec,
    )


def _explain_json(
    conn: psycopg.Connection[Any],
    query: sql.Composed,
    params: tuple[Any, ...],
) -> tuple[float, int, int]:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {}").format(query),
            params,
        )
        row = cur.fetchone()
    assert row is not None
    doc = row[0][0]
    root = doc["Plan"]
    return (
        float(doc["Execution Time"]),
        int(root.get("Shared Hit Blocks", 0)),
        int(root.get("Shared Read Blocks", 0)),
    )


def explain_workspace_queries(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    fixture_label: str,
    user_id: UUID,
    window_start_utc: datetime,
    window_end_utc: datetime,
    local_start_date: date,
    local_end_date: date,
) -> WorkspaceExplainMetrics:
    """Measure real PostgreSQL EXPLAIN (ANALYZE, BUFFERS) on workspace queries."""
    s = sql.Identifier(schema_name)
    t_ms, t_hit, t_read = _explain_json(
        conn,
        sql.SQL(
            """
            SELECT id, category_id, title, status, start_at, due_at, all_day_date
            FROM {s}.tasks
            WHERE user_id = %s
              AND (
                  (start_at < %s AND due_at > %s)
                  OR (all_day_date >= %s AND all_day_date < %s)
              )
            """
        ).format(s=s),
        (user_id, window_end_utc, window_start_utc, local_start_date, local_end_date),
    )
    st_ms, st_hit, st_read = _explain_json(
        conn,
        sql.SQL(
            """
            SELECT occurrence_id, last_segment_id, last_slot_index, status
            FROM {s}.occurrence_states
            WHERE user_id = %s
              AND disposition = 'active'
              AND (
                  (override_start_at < %s AND override_due_at > %s)
                  OR (override_all_day_date >= %s AND override_all_day_date < %s)
                  OR (snapshot_start_at < %s AND snapshot_due_at > %s)
                  OR (snapshot_all_day_date >= %s AND snapshot_all_day_date < %s)
              )
            """
        ).format(s=s),
        (
            user_id,
            window_end_utc,
            window_start_utc,
            local_start_date,
            local_end_date,
            window_end_utc,
            window_start_utc,
            local_start_date,
            local_end_date,
        ),
    )
    seg_ms, seg_hit, seg_read = _explain_json(
        conn,
        sql.SQL(
            """
            SELECT id, series_id, active_order, frequency, interval_step, anchor_date
            FROM {s}.recurrence_segments
            WHERE user_id = %s AND active_order IS NOT NULL
            """
        ).format(s=s),
        (user_id,),
    )
    return WorkspaceExplainMetrics(
        fixture_label=fixture_label,
        tasks_query_ms=t_ms,
        states_query_ms=st_ms,
        segments_query_ms=seg_ms,
        total_shared_hits=t_hit + st_hit + seg_hit,
        total_shared_reads=t_read + st_read + seg_read,
    )
