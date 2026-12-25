from datetime import date, datetime, time, timezone
from typing import Any
from uuid import UUID

import psycopg
import pytest
from psycopg import sql

from verification.postgres.harness import open_postgres_verification_harness
from verification.postgres.provenance_queries import (
    AmbiguousProvenanceError,
    BatchProvenanceQueryCandidate,
    IncompleteProvenanceError,
    resolve_provenance_and_exclusions_batch_pg,
)
from verification.postgres.workspace_queries import (
    create_workspace_schema_objects,
    query_tasks_view,
    query_timeline_window,
    query_workspace_counters,
)
from verification.recurrence.effective_state_oracle import TimedSchedule
from verification.recurrence.identity_oracle import derive_occurrence_identity


def _uuid(n: int) -> UUID:
    return UUID(int=0xF9000000_0000_4000_8000_000000000000 + n)


USER_1 = _uuid(1)
MON_JAN_4 = date(2027, 1, 4)


class _CountingCursor:
    def __init__(self, inner: psycopg.Cursor[Any], counter: list[int]) -> None:
        self._inner = inner
        self._counter = counter

    def execute(self, *args: Any, **kwargs: Any) -> Any:
        self._counter[0] += 1
        return self._inner.execute(*args, **kwargs)

    def fetchall(self) -> list[Any]:
        return self._inner.fetchall()

    def fetchone(self) -> Any:
        return self._inner.fetchone()

    def __enter__(self) -> "_CountingCursor":
        self._inner.__enter__()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Any:
        return self._inner.__exit__(exc_type, exc, tb)


class _CountingConnection:
    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        self._conn = conn
        self.query_count = [0]

    def cursor(self, *args: Any, **kwargs: Any) -> _CountingCursor:
        return _CountingCursor(self._conn.cursor(*args, **kwargs), self.query_count)


def _insert_series(conn: psycopg.Connection[Any], schema: str, series_id: UUID) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {}.recurring_series (id, user_id, version) "
                "VALUES (%s, %s, 1)"
            ).format(sql.Identifier(schema)),
            (series_id, USER_1),
        )


