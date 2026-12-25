import threading
from uuid import UUID

import psycopg
import pytest
from django.apps import apps

from verification.postgres.harness import (
    ALLOWED_TEST_DB_NAME,
    ALLOWED_TEST_DB_NAMES,
    UnsafeDatabaseTargetError,
    open_postgres_verification_harness,
    resolve_test_postgres_config,
    validate_disposable_postgres_target,
    validate_isolated_schema_name,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0xE0000000_0000_4000_8000_000000000000 + n)


ROW_1 = _uuid(1)
ROW_2 = _uuid(2)


def test_target_guards_block_sqlite_remote_hosts_and_non_test_databases() -> None:
    valid = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "paced_test",
        "HOST": "127.0.0.1",
        "PORT": 55432,
        "USER": "paced_local",
        "PASSWORD": "paced-local-only",
    }
    cfg = validate_disposable_postgres_target(valid)
    assert cfg.dbname == ALLOWED_TEST_DB_NAME

    # No SQLite fallback
    with pytest.raises(UnsafeDatabaseTargetError, match="no SQLite"):
        validate_disposable_postgres_target(
            {**valid, "ENGINE": "django.db.backends.sqlite3"}
        )

    # Reject non-test databases (e.g. paced_dev or production names)
    for bad_db in ("paced_dev", "paced_prod", "postgres"):
        with pytest.raises(UnsafeDatabaseTargetError, match="disposable database"):
            validate_disposable_postgres_target({**valid, "NAME": bad_db})

    # Reject remote / non-loopback hosts
    for bad_host in ("db.paced.example.com", "10.0.0.5", "0.0.0.0"):
        with pytest.raises(UnsafeDatabaseTargetError, match="loopback"):
            validate_disposable_postgres_target({**valid, "HOST": bad_host})

    # Reject non-isolated schema names (public, pg_catalog, arbitrary names)
    for bad_schema in ("public", "pg_catalog", "information_schema", "verify_short"):
        with pytest.raises(UnsafeDatabaseTargetError, match="Schema name"):
            validate_isolated_schema_name(bad_schema)


