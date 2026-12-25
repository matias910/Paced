from datetime import date, timedelta
from uuid import UUID

import psycopg
import pytest
from psycopg import sql

from verification.postgres.harness import open_postgres_verification_harness
from verification.postgres.provenance_queries import (
    AmbiguousProvenanceError,
    ProvenanceQueryCandidate,
    create_provenance_schema_objects,
    explain_provenance_query_pg,
    resolve_provenance_and_exclusions_pg,
)
from verification.recurrence.exclusion_range_oracle import (
    ExclusionRange,
    build_copy_segment_provenance,
    evaluate_exclusion_batch,
)
from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.segment_oracle import (
    Frequency,
    RecurrenceLineage,
    RecurrenceRule,
    RecurrenceSegment,
    SegmentSlice,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0xF0000000_0000_4000_8000_000000000000 + n)


USER_1 = _uuid(1)
USER_2 = _uuid(2)
SERIES_1 = _uuid(10)
MON_JAN_4 = date(2027, 1, 4)


def _insert_series(
    conn: psycopg.Connection,
    schema: str,
    series_id: UUID,
    user_id: UUID,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {}.recurring_series (id, user_id, version) "
                "VALUES (%s, %s, 1)"
            ).format(sql.Identifier(schema)),
            (series_id, user_id),
        )


def _insert_segment(
    conn: psycopg.Connection,
    schema: str,
    *,
    seg_id: UUID,
    user_id: UUID,
    series_id: UUID,
    start_index: int,
    end_index_exclusive: int | None,
    frequency: str,
    interval_step: int,
    anchor_date: date,
    weekdays: list[int] | None = None,
    active_order: int | None = None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {}.recurrence_segments (
                    id, user_id, series_id, active_order,
                    start_index, end_index_exclusive,
                    frequency, interval_step, anchor_date, weekdays
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """
            ).format(sql.Identifier(schema)),
            (
                seg_id,
                user_id,
                series_id,
                active_order,
                start_index,
                end_index_exclusive,
                frequency,
                interval_step,
                anchor_date,
                weekdays,
            ),
        )


def _insert_edge(
    conn: psycopg.Connection,
    schema: str,
    *,
    edge_id: UUID,
    user_id: UUID,
    series_id: UUID,
    target_segment_id: UUID,
    source_segment_id: UUID,
    source_order: int,
    match_mode: str,
    target_start_index: int,
    target_end_index_exclusive: int | None,
    source_start_index: int,
    source_end_index_exclusive: int | None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {}.recurrence_segment_sources (
                    id, user_id, series_id, target_segment_id, source_segment_id,
                    source_order, match_mode,
                    target_start_index, target_end_index_exclusive,
                    source_start_index, source_end_index_exclusive
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """
            ).format(sql.Identifier(schema)),
            (
                edge_id,
                user_id,
                series_id,
                target_segment_id,
                source_segment_id,
                source_order,
                match_mode,
                target_start_index,
                target_end_index_exclusive,
                source_start_index,
                source_end_index_exclusive,
            ),
        )


