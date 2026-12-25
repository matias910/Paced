from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from typing import Any
from uuid import UUID

import psycopg
import pytest
from psycopg import errors as pg_errors
from psycopg import sql

from verification.postgres.harness import open_postgres_verification_harness
from verification.postgres.locking_rollback import (
    AggregateNotFoundError,
    ExternalEffectEvent,
    FailureInjectionStage,
    InjectedMutationFailureError,
    OwnershipAuthorizationError,
    SeriesMutationRequest,
    SeriesMutationResult,
    StaleVersionError,
    batch_mutate_series_ordered,
    create_locking_schema_objects,
    delete_category_and_clear_references,
    mutate_series_optimistically,
    snapshot_database,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0xF5000000_0000_4000_8000_000000000000 + n)


USER_A = _uuid(1)
USER_B = _uuid(2)


def _seed_category(
    conn: psycopg.Connection[Any],
    schema: str,
    *,
    category_id: UUID,
    user_id: UUID,
    name: str,
    version: int = 1,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {}.categories (id, user_id, name, version) "
                "VALUES (%s, %s, %s, %s)"
            ).format(sql.Identifier(schema)),
            (category_id, user_id, name, version),
        )


def _seed_series(
    conn: psycopg.Connection[Any],
    schema: str,
    *,
    series_id: UUID,
    segment_id: UUID,
    user_id: UUID,
    title: str,
    version: int = 5,
    category_id: UUID | None = None,
    reminder_id: UUID | None = None,
    reminder_offset_minutes: int = 15,
) -> None:
    s = sql.Identifier(schema)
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
                "INSERT INTO {s}.recurrence_segments "
                "(id, user_id, series_id, title, category_id) "
                "VALUES (%s, %s, %s, %s, %s)"
            ).format(s=s),
            (segment_id, user_id, series_id, title, category_id),
        )
        if reminder_id is not None:
            cur.execute(
                sql.SQL(
                    "INSERT INTO {s}.reminders "
                    "(id, user_id, series_id, offset_minutes) "
                    "VALUES (%s, %s, %s, %s)"
                ).format(s=s),
                (reminder_id, user_id, series_id, reminder_offset_minutes),
            )


def _seed_task(
    conn: psycopg.Connection[Any],
    schema: str,
    *,
    task_id: UUID,
    user_id: UUID,
    title: str,
    category_id: UUID | None = None,
    version: int = 1,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {}.tasks (id, user_id, category_id, title, version) "
                "VALUES (%s, %s, %s, %s, %s)"
            ).format(sql.Identifier(schema)),
            (task_id, user_id, category_id, title, version),
        )


