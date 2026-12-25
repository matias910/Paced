from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

import psycopg
from psycopg import sql

from verification.postgres.harness import open_postgres_verification_harness
from verification.postgres.workspace_queries import (
    WorkspaceSortField,
    create_workspace_schema_objects,
    explain_workspace_queries,
    query_tasks_view,
    query_timeline_window,
    query_workspace_counters,
)
from verification.recurrence.effective_state_oracle import AllDaySchedule, TimedSchedule
from verification.recurrence.identity_oracle import derive_occurrence_identity


def _uuid(n: int) -> UUID:
    return UUID(int=0xF1000000_0000_4000_8000_000000000000 + n)


USER_1 = _uuid(1)
CAT_ALPHA = _uuid(10)
CAT_BETA = _uuid(11)


def _insert_category(
    conn: psycopg.Connection, schema: str, cat_id: UUID, name: str
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {}.categories (id, user_id, name) VALUES (%s, %s, %s)"
            ).format(sql.Identifier(schema)),
            (cat_id, USER_1, name),
        )


def _insert_task(
    conn: psycopg.Connection,
    schema: str,
    *,
    task_id: UUID,
    title: str,
    status: str = "pending",
    completed_at: datetime | None = None,
    category_id: UUID | None = None,
    description: str | None = None,
    priority: str | None = None,
    effort: str | None = None,
    start_at: datetime | None = None,
    due_at: datetime | None = None,
    all_day_date: date | None = None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {}.tasks (
                    id, user_id, category_id, title, description,
                    priority, effort, status, completed_at,
                    start_at, due_at, all_day_date
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """
            ).format(sql.Identifier(schema)),
            (
                task_id,
                USER_1,
                category_id,
                title,
                description,
                priority,
                effort,
                status,
                completed_at,
                start_at,
                due_at,
                all_day_date,
            ),
        )


def _insert_series_and_segment(
    conn: psycopg.Connection,
    schema: str,
    *,
    series_id: UUID,
    seg_id: UUID,
    title: str,
    anchor_date: date,
    frequency: str = "daily",
    interval_step: int = 1,
    weekdays: list[int] | None = None,
    end_date: date | None = None,
    max_occurrences: int | None = None,
    start_index: int = 0,
    end_index_exclusive: int | None = None,
    active_order: int | None = 0,
    local_start_time: time | None = None,
    duration_minutes: int | None = None,
    origin_timezone: str | None = None,
    category_id: UUID | None = None,
    priority: str | None = None,
    effort: str | None = None,
    description: str | None = None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {}.recurring_series (id, user_id, version) "
                "VALUES (%s, %s, 1)"
            ).format(sql.Identifier(schema)),
            (series_id, USER_1),
        )
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {}.recurrence_segments (
                    id, user_id, series_id, active_order, title, description,
                    category_id, priority, effort, frequency, interval_step,
                    anchor_date, weekdays, end_date, max_occurrences,
                    start_index, end_index_exclusive,
                    local_start_time, duration_minutes, origin_timezone
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                """
            ).format(sql.Identifier(schema)),
            (
                seg_id,
                USER_1,
                series_id,
                active_order,
                title,
                description,
                category_id,
                priority,
                effort,
                frequency,
                interval_step,
                anchor_date,
                weekdays,
                end_date,
                max_occurrences,
                start_index,
                end_index_exclusive,
                local_start_time,
                duration_minutes,
                origin_timezone,
            ),
        )