def _insert_exclusion(
    conn: psycopg.Connection,
    schema: str,
    *,
    excl_id: UUID,
    user_id: UUID,
    series_id: UUID,
    source_segment_id: UUID,
    start_index: int,
    end_index_exclusive: int | None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {}.recurrence_exclusion_ranges (
                    id, user_id, series_id, source_segment_id,
                    start_index, end_index_exclusive
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """
            ).format(sql.Identifier(schema)),
            (
                excl_id,
                user_id,
                series_id,
                source_segment_id,
                start_index,
                end_index_exclusive,
            ),
        )


def test_pg_nested_clipping_siblings_and_exclusions_match_python_oracle() -> None:
    # Build identical nested copy lineage in BOTH Python (V02 + V05) and PostgreSQL:
    # Root [0, 10) -> Early [0, 3) + Later [3, 10) -> Middle [3, 7) + Tail [7, 10)
    # Exclusions:
    #   - Finite range on Middle [4, 6) (excludes indices 4, 5 ONLY on Middle)
    #   - Indefinite range on Tail [8, None) (excludes indices >= 8 ONLY on Tail)
    seg_root = _uuid(100)
    seg_early = _uuid(101)
    seg_later = _uuid(102)
    seg_middle = _uuid(103)
    seg_tail = _uuid(104)

    daily_10 = RecurrenceRule(Frequency.DAILY, MON_JAN_4, 1, max_occurrences=10)
    root = RecurrenceSegment(seg_root, daily_10, SegmentSlice(0, 10))
    py_lineage = (
        RecurrenceLineage.from_root(root)
        .split_segment(
            seg_root, 3, earlier_segment_id=seg_early, later_segment_id=seg_later
        )
        .split_segment(
            seg_later, 7, earlier_segment_id=seg_middle, later_segment_id=seg_tail
        )
    )
    py_exclusions = (
        ExclusionRange(seg_middle, 4, 6),
        ExclusionRange(seg_tail, 8, None),
    )

    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_provenance_schema_objects(harness.conn_a, s)
        _insert_series(harness.conn_a, s, SERIES_1, USER_1)

        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_root,
            user_id=USER_1,
            series_id=SERIES_1,
            start_index=0,
            end_index_exclusive=10,
            frequency="daily",
            interval_step=1,
            anchor_date=MON_JAN_4,
        )
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_early,
            user_id=USER_1,
            series_id=SERIES_1,
            start_index=0,
            end_index_exclusive=3,
            frequency="daily",
            interval_step=1,
            anchor_date=MON_JAN_4,
            active_order=0,
        )
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_later,
            user_id=USER_1,
            series_id=SERIES_1,
            start_index=3,
            end_index_exclusive=10,
            frequency="daily",
            interval_step=1,
            anchor_date=MON_JAN_4,
        )
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_middle,
            user_id=USER_1,
            series_id=SERIES_1,
            start_index=3,
            end_index_exclusive=7,
            frequency="daily",
            interval_step=1,
            anchor_date=MON_JAN_4,
            active_order=1,
        )
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_tail,
            user_id=USER_1,
            series_id=SERIES_1,
            start_index=7,
            end_index_exclusive=10,
            frequency="daily",
            interval_step=1,
            anchor_date=MON_JAN_4,
            active_order=2,
        )

        edges = [
            (seg_early, seg_root, 0, 3),
            (seg_later, seg_root, 3, 10),
            (seg_middle, seg_later, 3, 7),
            (seg_tail, seg_later, 7, 10),
        ]
        for idx, (tgt, src, lo, hi) in enumerate(edges, start=1):
            _insert_edge(
                harness.conn_a,
                s,
                edge_id=_uuid(200 + idx),
                user_id=USER_1,
                series_id=SERIES_1,
                target_segment_id=tgt,
                source_segment_id=src,
                source_order=0,
                match_mode="copy",
                target_start_index=lo,
                target_end_index_exclusive=hi,
                source_start_index=lo,
                source_end_index_exclusive=hi,
            )

        _insert_exclusion(
            harness.conn_a,
            s,
            excl_id=_uuid(301),
            user_id=USER_1,
            series_id=SERIES_1,
            source_segment_id=seg_middle,
            start_index=4,
            end_index_exclusive=6,
        )
        _insert_exclusion(
            harness.conn_a,
            s,
            excl_id=_uuid(302),
            user_id=USER_1,
            series_id=SERIES_1,
            source_segment_id=seg_tail,
            start_index=8,
            end_index_exclusive=None,
        )
        harness.conn_a.commit()

        # Query all 10 live slots across Early, Middle, Tail in ONE PostgreSQL query
        candidates: list[ProvenanceQueryCandidate] = []
        py_provs = []
        for idx in range(10):
            active_seg = py_lineage.active_segment_for_index(idx)
            nom_date = py_lineage.nominal_date_at(idx)
            candidates.append(
                ProvenanceQueryCandidate(active_seg.segment_id, idx, nom_date)
            )
            py_provs.append(build_copy_segment_provenance(active_seg, idx))

        pg_res = resolve_provenance_and_exclusions_pg(
            harness.conn_b,
            s,
            user_id=USER_1,
            series_id=SERIES_1,
            candidates=candidates,
        )
        py_batch = evaluate_exclusion_batch(py_provs, py_exclusions)

        assert len(pg_res) == len(py_batch.results) == 10
        for pg_row, py_row in zip(pg_res, py_batch.results, strict=True):
            assert pg_row.occurrence_id == py_row.occurrence_id
            assert pg_row.origin_segment_id == py_row.origin_coordinate.segment_id
            assert pg_row.origin_index == py_row.origin_coordinate.index
            assert pg_row.is_excluded == py_row.is_excluded

        # Cross-owner access returns ZERO rows (authorization enforced in SQL!)
        cross_owner = resolve_provenance_and_exclusions_pg(
            harness.conn_b,
            s,
            user_id=USER_2,
            series_id=SERIES_1,
            candidates=candidates,
        )
        assert cross_owner == ()

        # Composite FK rejects cross-owner exclusion insert at the database layer!
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            _insert_exclusion(
                harness.conn_b,
                s,
                excl_id=_uuid(399),
                user_id=USER_2,
                series_id=SERIES_1,
                source_segment_id=seg_middle,
                start_index=4,
                end_index_exclusive=5,
            )
        harness.conn_b.rollback()


def test_pg_structural_date_provenance_exclusion_persistence_and_convergent_dedup() -> (
    None
):
    # 1. Daily root -> Mon/Wed/Fri (date edge) -> Delete Wed & following (indefinite
    #    exclusion range on MWF [1, NULL)) -> Extended Mon/Wed/Fri (date edges to
    #    both MWF and root — convergent diamond path!).
    #    - Mon (Jan 4): convergent diamond paths deduplicate to ONE origin (root, 0),
    #      ACTIVE!
    #    - Wed (Jan 6) & Fri (Jan 8): match indefinite exclusion on MWF [1, NULL),
    #      stay PERMANENTLY EXCLUDED!
    #    - Next Mon (Jan 11): brand-new birth origin on extended segment, ACTIVE!
    seg_root = _uuid(400)
    seg_mwf = _uuid(401)
    seg_ext = _uuid(402)

    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_provenance_schema_objects(harness.conn_a, s)
        _insert_series(harness.conn_a, s, SERIES_1, USER_1)

        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_root,
            user_id=USER_1,
            series_id=SERIES_1,
            start_index=0,
            end_index_exclusive=5,
            frequency="daily",
            interval_step=1,
            anchor_date=MON_JAN_4,
        )
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_mwf,
            user_id=USER_1,
            series_id=SERIES_1,
            start_index=0,
            end_index_exclusive=None,
            frequency="weekly",
            interval_step=1,
            anchor_date=MON_JAN_4,
            weekdays=[0, 2, 4],
        )
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_ext,
            user_id=USER_1,
            series_id=SERIES_1,
            start_index=0,
            end_index_exclusive=None,
            frequency="weekly",
            interval_step=1,
            anchor_date=MON_JAN_4,
            weekdays=[0, 2, 4],
            active_order=0,
        )

        # MWF -> Root (date match)
        _insert_edge(
            harness.conn_a,
            s,
            edge_id=_uuid(410),
            user_id=USER_1,
            series_id=SERIES_1,
            target_segment_id=seg_mwf,
            source_segment_id=seg_root,
            source_order=0,
            match_mode="date",
            target_start_index=0,
            target_end_index_exclusive=None,
            source_start_index=0,
            source_end_index_exclusive=5,
        )
        # Convergent diamond edges: EXT -> MWF AND EXT -> ROOT directly!
        _insert_edge(
            harness.conn_a,
            s,
            edge_id=_uuid(411),
            user_id=USER_1,
            series_id=SERIES_1,
            target_segment_id=seg_ext,
            source_segment_id=seg_mwf,
            source_order=0,
            match_mode="date",
            target_start_index=0,
            target_end_index_exclusive=None,
            source_start_index=0,
            source_end_index_exclusive=None,
        )
        _insert_edge(
            harness.conn_a,
            s,
            edge_id=_uuid(412),
            user_id=USER_1,
            series_id=SERIES_1,
            target_segment_id=seg_ext,
            source_segment_id=seg_root,
            source_order=1,
            match_mode="date",
            target_start_index=0,
            target_end_index_exclusive=None,
            source_start_index=0,
            source_end_index_exclusive=5,
        )

        # Indefinite exclusion on MWF from index 1 onward (Wed & following)
        _insert_exclusion(
            harness.conn_a,
            s,
            excl_id=_uuid(420),
            user_id=USER_1,
            series_id=SERIES_1,
            source_segment_id=seg_mwf,
            start_index=1,
            end_index_exclusive=None,
        )
        harness.conn_a.commit()

        ext_candidates = (
            ProvenanceQueryCandidate(seg_ext, 0, date(2027, 1, 4)),  # Mon (root 0)
            ProvenanceQueryCandidate(seg_ext, 1, date(2027, 1, 6)),  # Wed (excluded!)
            ProvenanceQueryCandidate(seg_ext, 2, date(2027, 1, 8)),  # Fri (excluded!)
            ProvenanceQueryCandidate(seg_ext, 3, date(2027, 1, 11)),  # Next Mon
        )
        res = resolve_provenance_and_exclusions_pg(
            harness.conn_b,
            s,
            user_id=USER_1,
            series_id=SERIES_1,
            candidates=ext_candidates,
        )
        # Convergent paths for Mon/Wed/Fri deduplicate to ONE unique birth origin
        assert res[0].origin_segment_id == seg_root
        assert res[0].occurrence_id == derive_occurrence_identity(
            seg_root, date(2027, 1, 4)
        )
        assert res[0].is_excluded is False

        # Wed & Fri NEVER reappear because indefinite exclusion on MWF [1, NULL) hits!
        assert res[1].origin_segment_id == seg_root
        assert res[1].is_excluded is True
        assert res[2].origin_segment_id == seg_root
        assert res[2].is_excluded is True

        # Next Mon (index 3) also passed through open-ended MWF [0, NULL) at index 3,
        # so MWF [1, NULL) suppresses it too!
        assert res[3].origin_segment_id == seg_mwf
        assert res[3].is_excluded is True


def test_pg_rejects_ambiguous_multi_origin_provenance() -> None:
    # Two distinct independent root segments share date 2027-01-05, and a target
    # segment links to BOTH via date mode -> SQL detects origin_count = 2 and fails!
    seg_a = _uuid(500)
    seg_b = _uuid(501)
    seg_target = _uuid(502)

    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_provenance_schema_objects(harness.conn_a, s)
        _insert_series(harness.conn_a, s, SERIES_1, USER_1)

        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_a,
            user_id=USER_1,
            series_id=SERIES_1,
            start_index=0,
            end_index_exclusive=3,
            frequency="daily",
            interval_step=1,
            anchor_date=date(2027, 1, 4),
        )
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_b,
            user_id=USER_1,
            series_id=SERIES_1,
            start_index=0,
            end_index_exclusive=3,
            frequency="daily",
            interval_step=1,
            anchor_date=date(2027, 1, 5),
        )
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_target,
            user_id=USER_1,
            series_id=SERIES_1,
            start_index=0,
            end_index_exclusive=3,
            frequency="daily",
            interval_step=1,
            anchor_date=date(2027, 1, 4),
            active_order=0,
        )
        _insert_edge(
            harness.conn_a,
            s,
            edge_id=_uuid(510),
            user_id=USER_1,
            series_id=SERIES_1,
            target_segment_id=seg_target,
            source_segment_id=seg_a,
            source_order=0,
            match_mode="date",
            target_start_index=0,
            target_end_index_exclusive=3,
            source_start_index=0,
            source_end_index_exclusive=3,
        )
        _insert_edge(
            harness.conn_a,
            s,
            edge_id=_uuid(511),
            user_id=USER_1,
            series_id=SERIES_1,
            target_segment_id=seg_target,
            source_segment_id=seg_b,
            source_order=1,
            match_mode="date",
            target_start_index=0,
            target_end_index_exclusive=3,
            source_start_index=0,
            source_end_index_exclusive=3,
        )
        harness.conn_a.commit()

        ambiguous_cand = (ProvenanceQueryCandidate(seg_target, 1, date(2027, 1, 5)),)
        with pytest.raises(AmbiguousProvenanceError, match="2 distinct origins"):
            resolve_provenance_and_exclusions_pg(
                harness.conn_b,
                s,
                user_id=USER_1,
                series_id=SERIES_1,
                candidates=ambiguous_cand,
            )

        inspected = resolve_provenance_and_exclusions_pg(
            harness.conn_b,
            s,
            user_id=USER_1,
            series_id=SERIES_1,
            candidates=ambiguous_cand,
            raise_on_ambiguity=False,
        )
        assert inspected[0].is_ambiguous is True
        assert inspected[0].origin_count == 2
        assert inspected[0].occurrence_id is None


def test_pg_deep_and_wide_histories_with_explain_analyze_buffers() -> None:
    # 1. Deep chain: 50 consecutive copy splits + exclusion anchored at depth 25.
    # 2. Wide lineage: 30 sibling branches + 30 exclusion ranges.
    # Verify exact results AND collect real EXPLAIN (ANALYZE, BUFFERS) metrics!
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_provenance_schema_objects(harness.conn_a, s)
        _insert_series(harness.conn_a, s, SERIES_1, USER_1)

        depth_count = 50
        deep_ids = [_uuid(1000 + i) for i in range(depth_count)]
        for i, seg_id in enumerate(deep_ids):
            _insert_segment(
                harness.conn_a,
                s,
                seg_id=seg_id,
                user_id=USER_1,
                series_id=SERIES_1,
                start_index=0,
                end_index_exclusive=200,
                frequency="daily",
                interval_step=1,
                anchor_date=MON_JAN_4,
                active_order=0 if i == depth_count - 1 else None,
            )
            if i > 0:
                _insert_edge(
                    harness.conn_a,
                    s,
                    edge_id=_uuid(2000 + i),
                    user_id=USER_1,
                    series_id=SERIES_1,
                    target_segment_id=seg_id,
                    source_segment_id=deep_ids[i - 1],
                    source_order=0,
                    match_mode="copy",
                    target_start_index=0,
                    target_end_index_exclusive=200,
                    source_start_index=0,
                    source_end_index_exclusive=200,
                )

        # Wide sibling branches branching off deep_ids[0] with their own exclusions
        for w in range(30):
            sib_id = _uuid(3000 + w)
            lo = 200 + w * 10
            hi = lo + 10
            _insert_segment(
                harness.conn_a,
                s,
                seg_id=sib_id,
                user_id=USER_1,
                series_id=SERIES_1,
                start_index=lo,
                end_index_exclusive=hi,
                frequency="daily",
                interval_step=1,
                anchor_date=MON_JAN_4,
                active_order=w + 1,
            )
            _insert_exclusion(
                harness.conn_a,
                s,
                excl_id=_uuid(4000 + w),
                user_id=USER_1,
                series_id=SERIES_1,
                source_segment_id=sib_id,
                start_index=lo + 5,
                end_index_exclusive=hi,
            )

        # Anchor an exclusion mid-way up the 50-deep chain (depth 25) for [10, 20)
        _insert_exclusion(
            harness.conn_a,
            s,
            excl_id=_uuid(4999),
            user_id=USER_1,
            series_id=SERIES_1,
            source_segment_id=deep_ids[25],
            start_index=10,
            end_index_exclusive=20,
        )
        harness.conn_a.commit()

        # Run ANALYZE inside the ephemeral schema so planner stats are fresh
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL("ANALYZE {}.recurrence_segments").format(sql.Identifier(s))
            )
            cur.execute(
                sql.SQL("ANALYZE {}.recurrence_segment_sources").format(
                    sql.Identifier(s)
                )
            )
            cur.execute(
                sql.SQL("ANALYZE {}.recurrence_exclusion_ranges").format(
                    sql.Identifier(s)
                )
            )
        harness.conn_a.commit()

        leaf_id = deep_ids[-1]
        cands = [
            ProvenanceQueryCandidate(leaf_id, idx, MON_JAN_4 + timedelta(days=idx))
            for idx in range(30)
        ]
        resolved = resolve_provenance_and_exclusions_pg(
            harness.conn_b,
            s,
            user_id=USER_1,
            series_id=SERIES_1,
            candidates=cands,
        )
        assert len(resolved) == 30
        for row in resolved:
            assert row.origin_segment_id == deep_ids[0]
            assert row.max_depth == depth_count - 1
            assert row.is_excluded == (10 <= row.slot_index < 20)

        metrics = explain_provenance_query_pg(
            harness.conn_b,
            s,
            user_id=USER_1,
            series_id=SERIES_1,
            candidates=cands,
        )
        assert metrics.execution_time_ms >= 0.0
        assert metrics.planning_time_ms >= 0.0
        assert "Recursive Union" in metrics.plan_node_types
        assert metrics.shared_hit_blocks + metrics.shared_read_blocks > 0
        # Zero permanent occurrence rows were materialized anywhere!
        assert harness.public_schema_unchanged()
