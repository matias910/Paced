"""PostgreSQL recurrence provenance and exclusion query verification (V13 / #129).

Translates Paced's recurrence ancestry DAG, nested slice clipping, shifted
explicit-anchor date mapping, convergent path deduplication, ambiguity and
incompleteness detection, and finite/indefinite exclusion range evaluation into
pure PostgreSQL queries over isolated ephemeral schemas with zero permanent
occurrence materialization.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql

from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.segment_oracle import OccurrenceCoordinate


class AmbiguousProvenanceError(ValueError):
    """Raised when a PostgreSQL provenance query detects multiple birth origins."""


class IncompleteProvenanceError(ValueError):
    """Raised when provenance data is missing, truncated, cyclic, or inconsistent."""


@dataclass(frozen=True, slots=True)
class ProvenanceQueryCandidate:
    segment_id: UUID
    slot_index: int
    nominal_date: date


@dataclass(frozen=True, slots=True)
class BatchProvenanceQueryCandidate:
    series_id: UUID
    segment_id: UUID
    slot_index: int
    nominal_date: date


@dataclass(frozen=True, slots=True)
class PostgresProvenanceResolution:
    segment_id: UUID
    slot_index: int
    nominal_date: date
    origin_segment_id: UUID | None
    origin_index: int | None
    origin_nominal_date: date | None
    occurrence_id: UUID | None
    is_excluded: bool
    is_ambiguous: bool
    origin_count: int
    matching_exclusion_count: int
    max_depth: int
    series_id: UUID | None = None
    excluded_by_unbounded_tail: bool = False


@dataclass(frozen=True, slots=True)
class ExplainPlanMetrics:
    planning_time_ms: float
    execution_time_ms: float
    shared_hit_blocks: int
    shared_read_blocks: int
    plan_node_types: tuple[str, ...]
    raw_plan: dict[str, Any]


def create_provenance_support_objects(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    commit: bool = True,
) -> None:
    """Create shared provenance edge table and immutable SQL calendar functions.

    Assumes `{schema_name}.recurring_series` and `{schema_name}.recurrence_segments`
    already exist in the isolated ephemeral schema.
    """
    schema_id = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE {s}.recurrence_segment_sources (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    target_segment_id UUID NOT NULL,
                    source_segment_id UUID NOT NULL,
                    source_order INT NOT NULL CHECK (source_order >= 0),
                    match_mode TEXT NOT NULL CHECK (
                        match_mode IN ('copy', 'date', 'explicit_anchor')
                    ),
                    target_start_index INT NOT NULL CHECK (target_start_index >= 0),
                    target_end_index_exclusive INT NULL CHECK (
                        target_end_index_exclusive IS NULL
                        OR target_end_index_exclusive > target_start_index
                    ),
                    source_start_index INT NOT NULL CHECK (source_start_index >= 0),
                    source_end_index_exclusive INT NULL CHECK (
                        source_end_index_exclusive IS NULL
                        OR source_end_index_exclusive > source_start_index
                    ),
                    CHECK (target_segment_id <> source_segment_id),
                    UNIQUE (target_segment_id, source_order),
                    FOREIGN KEY (user_id, series_id, target_segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, series_id, id),
                    FOREIGN KEY (user_id, series_id, source_segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, series_id, id)
                );

                CREATE INDEX segment_sources_target_idx
                    ON {s}.recurrence_segment_sources (
                        user_id, series_id, target_segment_id, source_order
                    );

                CREATE FUNCTION {s}.nominal_index_for_date(
                    p_freq TEXT,
                    p_anchor DATE,
                    p_interval INT,
                    p_weekdays INT[],
                    p_target DATE
                ) RETURNS INT
                LANGUAGE plpgsql
                IMMUTABLE
                AS $$
                DECLARE
                    v_delta INT;
                    v_wd INT;
                    v_start_wd INT;
                    v_first_offset INT;
                    v_first_occ DATE;
                    v_first_week_pos INT;
                    v_anchor_monday DATE;
                    v_week_delta INT;
                    v_target_pos INT;
                    v_per_week INT;
                    v_month_delta INT;
                    v_last_day INT;
                    v_year_delta INT;
                BEGIN
                    IF p_target < p_anchor THEN
                        RETURN NULL;
                    END IF;

                    IF p_freq = 'daily' THEN
                        v_delta := p_target - p_anchor;
                        IF v_delta % p_interval <> 0 THEN
                            RETURN NULL;
                        END IF;
                        RETURN v_delta / p_interval;
                    END IF;

                    IF p_freq = 'weekly' THEN
                        v_wd := EXTRACT(ISODOW FROM p_target)::INT - 1;
                        v_target_pos := array_position(p_weekdays, v_wd);
                        IF v_target_pos IS NULL THEN
                            RETURN NULL;
                        END IF;

                        v_start_wd := EXTRACT(ISODOW FROM p_anchor)::INT - 1;
                        v_per_week := cardinality(p_weekdays);
                        SELECT MIN((w - v_start_wd + 7) % 7)
                        INTO v_first_offset
                        FROM unnest(p_weekdays) AS w;

                        v_first_occ := p_anchor + v_first_offset;
                        IF p_target < v_first_occ THEN
                            RETURN NULL;
                        END IF;

                        v_first_week_pos := array_position(
                            p_weekdays,
                            EXTRACT(ISODOW FROM v_first_occ)::INT - 1
                        ) - 1;
                        v_anchor_monday := v_first_occ
                            - (EXTRACT(ISODOW FROM v_first_occ)::INT - 1);
                        v_week_delta := (p_target - v_anchor_monday) / 7;
                        IF v_week_delta % p_interval <> 0 THEN
                            RETURN NULL;
                        END IF;

                        RETURN (v_week_delta / p_interval) * v_per_week
                            + (v_target_pos - 1) - v_first_week_pos;
                    END IF;

                    IF p_freq = 'monthly' THEN
                        v_month_delta :=
                            (EXTRACT(YEAR FROM p_target)::INT
                             - EXTRACT(YEAR FROM p_anchor)::INT) * 12
                            + (EXTRACT(MONTH FROM p_target)::INT
                               - EXTRACT(MONTH FROM p_anchor)::INT);
                        IF v_month_delta < 0 OR v_month_delta % p_interval <> 0 THEN
                            RETURN NULL;
                        END IF;
                        v_last_day := EXTRACT(
                            DAY FROM (
                                date_trunc('month', p_target)
                                + INTERVAL '1 month - 1 day'
                            )
                        )::INT;
                        IF EXTRACT(DAY FROM p_target)::INT
                            <> LEAST(EXTRACT(DAY FROM p_anchor)::INT, v_last_day)
                        THEN
                            RETURN NULL;
                        END IF;
                        RETURN v_month_delta / p_interval;
                    END IF;

                    IF p_freq = 'yearly' THEN
                        IF EXTRACT(MONTH FROM p_target)::INT
                            <> EXTRACT(MONTH FROM p_anchor)::INT
                        THEN
                            RETURN NULL;
                        END IF;
                        v_year_delta :=
                            EXTRACT(YEAR FROM p_target)::INT
                            - EXTRACT(YEAR FROM p_anchor)::INT;
                        IF v_year_delta < 0 OR v_year_delta % p_interval <> 0 THEN
                            RETURN NULL;
                        END IF;
                        v_last_day := EXTRACT(
                            DAY FROM (
                                date_trunc('month', p_target)
                                + INTERVAL '1 month - 1 day'
                            )
                        )::INT;
                        IF EXTRACT(DAY FROM p_target)::INT
                            <> LEAST(EXTRACT(DAY FROM p_anchor)::INT, v_last_day)
                        THEN
                            RETURN NULL;
                        END IF;
                        RETURN v_year_delta / p_interval;
                    END IF;

                    RETURN NULL;
                END;
                $$;

                CREATE FUNCTION {s}.nominal_date_for_index(
                    p_freq TEXT,
                    p_anchor DATE,
                    p_interval INT,
                    p_weekdays INT[],
                    p_index INT
                ) RETURNS DATE
                LANGUAGE plpgsql
                IMMUTABLE
                AS $$
                DECLARE
                    v_start_wd INT;
                    v_first_offset INT;
                    v_first_occ DATE;
                    v_first_week_pos INT;
                    v_anchor_monday DATE;
                    v_per_week INT;
                    v_abs_pos INT;
                    v_week_group INT;
                    v_day_pos INT;
                    v_total_months INT;
                    v_year INT;
                    v_month INT;
                    v_month_start DATE;
                    v_last_day INT;
                BEGIN
                    IF p_index IS NULL OR p_index < 0 THEN
                        RETURN NULL;
                    END IF;

                    IF p_freq = 'daily' THEN
                        RETURN p_anchor + (p_index * p_interval);
                    END IF;

                    IF p_freq = 'weekly' THEN
                        IF p_weekdays IS NULL OR cardinality(p_weekdays) = 0 THEN
                            RETURN NULL;
                        END IF;
                        v_start_wd := EXTRACT(ISODOW FROM p_anchor)::INT - 1;
                        v_per_week := cardinality(p_weekdays);
                        SELECT MIN((w - v_start_wd + 7) % 7)
                        INTO v_first_offset
                        FROM unnest(p_weekdays) AS w;

                        v_first_occ := p_anchor + v_first_offset;
                        v_first_week_pos := array_position(
                            p_weekdays,
                            EXTRACT(ISODOW FROM v_first_occ)::INT - 1
                        ) - 1;
                        v_anchor_monday := v_first_occ
                            - (EXTRACT(ISODOW FROM v_first_occ)::INT - 1);
                        v_abs_pos := v_first_week_pos + p_index;
                        v_week_group := v_abs_pos / v_per_week;
                        v_day_pos := (v_abs_pos % v_per_week) + 1;

                        RETURN v_anchor_monday
                            + (v_week_group * p_interval * 7)
                            + p_weekdays[v_day_pos];
                    END IF;

                    IF p_freq = 'monthly' THEN
                        v_total_months :=
                            (EXTRACT(YEAR FROM p_anchor)::INT * 12
                             + (EXTRACT(MONTH FROM p_anchor)::INT - 1))
                            + (p_index * p_interval);
                        v_year := v_total_months / 12;
                        v_month := (v_total_months % 12) + 1;
                        v_month_start := make_date(v_year, v_month, 1);
                        v_last_day := EXTRACT(
                            DAY FROM (
                                v_month_start + INTERVAL '1 month - 1 day'
                            )
                        )::INT;
                        RETURN make_date(
                            v_year,
                            v_month,
                            LEAST(EXTRACT(DAY FROM p_anchor)::INT, v_last_day)
                        );
                    END IF;

                    IF p_freq = 'yearly' THEN
                        v_year :=
                            EXTRACT(YEAR FROM p_anchor)::INT
                            + (p_index * p_interval);
                        v_month := EXTRACT(MONTH FROM p_anchor)::INT;
                        v_month_start := make_date(v_year, v_month, 1);
                        v_last_day := EXTRACT(
                            DAY FROM (
                                v_month_start + INTERVAL '1 month - 1 day'
                            )
                        )::INT;
                        RETURN make_date(
                            v_year,
                            v_month,
                            LEAST(EXTRACT(DAY FROM p_anchor)::INT, v_last_day)
                        );
                    END IF;

                    RETURN NULL;
                END;
                $$;
                """
            ).format(s=schema_id)
        )
    if commit:
        conn.commit()