def _insert_segment(
    conn: psycopg.Connection[Any],
    schema: str,
    *,
    seg_id: UUID,
    series_id: UUID,
    title: str,
    anchor_date: date,
    frequency: str = "daily",
    interval_step: int = 1,
    weekdays: list[int] | None = None,
    max_occurrences: int | None = None,
    start_index: int = 0,
    end_index_exclusive: int | None = None,
    active_order: int | None = None,
    local_start_time: time | None = time(10, 0),
    duration_minutes: int | None = 30,
    origin_timezone: str | None = "UTC",
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {}.recurrence_segments (
                    id, user_id, series_id, active_order, title,
                    frequency, interval_step, anchor_date, weekdays,
                    max_occurrences, start_index, end_index_exclusive,
                    local_start_time, duration_minutes, origin_timezone
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                """
            ).format(sql.Identifier(schema)),
            (
                seg_id,
                USER_1,
                series_id,
                active_order,
                title,
                frequency,
                interval_step,
                anchor_date,
                weekdays,
                max_occurrences,
                start_index,
                end_index_exclusive,
                local_start_time,
                duration_minutes,
                origin_timezone,
            ),
        )


def _insert_edge(
    conn: psycopg.Connection[Any],
    schema: str,
    *,
    edge_id: UUID,
    series_id: UUID,
    target_segment_id: UUID,
    source_segment_id: UUID,
    source_order: int = 0,
    match_mode: str = "date",
    target_start_index: int = 0,
    target_end_index_exclusive: int | None = None,
    source_start_index: int = 0,
    source_end_index_exclusive: int | None = None,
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
                USER_1,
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
    conn: psycopg.Connection[Any],
    schema: str,
    *,
    excl_id: UUID,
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
                USER_1,
                series_id,
                source_segment_id,
                start_index,
                end_index_exclusive,
            ),
        )


def test_workspace_preserves_canonical_uuids_snapshots_overrides_and_ancestor_exclusions() -> (  # noqa: E501
    None
):
    """Live PostgreSQL regression test for #129:
    - Daily root (08:00) -> structural edit to Mon/Wed/Fri (10:00) -> delete Wed
      via exclusion on intermediate MWF [1, 2) -> extend to seg_ext [0, 6).
    - Monday retains root birth UUID and 08:00 completion snapshot.
    - Wednesday stays suppressed via intermediate ancestry (never resurrected).
    - Friday retains root birth UUID and title override ('Friday Retro').
    - Next Monday is a brand-new birth on seg_ext at 10:00.
    - Zero duplicates or resurrected occurrences across Timeline, Tasks, counters.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_workspace_schema_objects(harness.conn_a, s)

        series_id = _uuid(100)
        seg_root = _uuid(101)
        seg_mwf = _uuid(102)
        seg_ext = _uuid(103)
        _insert_series(harness.conn_a, s, series_id)

        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_root,
            series_id=series_id,
            title="Daily Standup",
            anchor_date=MON_JAN_4,
            frequency="daily",
            max_occurrences=5,
            start_index=0,
            end_index_exclusive=5,
            active_order=None,
            local_start_time=time(8, 0),
            duration_minutes=30,
        )
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_mwf,
            series_id=series_id,
            title="MWF Standup",
            anchor_date=MON_JAN_4,
            frequency="weekly",
            weekdays=[0, 2, 4],
            max_occurrences=3,
            start_index=0,
            end_index_exclusive=3,
            active_order=None,
            local_start_time=time(10, 0),
            duration_minutes=30,
        )
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_ext,
            series_id=series_id,
            title="MWF Standup",
            anchor_date=MON_JAN_4,
            frequency="weekly",
            weekdays=[0, 2, 4],
            max_occurrences=6,
            start_index=0,
            end_index_exclusive=6,
            active_order=0,
            local_start_time=time(10, 0),
            duration_minutes=30,
        )

        # MWF -> Root (date match), EXT -> MWF & EXT -> Root (convergent diamond)
        _insert_edge(
            harness.conn_a,
            s,
            edge_id=_uuid(110),
            series_id=series_id,
            target_segment_id=seg_mwf,
            source_segment_id=seg_root,
            source_order=0,
            match_mode="date",
            target_start_index=0,
            target_end_index_exclusive=3,
            source_start_index=0,
            source_end_index_exclusive=5,
        )
        _insert_edge(
            harness.conn_a,
            s,
            edge_id=_uuid(111),
            series_id=series_id,
            target_segment_id=seg_ext,
            source_segment_id=seg_mwf,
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
            edge_id=_uuid(112),
            series_id=series_id,
            target_segment_id=seg_ext,
            source_segment_id=seg_root,
            source_order=1,
            match_mode="date",
            target_start_index=0,
            target_end_index_exclusive=3,
            source_start_index=0,
            source_end_index_exclusive=5,
        )

        # Exclude Wednesday (index 1) on intermediate ancestor seg_mwf ONLY
        _insert_exclusion(
            harness.conn_a,
            s,
            excl_id=_uuid(120),
            series_id=series_id,
            source_segment_id=seg_mwf,
            start_index=1,
            end_index_exclusive=2,
        )

        mon_root_id = derive_occurrence_identity(seg_root, date(2027, 1, 4))
        wed_root_id = derive_occurrence_identity(seg_root, date(2027, 1, 6))
        fri_root_id = derive_occurrence_identity(seg_root, date(2027, 1, 8))
        next_mon_ext_id = derive_occurrence_identity(seg_ext, date(2027, 1, 11))

        # Persist completed snapshot on Mon (root UUID) and override on Fri (root UUID)
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {}.occurrence_states (
                        occurrence_id, user_id, series_id, origin_segment_id,
                        original_slot_date, last_segment_id, last_slot_index,
                        disposition, status, completed_at,
                        snapshot_start_at, snapshot_due_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, 0, 'active', 'completed',
                        %s, %s, %s
                    )
                    """
                ).format(sql.Identifier(s)),
                (
                    mon_root_id,
                    USER_1,
                    series_id,
                    seg_root,
                    date(2027, 1, 4),
                    seg_ext,
                    datetime(2027, 1, 4, 8, 25, tzinfo=timezone.utc),
                    datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc),
                    datetime(2027, 1, 4, 8, 30, tzinfo=timezone.utc),
                ),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {}.occurrence_states (
                        occurrence_id, user_id, series_id, origin_segment_id,
                        original_slot_date, last_segment_id, last_slot_index,
                        disposition, status, override_mask, override_title
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, 2, 'active', 'pending',
                        ARRAY['title'], 'Friday Retro'
                    )
                    """
                ).format(sql.Identifier(s)),
                (
                    fri_root_id,
                    USER_1,
                    series_id,
                    seg_root,
                    date(2027, 1, 8),
                    seg_ext,
                ),
            )
        harness.conn_a.commit()

        as_of = datetime(2027, 1, 7, 12, 0, tzinfo=timezone.utc)

        # 1. Timeline 7-day window (Jan 4 .. Jan 10): ONLY Mon + Fri (NO Wed!)
        week1 = query_timeline_window(
            harness.conn_b,
            s,
            user_id=USER_1,
            local_start_date=MON_JAN_4,
            num_days=7,
            display_timezone="UTC",
            as_of=as_of,
        )
        week1_by_id = {a.activity_id: a for a in week1}
        assert len(week1) == 2
        assert set(week1_by_id.keys()) == {mon_root_id, fri_root_id}
        assert wed_root_id not in week1_by_id
        # Stale seg_ext-derived UUIDs must NEVER appear!
        assert derive_occurrence_identity(seg_ext, date(2027, 1, 4)) not in week1_by_id
        assert derive_occurrence_identity(seg_ext, date(2027, 1, 8)) not in week1_by_id

        # Mon kept its 08:00 historical completion snapshot
        assert week1_by_id[mon_root_id].status == "completed"
        assert week1_by_id[mon_root_id].is_from_snapshot is True
        assert week1_by_id[mon_root_id].schedule == TimedSchedule(
            datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc),
            datetime(2027, 1, 4, 8, 30, tzinfo=timezone.utc),
        )
        # Fri kept its title override AND moved to 10:00 new default
        assert week1_by_id[fri_root_id].title == "Friday Retro"
        assert week1_by_id[fri_root_id].schedule == TimedSchedule(
            datetime(2027, 1, 8, 10, 0, tzinfo=timezone.utc),
            datetime(2027, 1, 8, 10, 30, tzinfo=timezone.utc),
        )

        # 2. Week 2 Timeline includes brand-new birth next_mon_ext_id
        week2 = query_timeline_window(
            harness.conn_b,
            s,
            user_id=USER_1,
            local_start_date=date(2027, 1, 11),
            num_days=7,
            display_timezone="UTC",
            as_of=as_of,
        )
        assert next_mon_ext_id in {a.activity_id for a in week2}

        # 3. Tasks view & counters: 1 completed (Mon), 1 pending (Fri — earliest
        #    upcoming AND overridden!), 0 overdue (Wed was excluded!).
        counters = query_workspace_counters(
            harness.conn_b,
            s,
            user_id=USER_1,
            as_of=as_of,
            display_timezone="UTC",
        )
        assert (counters.overdue, counters.pending_not_overdue, counters.completed) == (
            0,
            1,
            1,
        )
        tasks_res = query_tasks_view(
            harness.conn_b,
            s,
            user_id=USER_1,
            as_of=as_of,
            display_timezone="UTC",
        )
        assert {a.activity_id for a in tasks_res.items} == {mon_root_id, fri_root_id}