def test_concurrent_competing_mutations_version_5_to_6_and_stale_rejection() -> None:
    """Verify the required V15 concurrency scenario on two real PG connections:
    - Request A (expected version 5) locks, writes, commits -> version 6
    - Request B (expected version 5) waits on the real PG row lock, unblocks
      after A commits, observes version 6 != 5 -> rejected as stale, 0 changes.
    """
    with open_postgres_verification_harness() as harness:
        evidence = harness.collect_evidence()
        assert evidence.postgres_server_version_num >= 160000
        assert evidence.backend_pids[0] != evidence.backend_pids[1]

        s = harness.schema_name
        create_locking_schema_objects(harness.conn_a, s)

        series_id = _uuid(100)
        segment_id = _uuid(101)
        occ_a = _uuid(102)
        occ_b = _uuid(103)
        rem_id = _uuid(104)
        _seed_series(
            harness.conn_a,
            s,
            series_id=series_id,
            segment_id=segment_id,
            user_id=USER_A,
            title="Morning review",
            version=5,
            reminder_id=rem_id,
            reminder_offset_minutes=15,
        )
        harness.conn_a.commit()

        a_acquired_lock = Event()
        release_a = Event()
        effects_a: list[ExternalEffectEvent] = []
        effects_b: list[ExternalEffectEvent] = []

        def _hold_a_lock(observed_ver: int) -> None:
            assert observed_ver == 5
            a_acquired_lock.set()
            assert release_a.wait(timeout=3.0)

        def _run_request_a() -> SeriesMutationResult:
            return mutate_series_optimistically(
                harness.conn_a,
                s,
                SeriesMutationRequest(
                    user_id=USER_A,
                    series_id=series_id,
                    expected_version=5,
                    segment_id=segment_id,
                    new_title="Morning review (Request A)",
                    occurrence_id=occ_a,
                    occurrence_status="completed",
                    reminder_id=rem_id,
                    reminder_offset_minutes=30,
                    effect_summary="request_a_commit",
                ),
                after_lock_hook=_hold_a_lock,
                on_commit_effect=effects_a.append,
            )

        def _run_request_b() -> SeriesMutationResult:
            return mutate_series_optimistically(
                harness.conn_b,
                s,
                SeriesMutationRequest(
                    user_id=USER_A,
                    series_id=series_id,
                    expected_version=5,
                    segment_id=segment_id,
                    new_title="Morning review (Request B stale)",
                    occurrence_id=occ_b,
                    occurrence_status="completed",
                    reminder_id=rem_id,
                    reminder_offset_minutes=45,
                    effect_summary="request_b_commit",
                ),
                on_commit_effect=effects_b.append,
            )

        pid_b = harness.backend_pid(harness.conn_b)
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_a = pool.submit(_run_request_a)
            assert a_acquired_lock.wait(timeout=3.0)

            fut_b = pool.submit(_run_request_b)
            # Deterministically observe B blocked on PostgreSQL row lock.
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

            release_a.set()
            res_a = fut_a.result(timeout=3.0)

            with pytest.raises(StaleVersionError) as exc_info:
                fut_b.result(timeout=3.0)

        assert res_a.previous_version == 5
        assert res_a.new_version == 6
        assert exc_info.value.expected_version == 5
        assert exc_info.value.actual_version == 6

        # Exactly Request A's effect fired; Request B emitted zero effects.
        assert len(effects_a) == 1
        assert effects_a[0].new_version == 6
        assert effects_b == []

        # Database reflects ONLY Request A's committed state (version 6).
        snap = snapshot_database(harness.conn_b, s)
        assert snap.recurring_series == ((series_id, USER_A, 6),)
        assert snap.recurrence_segments == (
            (segment_id, USER_A, series_id, "Morning review (Request A)", None),
        )
        assert snap.occurrence_states == (
            (occ_a, USER_A, series_id, "completed", None),
        )
        assert snap.reminders == ((rem_id, USER_A, series_id, 30),)

        # Immediate stale versions (below and above current) also fail closed.
        for bad_version in (4, 5, 7):
            with pytest.raises(StaleVersionError) as stale_exc:
                mutate_series_optimistically(
                    harness.conn_a,
                    s,
                    SeriesMutationRequest(
                        user_id=USER_A,
                        series_id=series_id,
                        expected_version=bad_version,
                        segment_id=segment_id,
                        new_title="Should not write",
                    ),
                )
            assert stale_exc.value.actual_version == 6
        assert snapshot_database(harness.conn_b, s) == snap


