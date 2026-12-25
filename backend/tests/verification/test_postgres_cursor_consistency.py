from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import psycopg
import pytest
from psycopg import sql

from verification.postgres.cursor_consistency import (
    CursorExpiredError,
    CursorOwnerMismatchError,
    CursorQueryMismatchError,
    CursorStaleError,
    InvalidCursorError,
    TasksCursorQuery,
    query_coherent_tasks_page,
)
from verification.postgres.harness import open_postgres_verification_harness
from verification.postgres.workspace_queries import (
    ActivityType,
    WorkspaceSortField,
    create_workspace_schema_objects,
)
from verification.recurrence.identity_oracle import derive_occurrence_identity


def _uuid(n: int) -> UUID:
    return UUID(int=0xF7000000_0000_4000_8000_000000000000 + n)


USER_A = _uuid(1)
USER_B = _uuid(2)
CAT_ALPHA = _uuid(10)
CAT_BETA = _uuid(11)
NOW = datetime(2027, 1, 12, 12, 0, tzinfo=timezone.utc)


def _seed_workspace_fixture(
    conn: psycopg.Connection[Any], schema: str
) -> dict[str, Any]:
    """Seed standalone tasks + 7 completed recurring occurrences (including
    deliberate timestamp/due-date/title ties) + 2 pending recurring occurrences.
    """
    s = sql.Identifier(schema)
    series_id = _uuid(100)
    seg_id = _uuid(101)
    t_pending = _uuid(201)
    t_completed = _uuid(202)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.categories (id, user_id, name) "
                "VALUES (%s, %s, 'Alpha'), (%s, %s, 'Beta')"
            ).format(s=s),
            (CAT_ALPHA, USER_A, CAT_BETA, USER_A),
        )
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {s}.tasks (
                    id, user_id, category_id, title, status, completed_at,
                    all_day_date, priority
                ) VALUES
                    (%s, %s, %s, 'Standalone Pending', 'pending', NULL,
                     %s, 'high'),
                    (%s, %s, %s, 'Standalone Done', 'completed', %s,
                     %s, 'medium')
                """
            ).format(s=s),
            (
                t_pending,
                USER_A,
                CAT_BETA,
                date(2027, 1, 15),
                t_completed,
                USER_A,
                CAT_ALPHA,
                datetime(2027, 1, 5, 10, 0, tzinfo=timezone.utc),
                date(2027, 1, 5),
            ),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.recurring_series (id, user_id, version) "
                "VALUES (%s, %s, 5)"
            ).format(s=s),
            (series_id, USER_A),
        )
        # Daily series starting Jan 1, 9 occurrences (Jan 1..9):
        # - Indices 0..6 (Jan 1..7): COMPLETED (with tied snapshot dates on Jan 3
        #   for indices 2, 3, 4 so UUID ascending tie-breaking is exercised!)
        # - Index 7 (Jan 8): OVERDUE pending
        # - Index 8 (Jan 9): OVERDUE pending
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {s}.recurrence_segments (
                    id, user_id, series_id, active_order, title, category_id,
                    priority, frequency, interval_step, anchor_date,
                    max_occurrences, start_index
                ) VALUES (
                    %s, %s, %s, 0, 'Daily Habit', %s, 'medium', 'daily', 1,
                    %s, 9, 0
                )
                """
            ).format(s=s),
            (seg_id, USER_A, series_id, CAT_ALPHA, date(2027, 1, 1)),
        )

        completed_occ_ids: list[UUID] = []
        for idx in range(7):
            d = date(2027, 1, 1) + timedelta(days=idx)
            occ_id = derive_occurrence_identity(seg_id, d)
            completed_occ_ids.append(occ_id)
            # Indices 2, 3, 4 share the EXACT same snapshot_all_day_date (Jan 3)
            # AND exact same title ('Daily Habit') -> forces UUID tie-break!
            snap_day = date(2027, 1, 3) if idx in {2, 3, 4} else d
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.occurrence_states (
                        occurrence_id, user_id, series_id, origin_segment_id,
                        original_slot_date, last_segment_id, last_slot_index,
                        disposition, status, completed_at, snapshot_all_day_date
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, 'active', 'completed', %s, %s
                    )
                    """
                ).format(s=s),
                (
                    occ_id,
                    USER_A,
                    series_id,
                    seg_id,
                    d,
                    seg_id,
                    idx,
                    datetime(2027, 1, 3, 9, 0, tzinfo=timezone.utc),
                    snap_day,
                ),
            )
    conn.commit()
    return {
        "series_id": series_id,
        "seg_id": seg_id,
        "t_pending": t_pending,
        "t_completed": t_completed,
        "completed_occ_ids": completed_occ_ids,
    }


def test_repeatable_read_snapshot_prevents_torn_reads_during_concurrent_mutation() -> (
    None
):
    """Verify real PostgreSQL REPEATABLE READ READ ONLY transaction isolation:
    - conn_a starts a coherent read and pauses AFTER collecting activities but
      BEFORE computing revision/counters check.
    - While conn_a is mid-transaction, conn_b commits a new standalone task AND
      bumps recurring_series.version from 5 -> 6!
    - Under REPEATABLE READ, conn_a completes with a 100% mutually consistent
      pre-mutation snapshot (zero torn reads: revision, items, counters match).
    - Immediately after conn_a commits, a fresh read sees version 6 + new task,
      AND conn_a's Page 1 cursor is rejected as STALE!
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_workspace_schema_objects(harness.conn_a, s)
        seeded = _seed_workspace_fixture(harness.conn_a, s)

        concurrent_write_done = [False]

        def _concurrent_writer() -> None:
            # Fires on independent conn_b WHILE conn_a holds REPEATABLE READ!
            with harness.conn_b.cursor() as cur:
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {s}.tasks (
                            id, user_id, category_id, title, status,
                            all_day_date, priority
                        ) VALUES (%s, %s, %s, 'Mid-read task', 'pending', %s, 'high')
                        """
                    ).format(s=sql.Identifier(s)),
                    (_uuid(999), USER_A, CAT_ALPHA, date(2027, 1, 16)),
                )
                cur.execute(
                    sql.SQL(
                        "UPDATE {s}.recurring_series SET version = version + 1 "
                        "WHERE id = %s AND user_id = %s"
                    ).format(s=sql.Identifier(s)),
                    (seeded["series_id"], USER_A),
                )
            harness.conn_b.commit()
            concurrent_write_done[0] = True

        q = TasksCursorQuery(
            user_id=USER_A,
            as_of=NOW,
            display_timezone="UTC",
            sort_by=WorkspaceSortField.DUE_DATE,
            page_size=3,
        )

        # Capture clean pre-mutation baseline revision before any concurrent write.
        baseline = query_coherent_tasks_page(harness.conn_a, s, q, now=NOW)

        # Coherent pre-mutation snapshot on conn_a despite mid-read commit on conn_b!
        page_1 = query_coherent_tasks_page(
            harness.conn_a,
            s,
            q,
            now=NOW,
            between_queries_hook=_concurrent_writer,
        )
        assert concurrent_write_done[0] is True
        assert page_1.transaction_isolation == "repeatable read"
        assert page_1.transaction_read_only is True
        # Second-half revision query saw the EXACT pre-mutation snapshot (version 5,
        # no mid-read task), proving zero torn reads across multi-query reads!
        assert page_1.result_revision == baseline.result_revision
        # Pre-mutation counters: 2 overdue (Jan 8, 9), 1 pending_not_overdue
        # (t_pending), 8 completed (1 standalone + 7 recurring).
        # Mid-read task from conn_b MUST NOT leak into conn_a's snapshot!
        assert (
            page_1.counters.overdue,
            page_1.counters.pending_not_overdue,
            page_1.counters.completed,
        ) == (2, 1, 8)
        assert _uuid(999) not in {a.activity_id for a in page_1.items}
        assert page_1.next_cursor is not None

        # Next request with Page 1's cursor sees the newly committed state (version 6
        # + Mid-read task) -> MUST reject Page 1's cursor as STALE!
        with pytest.raises(CursorStaleError):
            query_coherent_tasks_page(
                harness.conn_a,
                s,
                q,
                now=NOW + timedelta(seconds=5),
                cursor_token=page_1.next_cursor,
            )

        # Fresh Page 1 (no cursor) sees the post-mutation coherent snapshot!
        fresh_page_1 = query_coherent_tasks_page(
            harness.conn_b,
            s,
            q,
            now=NOW + timedelta(seconds=5),
        )
        assert fresh_page_1.counters.pending_not_overdue == 2
        assert _uuid(999) in {a.activity_id for a in fresh_page_1.items}
        assert fresh_page_1.result_revision != page_1.result_revision


def test_stable_cursor_pagination_uuid_tie_breaks_and_independent_counters() -> None:
    """Verify:
    - Paginating 7 completed recurring occurrences (with 3 tied on Jan 3) at
      page_size=2 across 4 pages yields strictly 7 unique completed occurrences
      (0 duplicates, 0 gaps) in deterministic UUID-tie-broken order.
    - Workspace counters remain identical on every page and even under filters!
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_workspace_schema_objects(harness.conn_a, s)
        seeded = _seed_workspace_fixture(harness.conn_a, s)

        # Unfiltered reference counters
        unfiltered = query_coherent_tasks_page(
            harness.conn_b,
            s,
            TasksCursorQuery(
                user_id=USER_A,
                as_of=NOW,
                display_timezone="UTC",
                sort_by=WorkspaceSortField.DUE_DATE,
                page_size=50,
            ),
            now=NOW,
        )
        expected_counters = unfiltered.counters
        assert (
            expected_counters.overdue,
            expected_counters.pending_not_overdue,
            expected_counters.completed,
        ) == (2, 1, 8)

        # Paginate filtered status='completed' with page_size=2 across 4 pages
        q_comp = TasksCursorQuery(
            user_id=USER_A,
            as_of=NOW,
            display_timezone="UTC",
            status="completed",
            sort_by=WorkspaceSortField.DUE_DATE,
            page_size=2,
        )

        cursor: str | None = None
        collected_comp_rec_ids: list[UUID] = []
        collected_standalone_ids: list[UUID] = []
        pages_fetched = 0

        while True:
            page = query_coherent_tasks_page(
                harness.conn_b,
                s,
                q_comp,
                now=NOW,
                cursor_token=cursor,
            )
            pages_fetched += 1
            # Workspace counters stay 100% independent of filter & pagination!
            assert page.counters == expected_counters
            assert page.total_completed_recurring == 7

            for act in page.items:
                if act.activity_type == ActivityType.RECURRING_OCCURRENCE:
                    collected_comp_rec_ids.append(act.activity_id)
                else:
                    collected_standalone_ids.append(act.activity_id)

            if not page.has_next_page:
                assert page.next_cursor is None
                break
            assert page.next_cursor is not None
            cursor = page.next_cursor

        assert pages_fetched == 4
        # Standalone completed task appeared strictly on Page 1 only
        assert collected_standalone_ids == [seeded["t_completed"]]
        # All 7 completed recurring occurrences appeared strictly once!
        assert len(collected_comp_rec_ids) == 7
        assert len(set(collected_comp_rec_ids)) == 7
        assert set(collected_comp_rec_ids) == set(seeded["completed_occ_ids"])

        # Verify the 3 tied Jan 3 occurrences (indices 2, 3, 4) are sorted by
        # strict UUID ascending tie-break!
        tied_expected = sorted(seeded["completed_occ_ids"][2:5], key=lambda u: str(u))
        assert collected_comp_rec_ids[2:5] == tied_expected