def test_workspace_handles_shifted_explicit_anchors_and_multi_hop_exclusions() -> None:
    """Verify shifted explicit anchors:
    Daily root (Jan 4..8) -> MWF (date edge) -> Shifted segment starting Thu Jan 7
    linked via `explicit_anchor` (target 0 -> MWF 1, which is Wed Jan 6!).
    - Thu Jan 7 resolves to root birth UUID (seg_root, Jan 6) and preserves override!
    - Adding an exclusion on intermediate MWF [1, 2) suppresses Thu Jan 7 cleanly!
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_workspace_schema_objects(harness.conn_a, s)

        series_id = _uuid(200)
        seg_root = _uuid(201)
        seg_mwf = _uuid(202)
        seg_shifted = _uuid(203)
        _insert_series(harness.conn_a, s, series_id)

        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_root,
            series_id=series_id,
            title="Daily",
            anchor_date=MON_JAN_4,
            frequency="daily",
            max_occurrences=5,
            start_index=0,
            end_index_exclusive=5,
            active_order=None,
        )
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_mwf,
            series_id=series_id,
            title="MWF",
            anchor_date=MON_JAN_4,
            frequency="weekly",
            weekdays=[0, 2, 4],
            max_occurrences=3,
            start_index=0,
            end_index_exclusive=3,
            active_order=None,
        )
        # Shifted segment: starts Thu Jan 7 (weekly Thu/Fri) where index 0 is
        # explicitly anchored to seg_mwf index 1 (Wed Jan 6)!
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_shifted,
            series_id=series_id,
            title="Shifted Thu/Fri",
            anchor_date=date(2027, 1, 7),
            frequency="weekly",
            weekdays=[3, 4],
            max_occurrences=2,
            start_index=0,
            end_index_exclusive=2,
            active_order=0,
            local_start_time=time(14, 0),
            duration_minutes=45,
        )

        _insert_edge(
            harness.conn_a,
            s,
            edge_id=_uuid(210),
            series_id=series_id,
            target_segment_id=seg_mwf,
            source_segment_id=seg_root,
            match_mode="date",
            target_start_index=0,
            target_end_index_exclusive=3,
            source_start_index=0,
            source_end_index_exclusive=5,
        )
        _insert_edge(
            harness.conn_a,
            s,
            edge_id=_uuid(211),
            series_id=series_id,
            target_segment_id=seg_shifted,
            source_segment_id=seg_mwf,
            source_order=0,
            match_mode="explicit_anchor",
            target_start_index=0,
            target_end_index_exclusive=1,
            source_start_index=1,
            source_end_index_exclusive=2,
        )
        _insert_edge(
            harness.conn_a,
            s,
            edge_id=_uuid(212),
            series_id=series_id,
            target_segment_id=seg_shifted,
            source_segment_id=seg_mwf,
            source_order=1,
            match_mode="date",
            target_start_index=1,
            target_end_index_exclusive=2,
            source_start_index=0,
            source_end_index_exclusive=3,
        )

        # Attach title override to the original Wednesday root birth UUID!
        wed_root_id = derive_occurrence_identity(seg_root, date(2027, 1, 6))
        fri_root_id = derive_occurrence_identity(seg_root, date(2027, 1, 8))
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {}.occurrence_states (
                        occurrence_id, user_id, series_id, origin_segment_id,
                        original_slot_date, last_segment_id, last_slot_index,
                        disposition, status, override_mask, override_title
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, 0, 'active', 'pending',
                        ARRAY['title'], 'Anchored Custom Title'
                    )
                    """
                ).format(sql.Identifier(s)),
                (
                    wed_root_id,
                    USER_1,
                    series_id,
                    seg_root,
                    date(2027, 1, 6),
                    seg_shifted,
                ),
            )
        harness.conn_a.commit()

        as_of = datetime(2027, 1, 7, 9, 0, tzinfo=timezone.utc)
        thu_items = query_timeline_window(
            harness.conn_b,
            s,
            user_id=USER_1,
            local_start_date=date(2027, 1, 7),
            num_days=1,
            display_timezone="UTC",
            as_of=as_of,
        )
        assert len(thu_items) == 1
        thu_act = thu_items[0]
        assert thu_act.activity_id == wed_root_id
        assert thu_act.origin_nominal_date == date(2027, 1, 6)
        assert thu_act.title == "Anchored Custom Title"
        assert thu_act.schedule == TimedSchedule(
            datetime(2027, 1, 7, 14, 0, tzinfo=timezone.utc),
            datetime(2027, 1, 7, 14, 45, tzinfo=timezone.utc),
        )

        # Now exclude index 1 (Wed Jan 6) on intermediate seg_mwf -> suppresses
        # the shifted Thursday occurrence (including its persisted state row)!
        _insert_exclusion(
            harness.conn_a,
            s,
            excl_id=_uuid(220),
            series_id=series_id,
            source_segment_id=seg_mwf,
            start_index=1,
            end_index_exclusive=2,
        )
        harness.conn_a.commit()

        thu_after = query_timeline_window(
            harness.conn_b,
            s,
            user_id=USER_1,
            local_start_date=date(2027, 1, 7),
            num_days=1,
            display_timezone="UTC",
            as_of=as_of,
        )
        assert thu_after == ()

        tasks_after = query_tasks_view(
            harness.conn_b,
            s,
            user_id=USER_1,
            as_of=as_of,
            display_timezone="UTC",
        )
        assert [a.activity_id for a in tasks_after.items] == [fri_root_id]