def test_symmetric_race_exactly_one_competing_mutation_succeeds() -> None:
    """Two barrier-synchronized concurrent requests compete with expected
    version 5; regardless of OS scheduling, strictly one commits (version 6)
    and strictly one fails with StaleVersionError(5, 6).
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_locking_schema_objects(harness.conn_a, s)

        series_id = _uuid(150)
        segment_id = _uuid(151)
        _seed_series(
            harness.conn_a,
            s,
            series_id=series_id,
            segment_id=segment_id,
            user_id=USER_A,
            title="Initial title",
            version=5,
        )
        harness.conn_a.commit()

        start_barrier = Barrier(2)
        emitted: list[ExternalEffectEvent] = []

        def _compete(conn: psycopg.Connection[Any], label: str) -> tuple[str, Any]:
            start_barrier.wait(timeout=3.0)
            try:
                res = mutate_series_optimistically(
                    conn,
                    s,
                    SeriesMutationRequest(
                        user_id=USER_A,
                        series_id=series_id,
                        expected_version=5,
                        segment_id=segment_id,
                        new_title=f"Winner {label}",
                        effect_summary=f"winner_{label}",
                    ),
                    on_commit_effect=emitted.append,
                )
                return ("committed", res)
            except StaleVersionError as exc:
                return ("stale", exc)

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_1 = pool.submit(_compete, harness.conn_a, "A")
            fut_2 = pool.submit(_compete, harness.conn_b, "B")
            outcomes = [fut_1.result(timeout=3.0), fut_2.result(timeout=3.0)]

        committed = [payload for status, payload in outcomes if status == "committed"]
        stale = [payload for status, payload in outcomes if status == "stale"]
        assert len(committed) == 1
        assert len(stale) == 1
        assert committed[0].new_version == 6
        assert stale[0].expected_version == 5
        assert stale[0].actual_version == 6
        assert len(emitted) == 1

        snap = snapshot_database(harness.conn_a, s)
        assert snap.recurring_series == ((series_id, USER_A, 6),)
        assert snap.recurrence_segments[0][3] == committed[0].title


def test_unrelated_aggregates_proceed_independently_without_blocking() -> None:
    """While conn_a holds an uncommitted FOR UPDATE lock on series_1, conn_b
    commits an update to unrelated series_2 immediately without waiting.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_locking_schema_objects(harness.conn_a, s)

        series_1, seg_1 = _uuid(201), _uuid(202)
        series_2, seg_2 = _uuid(203), _uuid(204)
        _seed_series(
            harness.conn_a,
            s,
            series_id=series_1,
            segment_id=seg_1,
            user_id=USER_A,
            title="Series One",
            version=1,
        )
        _seed_series(
            harness.conn_a,
            s,
            series_id=series_2,
            segment_id=seg_2,
            user_id=USER_A,
            title="Series Two",
            version=1,
        )
        harness.conn_a.commit()

        locked_s1 = Event()
        release_s1 = Event()

        def _hold_s1(_ver: int) -> None:
            locked_s1.set()
            assert release_s1.wait(timeout=3.0)

        with ThreadPoolExecutor(max_workers=1) as pool:
            fut_s1 = pool.submit(
                mutate_series_optimistically,
                harness.conn_a,
                s,
                SeriesMutationRequest(
                    user_id=USER_A,
                    series_id=series_1,
                    expected_version=1,
                    segment_id=seg_1,
                    new_title="Series One Updated",
                ),
                after_lock_hook=_hold_s1,
            )
            assert locked_s1.wait(timeout=3.0)

            # While series_1 is still locked by conn_a, conn_b commits series_2!
            res_s2 = mutate_series_optimistically(
                harness.conn_b,
                s,
                SeriesMutationRequest(
                    user_id=USER_A,
                    series_id=series_2,
                    expected_version=1,
                    segment_id=seg_2,
                    new_title="Series Two Updated",
                ),
            )
            assert res_s2.new_version == 2

            release_s1.set()
            res_s1 = fut_s1.result(timeout=3.0)
            assert res_s1.new_version == 2

        snap = snapshot_database(harness.conn_b, s)
        assert snap.recurring_series == (
            (series_1, USER_A, 2),
            (series_2, USER_A, 2),
        )