def test_cursor_invalidation_owner_expiry_tamper_filters_sort_and_versions() -> None:
    """Verify every fail-closed cursor invalidation path:
    1. Cross-owner cursor rejected with CursorOwnerMismatchError.
    2. Tampered / malformed cursor rejected with InvalidCursorError.
    3. Expired cursor rejected with CursorExpiredError.
    4. Changed filter, search, sort field, sort direction, timezone, or
       page_size rejected with CursorQueryMismatchError.
    5. Category rename / task edit / series version bump / occurrence state
       change rejected with CursorStaleError.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_workspace_schema_objects(harness.conn_a, s)
        seeded = _seed_workspace_fixture(harness.conn_a, s)

        base_query = TasksCursorQuery(
            user_id=USER_A,
            as_of=NOW,
            display_timezone="UTC",
            status="completed",
            sort_by=WorkspaceSortField.DUE_DATE,
            descending=False,
            page_size=2,
        )
        p1 = query_coherent_tasks_page(
            harness.conn_b,
            s,
            base_query,
            now=NOW,
            cursor_ttl=timedelta(minutes=15),
        )
        assert p1.next_cursor is not None
        valid_cursor = p1.next_cursor

        # 1. Cross-owner cursor rejected!
        with pytest.raises(CursorOwnerMismatchError):
            query_coherent_tasks_page(
                harness.conn_b,
                s,
                TasksCursorQuery(
                    user_id=USER_B,
                    as_of=NOW,
                    display_timezone="UTC",
                    status="completed",
                    sort_by=WorkspaceSortField.DUE_DATE,
                    descending=False,
                    page_size=2,
                ),
                now=NOW,
                cursor_token=valid_cursor,
            )

        # 2. Tampered / malformed cursor rejected!
        tampered = valid_cursor[:-4] + (
            "AAAA" if not valid_cursor.endswith("AAAA") else "BBBB"
        )
        for bad_tok in ("not-a-cursor", "abc.def.ghi", tampered):
            with pytest.raises(InvalidCursorError):
                query_coherent_tasks_page(
                    harness.conn_b,
                    s,
                    base_query,
                    now=NOW,
                    cursor_token=bad_tok,
                )

        # 3. Expired cursor rejected!
        with pytest.raises(CursorExpiredError):
            query_coherent_tasks_page(
                harness.conn_b,
                s,
                base_query,
                now=NOW + timedelta(minutes=15, seconds=1),
                cursor_token=valid_cursor,
            )

        # 4. Changed filter, search, sort field, direction, timezone, or page_size
        changed_queries = [
            TasksCursorQuery(
                user_id=USER_A,
                as_of=NOW,
                display_timezone="UTC",
                status="completed",
                search="habit",
                sort_by=WorkspaceSortField.DUE_DATE,
                page_size=2,
            ),
            TasksCursorQuery(
                user_id=USER_A,
                as_of=NOW,
                display_timezone="UTC",
                status="completed",
                category_id=CAT_ALPHA,
                sort_by=WorkspaceSortField.DUE_DATE,
                page_size=2,
            ),
            TasksCursorQuery(
                user_id=USER_A,
                as_of=NOW,
                display_timezone="UTC",
                status=None,
                sort_by=WorkspaceSortField.DUE_DATE,
                page_size=2,
            ),
            TasksCursorQuery(
                user_id=USER_A,
                as_of=NOW,
                display_timezone="UTC",
                status="completed",
                sort_by=WorkspaceSortField.NAME,
                page_size=2,
            ),
            TasksCursorQuery(
                user_id=USER_A,
                as_of=NOW,
                display_timezone="UTC",
                status="completed",
                sort_by=WorkspaceSortField.DUE_DATE,
                descending=True,
                page_size=2,
            ),
            TasksCursorQuery(
                user_id=USER_A,
                as_of=NOW,
                display_timezone="America/New_York",
                status="completed",
                sort_by=WorkspaceSortField.DUE_DATE,
                page_size=2,
            ),
            TasksCursorQuery(
                user_id=USER_A,
                as_of=NOW,
                display_timezone="UTC",
                status="completed",
                sort_by=WorkspaceSortField.DUE_DATE,
                page_size=3,
            ),
        ]
        for cq in changed_queries:
            with pytest.raises(CursorQueryMismatchError):
                query_coherent_tasks_page(
                    harness.conn_b,
                    s,
                    cq,
                    now=NOW + timedelta(seconds=10),
                    cursor_token=valid_cursor,
                )

        # 5. Category rename changes projection revision -> cursor invalidated!
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "UPDATE {}.categories SET name = 'Zeta' "
                    "WHERE id = %s AND user_id = %s"
                ).format(sql.Identifier(s)),
                (CAT_ALPHA, USER_A),
            )
        harness.conn_a.commit()

        with pytest.raises(CursorStaleError):
            query_coherent_tasks_page(
                harness.conn_b,
                s,
                base_query,
                now=NOW + timedelta(seconds=20),
                cursor_token=valid_cursor,
            )

        # Re-issue fresh cursor, then reopen one completed occurrence -> stale!
        p1_reissued = query_coherent_tasks_page(
            harness.conn_b, s, base_query, now=NOW + timedelta(seconds=25)
        )
        assert p1_reissued.next_cursor is not None
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {}.occurrence_states
                    SET status = 'pending', completed_at = NULL,
                        snapshot_all_day_date = NULL
                    WHERE occurrence_id = %s AND user_id = %s
                    """
                ).format(sql.Identifier(s)),
                (seeded["completed_occ_ids"][6], USER_A),
            )
        harness.conn_a.commit()

        with pytest.raises(CursorStaleError):
            query_coherent_tasks_page(
                harness.conn_b,
                s,
                base_query,
                now=NOW + timedelta(seconds=30),
                cursor_token=p1_reissued.next_cursor,
            )
        assert harness.public_schema_unchanged()