def test_workspace_rejects_ambiguous_and_incomplete_provenance() -> None:
    """Verify workspace queries fail closed on ambiguous multi-origin graphs,
    corrupted/mismatched persisted state provenance, and depth-truncated chains.
    """
    # 1. Ambiguous multi-origin provenance
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_workspace_schema_objects(harness.conn_a, s)

        ser = _uuid(300)
        seg_a, seg_b, seg_tgt = _uuid(301), _uuid(302), _uuid(303)
        _insert_series(harness.conn_a, s, ser)
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_a,
            series_id=ser,
            title="Root A",
            anchor_date=date(2027, 1, 4),
            max_occurrences=3,
            end_index_exclusive=3,
        )
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_b,
            series_id=ser,
            title="Root B",
            anchor_date=date(2027, 1, 5),
            max_occurrences=3,
            end_index_exclusive=3,
        )
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_tgt,
            series_id=ser,
            title="Target",
            anchor_date=date(2027, 1, 4),
            max_occurrences=3,
            end_index_exclusive=3,
            active_order=0,
        )
        _insert_edge(
            harness.conn_a,
            s,
            edge_id=_uuid(310),
            series_id=ser,
            target_segment_id=seg_tgt,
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
            edge_id=_uuid(311),
            series_id=ser,
            target_segment_id=seg_tgt,
            source_segment_id=seg_b,
            source_order=1,
            match_mode="date",
            target_start_index=0,
            target_end_index_exclusive=3,
            source_start_index=0,
            source_end_index_exclusive=3,
        )
        harness.conn_a.commit()

        as_of = datetime(2027, 1, 5, 12, 0, tzinfo=timezone.utc)
        with pytest.raises(AmbiguousProvenanceError):
            query_timeline_window(
                harness.conn_b,
                s,
                user_id=USER_1,
                local_start_date=date(2027, 1, 4),
                num_days=7,
                display_timezone="UTC",
                as_of=as_of,
            )
        with pytest.raises(AmbiguousProvenanceError):
            query_tasks_view(
                harness.conn_b,
                s,
                user_id=USER_1,
                as_of=as_of,
                display_timezone="UTC",
            )

    # 2. Incomplete provenance: state row disagrees with provenance graph +
    #    depth truncation rejection
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_workspace_schema_objects(harness.conn_a, s)

        ser = _uuid(350)
        seg_r, seg_c = _uuid(351), _uuid(352)
        _insert_series(harness.conn_a, s, ser)
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_r,
            series_id=ser,
            title="Root",
            anchor_date=MON_JAN_4,
            max_occurrences=3,
            end_index_exclusive=3,
        )
        _insert_segment(
            harness.conn_a,
            s,
            seg_id=seg_c,
            series_id=ser,
            title="Child",
            anchor_date=MON_JAN_4,
            max_occurrences=3,
            end_index_exclusive=3,
            active_order=0,
        )
        _insert_edge(
            harness.conn_a,
            s,
            edge_id=_uuid(360),
            series_id=ser,
            target_segment_id=seg_c,
            source_segment_id=seg_r,
            match_mode="copy",
            target_start_index=0,
            target_end_index_exclusive=3,
            source_start_index=0,
            source_end_index_exclusive=3,
        )

        # Depth limit truncation (max_depth=0 on a 1-hop chain) fails closed!
        harness.conn_a.commit()
        with pytest.raises(IncompleteProvenanceError, match="max_depth"):
            resolve_provenance_and_exclusions_batch_pg(
                harness.conn_b,
                s,
                user_id=USER_1,
                candidates=(BatchProvenanceQueryCandidate(ser, seg_c, 0, MON_JAN_4),),
                max_depth=0,
            )

        # Corrupted occurrence_states row claiming seg_c as origin even though
        # provenance graph maps (seg_c, 0) to seg_r!
        wrong_occ_id = derive_occurrence_identity(seg_c, MON_JAN_4)
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {}.occurrence_states (
                        occurrence_id, user_id, series_id, origin_segment_id,
                        original_slot_date, last_segment_id, last_slot_index,
                        disposition, status, completed_at,
                        snapshot_start_at, snapshot_due_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, 0, 'active', 'completed',
                        %s, %s, %s
                    )
                    """
                ).format(sql.Identifier(s)),
                (
                    wrong_occ_id,
                    USER_1,
                    ser,
                    seg_c,
                    MON_JAN_4,
                    seg_c,
                    datetime(2027, 1, 4, 10, 15, tzinfo=timezone.utc),
                    datetime(2027, 1, 4, 10, 0, tzinfo=timezone.utc),
                    datetime(2027, 1, 4, 10, 30, tzinfo=timezone.utc),
                ),
            )
        harness.conn_a.commit()

        as_of = datetime(2027, 1, 5, 12, 0, tzinfo=timezone.utc)
        with pytest.raises(IncompleteProvenanceError):
            query_timeline_window(
                harness.conn_b,
                s,
                user_id=USER_1,
                local_start_date=MON_JAN_4,
                num_days=7,
                display_timezone="UTC",
                as_of=as_of,
            )
        with pytest.raises(IncompleteProvenanceError):
            query_tasks_view(
                harness.conn_b,
                s,
                user_id=USER_1,
                as_of=as_of,
                display_timezone="UTC",
            )


def test_workspace_queries_avoid_n_plus_1_across_scaling_series() -> None:
    """Prove SQL query count stays strictly O(1) (no N+1) when scaling from
    5 multi-hop series to 40 multi-hop series with exclusions.
    """
    counts_by_size: dict[int, tuple[int, int, int]] = {}
    as_of = datetime(2027, 1, 7, 12, 0, tzinfo=timezone.utc)

    for series_count in (5, 40):
        with open_postgres_verification_harness() as harness:
            s = harness.schema_name
            create_workspace_schema_objects(harness.conn_a, s)

            for i in range(series_count):
                base = 5000 + i * 10
                ser = _uuid(base)
                r_seg = _uuid(base + 1)
                c_seg = _uuid(base + 2)
                _insert_series(harness.conn_a, s, ser)
                _insert_segment(
                    harness.conn_a,
                    s,
                    seg_id=r_seg,
                    series_id=ser,
                    title=f"Root {i}",
                    anchor_date=MON_JAN_4,
                    frequency="daily",
                    start_index=0,
                    end_index_exclusive=None,
                    active_order=None,
                )
                _insert_segment(
                    harness.conn_a,
                    s,
                    seg_id=c_seg,
                    series_id=ser,
                    title=f"Active {i}",
                    anchor_date=MON_JAN_4,
                    frequency="weekly",
                    weekdays=[0, 2, 4],
                    start_index=0,
                    end_index_exclusive=None,
                    active_order=0,
                )
                _insert_edge(
                    harness.conn_a,
                    s,
                    edge_id=_uuid(base + 3),
                    series_id=ser,
                    target_segment_id=c_seg,
                    source_segment_id=r_seg,
                    match_mode="date",
                    target_start_index=0,
                    target_end_index_exclusive=None,
                    source_start_index=0,
                    source_end_index_exclusive=None,
                )
                _insert_exclusion(
                    harness.conn_a,
                    s,
                    excl_id=_uuid(base + 4),
                    series_id=ser,
                    source_segment_id=r_seg,
                    start_index=2,
                    end_index_exclusive=3,
                )
            harness.conn_a.commit()

            cc_tl = _CountingConnection(harness.conn_b)
            tl_items = query_timeline_window(
                cc_tl,  # type: ignore[arg-type]
                s,
                user_id=USER_1,
                local_start_date=MON_JAN_4,
                num_days=7,
                display_timezone="UTC",
                as_of=as_of,
            )
            # Every series produces Mon & Fri (Wed excluded via root!) -> 2 * N
            assert len(tl_items) == 2 * series_count

            cc_tasks = _CountingConnection(harness.conn_b)
            tasks_res = query_tasks_view(
                cc_tasks,  # type: ignore[arg-type]
                s,
                user_id=USER_1,
                as_of=as_of,
                display_timezone="UTC",
            )
            assert len(tasks_res.items) == 2 * series_count

            cc_cnt = _CountingConnection(harness.conn_b)
            counters = query_workspace_counters(
                cc_cnt,  # type: ignore[arg-type]
                s,
                user_id=USER_1,
                as_of=as_of,
                display_timezone="UTC",
            )
            assert counters.overdue == series_count
            assert counters.pending_not_overdue == series_count

            counts_by_size[series_count] = (
                cc_tl.query_count[0],
                cc_tasks.query_count[0],
                cc_cnt.query_count[0],
            )

    # Query count MUST be identical between 5 series and 40 series (strictly O(1))!
    assert counts_by_size[5] == counts_by_size[40]
    tl_q, tasks_q, cnt_q = counts_by_size[40]
    assert tl_q <= 6
    assert tasks_q <= 5
    assert cnt_q <= 5