def test_deterministic_lock_ordering_prevents_deadlocks() -> None:
    """Verify canonical lock ordering across:
    1. Multi-series batch mutations passed in opposite input orders.
    2. Category deletion racing with a series mutation referencing that category.
    Zero PostgreSQL deadlocks occur under concurrent execution.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_locking_schema_objects(harness.conn_a, s)

        cat_id = _uuid(300)
        _seed_category(
            harness.conn_a,
            s,
            category_id=cat_id,
            user_id=USER_A,
            name="Work",
            version=1,
        )
        s1, seg1 = _uuid(301), _uuid(311)
        s2, seg2 = _uuid(302), _uuid(312)
        s3, seg3 = _uuid(303), _uuid(313)
        t1 = _uuid(321)
        t2 = _uuid(322)
        for sid, sgid, label in (
            (s1, seg1, "Alpha"),
            (s2, seg2, "Beta"),
            (s3, seg3, "Gamma"),
        ):
            _seed_series(
                harness.conn_a,
                s,
                series_id=sid,
                segment_id=sgid,
                user_id=USER_A,
                title=label,
                version=1,
                category_id=cat_id,
            )
        _seed_task(
            harness.conn_a,
            s,
            task_id=t1,
            user_id=USER_A,
            title="Task 1",
            category_id=cat_id,
            version=1,
        )
        _seed_task(
            harness.conn_a,
            s,
            task_id=t2,
            user_id=USER_A,
            title="Task 2",
            category_id=cat_id,
            version=1,
        )
        harness.conn_a.commit()

        # Part 1: Reversed caller input orders ([s3, s1, s2] vs [s2, s3, s1]).
        # Canonical lock order forces both connections to lock s1 first.
        barrier = Barrier(2)

        def _batch_worker(
            conn: psycopg.Connection[Any],
            targets: list[tuple[UUID, int]],
            suffix: str,
        ) -> tuple[str, Any]:
            barrier.wait(timeout=3.0)
            try:
                res = batch_mutate_series_ordered(
                    conn,
                    s,
                    user_id=USER_A,
                    series_expected_versions=targets,
                    title_suffix=suffix,
                )
                return ("ok", res)
            except StaleVersionError as exc:
                return ("stale", exc)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_a = pool.submit(
                _batch_worker,
                harness.conn_a,
                [(s3, 1), (s1, 1), (s2, 1)],
                " [A]",
            )
            f_b = pool.submit(
                _batch_worker,
                harness.conn_b,
                [(s2, 1), (s3, 1), (s1, 1)],
                " [B]",
            )
            results = [f_a.result(timeout=3.0), f_b.result(timeout=3.0)]

        ok = [p for st, p in results if st == "ok"]
        stale = [p for st, p in results if st == "stale"]
        assert len(ok) == 1
        assert len(stale) == 1
        # Confirmed canonical ascending UUID lock order regardless of caller order!
        assert ok[0].locked_order == (s1, s2, s3)
        assert ok[0].updated_versions == {s1: 2, s2: 2, s3: 2}

        # Part 2: Category deletion vs concurrent series mutation touching cat_id.
        # Both lock category BEFORE series, preventing any AB/BA deadlock.
        cat_locked = Event()
        release_cat = Event()

        def _hold_cat_lock() -> None:
            cat_locked.set()
            assert release_cat.wait(timeout=3.0)

        pid_b = harness.backend_pid(harness.conn_b)
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_del = pool.submit(
                delete_category_and_clear_references,
                harness.conn_a,
                s,
                user_id=USER_A,
                category_id=cat_id,
                expected_category_version=1,
                after_category_lock_hook=_hold_cat_lock,
            )
            assert cat_locked.wait(timeout=3.0)

            fut_mut = pool.submit(
                mutate_series_optimistically,
                harness.conn_b,
                s,
                SeriesMutationRequest(
                    user_id=USER_A,
                    series_id=s1,
                    expected_version=2,
                    segment_id=seg1,
                    new_title="Re-assigning deleted category",
                    new_category_id=cat_id,
                    update_category=True,
                ),
            )
            # conn_b blocks cleanly on category row lock (no deadlock).
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

            release_cat.set()
            del_res = fut_del.result(timeout=3.0)
            with pytest.raises(AggregateNotFoundError):
                fut_mut.result(timeout=3.0)

        assert del_res.locked_series_order == (s1, s2, s3)
        assert del_res.locked_task_order == (t1, t2)
        assert del_res.updated_series_versions == {s1: 3, s2: 3, s3: 3}
        assert del_res.updated_task_versions == {t1: 2, t2: 2}

        snap = snapshot_database(harness.conn_b, s)
        assert snap.categories == ()
        assert all(seg[4] is None for seg in snap.recurrence_segments)
        assert all(task[2] is None for task in snap.tasks)


def test_injected_failures_and_db_constraints_roll_back_every_record() -> None:
    """Every pre-commit failure stage (RA-22) and database constraint error
    rolls back all multi-table writes and leaves version and rows identical,
    while emitting zero external effects.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_locking_schema_objects(harness.conn_a, s)

        cat_a = _uuid(400)
        cat_b = _uuid(401)
        _seed_category(
            harness.conn_a, s, category_id=cat_a, user_id=USER_A, name="Personal"
        )
        _seed_category(
            harness.conn_a, s, category_id=cat_b, user_id=USER_B, name="OtherUser"
        )
        series_id = _uuid(410)
        segment_id = _uuid(411)
        rem_id = _uuid(412)
        _seed_series(
            harness.conn_a,
            s,
            series_id=series_id,
            segment_id=segment_id,
            user_id=USER_A,
            title="Atomic baseline",
            version=5,
            category_id=cat_a,
            reminder_id=rem_id,
            reminder_offset_minutes=10,
        )
        harness.conn_a.commit()

        baseline = snapshot_database(harness.conn_b, s)
        emitted: list[ExternalEffectEvent] = []

        # 1. Inject failure at every single pre-commit stage.
        for idx, stage in enumerate(FailureInjectionStage):
            with pytest.raises(InjectedMutationFailureError) as exc_info:
                mutate_series_optimistically(
                    harness.conn_a,
                    s,
                    SeriesMutationRequest(
                        user_id=USER_A,
                        series_id=series_id,
                        expected_version=5,
                        segment_id=segment_id,
                        new_title=f"Mutated before {stage.value}",
                        occurrence_id=_uuid(450 + idx),
                        occurrence_status="completed",
                        reminder_id=rem_id,
                        reminder_offset_minutes=60,
                        detached_task_id=_uuid(480 + idx),
                        detached_task_title="Detached survivor",
                    ),
                    fail_at=stage,
                    on_commit_effect=emitted.append,
                )
            assert exc_info.value.stage is stage
            assert emitted == []
            assert snapshot_database(harness.conn_a, s) == baseline
            assert snapshot_database(harness.conn_b, s) == baseline

        # 2. Injected rollback during multi-aggregate category deletion.
        with pytest.raises(InjectedMutationFailureError):
            delete_category_and_clear_references(
                harness.conn_a,
                s,
                user_id=USER_A,
                category_id=cat_a,
                expected_category_version=1,
                fail_before_commit=True,
                on_commit_effect=emitted.append,
            )
        assert emitted == []
        assert snapshot_database(harness.conn_b, s) == baseline

        # 3. Database-enforced CHECK constraint failure mid-transaction
        #    (blank title) rolls back cleanly with zero side effects.
        with pytest.raises(pg_errors.CheckViolation):
            mutate_series_optimistically(
                harness.conn_a,
                s,
                SeriesMutationRequest(
                    user_id=USER_A,
                    series_id=series_id,
                    expected_version=5,
                    segment_id=segment_id,
                    new_title="   ",
                    occurrence_id=_uuid(499),
                ),
                on_commit_effect=emitted.append,
            )
        assert emitted == []
        assert snapshot_database(harness.conn_b, s) == baseline

        # 4. Database-enforced composite FK prevents cross-owner category
        #    assignment even when application check is bypassed.
        with pytest.raises(pg_errors.ForeignKeyViolation):
            mutate_series_optimistically(
                harness.conn_a,
                s,
                SeriesMutationRequest(
                    user_id=USER_A,
                    series_id=series_id,
                    expected_version=5,
                    segment_id=segment_id,
                    new_title="Cross-owner FK bypass attempt",
                    new_category_id=cat_b,
                    update_category=True,
                ),
                enforce_app_category_ownership=False,
                on_commit_effect=emitted.append,
            )
        assert emitted == []
        assert snapshot_database(harness.conn_b, s) == baseline