def test_timeline_overlap_cross_midnight_moved_in_snapshots_and_dst() -> None:
    # Covers:
    # - Half-open overlap & boundary-only due == window_start excluded (RA-18)
    # - Cross-midnight task overlaps BOTH days, deduplicated in Week view
    # - Ended segment occurrence moved far into future still surfaces (RA-17)
    # - Completed occurrence retains historical snapshot after default schedule move
    # - DST spring-forward gap & floating all-day independence across timezones
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_workspace_schema_objects(harness.conn_a, s)

        # 1. Cross-midnight standalone task: 2027-01-04 23:00 -> 2027-01-05 01:30 UTC
        cross_id = _uuid(100)
        _insert_task(
            harness.conn_a,
            s,
            task_id=cross_id,
            title="Cross midnight deploy",
            start_at=datetime(2027, 1, 4, 23, 0, tzinfo=timezone.utc),
            due_at=datetime(2027, 1, 5, 1, 30, tzinfo=timezone.utc),
        )

        # 2. Boundary-only task ending EXACTLY at 2027-01-05 00:00 UTC -> must NOT
        #    appear on Jan 5 window!
        boundary_id = _uuid(101)
        _insert_task(
            harness.conn_a,
            s,
            task_id=boundary_id,
            title="Ends at midnight",
            start_at=datetime(2027, 1, 4, 22, 0, tzinfo=timezone.utc),
            due_at=datetime(2027, 1, 5, 0, 0, tzinfo=timezone.utc),
        )

        # 3. Ended series (2026-12-01, 1 occurrence) moved far into 2027-01-05!
        ended_series = _uuid(200)
        ended_seg = _uuid(201)
        _insert_series_and_segment(
            harness.conn_a,
            s,
            series_id=ended_series,
            seg_id=ended_seg,
            title="Ended series moved forward",
            anchor_date=date(2026, 12, 1),
            max_occurrences=1,
            local_start_time=time(9, 0),
            duration_minutes=30,
            origin_timezone="UTC",
        )
        moved_occ_id = derive_occurrence_identity(ended_seg, date(2026, 12, 1))
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {}.occurrence_states (
                        occurrence_id, user_id, series_id, origin_segment_id,
                        original_slot_date, last_segment_id, last_slot_index,
                        disposition, status, override_mask,
                        override_start_at, override_due_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, 0, 'active', 'pending',
                        ARRAY['schedule'], %s, %s
                    )
                    """
                ).format(sql.Identifier(s)),
                (
                    moved_occ_id,
                    USER_1,
                    ended_series,
                    ended_seg,
                    date(2026, 12, 1),
                    ended_seg,
                    datetime(2027, 1, 5, 15, 0, tzinfo=timezone.utc),
                    datetime(2027, 1, 5, 16, 0, tzinfo=timezone.utc),
                ),
            )

        # 4. Daily series default 10:00 UTC, but Jan 4 completed with 08:00 snapshot!
        snap_series = _uuid(210)
        snap_seg = _uuid(211)
        _insert_series_and_segment(
            harness.conn_a,
            s,
            series_id=snap_series,
            seg_id=snap_seg,
            title="Daily meds",
            anchor_date=date(2027, 1, 4),
            max_occurrences=2,
            local_start_time=time(10, 0),
            duration_minutes=30,
            origin_timezone="UTC",
        )
        snap_occ_id = derive_occurrence_identity(snap_seg, date(2027, 1, 4))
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
                    snap_occ_id,
                    USER_1,
                    snap_series,
                    snap_seg,
                    date(2027, 1, 4),
                    snap_seg,
                    datetime(2027, 1, 4, 8, 15, tzinfo=timezone.utc),
                    datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc),
                    datetime(2027, 1, 4, 8, 30, tzinfo=timezone.utc),
                ),
            )

        # 5. Floating all-day series + DST spring-forward series (America/New_York)
        all_day_series = _uuid(220)
        all_day_seg = _uuid(221)
        _insert_series_and_segment(
            harness.conn_a,
            s,
            series_id=all_day_series,
            seg_id=all_day_seg,
            title="Floating holiday",
            anchor_date=date(2027, 3, 14),
            max_occurrences=1,
        )
        dst_series = _uuid(230)
        dst_seg = _uuid(231)
        _insert_series_and_segment(
            harness.conn_a,
            s,
            series_id=dst_series,
            seg_id=dst_seg,
            title="DST gap shift",
            anchor_date=date(2027, 3, 14),
            max_occurrences=1,
            local_start_time=time(2, 30),
            duration_minutes=60,
            origin_timezone="America/New_York",
        )
        harness.conn_a.commit()

        as_of = datetime(2027, 1, 5, 12, 0, tzinfo=timezone.utc)

        # Day 1 (Jan 4): cross_id, boundary_id, snap_occ_id (at 08:00 snapshot!)
        day1 = query_timeline_window(
            harness.conn_b,
            s,
            user_id=USER_1,
            local_start_date=date(2027, 1, 4),
            num_days=1,
            display_timezone="UTC",
            as_of=as_of,
        )
        day1_by_id = {a.activity_id: a for a in day1}
        assert {cross_id, boundary_id, snap_occ_id}.issubset(day1_by_id.keys())
        assert day1_by_id[snap_occ_id].is_from_snapshot is True
        assert day1_by_id[snap_occ_id].schedule == TimedSchedule(
            datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc),
            datetime(2027, 1, 4, 8, 30, tzinfo=timezone.utc),
        )

        # Day 2 (Jan 5): cross_id (overlap!), moved_occ_id (from ended 2026 series!),
        # Jan 5 daily meds — and NOT boundary_id!
        day2 = query_timeline_window(
            harness.conn_b,
            s,
            user_id=USER_1,
            local_start_date=date(2027, 1, 5),
            num_days=1,
            display_timezone="UTC",
            as_of=as_of,
        )
        day2_ids = {a.activity_id for a in day2}
        assert cross_id in day2_ids
        assert moved_occ_id in day2_ids
        assert boundary_id not in day2_ids

        # Original 2026-12-01 window does NOT contain moved_occ_id (moved out!)
        orig_dec = query_timeline_window(
            harness.conn_b,
            s,
            user_id=USER_1,
            local_start_date=date(2026, 12, 1),
            num_days=1,
            display_timezone="UTC",
            as_of=as_of,
        )
        assert moved_occ_id not in {a.activity_id for a in orig_dec}

        # Week view deduplicates cross_id to exactly ONE entry
        week = query_timeline_window(
            harness.conn_b,
            s,
            user_id=USER_1,
            local_start_date=date(2027, 1, 4),
            num_days=7,
            display_timezone="UTC",
            as_of=as_of,
        )
        assert len([a for a in week if a.activity_id == cross_id]) == 1

        # DST day (2027-03-14): 02:30 America/New_York -> 03:00 EDT (07:00 UTC),
        # 60m duration; floating all-day displays on 2027-03-14 in BOTH UTC & Tokyo!
        dst_day_ny = query_timeline_window(
            harness.conn_b,
            s,
            user_id=USER_1,
            local_start_date=date(2027, 3, 14),
            num_days=1,
            display_timezone="America/New_York",
            as_of=datetime(2027, 3, 14, 12, 0, tzinfo=timezone.utc),
        )
        by_title_ny = {a.title: a for a in dst_day_ny}
        assert by_title_ny["DST gap shift"].schedule == TimedSchedule(
            datetime(2027, 3, 14, 7, 0, tzinfo=timezone.utc),
            datetime(2027, 3, 14, 8, 0, tzinfo=timezone.utc),
        )
        assert by_title_ny["Floating holiday"].schedule == AllDaySchedule(
            date(2027, 3, 14)
        )

        # Floating all-day overdue respects display_timezone local calendar day end:
        # At 2027-03-14 20:00 UTC:
        #   - America/New_York is 2027-03-14 16:00 EDT -> NOT overdue
        #   - Asia/Tokyo is 2027-03-15 05:00 JST -> OVERDUE!
        at_20_utc = datetime(2027, 3, 14, 20, 0, tzinfo=timezone.utc)
        ny_check = {
            a.title: a
            for a in query_timeline_window(
                harness.conn_b,
                s,
                user_id=USER_1,
                local_start_date=date(2027, 3, 14),
                num_days=1,
                display_timezone="America/New_York",
                as_of=at_20_utc,
            )
        }
        tokyo_check = {
            a.title: a
            for a in query_timeline_window(
                harness.conn_b,
                s,
                user_id=USER_1,
                local_start_date=date(2027, 3, 14),
                num_days=1,
                display_timezone="Asia/Tokyo",
                as_of=at_20_utc,
            )
        }
        assert ny_check["Floating holiday"].is_overdue is False
        assert tokyo_check["Floating holiday"].is_overdue is True


def test_counters_search_filtering_sorting_and_completed_pagination() -> None:
    # Covers REC-16, RA-19, RA-20:
    # - Exact workspace-wide counters matching independent brute-force expectations
    # - Effective search (matching customized future title!) + category/status filters
    # - Alphabetical category grouping with Uncategorized last, missing values last
    # - Paginated completed recurring results across multiple pages with 0 dupes/gaps
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_workspace_schema_objects(harness.conn_a, s)
        _insert_category(harness.conn_a, s, CAT_ALPHA, "Alpha")
        _insert_category(harness.conn_a, s, CAT_BETA, "Beta")

        # Standalone tasks: 1 overdue pending (Beta), 1 unscheduled pending (Uncat),
        # 1 completed standalone (Alpha)
        t_overdue = _uuid(301)
        t_inbox = _uuid(302)
        t_comp = _uuid(303)
        _insert_task(
            harness.conn_a,
            s,
            task_id=t_overdue,
            title="Pay invoice",
            category_id=CAT_BETA,
            priority="high",
            all_day_date=date(2027, 1, 1),
        )
        _insert_task(
            harness.conn_a,
            s,
            task_id=t_inbox,
            title="Inbox idea",
            priority=None,
        )
        _insert_task(
            harness.conn_a,
            s,
            task_id=t_comp,
            title="Shipped milestone",
            category_id=CAT_ALPHA,
            status="completed",
            completed_at=datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc),
            all_day_date=date(2027, 1, 2),
        )

        # Indefinite daily series starting Jan 1 (as_of = Jan 10):
        # - Indices 0..4 (Jan 1..5): COMPLETED (5 completed recurring!)
        # - Index 5 (Jan 6): EXCLUDED via ExclusionRange [5, 6)
        # - Indices 6..8 (Jan 7..9): OVERDUE pending (3 overdue!)
        # - Index 9 (Jan 10): CURRENTLY ACTIVE pending (1 pending_not_overdue!)
        # - Index 10 (Jan 11): NEXT UPCOMING pending (1 pending_not_overdue!)
        # - Index 15 (Jan 16): CUSTOMIZED FUTURE pending title "Quarterly Audit"
        #   (1 pending_not_overdue, searchable via REC-16!)
        series_id = _uuid(400)
        seg_id = _uuid(401)
        _insert_series_and_segment(
            harness.conn_a,
            s,
            series_id=series_id,
            seg_id=seg_id,
            title="Daily log",
            anchor_date=date(2027, 1, 1),
            category_id=CAT_ALPHA,
            priority="medium",
        )
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {}.recurrence_exclusion_ranges (
                        id, user_id, series_id, source_segment_id,
                        start_index, end_index_exclusive
                    ) VALUES (%s, %s, %s, %s, 5, 6)
                    """
                ).format(sql.Identifier(s)),
                (_uuid(450), USER_1, series_id, seg_id),
            )
            for idx in range(5):
                d = date(2027, 1, 1) + timedelta(days=idx)
                occ_id = derive_occurrence_identity(seg_id, d)
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {}.occurrence_states (
                            occurrence_id, user_id, series_id, origin_segment_id,
                            original_slot_date, last_segment_id, last_slot_index,
                            disposition, status, completed_at, snapshot_all_day_date
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, 'active', 'completed', %s, %s
                        )
                        """
                    ).format(sql.Identifier(s)),
                    (
                        occ_id,
                        USER_1,
                        series_id,
                        seg_id,
                        d,
                        seg_id,
                        idx,
                        datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
                        + timedelta(days=idx),
                        d,
                    ),
                )
            # Customized future occurrence at index 15 (Jan 16)
            d_fut = date(2027, 1, 16)
            fut_occ_id = derive_occurrence_identity(seg_id, d_fut)
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {}.occurrence_states (
                        occurrence_id, user_id, series_id, origin_segment_id,
                        original_slot_date, last_segment_id, last_slot_index,
                        disposition, status, override_mask, override_title
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, 15, 'active', 'pending',
                        ARRAY['title'], 'Quarterly Audit'
                    )
                    """
                ).format(sql.Identifier(s)),
                (fut_occ_id, USER_1, series_id, seg_id, d_fut, seg_id),
            )
        harness.conn_a.commit()

        as_of = datetime(2027, 1, 10, 12, 0, tzinfo=timezone.utc)

        # 1. Exact workspace-wide counters:
        #    - Overdue: t_overdue (1) + Jan 7, 8, 9 (3) = 4
        #    - Pending not overdue: t_inbox (1) + Jan 10 active (1) + Jan 11 next (1)
        #      + Jan 16 customized future (1) = 4
        #    - Completed: t_comp (1) + Jan 1..5 (5) = 6
        counters = query_workspace_counters(
            harness.conn_b,
            s,
            user_id=USER_1,
            as_of=as_of,
            display_timezone="UTC",
        )
        assert counters.overdue == 4
        assert counters.pending_not_overdue == 4
        assert counters.completed == 6

        # 2. REC-16: Searching customized future title surfaces fut_occ_id
        search_res = query_tasks_view(
            harness.conn_b,
            s,
            user_id=USER_1,
            as_of=as_of,
            display_timezone="UTC",
            search="quarterly audit",
        )
        assert [a.activity_id for a in search_res.items] == [fut_occ_id]

        # 2b. Explicit category_id, uncategorized_only, and cross-owner isolation
        beta_res = query_tasks_view(
            harness.conn_b,
            s,
            user_id=USER_1,
            as_of=as_of,
            display_timezone="UTC",
            category_id=CAT_BETA,
        )
        assert [a.activity_id for a in beta_res.items] == [t_overdue]

        uncat_res = query_tasks_view(
            harness.conn_b,
            s,
            user_id=USER_1,
            as_of=as_of,
            display_timezone="UTC",
            uncategorized_only=True,
        )
        assert [a.activity_id for a in uncat_res.items] == [t_inbox]

        other_user = _uuid(2)
        other_counters = query_workspace_counters(
            harness.conn_b,
            s,
            user_id=other_user,
            as_of=as_of,
            display_timezone="UTC",
        )
        assert (
            other_counters.overdue,
            other_counters.pending_not_overdue,
            other_counters.completed,
        ) == (0, 0, 0)

        # 3. Category grouping (Alpha -> Beta -> Uncategorized) & missing priority last
        all_pending = query_tasks_view(
            harness.conn_b,
            s,
            user_id=USER_1,
            as_of=as_of,
            display_timezone="UTC",
            status="pending",
            sort_by=WorkspaceSortField.PRIORITY,
            descending=True,
        )
        all_pending_repeat = query_tasks_view(
            harness.conn_b,
            s,
            user_id=USER_1,
            as_of=as_of,
            display_timezone="UTC",
            status="pending",
            sort_by=WorkspaceSortField.PRIORITY,
            descending=True,
        )
        assert [a.activity_id for a in all_pending.items] == [
            a.activity_id for a in all_pending_repeat.items
        ]
        cat_sequence = [a.category_name for a in all_pending.items]
        assert cat_sequence[0] == "Alpha"
        assert "Beta" in cat_sequence
        assert cat_sequence[-1] is None  # Uncategorized strictly last!

        # 4. Paginate 5 completed recurring items with page_size=2 across 3 pages:
        #    Page 1 gets t_comp (standalone) + 2 completed recurring;
        #    Page 2 gets 2 completed recurring; Page 3 gets 1 completed recurring.
        seen_ids: list[UUID] = []
        for page_num, expected_has_next in ((1, True), (2, True), (3, False)):
            pg = query_tasks_view(
                harness.conn_b,
                s,
                user_id=USER_1,
                as_of=as_of,
                display_timezone="UTC",
                status="completed",
                sort_by=WorkspaceSortField.DUE_DATE,
                page=page_num,
                page_size=2,
            )
            assert pg.total_completed_recurring == 5
            assert pg.has_next_page is expected_has_next
            seen_ids.extend(a.activity_id for a in pg.items)

        # Zero duplicates and zero omissions across all 6 completed items!
        assert len(seen_ids) == 6
        assert len(set(seen_ids)) == 6
        assert t_comp in seen_ids