def test_isolated_schema_evidence_two_connections_and_reliable_cleanup() -> None:
    baseline_models = list(apps.get_models())

    captured_schema: str | None = None
    initial_public_tables: frozenset[str] = frozenset()
    with open_postgres_verification_harness() as harness:
        captured_schema = harness.schema_name
        initial_public_tables = harness.initial_public_tables
        evidence = harness.collect_evidence()

        assert evidence.database_name in ALLOWED_TEST_DB_NAMES
        assert evidence.schema_name == captured_schema
        assert evidence.postgres_server_version_num >= 160000
        assert "PostgreSQL" in evidence.postgres_full_version
        assert evidence.django_version.startswith("5.2")
        assert evidence.psycopg_version.startswith("3.")
        # Two genuinely independent PostgreSQL backend sessions
        assert evidence.backend_pids[0] != evidence.backend_pids[1]

        harness.create_aggregate_probe_table()
        assert harness.schema_exists(captured_schema) is True
        # public schema remains completely untouched (probe stays isolated)
        assert harness.public_schema_unchanged() is True
        assert "aggregate_probe" not in harness.public_table_names()

    # After normal exit: both connections closed and ephemeral schema dropped!
    assert harness.conn_a.closed is True
    assert harness.conn_b.closed is True
    assert captured_schema is not None
    assert list(apps.get_models()) == baseline_models

    cfg = resolve_test_postgres_config()
    with psycopg.connect(**cfg.conninfo_kwargs()) as verify_conn:
        with verify_conn.cursor() as cur:
            cur.execute(
                """
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.schemata WHERE schema_name = %s
                )
                """,
                (captured_schema,),
            )
            assert cur.fetchone() == (False,)
            cur.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
                """
            )
            assert {str(r[0]) for r in cur.fetchall()} == initial_public_tables

    # Forced exception inside context STILL cleans up schema and closes connections
    failed_schema: str | None = None
    with pytest.raises(RuntimeError, match="forced failure"):
        with open_postgres_verification_harness() as err_harness:
            failed_schema = err_harness.schema_name
            err_harness.create_aggregate_probe_table()
            raise RuntimeError("forced failure")

    assert err_harness.conn_a.closed is True
    assert err_harness.conn_b.closed is True
    assert failed_schema is not None
    with psycopg.connect(**cfg.conninfo_kwargs()) as verify_conn:
        with verify_conn.cursor() as cur:
            cur.execute(
                """
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.schemata WHERE schema_name = %s
                )
                """,
                (failed_schema,),
            )
            assert cur.fetchone() == (False,)


def test_transaction_commit_isolation_rollback_and_savepoints() -> None:
    with open_postgres_verification_harness() as harness:
        harness.create_aggregate_probe_table()

        # 1. Uncommitted insert on conn_a is invisible to conn_b; rollback removes it
        with harness.conn_a.cursor() as cur_a:
            cur_a.execute(
                "INSERT INTO aggregate_probe (id, label, version) VALUES (%s, %s, %s)",
                (ROW_1, "uncommitted", 1),
            )
        with harness.conn_b.cursor() as cur_b:
            cur_b.execute(
                "SELECT COUNT(*) FROM aggregate_probe WHERE id = %s", (ROW_1,)
            )
            assert cur_b.fetchone() == (0,)
        harness.conn_b.rollback()

        harness.conn_a.rollback()
        with harness.conn_a.cursor() as cur_a:
            cur_a.execute(
                "SELECT COUNT(*) FROM aggregate_probe WHERE id = %s", (ROW_1,)
            )
            assert cur_a.fetchone() == (0,)
        harness.conn_a.rollback()

        # 2. Committed insert on conn_a is visible to conn_b
        with harness.conn_a.cursor() as cur_a:
            cur_a.execute(
                "INSERT INTO aggregate_probe (id, label, version) VALUES (%s, %s, %s)",
                (ROW_1, "committed", 1),
            )
        harness.conn_a.commit()

        with harness.conn_b.cursor() as cur_b:
            cur_b.execute(
                "SELECT label, version FROM aggregate_probe WHERE id = %s", (ROW_1,)
            )
            assert cur_b.fetchone() == ("committed", 1)
        harness.conn_b.rollback()

        # 3. Savepoint rollback discards inner failure while preserving outer commit
        with harness.conn_a.cursor() as cur_a:
            cur_a.execute(
                "UPDATE aggregate_probe SET label = %s, version = 2 WHERE id = %s",
                ("outer-update", ROW_1),
            )
            cur_a.execute("SAVEPOINT sp_fail")
            cur_a.execute(
                "UPDATE aggregate_probe SET label = %s, version = 99 WHERE id = %s",
                ("rolled-back-inner", ROW_1),
            )
            cur_a.execute("ROLLBACK TO SAVEPOINT sp_fail")
        harness.conn_a.commit()

        with harness.conn_b.cursor() as cur_b:
            cur_b.execute(
                "SELECT label, version FROM aggregate_probe WHERE id = %s", (ROW_1,)
            )
            assert cur_b.fetchone() == ("outer-update", 2)
        harness.conn_b.rollback()


def test_deterministic_row_lock_blocking_nowait_and_optimistic_version_race() -> None:
    with open_postgres_verification_harness() as harness:
        harness.create_aggregate_probe_table()
        with harness.conn_a.cursor() as cur_a:
            cur_a.execute(
                "INSERT INTO aggregate_probe (id, label, version) VALUES (%s, %s, %s)",
                (ROW_1, "initial", 1),
            )
        harness.conn_a.commit()

        pid_b = harness.backend_pid(harness.conn_b)

        # 1. conn_a locks ROW_1 FOR UPDATE; conn_b NOWAIT immediately fails
        with harness.conn_a.cursor() as cur_a:
            cur_a.execute(
                "SELECT version FROM aggregate_probe WHERE id = %s FOR UPDATE",
                (ROW_1,),
            )
            assert cur_a.fetchone() == (1,)

        with pytest.raises(psycopg.errors.LockNotAvailable):
            with harness.conn_b.cursor() as cur_b:
                cur_b.execute(
                    "SELECT version FROM aggregate_probe WHERE id = %s "
                    "FOR UPDATE NOWAIT",
                    (ROW_1,),
                )
        harness.conn_b.rollback()

        # 2. Deterministic concurrent blocking + optimistic version conflict:
        #    conn_b attempts FOR UPDATE while conn_a holds the lock, verified via
        #    pg_stat_activity (wait_event_type = 'Lock'), then unblocks after conn_a
        #    commits version 2 and rejects its stale expected version 1!
        observed_version_on_b: list[int] = []
        worker_errors: list[BaseException] = []
        worker_started = threading.Event()

        def _worker_b() -> None:
            try:
                worker_started.set()
                with harness.conn_b.cursor() as cur_b:
                    cur_b.execute(
                        "SELECT version FROM aggregate_probe WHERE id = %s FOR UPDATE",
                        (ROW_1,),
                    )
                    row = cur_b.fetchone()
                    assert row is not None
                    observed_version_on_b.append(int(row[0]))
                    # Expected version was 1; observed version 2 -> reject & rollback!
                    if row[0] != 1:
                        harness.conn_b.rollback()
                    else:
                        cur_b.execute(
                            "UPDATE aggregate_probe SET label = %s, version = 2 "
                            "WHERE id = %s",
                            ("stale-overwrite", ROW_1),
                        )
                        harness.conn_b.commit()
            except BaseException as exc:  # pragma: no cover - surfaced in assertion
                worker_errors.append(exc)

        thread_b = threading.Thread(target=_worker_b)
        thread_b.start()
        assert worker_started.wait(timeout=2.0)

        # Deterministically observe PostgreSQL lock wait before releasing conn_a
        assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0) is True
        assert observed_version_on_b == []

        with harness.conn_a.cursor() as cur_a:
            cur_a.execute(
                "UPDATE aggregate_probe SET label = %s, version = 2 WHERE id = %s",
                ("winner-a", ROW_1),
            )
        harness.conn_a.commit()

        thread_b.join(timeout=3.0)
        assert not thread_b.is_alive()
        assert worker_errors == []
        assert observed_version_on_b == [2]

        # Final committed state reflects winner-a with zero lost updates
        with harness.conn_a.cursor() as cur_a:
            cur_a.execute(
                "SELECT label, version FROM aggregate_probe WHERE id = %s", (ROW_1,)
            )
            assert cur_a.fetchone() == ("winner-a", 2)
        harness.conn_a.rollback()


def test_consistent_lock_ordering_succeeds_and_reversed_order_deadlocks() -> None:
    with open_postgres_verification_harness(lock_timeout_ms=5_000) as harness:
        harness.create_aggregate_probe_table()
        with harness.conn_a.cursor() as cur_a:
            cur_a.execute(
                "INSERT INTO aggregate_probe (id, label, version) VALUES (%s, %s, %s)",
                (ROW_1, "first", 1),
            )
            cur_a.execute(
                "INSERT INTO aggregate_probe (id, label, version) VALUES (%s, %s, %s)",
                (ROW_2, "second", 1),
            )
        harness.conn_a.commit()

        # 1. Consistent lock order (ROW_1 -> ROW_2) across two concurrent connections
        #    serializes cleanly with zero deadlocks!
        order_barrier = threading.Barrier(2)
        order_errors: list[BaseException] = []

        def _consistent_updater(conn: psycopg.Connection, delta_label: str) -> None:
            try:
                order_barrier.wait(timeout=3.0)
                with conn.cursor() as cur:
                    for row_id in (ROW_1, ROW_2):
                        cur.execute(
                            "SELECT version FROM aggregate_probe WHERE id = %s "
                            "FOR UPDATE",
                            (row_id,),
                        )
                        cur.execute(
                            "UPDATE aggregate_probe "
                            "SET label = label || %s, version = version + 1 "
                            "WHERE id = %s",
                            (delta_label, row_id),
                        )
                conn.commit()
            except BaseException as exc:  # pragma: no cover
                order_errors.append(exc)

        t1 = threading.Thread(target=_consistent_updater, args=(harness.conn_a, "+A"))
        t2 = threading.Thread(target=_consistent_updater, args=(harness.conn_b, "+B"))
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)
        assert order_errors == []

        with harness.conn_a.cursor() as cur:
            cur.execute(
                "SELECT version FROM aggregate_probe WHERE id IN (%s, %s)",
                (ROW_1, ROW_2),
            )
            assert cur.fetchall() == [(3,), (3,)]
        harness.conn_a.rollback()

        # 2. Reversed lock order (conn_a: ROW_1 -> ROW_2; conn_b: ROW_2 -> ROW_1)
        #    synchronized at a barrier deterministically triggers PostgreSQL's
        #    native DeadlockDetected on one backend while the survivor commits!
        deadlock_barrier = threading.Barrier(2)
        deadlocks: list[BaseException] = []
        survivor_commits: list[str] = []

        def _reversed_locker(
            conn: psycopg.Connection, first_id: UUID, second_id: UUID, name: str
        ) -> None:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT version FROM aggregate_probe WHERE id = %s FOR UPDATE",
                        (first_id,),
                    )
                    deadlock_barrier.wait(timeout=3.0)
                    cur.execute(
                        "SELECT version FROM aggregate_probe WHERE id = %s FOR UPDATE",
                        (second_id,),
                    )
                conn.commit()
                survivor_commits.append(name)
            except psycopg.errors.DeadlockDetected as exc:
                conn.rollback()
                deadlocks.append(exc)

        ta = threading.Thread(
            target=_reversed_locker, args=(harness.conn_a, ROW_1, ROW_2, "a")
        )
        tb = threading.Thread(
            target=_reversed_locker, args=(harness.conn_b, ROW_2, ROW_1, "b")
        )
        ta.start()
        tb.start()
        ta.join(timeout=5.0)
        tb.join(timeout=5.0)

        assert len(deadlocks) == 1
        assert len(survivor_commits) == 1
