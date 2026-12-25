"""Integrated PostgreSQL candidate persistence & lock-order tests (PF-02 / #151)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from threading import Event
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import sql

from verification.postgres.harness import open_postgres_verification_harness
from verification.postgres.integrated_persistence import (
    APPROVED_PRODUCT_DECISIONS,
    PROPOSED_SCHEMA_RECONCILIATIONS,
    UNIFIED_CANDIDATE_TABLES,
    CategoryNotFoundError,
    IdempotencyKeyReusedError,
    IdempotencyValidationError,
    InjectedIntegratedFailureError,
    RateLimitExceededError,
    SeriesStoppedError,
    SessionAuthorizationError,
    authenticated_assign_occurrence_category,
    authenticated_attempt_extend_series_pd01,
    authenticated_create_task_with_reminder,
    authenticated_delete_category_pd02,
    authenticated_stop_series_pd01,
    count_user_rows_across_schema,
    create_category_integrated,
    destroy_account_integrated,
    issue_native_session_integrated,
    list_schema_tables,
    open_integrated_persistence_environment,
    register_account,
    reserve_auth_rate_limit_rank0,
    revoke_all_sessions_integrated,
    run_clearsessions_expired_purge,
    seed_series_with_completed_occurrence_and_reminder,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0xF2000000_0000_4000_8000_000000000000 + n)


USER_1 = _uuid(1)
USER_2 = _uuid(2)
CAT_1 = _uuid(10)
CAT_2 = _uuid(11)
TASK_1 = _uuid(20)
TASK_2 = _uuid(21)
SERIES_1 = _uuid(30)
SEG_1 = _uuid(31)
SEG_1B = _uuid(32)
OCC_1 = _uuid(33)
SERIES_NEW = _uuid(40)
SEG_NEW = _uuid(41)

T0 = datetime(2027, 1, 10, 9, 0, tzinfo=timezone.utc)


def test_unified_schema_inventory_and_negative_sql_constraints(
    django_db_blocker,
) -> None:
    """PF-02 Test 1: Verify single 17-table candidate schema & native PG constraints."""
    assert set(APPROVED_PRODUCT_DECISIONS) == {"PD-01", "PD-02"}
    assert "explicit_anchor_representation" in PROPOSED_SCHEMA_RECONCILIATIONS

    with (
        django_db_blocker.unblock(),
        open_postgres_verification_harness() as harness,
        open_integrated_persistence_environment(harness) as s,
    ):
        tables = list_schema_tables(harness.conn_a, s)
        assert set(tables) == set(UNIFIED_CANDIDATE_TABLES)
        assert len(tables) == 17
        assert harness.public_schema_unchanged()

        register_account(
            harness.conn_a,
            s,
            user_id=USER_1,
            email="Owner@Example.com",
            raw_password="StrongPassword!123",
            now=T0,
        )
        register_account(
            harness.conn_a,
            s,
            user_id=USER_2,
            email="peer@example.com",
            raw_password="PeerPassword!123",
            now=T0,
        )
        sess1 = issue_native_session_integrated(
            s, user_id=USER_1, raw_password="StrongPassword!123", now=T0
        )
        sess2 = issue_native_session_integrated(
            s, user_id=USER_2, raw_password="PeerPassword!123", now=T0
        )
        create_category_integrated(
            harness.conn_a,
            s,
            session_key=sess1.session_key,
            category_id=CAT_1,
            name="Work",
            now=T0,
        )
        create_category_integrated(
            harness.conn_a,
            s,
            session_key=sess2.session_key,
            category_id=CAT_2,
            name="Work",  # Same name allowed across distinct accounts!
            now=T0,
        )

        si = sql.Identifier(s)

        def _expect_pg_error(stmt: sql.Composed, params: tuple[object, ...]) -> None:
            with pytest.raises(psycopg.Error), harness.conn_a.cursor() as cur:
                cur.execute(stmt, params)
            harness.conn_a.rollback()

        # 1. Reserved category name & case-insensitive duplicate rejected
        _expect_pg_error(
            sql.SQL(
                "INSERT INTO {s}.categories "
                "(id, user_id, name, version, created_at, updated_at) "
                "VALUES (%s, %s, 'Uncategorized', 1, %s, %s)"
            ).format(s=si),
            (uuid4(), USER_1, T0, T0),
        )
        _expect_pg_error(
            sql.SQL(
                "INSERT INTO {s}.categories "
                "(id, user_id, name, version, created_at, updated_at) "
                "VALUES (%s, %s, 'work', 1, %s, %s)"
            ).format(s=si),
            (uuid4(), USER_1, T0, T0),
        )

        # 2. Cross-owner category FK & invalid task schedule constraints
        _expect_pg_error(
            sql.SQL(
                "INSERT INTO {s}.tasks (id, user_id, category_id, title, status) "
                "VALUES (%s, %s, %s, 'Cross owner', 'pending')"
            ).format(s=si),
            (uuid4(), USER_1, CAT_2),
        )
        _expect_pg_error(
            sql.SQL(
                "INSERT INTO {s}.tasks (id, user_id, title, status, start_at, due_at) "
                "VALUES (%s, %s, 'Too long', 'pending', %s, %s)"
            ).format(s=si),
            (uuid4(), USER_1, T0, T0 + timedelta(hours=24)),
        )
        _expect_pg_error(
            sql.SQL(
                "INSERT INTO {s}.tasks (id, user_id, title, status) "
                "VALUES (%s, %s, 'Missing ts', 'completed')"
            ).format(s=si),
            (uuid4(), USER_1),
        )

        # 3. ISO weekdays 1..7 & 3-way end_type constraints
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "INSERT INTO {s}.recurring_series (id, user_id, version) "
                    "VALUES (%s, %s, 1)"
                ).format(s=si),
                (SERIES_1, USER_1),
            )
        harness.conn_a.commit()

        # Invalid weekday 0 (Python encoding rejected; ISO 1..7 required!)
        _expect_pg_error(
            sql.SQL(
                "INSERT INTO {s}.recurrence_segments ("
                "id, user_id, series_id, active_order, title, frequency, interval_step,"
                "anchor_date, first_occurrence_date, weekdays, end_type, start_index"
                ") VALUES (%s, %s, %s, 0, 'Bad', 'weekly', 1, %s, %s, "
                "ARRAY[0, 2, 4], 'never', 0)"
            ).format(s=si),
            (uuid4(), USER_1, SERIES_1, date(2027, 1, 4), date(2027, 1, 4)),
        )
        # Unsorted or duplicate ISO weekdays rejected
        _expect_pg_error(
            sql.SQL(
                "INSERT INTO {s}.recurrence_segments ("
                "id, user_id, series_id, active_order, title, frequency, interval_step,"
                "anchor_date, first_occurrence_date, weekdays, end_type, start_index"
                ") VALUES (%s, %s, %s, 0, 'Bad', 'weekly', 1, %s, %s, "
                "ARRAY[3, 1], 'never', 0)"
            ).format(s=si),
            (uuid4(), USER_1, SERIES_1, date(2027, 1, 4), date(2027, 1, 4)),
        )
        # end_type = 'date' with end_date < first_occurrence_date rejected
        _expect_pg_error(
            sql.SQL(
                "INSERT INTO {s}.recurrence_segments ("
                "id, user_id, series_id, active_order, title, frequency, interval_step,"
                "anchor_date, first_occurrence_date, weekdays, end_type, "
                "end_date, start_index"
                ") VALUES (%s, %s, %s, 0, 'Bad', 'daily', 1, "
                "%s, %s, NULL, 'date', %s, 0)"
            ).format(s=si),
            (
                uuid4(),
                USER_1,
                SERIES_1,
                date(2027, 1, 4),
                date(2027, 1, 4),
                date(2027, 1, 3),
            ),
        )
        # end_type = 'count' with end_count = 1000 rejected
        _expect_pg_error(
            sql.SQL(
                "INSERT INTO {s}.recurrence_segments ("
                "id, user_id, series_id, active_order, title, frequency, interval_step,"
                "anchor_date, first_occurrence_date, weekdays, end_type, "
                "end_count, start_index"
                ") VALUES (%s, %s, %s, 0, 'Bad', 'daily', 1, "
                "%s, %s, NULL, 'count', 1000, 0)"
            ).format(s=si),
            (uuid4(), USER_1, SERIES_1, date(2027, 1, 4), date(2027, 1, 4)),
        )

        # 4. Full reminders dual-XOR + same-owner FK + ON DELETE RESTRICT category
        created = authenticated_create_task_with_reminder(
            harness.conn_a,
            s,
            session_key=sess1.session_key,
            idempotency_key="valid-key-1",
            title="Timed Task",
            category_id=CAT_1,
            start_at=T0 + timedelta(hours=1),
            due_at=T0 + timedelta(hours=2),
            all_day_date=None,
            reminder_offset_minutes=15,
            reminder_local_time=None,
            now=T0,
            task_id=TASK_1,
        )
        assert created.task_id == TASK_1
        assert created.reminder_id is not None

        # Raw DELETE on referenced category blocked by ON DELETE RESTRICT!
        _expect_pg_error(
            sql.SQL("DELETE FROM {s}.categories WHERE id = %s").format(s=si),
            (CAT_1,),
        )
        # Reminder with 0 owners rejected
        _expect_pg_error(
            sql.SQL(
                "INSERT INTO {s}.reminders (id, user_id, offset_minutes) "
                "VALUES (%s, %s, 15)"
            ).format(s=si),
            (uuid4(), USER_1),
        )
        # Reminder with invalid offset 45 rejected
        _expect_pg_error(
            sql.SQL(
                "INSERT INTO {s}.reminders (id, user_id, task_id, offset_minutes) "
                "VALUES (%s, %s, %s, 45)"
            ).format(s=si),
            (uuid4(), USER_1, TASK_1),
        )
        # Reminder with BOTH offset_minutes and local_reminder_time rejected
        _expect_pg_error(
            sql.SQL(
                "INSERT INTO {s}.reminders "
                "(id, user_id, task_id, offset_minutes, local_reminder_time) "
                "VALUES (%s, %s, %s, 15, TIME '09:00')"
            ).format(s=si),
            (uuid4(), USER_1, TASK_1),
        )
        # Cross-owner reminder FK rejected (USER_2 targeting USER_1's task)
        _expect_pg_error(
            sql.SQL(
                "INSERT INTO {s}.reminders (id, user_id, task_id, offset_minutes) "
                "VALUES (%s, %s, %s, 15)"
            ).format(s=si),
            (uuid4(), USER_2, TASK_1),
        )

        # 5. Idempotency-Key strictly 1..128 chars (OpenAPI contract)
        with pytest.raises(IdempotencyValidationError):
            authenticated_create_task_with_reminder(
                harness.conn_a,
                s,
                session_key=sess1.session_key,
                idempotency_key="x" * 129,
                title="Oversized key",
                category_id=None,
                start_at=None,
                due_at=None,
                all_day_date=None,
                reminder_offset_minutes=None,
                reminder_local_time=None,
                now=T0,
            )

        # 6. Rank 0 rate limit returns RATE_LIMIT_EXCEEDED & is NOT held into Ranks 1-6
        assert (
            reserve_auth_rate_limit_rank0(
                harness.conn_a,
                s,
                operation="login",
                scope_kind="email_digest",
                scope_key="owner@example.com",
                limit=2,
                now=T0,
                user_id=USER_1,
            )
            == 1
        )
        assert (
            reserve_auth_rate_limit_rank0(
                harness.conn_a,
                s,
                operation="login",
                scope_kind="email_digest",
                scope_key="owner@example.com",
                limit=2,
                now=T0,
                user_id=USER_1,
            )
            == 2
        )
        with pytest.raises(RateLimitExceededError) as rl_exc:
            reserve_auth_rate_limit_rank0(
                harness.conn_a,
                s,
                operation="login",
                scope_kind="email_digest",
                scope_key="owner@example.com",
                limit=2,
                now=T0,
                user_id=USER_1,
            )
        assert rl_exc.value.code == "RATE_LIMIT_EXCEEDED"


def test_composed_rank0_to_rank6_idempotency_replay_race_and_rollback(
    django_db_blocker,
) -> None:
    """PF-02 Test 2: Dual-connection Rank 1-6 idempotency race, mismatch & rollback."""
    with (
        django_db_blocker.unblock(),
        open_postgres_verification_harness() as harness,
        open_integrated_persistence_environment(harness) as s,
    ):
        register_account(
            harness.conn_a,
            s,
            user_id=USER_1,
            email="alice@example.com",
            raw_password="AlicePassword!123",
            now=T0,
        )
        # Rank 0 commits & releases BEFORE Rank 1-6 login & mutation!
        reserve_auth_rate_limit_rank0(
            harness.conn_a,
            s,
            operation="login",
            scope_kind="email_digest",
            scope_key="alice@example.com",
            limit=5,
            now=T0,
            user_id=USER_1,
        )
        sess = issue_native_session_integrated(
            s, user_id=USER_1, raw_password="AlicePassword!123", now=T0
        )
        create_category_integrated(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            category_id=CAT_1,
            name="Deep Work",
            now=T0,
        )

        # 1. Pre-commit failure after Rank 6 dependent writes rolls back EVERY table
        with pytest.raises(InjectedIntegratedFailureError):
            authenticated_create_task_with_reminder(
                harness.conn_a,
                s,
                session_key=sess.session_key,
                idempotency_key="retryable-key-1",
                title="Atomic Task",
                category_id=CAT_1,
                start_at=T0 + timedelta(hours=1),
                due_at=T0 + timedelta(hours=2),
                all_day_date=None,
                reminder_offset_minutes=30,
                reminder_local_time=None,
                now=T0,
                task_id=TASK_1,
                fail_before_commit=True,
            )
        counts_after_rb = count_user_rows_across_schema(
            harness.conn_b, s, user_id=USER_1
        )
        assert counts_after_rb["tasks"] == 0
        assert counts_after_rb["reminders"] == 0
        assert counts_after_rb["idempotency_ledger"] == 0

        # 2. Concurrent dual-connection race with same Idempotency-Key after rollback!
        rank3_held = Event()
        release_rank3 = Event()

        def _hold_rank3() -> None:
            rank3_held.set()
            assert release_rank3.wait(timeout=3.0)

        pid_b = harness.backend_pid(harness.conn_b)
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_a = pool.submit(
                authenticated_create_task_with_reminder,
                harness.conn_a,
                s,
                session_key=sess.session_key,
                idempotency_key="retryable-key-1",
                title="Atomic Task",
                category_id=CAT_1,
                start_at=T0 + timedelta(hours=1),
                due_at=T0 + timedelta(hours=2),
                all_day_date=None,
                reminder_offset_minutes=30,
                reminder_local_time=None,
                now=T0,
                task_id=TASK_1,
                after_rank3_hook=_hold_rank3,
            )
            assert rank3_held.wait(timeout=3.0)

            fut_b = pool.submit(
                authenticated_create_task_with_reminder,
                harness.conn_b,
                s,
                session_key=sess.session_key,
                idempotency_key="retryable-key-1",
                title="Atomic Task",
                category_id=CAT_1,
                start_at=T0 + timedelta(hours=1),
                due_at=T0 + timedelta(hours=2),
                all_day_date=None,
                reminder_offset_minutes=30,
                reminder_local_time=None,
                now=T0,
                task_id=TASK_2,
            )
            # conn_b genuinely waits on the unique-index insertion of conn_a!
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)
            release_rank3.set()
            res_a = fut_a.result(timeout=3.0)
            res_b = fut_b.result(timeout=3.0)

        assert res_a.replayed is False
        assert res_b.replayed is True
        assert res_b.task_id == res_a.task_id == TASK_1
        assert res_b.reminder_id == res_a.reminder_id

        # 3. Same key with DIFFERENT payload rejects with IDEMPOTENCY_KEY_REUSED
        with pytest.raises(IdempotencyKeyReusedError) as reuse_exc:
            authenticated_create_task_with_reminder(
                harness.conn_b,
                s,
                session_key=sess.session_key,
                idempotency_key="retryable-key-1",
                title="Mutated Title",
                category_id=CAT_1,
                start_at=T0 + timedelta(hours=1),
                due_at=T0 + timedelta(hours=2),
                all_day_date=None,
                reminder_offset_minutes=30,
                reminder_local_time=None,
                now=T0,
            )
        assert reuse_exc.value.code == "IDEMPOTENCY_KEY_REUSED"

        counts = count_user_rows_across_schema(harness.conn_b, s, user_id=USER_1)
        assert counts["tasks"] == 1
        assert counts["reminders"] == 1
        assert counts["idempotency_ledger"] == 1


def test_category_deletion_race_pd02_and_stop_extension_policy_pd01(
    django_db_blocker,
) -> None:
    """PF-02 Test 3: Category delete race (PD-02 A) & stop policy (PD-01 A)."""
    with (
        django_db_blocker.unblock(),
        open_postgres_verification_harness() as harness,
        open_integrated_persistence_environment(harness) as s,
    ):
        register_account(
            harness.conn_a,
            s,
            user_id=USER_1,
            email="pd@example.com",
            raw_password="PdPassword!123",
            now=T0,
        )
        sess = issue_native_session_integrated(
            s, user_id=USER_1, raw_password="PdPassword!123", now=T0
        )
        create_category_integrated(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            category_id=CAT_1,
            name="Health",
            now=T0,
        )
        # Seed a completed standalone task AND a completed recurring occurrence in CAT_1
        si = sql.Identifier(s)
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.tasks (
                        id, user_id, category_id, title, status,
                        all_day_date, completed_at, version
                    ) VALUES (
                        %s, %s, %s, 'Completed Standalone', 'completed', %s, %s, 1
                    )
                    """
                ).format(s=si),
                (TASK_1, USER_1, CAT_1, date(2027, 1, 10), T0),
            )
        harness.conn_a.commit()

        seed_series_with_completed_occurrence_and_reminder(
            harness.conn_a,
            s,
            user_id=USER_1,
            series_id=SERIES_1,
            segment_id=SEG_1,
            occurrence_id=OCC_1,
            category_id=CAT_1,
            anchor_date=date(2027, 1, 4),
            completed_at=T0,
            snapshot_start_at=datetime(2027, 1, 4, 9, 0, tzinfo=timezone.utc),
            snapshot_due_at=datetime(2027, 1, 4, 10, 0, tzinfo=timezone.utc),
        )

        # 1. Real dual-connection race: conn_a deletes CAT_1 (Rank 4 FOR UPDATE),
        #    conn_b tries to assign CAT_1 to OCC_1 (Rank 4 FOR SHARE) -> blocks,
        #    then sees CategoryNotFoundError!
        del_lock_held = Event()
        release_del_lock = Event()

        def _hold_cat_delete() -> None:
            del_lock_held.set()
            assert release_del_lock.wait(timeout=3.0)

        pid_b = harness.backend_pid(harness.conn_b)
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_del = pool.submit(
                authenticated_delete_category_pd02,
                harness.conn_a,
                s,
                session_key=sess.session_key,
                category_id=CAT_1,
                now=T0,
                after_rank4_hook=_hold_cat_delete,
            )
            assert del_lock_held.wait(timeout=3.0)

            fut_assign = pool.submit(
                authenticated_assign_occurrence_category,
                harness.conn_b,
                s,
                session_key=sess.session_key,
                series_id=SERIES_1,
                occurrence_id=OCC_1,
                category_id=CAT_1,
                expected_series_version=1,
                now=T0,
            )
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)
            release_del_lock.set()

            del_out = fut_del.result(timeout=3.0)
            with pytest.raises(CategoryNotFoundError):
                fut_assign.result(timeout=3.0)

        # Verify PD-02 Option A: completed task & occurrence become Uncategorized
        assert del_out.cleared_task_ids == (TASK_1,)
        assert del_out.cleared_segment_ids == (SEG_1,)
        assert del_out.cleared_occurrence_ids == (OCC_1,)

        with harness.conn_b.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT status, category_id, version FROM {s}.tasks WHERE id = %s"
                ).format(s=si),
                (TASK_1,),
            )
            assert cur.fetchone() == ("completed", None, 2)

            cur.execute(
                sql.SQL(
                    "SELECT status, override_category_id, override_mask "
                    "FROM {s}.occurrence_states WHERE occurrence_id = %s"
                ).format(s=si),
                (OCC_1,),
            )
            occ_row = cur.fetchone()
            assert occ_row == ("completed", None, ["category"])
        harness.conn_b.commit()

        # 2. Verify PD-01 Option A: Stop repeating prevents resuming/extending;
        #    creating a brand new series succeeds independently!
        v_stopped = authenticated_stop_series_pd01(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            series_id=SERIES_1,
            stop_after_index=0,
            now=T0 + timedelta(minutes=5),
        )
        assert v_stopped == 3  # 1 -> 2 (cat delete) -> 3 (stop)

        with pytest.raises(SeriesStoppedError) as stop_exc:
            authenticated_attempt_extend_series_pd01(
                harness.conn_b,
                s,
                session_key=sess.session_key,
                series_id=SERIES_1,
                new_end_count=12,
                now=T0 + timedelta(minutes=10),
            )
        assert stop_exc.value.code == "SERIES_STOPPED"

        # Series version stayed 3 and stopped flag remained TRUE
        with harness.conn_b.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT version, is_stopped FROM {s}.recurring_series WHERE id = %s"
                ).format(s=si),
                (SERIES_1,),
            )
            assert cur.fetchone() == (3, True)
        harness.conn_b.commit()

        # Creating a brand-new series succeeds cleanly per PD-01 Option A
        seed_series_with_completed_occurrence_and_reminder(
            harness.conn_a,
            s,
            user_id=USER_1,
            series_id=SERIES_NEW,
            segment_id=SEG_NEW,
            occurrence_id=_uuid(42),
            category_id=None,
            anchor_date=date(2027, 1, 11),
            completed_at=T0 + timedelta(hours=1),
            snapshot_start_at=datetime(2027, 1, 11, 9, 0, tzinfo=timezone.utc),
            snapshot_due_at=datetime(2027, 1, 11, 10, 0, tzinfo=timezone.utc),
        )
        v_ext = authenticated_attempt_extend_series_pd01(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            series_id=SERIES_NEW,
            new_end_count=10,
            now=T0 + timedelta(hours=2),
        )
        assert v_ext == 2