def test_external_effects_fire_strictly_after_commit_and_ownership_enforced() -> None:
    """Verify:
    - Post-commit external effects observe the committed state on an
      independent PostgreSQL connection (`conn_b`) INSIDE the callback.
    - Cross-owner mutations and cross-owner category assignments fail closed
      with OwnershipAuthorizationError and zero side effects.
    - Isolated schema is dropped on teardown and `public` schema stays empty.
    """
    created_schema: str | None = None
    with open_postgres_verification_harness() as harness:
        created_schema = harness.schema_name
        s = harness.schema_name
        create_locking_schema_objects(harness.conn_a, s)

        cat_b = _uuid(501)
        _seed_category(
            harness.conn_a, s, category_id=cat_b, user_id=USER_B, name="Private B"
        )
        series_id = _uuid(510)
        segment_id = _uuid(511)
        _seed_series(
            harness.conn_a,
            s,
            series_id=series_id,
            segment_id=segment_id,
            user_id=USER_A,
            title="Owned by A",
            version=5,
        )
        harness.conn_a.commit()
        baseline = snapshot_database(harness.conn_b, s)

        emitted: list[ExternalEffectEvent] = []

        # 1. Cross-owner mutation on USER_A's series by USER_B fails closed.
        with pytest.raises(OwnershipAuthorizationError):
            mutate_series_optimistically(
                harness.conn_a,
                s,
                SeriesMutationRequest(
                    user_id=USER_B,
                    series_id=series_id,
                    expected_version=5,
                    segment_id=segment_id,
                    new_title="Hijacked",
                ),
                on_commit_effect=emitted.append,
            )
        assert emitted == []
        assert snapshot_database(harness.conn_b, s) == baseline

        # 2. Cross-owner category assignment by USER_A referencing USER_B's cat.
        with pytest.raises(OwnershipAuthorizationError):
            mutate_series_optimistically(
                harness.conn_a,
                s,
                SeriesMutationRequest(
                    user_id=USER_A,
                    series_id=series_id,
                    expected_version=5,
                    segment_id=segment_id,
                    new_title="Cross-owner cat",
                    new_category_id=cat_b,
                    update_category=True,
                ),
                on_commit_effect=emitted.append,
            )
        assert emitted == []
        assert snapshot_database(harness.conn_b, s) == baseline

        # 3. Cross-owner category deletion by USER_A on USER_B's category.
        with pytest.raises(OwnershipAuthorizationError):
            delete_category_and_clear_references(
                harness.conn_a,
                s,
                user_id=USER_A,
                category_id=cat_b,
                expected_category_version=1,
                on_commit_effect=emitted.append,
            )
        assert emitted == []
        assert snapshot_database(harness.conn_b, s) == baseline

        # 4. Successful commit fires external effect STRICTLY AFTER commit:
        #    Inside the callback, peer conn_b must ALREADY see version 6!
        observed_from_peer_inside_callback: list[tuple[int, str]] = []

        def _verify_visible_on_peer(event: ExternalEffectEvent) -> None:
            emitted.append(event)
            peer_snap = snapshot_database(harness.conn_b, s)
            peer_ver = peer_snap.recurring_series[0][2]
            peer_title = peer_snap.recurrence_segments[0][3]
            observed_from_peer_inside_callback.append((peer_ver, peer_title))

        res = mutate_series_optimistically(
            harness.conn_a,
            s,
            SeriesMutationRequest(
                user_id=USER_A,
                series_id=series_id,
                expected_version=5,
                segment_id=segment_id,
                new_title="Committed post-effect check",
                effect_summary="notify_committed",
            ),
            on_commit_effect=_verify_visible_on_peer,
        )
        assert res.new_version == 6
        assert len(emitted) == 1
        assert emitted[0].summary == "notify_committed"
        assert observed_from_peer_inside_callback == [
            (6, "Committed post-effect check")
        ]
        assert harness.public_schema_unchanged()

    # Verify safe cleanup after harness exit: ephemeral schema dropped,
    # public schema remains completely untouched (0 tables).
    assert created_schema is not None
    with open_postgres_verification_harness() as verify_harness:
        assert verify_harness.schema_exists(created_schema) is False
        assert verify_harness.public_schema_unchanged()