def test_workspace_query_performance_across_fixture_sizes() -> None:
    # Measure real EXPLAIN (ANALYZE, BUFFERS) across small (10), medium (40),
    # and large (120) series fixtures with sparse overrides and completed rows.
    measured = []
    for label, series_count in (
        ("small_10", 10),
        ("medium_40", 40),
        ("large_120", 120),
    ):
        with open_postgres_verification_harness() as harness:
            s = harness.schema_name
            create_workspace_schema_objects(harness.conn_a, s)
            for i in range(series_count):
                ser_id = _uuid(5000 + i)
                seg_id = _uuid(6000 + i)
                _insert_series_and_segment(
                    harness.conn_a,
                    s,
                    series_id=ser_id,
                    seg_id=seg_id,
                    title=f"Series {i}",
                    anchor_date=date(2027, 1, 1),
                    local_start_time=time(9, 0),
                    duration_minutes=30,
                    origin_timezone="UTC",
                )
                _insert_task(
                    harness.conn_a,
                    s,
                    task_id=_uuid(7000 + i),
                    title=f"Standalone {i}",
                    start_at=datetime(2027, 1, 4, 10, 0, tzinfo=timezone.utc)
                    + timedelta(days=i % 14),
                    due_at=datetime(2027, 1, 4, 11, 0, tzinfo=timezone.utc)
                    + timedelta(days=i % 14),
                )
                # 2 sparse states per series (1 completed snapshot, 1 moved override)
                d0 = date(2027, 1, 1)
                d1 = date(2027, 1, 2)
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
                            derive_occurrence_identity(seg_id, d0),
                            USER_1,
                            ser_id,
                            seg_id,
                            d0,
                            seg_id,
                            datetime(2027, 1, 1, 9, 15, tzinfo=timezone.utc),
                            datetime(2027, 1, 1, 9, 0, tzinfo=timezone.utc),
                            datetime(2027, 1, 1, 9, 30, tzinfo=timezone.utc),
                        ),
                    )
                    cur.execute(
                        sql.SQL(
                            """
                            INSERT INTO {}.occurrence_states (
                                occurrence_id, user_id, series_id, origin_segment_id,
                                original_slot_date, last_segment_id, last_slot_index,
                                disposition, status, override_mask,
                                override_start_at, override_due_at
                            ) VALUES (
                                %s, %s, %s, %s, %s, %s, 1, 'active', 'pending',
                                ARRAY['schedule'], %s, %s
                            )
                            """
                        ).format(sql.Identifier(s)),
                        (
                            derive_occurrence_identity(seg_id, d1),
                            USER_1,
                            ser_id,
                            seg_id,
                            d1,
                            seg_id,
                            datetime(2027, 1, 6, 14, 0, tzinfo=timezone.utc),
                            datetime(2027, 1, 6, 15, 0, tzinfo=timezone.utc),
                        ),
                    )
            harness.conn_a.commit()

            with harness.conn_a.cursor() as cur:
                for tbl in ("tasks", "recurrence_segments", "occurrence_states"):
                    cur.execute(
                        sql.SQL("ANALYZE {}.{}").format(
                            sql.Identifier(s), sql.Identifier(tbl)
                        )
                    )
            harness.conn_a.commit()

            metrics = explain_workspace_queries(
                harness.conn_b,
                s,
                fixture_label=label,
                user_id=USER_1,
                window_start_utc=datetime(2027, 1, 4, 0, 0, tzinfo=timezone.utc),
                window_end_utc=datetime(2027, 1, 11, 0, 0, tzinfo=timezone.utc),
                local_start_date=date(2027, 1, 4),
                local_end_date=date(2027, 1, 11),
            )
            measured.append(metrics)
            assert metrics.tasks_query_ms >= 0.0
            assert metrics.states_query_ms >= 0.0
            assert metrics.segments_query_ms >= 0.0
            assert metrics.total_shared_hits + metrics.total_shared_reads > 0

    assert len(measured) == 3