def test_account_revocation_clearsessions_rollback_and_17_table_destruction(
    django_db_blocker,
) -> None:
    """PF-02 Test 4: Revocation race, clearsessions cascade, rollback & purge."""
    with (
        django_db_blocker.unblock(),
        open_postgres_verification_harness() as harness,
        open_integrated_persistence_environment(harness) as s,
    ):
        si = sql.Identifier(s)
        register_account(
            harness.conn_a,
            s,
            user_id=USER_1,
            email="victim@example.com",
            raw_password="VictimPassword!123",
            now=T0,
        )
        register_account(
            harness.conn_a,
            s,
            user_id=USER_2,
            email="bystander@example.com",
            raw_password="BystanderPassword!123",
            now=T0,
        )
        sess1_old = issue_native_session_integrated(
            s, user_id=USER_1, raw_password="VictimPassword!123", now=T0
        )
        sess2 = issue_native_session_integrated(
            s, user_id=USER_2, raw_password="BystanderPassword!123", now=T0
        )

        # Populate bystander data to prove complete cross-account isolation
        create_category_integrated(
            harness.conn_a,
            s,
            session_key=sess2.session_key,
            category_id=CAT_2,
            name="Personal",
            now=T0,
        )
        authenticated_create_task_with_reminder(
            harness.conn_a,
            s,
            session_key=sess2.session_key,
            idempotency_key="u2-key-1",
            title="Bystander Task",
            category_id=CAT_2,
            start_at=None,
            due_at=None,
            all_day_date=date(2027, 1, 15),
            reminder_offset_minutes=None,
            reminder_local_time=time(8, 30),
            now=T0,
            task_id=TASK_2,
        )

        # 1. Real concurrent Rank 1 race: conn_a holds FOR SHARE in domain write,
        #    conn_b attempts exclusive password revocation (FOR UPDATE) -> waits!
        share_held = Event()
        release_share = Event()

        def _hold_rank1_share(_uid: UUID, epoch: int) -> None:
            assert epoch == 1
            share_held.set()
            assert release_share.wait(timeout=3.0)

        pid_b = harness.backend_pid(harness.conn_b)
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_write = pool.submit(
                authenticated_create_task_with_reminder,
                harness.conn_a,
                s,
                session_key=sess1_old.session_key,
                idempotency_key="u1-before-revoke",
                title="Authorized In-Flight",
                category_id=None,
                start_at=T0 + timedelta(hours=1),
                due_at=T0 + timedelta(hours=2),
                all_day_date=None,
                reminder_offset_minutes=5,
                reminder_local_time=None,
                now=T0,
                task_id=TASK_1,
                after_rank1_hook=_hold_rank1_share,
            )
            assert share_held.wait(timeout=3.0)

            fut_revoke = pool.submit(
                revoke_all_sessions_integrated,
                harness.conn_b,
                s,
                user_id=USER_1,
                new_raw_password="RotatedPassword!456",
                now=T0 + timedelta(minutes=1),
            )
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)
            release_share.set()

            write_res = fut_write.result(timeout=3.0)
            new_epoch = fut_revoke.result(timeout=3.0)

        assert write_res.task_id == TASK_1
        assert new_epoch == 2

        # Subsequent request using revoked session fails immediately
        with pytest.raises(SessionAuthorizationError):
            authenticated_create_task_with_reminder(
                harness.conn_a,
                s,
                session_key=sess1_old.session_key,
                idempotency_key="u1-after-revoke",
                title="Must Reject",
                category_id=None,
                start_at=None,
                due_at=None,
                all_day_date=None,
                reminder_offset_minutes=None,
                reminder_local_time=None,
                now=T0 + timedelta(minutes=2),
            )

        # 2. Native clearsessions interaction: expired session cascades cleanly
        #    while fresh session remains valid and usable!
        sess1_expired = issue_native_session_integrated(
            s,
            user_id=USER_1,
            raw_password="RotatedPassword!456",
            now=T0 + timedelta(minutes=3),
        )
        sess1_live = issue_native_session_integrated(
            s,
            user_id=USER_1,
            raw_password="RotatedPassword!456",
            now=T0 + timedelta(days=5),
        )
        # Expire only sess1_expired by shifting its expire_date past T0+5d.
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "UPDATE {s}.django_session SET expire_date = %s "
                    "WHERE session_key = %s"
                ).format(s=si),
                (T0 + timedelta(days=4), sess1_expired.session_key),
            )
        harness.conn_a.commit()

        purged = run_clearsessions_expired_purge(
            harness.conn_b, s, now=T0 + timedelta(days=5)
        )
        assert purged == 1

        # Expired session rejected; live session works!
        with pytest.raises(SessionAuthorizationError):
            create_category_integrated(
                harness.conn_a,
                s,
                session_key=sess1_expired.session_key,
                category_id=CAT_1,
                name="Should Fail",
                now=T0 + timedelta(days=5),
            )
        create_category_integrated(
            harness.conn_a,
            s,
            session_key=sess1_live.session_key,
            category_id=CAT_1,
            name="Live Cat",
            now=T0 + timedelta(days=5),
        )

        # 3. Populate ALL remaining USER_1 tables (series, segments, sources,
        #    exclusion ranges, states, reminders, recovery challenge/grant/outbox,
        #    rate buckets) and test rollback + complete 17-table destruction!
        seed_series_with_completed_occurrence_and_reminder(
            harness.conn_a,
            s,
            user_id=USER_1,
            series_id=SERIES_1,
            segment_id=SEG_1,
            occurrence_id=OCC_1,
            category_id=CAT_1,
            anchor_date=date(2027, 1, 4),
            completed_at=T0 + timedelta(days=5),
            snapshot_start_at=datetime(2027, 1, 4, 9, 0, tzinfo=timezone.utc),
            snapshot_due_at=datetime(2027, 1, 4, 10, 0, tzinfo=timezone.utc),
        )
        with harness.conn_a.cursor() as cur:
            # Second segment + canonical explicit_anchor source + exclusion range
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recurrence_segments (
                        id, user_id, series_id, active_order, title,
                        frequency, interval_step, anchor_date, first_occurrence_date,
                        weekdays, end_type, start_index
                    ) VALUES (
                        %s, %s, %s, NULL, 'Retired Split',
                        'daily', 1, %s, %s, NULL, 'never', 0
                    )
                    """
                ).format(s=si),
                (SEG_1B, USER_1, SERIES_1, date(2027, 1, 4), date(2027, 1, 4)),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recurrence_segment_sources (
                        id, user_id, series_id, target_segment_id, source_segment_id,
                        source_order, source_start_index, source_end_index_exclusive,
                        target_start_index, target_end_index_exclusive, match_mode
                    ) VALUES (%s, %s, %s, %s, %s, 0, 0, 1, 0, 1, 'explicit_anchor')
                    """
                ).format(s=si),
                (uuid4(), USER_1, SERIES_1, SEG_1, SEG_1B),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recurrence_exclusion_ranges (
                        id, user_id, series_id, source_segment_id,
                        start_index, end_index_exclusive
                    ) VALUES (%s, %s, %s, %s, 3, NULL)
                    """
                ).format(s=si),
                (uuid4(), USER_1, SERIES_1, SEG_1),
            )
            # Recovery challenge + grant + outbox
            ch_id = uuid4()
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recovery_challenges (
                        id, user_id, target_digest, issued_auth_epoch, code_digest,
                        code_key_id, issued_at, expires_at, resend_after, state
                    ) VALUES (%s, %s, %s, 2, %s, 'k1', %s, %s, %s, 'verified')
                    """
                ).format(s=si),
                (
                    ch_id,
                    USER_1,
                    b"\x11" * 32,
                    b"\x22" * 32,
                    T0 + timedelta(days=5),
                    T0 + timedelta(days=5, minutes=10),
                    T0 + timedelta(days=5, minutes=1),
                ),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.reset_grants (
                        id, user_id, challenge_id, issued_auth_epoch, grant_digest,
                        issued_at, expires_at
                    ) VALUES (%s, %s, %s, 2, %s, %s, %s)
                    """
                ).format(s=si),
                (
                    uuid4(),
                    USER_1,
                    ch_id,
                    b"\x33" * 32,
                    T0 + timedelta(days=5),
                    T0 + timedelta(days=5, minutes=10),
                ),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recovery_mail_outbox (
                        id, challenge_id, encrypted_payload, key_id,
                        created_at, expires_at, state
                    ) VALUES (%s, %s, %s, 'k1', %s, %s, 'pending')
                    """
                ).format(s=si),
                (
                    uuid4(),
                    ch_id,
                    b"ciphertext-fixture",
                    T0 + timedelta(days=5),
                    T0 + timedelta(days=5, minutes=10),
                ),
            )
        harness.conn_a.commit()

        reserve_auth_rate_limit_rank0(
            harness.conn_a,
            s,
            operation="delete",
            scope_kind="account",
            scope_key=str(USER_1),
            limit=5,
            now=T0 + timedelta(days=5),
            user_id=USER_1,
        )

        # Pre-commit failure during account destruction rolls back EVERYTHING!
        pre_delete_counts = count_user_rows_across_schema(
            harness.conn_b, s, user_id=USER_1
        )
        assert all(v >= 1 for v in pre_delete_counts.values())

        with pytest.raises(InjectedIntegratedFailureError):
            destroy_account_integrated(
                harness.conn_a,
                s,
                user_id=USER_1,
                user_email="victim@example.com",
                fail_before_commit=True,
            )
        assert (
            count_user_rows_across_schema(harness.conn_b, s, user_id=USER_1)
            == pre_delete_counts
        )

        # Real account destruction succeeds -> 0 owned rows across ALL 17 tables!
        destroy_account_integrated(
            harness.conn_a,
            s,
            user_id=USER_1,
            user_email="victim@example.com",
        )
        post_delete_u1 = count_user_rows_across_schema(
            harness.conn_b, s, user_id=USER_1
        )
        assert all(v == 0 for v in post_delete_u1.values()), post_delete_u1

        # Native django_session has ONLY USER_2's single session left!
        with harness.conn_b.cursor() as cur:
            cur.execute(
                sql.SQL("SELECT session_key FROM {s}.django_session").format(s=si)
            )
            remaining_skeys = [r[0] for r in cur.fetchall()]
        harness.conn_b.commit()
        assert remaining_skeys == [sess2.session_key]

        # Bystander USER_2 completely unaffected
        u2_counts = count_user_rows_across_schema(harness.conn_b, s, user_id=USER_2)
        assert u2_counts["users"] == 1
        assert u2_counts["categories"] == 1
        assert u2_counts["tasks"] == 1
        assert u2_counts["reminders"] == 1
        assert u2_counts["authenticated_sessions"] == 1
        assert harness.public_schema_unchanged()