def create_provenance_schema_objects(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> None:
    """Create disposable V13 provenance/exclusion tables, constraints, indexes,
    and pure SQL calendar rank helpers inside the isolated ephemeral schema.
    """
    schema_id = sql.Identifier(schema_name)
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
                    start_index INT NOT NULL CHECK (start_index >= 0),
                    end_index_exclusive INT NULL CHECK (
                        end_index_exclusive IS NULL
                        OR end_index_exclusive > start_index
                    ),
                    frequency TEXT NOT NULL CHECK (
                        frequency IN ('daily', 'weekly', 'monthly', 'yearly')
                    ),
                    interval_step INT NOT NULL CHECK (interval_step BETWEEN 1 AND 99),
                    anchor_date DATE NOT NULL,
                    weekdays INT[] NULL,
                    UNIQUE (user_id, series_id, id),
                    FOREIGN KEY (user_id, series_id)
                        REFERENCES {s}.recurring_series (user_id, id)
                );

                CREATE UNIQUE INDEX segments_live_order_uq
                    ON {s}.recurrence_segments (series_id, active_order)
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

                CREATE INDEX exclusion_ranges_lookup_idx
                    ON {s}.recurrence_exclusion_ranges (
                        user_id, series_id, source_segment_id, start_index
                    );
                """
            ).format(s=schema_id)
        )
    create_provenance_support_objects(conn, schema_name, commit=False)
    conn.commit()


def _build_batch_provenance_query_sql(schema_name: str) -> sql.Composed:
    """Single non-materializing multi-series WITH RECURSIVE provenance query."""
    s = sql.Identifier(schema_name)
    return sql.SQL(
        """
        WITH RECURSIVE
        requested AS (
            SELECT
                req.ord,
                req.series_id,
                req.segment_id,
                req.slot_index,
                req.nominal_date
            FROM unnest(
                %s::UUID[],
                %s::UUID[],
                %s::INT[],
                %s::DATE[]
            ) WITH ORDINALITY AS req(
                series_id, segment_id, slot_index, nominal_date, ord
            )
        ),
        walk(
            req_ord,
            series_id,
            req_segment_id,
            req_slot_index,
            req_nominal_date,
            cur_segment_id,
            cur_slot_index,
            cur_nominal_date,
            depth,
            visited_segments,
            unbounded_tail_path
        ) AS (
            SELECT
                r.ord,
                r.series_id,
                r.segment_id,
                r.slot_index,
                r.nominal_date,
                seg.id,
                r.slot_index,
                r.nominal_date,
                0,
                ARRAY[seg.id],
                (seg.end_index_exclusive IS NULL)
            FROM requested r
            JOIN {s}.recurrence_segments seg
              ON seg.id = r.segment_id
             AND seg.user_id = %s
             AND seg.series_id = r.series_id
             AND r.slot_index >= seg.start_index
             AND (
                 seg.end_index_exclusive IS NULL
                 OR r.slot_index < seg.end_index_exclusive
             )

            UNION ALL

            SELECT
                w.req_ord,
                w.series_id,
                w.req_segment_id,
                w.req_slot_index,
                w.req_nominal_date,
                src_seg.id,
                mapped.parent_index,
                mapped.parent_nominal_date,
                w.depth + 1,
                w.visited_segments || src_seg.id,
                (
                    w.unbounded_tail_path
                    AND edge.match_mode IN ('copy', 'date')
                    AND edge.target_end_index_exclusive IS NULL
                    AND edge.source_end_index_exclusive IS NULL
                    AND src_seg.end_index_exclusive IS NULL
                )
            FROM walk w
            JOIN {s}.recurrence_segment_sources edge
              ON edge.user_id = %s
             AND edge.series_id = w.series_id
             AND edge.target_segment_id = w.cur_segment_id
             AND w.cur_slot_index >= edge.target_start_index
             AND (
                 edge.target_end_index_exclusive IS NULL
                 OR w.cur_slot_index < edge.target_end_index_exclusive
             )
            JOIN {s}.recurrence_segments src_seg
              ON src_seg.id = edge.source_segment_id
             AND src_seg.user_id = %s
             AND src_seg.series_id = w.series_id
            CROSS JOIN LATERAL (
                SELECT
                    idx_calc.parent_index,
                    CASE
                        WHEN idx_calc.parent_index IS NULL THEN NULL
                        WHEN edge.match_mode = 'explicit_anchor' THEN
                            {s}.nominal_date_for_index(
                                src_seg.frequency,
                                src_seg.anchor_date,
                                src_seg.interval_step,
                                src_seg.weekdays,
                                idx_calc.parent_index
                            )
                        ELSE w.cur_nominal_date
                    END AS parent_nominal_date
                FROM (
                    SELECT CASE
                        WHEN edge.match_mode = 'copy' THEN w.cur_slot_index
                        WHEN edge.match_mode = 'explicit_anchor' THEN
                            CASE
                                WHEN w.cur_slot_index = edge.target_start_index
                                THEN edge.source_start_index
                                ELSE NULL
                            END
                        WHEN edge.match_mode = 'date' THEN
                            {s}.nominal_index_for_date(
                                src_seg.frequency,
                                src_seg.anchor_date,
                                src_seg.interval_step,
                                src_seg.weekdays,
                                w.cur_nominal_date
                            )
                        ELSE NULL
                    END AS parent_index
                ) idx_calc
            ) mapped
            WHERE mapped.parent_index IS NOT NULL
              AND mapped.parent_nominal_date IS NOT NULL
              AND mapped.parent_index >= edge.source_start_index
              AND (
                  edge.source_end_index_exclusive IS NULL
                  OR mapped.parent_index < edge.source_end_index_exclusive
              )
              AND mapped.parent_index >= src_seg.start_index
              AND (
                  src_seg.end_index_exclusive IS NULL
                  OR mapped.parent_index < src_seg.end_index_exclusive
              )
              AND NOT (src_seg.id = ANY(w.visited_segments))
              AND w.depth < %s
        ),
        dedup_visited AS (
            SELECT
                req_ord,
                series_id,
                req_segment_id,
                req_slot_index,
                req_nominal_date,
                cur_segment_id,
                cur_slot_index,
                cur_nominal_date,
                BOOL_OR(unbounded_tail_path) AS unbounded_tail_path
            FROM walk
            GROUP BY
                req_ord,
                series_id,
                req_segment_id,
                req_slot_index,
                req_nominal_date,
                cur_segment_id,
                cur_slot_index,
                cur_nominal_date
        ),
        incomplete_walk AS (
            SELECT
                w.req_ord,
                BOOL_OR(
                    w.depth = %s
                    AND NOT (src_seg.id = ANY(w.visited_segments))
                ) AS hit_depth_limit,
                BOOL_OR(src_seg.id = ANY(w.visited_segments)) AS hit_cycle
            FROM walk w
            JOIN {s}.recurrence_segment_sources edge
              ON edge.user_id = %s
             AND edge.series_id = w.series_id
             AND edge.target_segment_id = w.cur_segment_id
             AND w.cur_slot_index >= edge.target_start_index
             AND (
                 edge.target_end_index_exclusive IS NULL
                 OR w.cur_slot_index < edge.target_end_index_exclusive
             )
            JOIN {s}.recurrence_segments src_seg
              ON src_seg.id = edge.source_segment_id
             AND src_seg.user_id = %s
             AND src_seg.series_id = w.series_id
            CROSS JOIN LATERAL (
                SELECT CASE
                    WHEN edge.match_mode = 'copy' THEN w.cur_slot_index
                    WHEN edge.match_mode = 'explicit_anchor' THEN
                        CASE
                            WHEN w.cur_slot_index = edge.target_start_index
                            THEN edge.source_start_index
                            ELSE NULL
                        END
                    WHEN edge.match_mode = 'date' THEN
                        {s}.nominal_index_for_date(
                            src_seg.frequency,
                            src_seg.anchor_date,
                            src_seg.interval_step,
                            src_seg.weekdays,
                            w.cur_nominal_date
                        )
                    ELSE NULL
                END AS parent_index
            ) mapped
            WHERE mapped.parent_index IS NOT NULL
              AND mapped.parent_index >= edge.source_start_index
              AND (
                  edge.source_end_index_exclusive IS NULL
                  OR mapped.parent_index < edge.source_end_index_exclusive
              )
              AND mapped.parent_index >= src_seg.start_index
              AND (
                  src_seg.end_index_exclusive IS NULL
                  OR mapped.parent_index < src_seg.end_index_exclusive
              )
              AND (
                  w.depth = %s
                  OR src_seg.id = ANY(w.visited_segments)
              )
            GROUP BY w.req_ord
        ),
        terminal_origins AS (
            SELECT DISTINCT
                dv.req_ord,
                dv.cur_segment_id AS origin_segment_id,
                dv.cur_slot_index AS origin_index,
                dv.cur_nominal_date AS origin_nominal_date
            FROM dedup_visited dv
            WHERE NOT EXISTS (
                SELECT 1
                FROM {s}.recurrence_segment_sources edge
                JOIN {s}.recurrence_segments src_seg
                  ON src_seg.id = edge.source_segment_id
                 AND src_seg.user_id = %s
                 AND src_seg.series_id = dv.series_id
                CROSS JOIN LATERAL (
                    SELECT CASE
                        WHEN edge.match_mode = 'copy' THEN dv.cur_slot_index
                        WHEN edge.match_mode = 'explicit_anchor' THEN
                            CASE
                                WHEN dv.cur_slot_index = edge.target_start_index
                                THEN edge.source_start_index
                                ELSE NULL
                            END
                        WHEN edge.match_mode = 'date' THEN
                            {s}.nominal_index_for_date(
                                src_seg.frequency,
                                src_seg.anchor_date,
                                src_seg.interval_step,
                                src_seg.weekdays,
                                dv.cur_nominal_date
                            )
                        ELSE NULL
                    END AS parent_index
                ) mapped
                WHERE edge.user_id = %s
                  AND edge.series_id = dv.series_id
                  AND edge.target_segment_id = dv.cur_segment_id
                  AND dv.cur_slot_index >= edge.target_start_index
                  AND (
                      edge.target_end_index_exclusive IS NULL
                      OR dv.cur_slot_index < edge.target_end_index_exclusive
                  )
                  AND mapped.parent_index IS NOT NULL
                  AND mapped.parent_index >= edge.source_start_index
                  AND (
                      edge.source_end_index_exclusive IS NULL
                      OR mapped.parent_index < edge.source_end_index_exclusive
                  )
                  AND mapped.parent_index >= src_seg.start_index
                  AND (
                      src_seg.end_index_exclusive IS NULL
                      OR mapped.parent_index < src_seg.end_index_exclusive
                  )
            )
        ),
        origin_summary AS (
            SELECT
                req_ord,
                COUNT(*) AS origin_count,
                CASE WHEN COUNT(*) = 1 THEN MIN(origin_segment_id::TEXT)::UUID END
                    AS origin_segment_id,
                CASE WHEN COUNT(*) = 1 THEN MIN(origin_index) END AS origin_index,
                CASE WHEN COUNT(*) = 1 THEN MIN(origin_nominal_date) END
                    AS origin_nominal_date
            FROM terminal_origins
            GROUP BY req_ord
        ),
        exclusion_hits AS (
            SELECT
                dv.req_ord,
                COUNT(DISTINCT er.id) AS matching_exclusion_count,
                BOOL_OR(
                    er.end_index_exclusive IS NULL AND dv.unbounded_tail_path
                ) AS excluded_by_unbounded_tail
            FROM dedup_visited dv
            JOIN {s}.recurrence_exclusion_ranges er
              ON er.user_id = %s
             AND er.series_id = dv.series_id
             AND er.source_segment_id = dv.cur_segment_id
             AND dv.cur_slot_index >= er.start_index
             AND (
                 er.end_index_exclusive IS NULL
                 OR dv.cur_slot_index < er.end_index_exclusive
             )
            GROUP BY dv.req_ord
        ),
        depth_summary AS (
            SELECT req_ord, MAX(depth) AS max_depth
            FROM walk
            GROUP BY req_ord
        )
        SELECT
            r.series_id,
            r.segment_id,
            r.slot_index,
            r.nominal_date,
            os.origin_segment_id,
            os.origin_index,
            os.origin_nominal_date,
            COALESCE(os.origin_count, 0) AS origin_count,
            COALESCE(eh.matching_exclusion_count, 0) AS matching_exclusion_count,
            ds.max_depth,
            COALESCE(eh.excluded_by_unbounded_tail, FALSE)
                AS excluded_by_unbounded_tail,
            COALESCE(iw.hit_depth_limit, FALSE) AS hit_depth_limit,
            COALESCE(iw.hit_cycle, FALSE) AS hit_cycle
        FROM requested r
        LEFT JOIN depth_summary ds ON ds.req_ord = r.ord
        LEFT JOIN origin_summary os ON os.req_ord = r.ord
        LEFT JOIN exclusion_hits eh ON eh.req_ord = r.ord
        LEFT JOIN incomplete_walk iw ON iw.req_ord = r.ord
        ORDER BY r.ord
        """
    ).format(s=s)


def _batch_provenance_query_params(
    user_id: UUID,
    candidates: Sequence[BatchProvenanceQueryCandidate],
    max_depth: int,
) -> tuple[Any, ...]:
    series_ids = [c.series_id for c in candidates]
    seg_ids = [c.segment_id for c in candidates]
    slot_indices = [c.slot_index for c in candidates]
    nom_dates = [c.nominal_date for c in candidates]
    return (
        series_ids,
        seg_ids,
        slot_indices,
        nom_dates,
        user_id,
        user_id,
        user_id,
        max_depth,
        max_depth,
        user_id,
        user_id,
        max_depth,
        user_id,
        user_id,
        user_id,
    )


def resolve_provenance_and_exclusions_batch_pg(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    candidates: Iterable[BatchProvenanceQueryCandidate],
    max_depth: int = 128,
    raise_on_ambiguity: bool = True,
    raise_on_incomplete: bool = True,
) -> tuple[PostgresProvenanceResolution, ...]:
    """Execute one batch non-materializing PostgreSQL provenance query across
    any number of series for a user (O(1) SQL queries, no N+1).
    """
    cand_list = list(candidates)
    if not cand_list:
        return ()

    query = _build_batch_provenance_query_sql(schema_name)
    params = _batch_provenance_query_params(user_id, cand_list, max_depth)

    with conn.cursor() as cur:
        cur.execute(query, params)
        rows = cur.fetchall()

    results: list[PostgresProvenanceResolution] = []
    for row in rows:
        (
            series_id,
            seg_id,
            slot_idx,
            nom_date,
            origin_seg_id,
            origin_idx,
            origin_nom_date,
            origin_count,
            excl_count,
            depth,
            excluded_unbounded,
            hit_depth_limit,
            hit_cycle,
        ) = row
        if depth is None:
            if raise_on_incomplete:
                raise IncompleteProvenanceError(
                    f"Incomplete provenance: coordinate ({seg_id}, {slot_idx}) "
                    f"in series {series_id} was not found or outside segment slice."
                )
            continue
        if hit_cycle:
            raise IncompleteProvenanceError(
                f"Cyclic provenance detected for ({seg_id}, {slot_idx}) "
                f"on {nom_date.isoformat()}."
            )
        if hit_depth_limit:
            raise IncompleteProvenanceError(
                f"Incomplete provenance: traversal for ({seg_id}, {slot_idx}) "
                f"exceeded max_depth={max_depth}."
            )

        is_ambiguous = int(origin_count) != 1
        if is_ambiguous and raise_on_ambiguity:
            raise AmbiguousProvenanceError(
                f"Ambiguous provenance for ({seg_id}, {slot_idx}) on "
                f"{nom_date.isoformat()}: resolved {origin_count} distinct origins."
            )
        occ_id = (
            derive_occurrence_identity(origin_seg_id, origin_nom_date)
            if not is_ambiguous
            and origin_seg_id is not None
            and origin_nom_date is not None
            else None
        )
        results.append(
            PostgresProvenanceResolution(
                series_id=series_id,
                segment_id=seg_id,
                slot_index=int(slot_idx),
                nominal_date=nom_date,
                origin_segment_id=origin_seg_id,
                origin_index=int(origin_idx) if origin_idx is not None else None,
                origin_nominal_date=origin_nom_date,
                occurrence_id=occ_id,
                is_excluded=int(excl_count) > 0,
                is_ambiguous=is_ambiguous,
                origin_count=int(origin_count),
                matching_exclusion_count=int(excl_count),
                max_depth=int(depth),
                excluded_by_unbounded_tail=bool(excluded_unbounded),
            )
        )
    return tuple(results)


def resolve_provenance_and_exclusions_pg(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    series_id: UUID,
    candidates: Iterable[ProvenanceQueryCandidate],
    max_depth: int = 128,
    raise_on_ambiguity: bool = True,
    raise_on_incomplete: bool = False,
) -> tuple[PostgresProvenanceResolution, ...]:
    """Execute the non-materializing PostgreSQL provenance & exclusion query
    for a single series (delegating to the shared batch resolver).
    """
    batch_candidates = [
        BatchProvenanceQueryCandidate(
            series_id=series_id,
            segment_id=c.segment_id,
            slot_index=c.slot_index,
            nominal_date=c.nominal_date,
        )
        for c in candidates
    ]
    return resolve_provenance_and_exclusions_batch_pg(
        conn,
        schema_name,
        user_id=user_id,
        candidates=batch_candidates,
        max_depth=max_depth,
        raise_on_ambiguity=raise_on_ambiguity,
        raise_on_incomplete=raise_on_incomplete,
    )


def _collect_plan_stats(
    node: dict[str, Any],
) -> tuple[int, int, list[str]]:
    hit = int(node.get("Shared Hit Blocks", 0))
    read = int(node.get("Shared Read Blocks", 0))
    node_types: list[str] = []
    if "Node Type" in node:
        node_types.append(str(node["Node Type"]))
    for child in node.get("Plans", ()):
        c_hit, c_read, c_types = _collect_plan_stats(child)
        hit = max(hit, c_hit)
        read = max(read, c_read)
        node_types.extend(c_types)
    return hit, read, node_types


def explain_provenance_query_pg(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    series_id: UUID,
    candidates: Sequence[ProvenanceQueryCandidate],
    max_depth: int = 128,
) -> ExplainPlanMetrics:
    """Run real EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) against PostgreSQL."""
    batch_candidates = [
        BatchProvenanceQueryCandidate(
            series_id=series_id,
            segment_id=c.segment_id,
            slot_index=c.slot_index,
            nominal_date=c.nominal_date,
        )
        for c in candidates
    ]
    base_query = _build_batch_provenance_query_sql(schema_name)
    explain_query = sql.SQL("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {}").format(
        base_query
    )
    params = _batch_provenance_query_params(user_id, batch_candidates, max_depth)

    with conn.cursor() as cur:
        cur.execute(explain_query, params)
        row = cur.fetchone()
    assert row is not None
    plan_doc = row[0][0]
    root_plan = plan_doc["Plan"]
    hit, read, node_types = _collect_plan_stats(root_plan)
    return ExplainPlanMetrics(
        planning_time_ms=float(plan_doc["Planning Time"]),
        execution_time_ms=float(plan_doc["Execution Time"]),
        shared_hit_blocks=hit,
        shared_read_blocks=read,
        plan_node_types=tuple(dict.fromkeys(node_types)),
        raw_plan=plan_doc,
    )


def coordinate_of(seg_id: UUID, idx: int) -> OccurrenceCoordinate:
    return OccurrenceCoordinate(seg_id, idx)
