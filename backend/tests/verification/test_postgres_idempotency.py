from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier, Event
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import errors as pg_errors
from psycopg import sql

from verification.postgres.harness import open_postgres_verification_harness
from verification.postgres.idempotency_replay import (
    IdempotencyKeyExpiredError,
    IdempotencyKeyReusedError,
    IdempotentExecutionOutcome,
    IdempotentRequestContext,
    InjectedIdempotentMutationError,
    UnauthorizedActorError,
    UnsafeReplayPayloadError,
    compute_request_fingerprint,
    create_idempotency_schema_objects,
    execute_idempotent_mutation,
    purge_expired_idempotency_keys,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0xF6000000_0000_4000_8000_000000000000 + n)


USER_A = _uuid(1)
USER_B = _uuid(2)
T0 = datetime(2027, 2, 1, 12, 0, tzinfo=timezone.utc)


def _seed_account(
    conn: psycopg.Connection[Any],
    schema: str,
    *,
    user_id: UUID,
    is_active: bool = True,
    auth_epoch: int = 1,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {}.accounts (user_id, is_active, auth_epoch) "
                "VALUES (%s, %s, %s)"
            ).format(sql.Identifier(schema)),
            (user_id, is_active, auth_epoch),
        )


def _task_count(conn: psycopg.Connection[Any], schema: str, user_id: UUID) -> int:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT COUNT(*) FROM {}.tasks WHERE user_id = %s").format(
                sql.Identifier(schema)
            ),
            (user_id,),
        )
        row = cur.fetchone()
    conn.commit()
    assert row is not None
    return int(row[0])


def _detach_occurrence_mutation(
    schema: str,
    *,
    user_id: UUID,
    title: str,
    occurrence_id: UUID,
    execution_counter: list[int],
) -> Any:
    s = sql.Identifier(schema)

    def _run(
        cur: psycopg.Cursor[Any],
    ) -> tuple[int, dict[str, Any], dict[str, str]]:
        execution_counter[0] += 1
        new_task_id = uuid4()
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {s}.tasks (
                    id, user_id, title, source_occurrence_id, version
                ) VALUES (%s, %s, %s, %s, 1)
                """
            ).format(s=s),
            (new_task_id, user_id, title, occurrence_id),
        )
        return (
            201,
            {
                "task_id": str(new_task_id),
                "title": title,
                "source_occurrence_id": str(occurrence_id),
                "version": 1,
            },
            {
                "Content-Type": "application/json",
                "ETag": '"v1"',
                # Forbidden headers MUST be stripped by allowlist!
                "Authorization": "Bearer super-secret-token",
                "Set-Cookie": "sessionid=secret-cookie-value",
            },
        )

    return _run


def test_same_key_replay_payload_mismatch_and_cross_owner_isolation() -> None:
    """Verify:
    - Same key + same request replays original 201 response (1 detached task,
      RA-23), even when payload key order differs or auth header rotates.
    - Same key + different payload (including omitted vs explicit null!) rejects
      with IdempotencyKeyReusedError and zero extra writes.
    - Different owner + same key operates completely independently.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_idempotency_schema_objects(harness.conn_a, s)
        _seed_account(harness.conn_a, s, user_id=USER_A, auth_epoch=1)
        _seed_account(harness.conn_a, s, user_id=USER_B, auth_epoch=1)
        harness.conn_a.commit()

        occ_id = _uuid(100)
        shared_key = "idem-detach-shared-001"
        exec_a = [0]

        ctx_a1 = IdempotentRequestContext(
            user_id=USER_A,
            auth_epoch=1,
            idempotency_key=shared_key,
            operation="POST",
            normalized_path="/api/v1/occurrences/detach",
            target_id=occ_id,
            expected_version=5,
            display_timezone="UTC",
            payload={"title": "Detached review", "priority": "high"},
            raw_headers={"Authorization": "Bearer token-1"},
        )
        out_1 = execute_idempotent_mutation(
            harness.conn_a,
            s,
            ctx_a1,
            now=T0,
            mutation_fn=_detach_occurrence_mutation(
                s,
                user_id=USER_A,
                title="Detached review",
                occurrence_id=occ_id,
                execution_counter=exec_a,
            ),
        )
        assert out_1.replayed is False
        assert out_1.response_status == 201
        assert exec_a[0] == 1
        assert _task_count(harness.conn_b, s, USER_A) == 1

        # 1. Replay with same logical request (reordered keys + rotated token):
        #    returns exact same task_id WITHOUT invoking mutation_fn again!
        ctx_a1_replay = IdempotentRequestContext(
            user_id=USER_A,
            auth_epoch=1,
            idempotency_key=shared_key,
            operation="post",
            normalized_path="/api/v1/occurrences/detach",
            target_id=occ_id,
            expected_version=5,
            display_timezone="UTC",
            payload={"priority": "high", "title": "Detached review"},
            raw_headers={"Authorization": "Bearer token-2"},
        )
        out_replay = execute_idempotent_mutation(
            harness.conn_b,
            s,
            ctx_a1_replay,
            now=T0 + timedelta(minutes=5),
            mutation_fn=_detach_occurrence_mutation(
                s,
                user_id=USER_A,
                title="Detached review",
                occurrence_id=occ_id,
                execution_counter=exec_a,
            ),
        )
        assert out_replay.replayed is True
        assert out_replay.response_body == out_1.response_body
        assert out_replay.ledger_id == out_1.ledger_id
        assert exec_a[0] == 1
        assert _task_count(harness.conn_b, s, USER_A) == 1

        # 2. Same key + different payload, version, timezone, or omitted vs null:
        mismatch_variants = [
            IdempotentRequestContext(
                user_id=USER_A,
                auth_epoch=1,
                idempotency_key=shared_key,
                operation="POST",
                normalized_path="/api/v1/occurrences/detach",
                target_id=occ_id,
                expected_version=5,
                display_timezone="UTC",
                payload={"title": "Different title", "priority": "high"},
            ),
            # Omitted vs explicit null MUST produce distinct fingerprints!
            IdempotentRequestContext(
                user_id=USER_A,
                auth_epoch=1,
                idempotency_key=shared_key,
                operation="POST",
                normalized_path="/api/v1/occurrences/detach",
                target_id=occ_id,
                expected_version=5,
                display_timezone="UTC",
                payload={
                    "title": "Detached review",
                    "priority": "high",
                    "description": None,
                },
            ),
            IdempotentRequestContext(
                user_id=USER_A,
                auth_epoch=1,
                idempotency_key=shared_key,
                operation="POST",
                normalized_path="/api/v1/occurrences/detach",
                target_id=occ_id,
                expected_version=6,
                display_timezone="UTC",
                payload={"title": "Detached review", "priority": "high"},
            ),
            IdempotentRequestContext(
                user_id=USER_A,
                auth_epoch=1,
                idempotency_key=shared_key,
                operation="POST",
                normalized_path="/api/v1/occurrences/detach",
                target_id=occ_id,
                expected_version=5,
                display_timezone="America/New_York",
                payload={"title": "Detached review", "priority": "high"},
            ),
        ]
        for bad_ctx in mismatch_variants:
            assert compute_request_fingerprint(bad_ctx) != compute_request_fingerprint(
                ctx_a1
            )
            with pytest.raises(IdempotencyKeyReusedError):
                execute_idempotent_mutation(
                    harness.conn_a,
                    s,
                    bad_ctx,
                    now=T0 + timedelta(minutes=10),
                    mutation_fn=_detach_occurrence_mutation(
                        s,
                        user_id=USER_A,
                        title="Should never run",
                        occurrence_id=occ_id,
                        execution_counter=exec_a,
                    ),
                )
        assert exec_a[0] == 1
        assert _task_count(harness.conn_b, s, USER_A) == 1

        # 3. Different owner (USER_B) using the EXACT SAME idempotency_key
        #    executes completely independently!
        exec_b = [0]
        ctx_b = IdempotentRequestContext(
            user_id=USER_B,
            auth_epoch=1,
            idempotency_key=shared_key,
            operation="POST",
            normalized_path="/api/v1/occurrences/detach",
            target_id=_uuid(200),
            expected_version=1,
            display_timezone="UTC",
            payload={"title": "User B independent task"},
        )
        out_b = execute_idempotent_mutation(
            harness.conn_b,
            s,
            ctx_b,
            now=T0 + timedelta(minutes=12),
            mutation_fn=_detach_occurrence_mutation(
                s,
                user_id=USER_B,
                title="User B independent task",
                occurrence_id=_uuid(200),
                execution_counter=exec_b,
            ),
        )
        assert out_b.replayed is False
        assert out_b.response_body["task_id"] != out_1.response_body["task_id"]
        assert exec_b[0] == 1
        assert _task_count(harness.conn_a, s, USER_B) == 1


def test_concurrent_identical_requests_execute_exactly_one_mutation() -> None:
    """Two real PostgreSQL connections race with identical idempotency key:
    1. Deterministic lock-wait proof: conn_b blocks on PostgreSQL's unique
       reservation lock while conn_a runs, then replays conn_a's result.
    2. Symmetric barrier race: strictly 1 fresh execution + 1 replay, 1 task.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_idempotency_schema_objects(harness.conn_a, s)
        _seed_account(harness.conn_a, s, user_id=USER_A, auth_epoch=1)
        harness.conn_a.commit()

        # Part 1: Deterministic lock-wait + replay via pg_stat_activity
        occ_1 = _uuid(301)
        ctx_1 = IdempotentRequestContext(
            user_id=USER_A,
            auth_epoch=1,
            idempotency_key="idem-concurrent-deterministic",
            operation="POST",
            normalized_path="/api/v1/occurrences/detach",
            target_id=occ_1,
            expected_version=5,
            payload={"title": "Concurrent detach 1"},
        )
        reserved_a = Event()
        release_a = Event()
        exec_count_1 = [0]

        def _hold_reservation(_ledger_id: UUID) -> None:
            reserved_a.set()
            assert release_a.wait(timeout=3.0)

        pid_b = harness.backend_pid(harness.conn_b)
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_a = pool.submit(
                execute_idempotent_mutation,
                harness.conn_a,
                s,
                ctx_1,
                now=T0,
                mutation_fn=_detach_occurrence_mutation(
                    s,
                    user_id=USER_A,
                    title="Concurrent detach 1",
                    occurrence_id=occ_1,
                    execution_counter=exec_count_1,
                ),
                after_reservation_hook=_hold_reservation,
            )
            assert reserved_a.wait(timeout=3.0)

            fut_b = pool.submit(
                execute_idempotent_mutation,
                harness.conn_b,
                s,
                ctx_1,
                now=T0,
                mutation_fn=_detach_occurrence_mutation(
                    s,
                    user_id=USER_A,
                    title="Concurrent detach 1",
                    occurrence_id=occ_1,
                    execution_counter=exec_count_1,
                ),
            )
            # Confirm conn_b is genuinely blocked on PostgreSQL unique-index lock
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

            release_a.set()
            res_a = fut_a.result(timeout=3.0)
            res_b = fut_b.result(timeout=3.0)

        assert res_a.replayed is False
        assert res_b.replayed is True
        assert res_b.response_body == res_a.response_body
        assert exec_count_1[0] == 1
        assert _task_count(harness.conn_a, s, USER_A) == 1

        # Part 2: Symmetric barrier race -> strictly 1 executed, 1 replayed!
        occ_2 = _uuid(302)
        ctx_2 = IdempotentRequestContext(
            user_id=USER_A,
            auth_epoch=1,
            idempotency_key="idem-concurrent-barrier",
            operation="POST",
            normalized_path="/api/v1/occurrences/detach",
            target_id=occ_2,
            expected_version=6,
            payload={"title": "Barrier detach"},
        )
        barrier = Barrier(2)
        exec_count_2 = [0]

        def _race(conn: psycopg.Connection[Any]) -> IdempotentExecutionOutcome:
            barrier.wait(timeout=3.0)
            return execute_idempotent_mutation(
                conn,
                s,
                ctx_2,
                now=T0,
                mutation_fn=_detach_occurrence_mutation(
                    s,
                    user_id=USER_A,
                    title="Barrier detach",
                    occurrence_id=occ_2,
                    execution_counter=exec_count_2,
                ),
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_race, harness.conn_a)
            f2 = pool.submit(_race, harness.conn_b)
            r1, r2 = f1.result(timeout=3.0), f2.result(timeout=3.0)

        assert sorted([r1.replayed, r2.replayed]) == [False, True]
        assert r1.response_body == r2.response_body
        assert exec_count_2[0] == 1
        assert _task_count(harness.conn_a, s, USER_A) == 2


def test_failed_transaction_releases_reservation_for_safe_retry() -> None:
    """Verify:
    1. Injected pre-commit failure rolls back BOTH domain task and reservation;
       retrying with the exact same key succeeds cleanly (1 committed task).
    2. PostgreSQL constraint violation rolls back cleanly allowing safe retry.
    3. If a concurrent peer is blocked on a transaction that rolls back, the
       peer unblocks, claims the reservation, and commits cleanly!
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_idempotency_schema_objects(harness.conn_a, s)
        _seed_account(harness.conn_a, s, user_id=USER_A, auth_epoch=1)
        harness.conn_a.commit()

        occ_id = _uuid(401)
        ctx = IdempotentRequestContext(
            user_id=USER_A,
            auth_epoch=1,
            idempotency_key="idem-fail-then-retry",
            operation="POST",
            normalized_path="/api/v1/occurrences/detach",
            target_id=occ_id,
            payload={"title": "Retryable detach"},
        )
        exec_counter = [0]

        # 1. Fail after writing domain row + ledger row -> full rollback!
        with pytest.raises(InjectedIdempotentMutationError):
            execute_idempotent_mutation(
                harness.conn_a,
                s,
                ctx,
                now=T0,
                mutation_fn=_detach_occurrence_mutation(
                    s,
                    user_id=USER_A,
                    title="Retryable detach",
                    occurrence_id=occ_id,
                    execution_counter=exec_counter,
                ),
                fail_after_mutation=True,
            )
        assert _task_count(harness.conn_b, s, USER_A) == 0

        # Immediate safe retry with the SAME key succeeds!
        retry_out = execute_idempotent_mutation(
            harness.conn_b,
            s,
            ctx,
            now=T0 + timedelta(seconds=5),
            mutation_fn=_detach_occurrence_mutation(
                s,
                user_id=USER_A,
                title="Retryable detach",
                occurrence_id=occ_id,
                execution_counter=exec_counter,
            ),
        )
        assert retry_out.replayed is False
        assert _task_count(harness.conn_a, s, USER_A) == 1

        # 2. PostgreSQL CHECK constraint failure (blank title) rolls back cleanly
        ctx_check = IdempotentRequestContext(
            user_id=USER_A,
            auth_epoch=1,
            idempotency_key="idem-check-violation",
            operation="POST",
            normalized_path="/api/v1/tasks",
            payload={"title": "   "},
        )
        with pytest.raises(pg_errors.CheckViolation):
            execute_idempotent_mutation(
                harness.conn_a,
                s,
                ctx_check,
                now=T0,
                mutation_fn=_detach_occurrence_mutation(
                    s,
                    user_id=USER_A,
                    title="   ",
                    occurrence_id=_uuid(402),
                    execution_counter=exec_counter,
                ),
            )
        assert _task_count(harness.conn_b, s, USER_A) == 1

        # 3. Concurrent peer waiting on a failing transaction wakes up and succeeds!
        ctx_handoff = IdempotentRequestContext(
            user_id=USER_A,
            auth_epoch=1,
            idempotency_key="idem-concurrent-rollback-handoff",
            operation="POST",
            normalized_path="/api/v1/occurrences/detach",
            target_id=_uuid(403),
            payload={"title": "Handoff after rollback"},
        )
        reserved_a = Event()
        release_a = Event()
        pid_b = harness.backend_pid(harness.conn_b)

        def _hold_before_fail(_lid: UUID) -> None:
            reserved_a.set()
            assert release_a.wait(timeout=3.0)

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_a = pool.submit(
                execute_idempotent_mutation,
                harness.conn_a,
                s,
                ctx_handoff,
                now=T0,
                mutation_fn=_detach_occurrence_mutation(
                    s,
                    user_id=USER_A,
                    title="Handoff after rollback",
                    occurrence_id=_uuid(403),
                    execution_counter=exec_counter,
                ),
                after_reservation_hook=_hold_before_fail,
                fail_after_mutation=True,
            )
            assert reserved_a.wait(timeout=3.0)

            fut_b = pool.submit(
                execute_idempotent_mutation,
                harness.conn_b,
                s,
                ctx_handoff,
                now=T0,
                mutation_fn=_detach_occurrence_mutation(
                    s,
                    user_id=USER_A,
                    title="Handoff after rollback",
                    occurrence_id=_uuid(403),
                    execution_counter=exec_counter,
                ),
            )
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

            release_a.set()
            with pytest.raises(InjectedIdempotentMutationError):
                fut_a.result(timeout=3.0)
            res_b = fut_b.result(timeout=3.0)

        assert res_b.replayed is False
        assert _task_count(harness.conn_a, s, USER_A) == 2


def test_expiry_policy_authorization_before_replay_and_credential_hygiene() -> None:
    """Verify:
    - Documented 24h expiry policy: expired unpurged key fails closed with
      IdempotencyKeyExpiredError; batched SKIP LOCKED purge cleans expired rows
      without disturbing live rows.
    - Authorization fence runs BEFORE replay (revoked epoch or inactive account
      fails with UnauthorizedActorError and never replays).
    - Zero credentials/tokens/cookies/raw keys are stored in idempotency_ledger.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_idempotency_schema_objects(harness.conn_a, s)
        _seed_account(harness.conn_a, s, user_id=USER_A, auth_epoch=1)
        harness.conn_a.commit()

        raw_key = "idem-secret-hygiene-001"
        ctx = IdempotentRequestContext(
            user_id=USER_A,
            auth_epoch=1,
            idempotency_key=raw_key,
            operation="POST",
            normalized_path="/api/v1/occurrences/detach",
            target_id=_uuid(501),
            payload={
                "title": "Clean task",
                "password": "caller-leaked-password-must-not-persist",
            },
            raw_headers={
                "Authorization": "Bearer secret-bearer-999",
                "Cookie": "sessionid=secret-session-999",
            },
        )
        exec_counter = [0]
        out = execute_idempotent_mutation(
            harness.conn_a,
            s,
            ctx,
            now=T0,
            ttl=timedelta(hours=24),
            mutation_fn=_detach_occurrence_mutation(
                s,
                user_id=USER_A,
                title="Clean task",
                occurrence_id=_uuid(501),
                execution_counter=exec_counter,
            ),
        )
        assert out.replayed is False
        # Strict allowlist kept Content-Type/ETag and stripped Authorization/Set-Cookie
        assert out.response_headers == {
            "content-type": "application/json",
            "etag": '"v1"',
        }

        # Inspect raw PostgreSQL ledger row: ZERO credentials or raw key stored!
        with harness.conn_b.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    SELECT key_digest, response_body::TEXT, response_headers::TEXT
                    FROM {}.idempotency_ledger
                    WHERE id = %s
                    """
                ).format(sql.Identifier(s)),
                (out.ledger_id,),
            )
            row = cur.fetchone()
        harness.conn_b.commit()
        assert row is not None
        raw_digest, body_text, headers_text = row
        combined = f"{body_text} {headers_text}"
        for forbidden in (
            raw_key,
            "super-secret-token",
            "secret-cookie-value",
            "secret-bearer-999",
            "secret-session-999",
            "caller-leaked-password",
            "authorization",
            "set-cookie",
        ):
            assert forbidden not in combined.lower()
            assert forbidden.encode("utf-8") not in bytes(raw_digest)

        # Attempting to persist a credential field inside response_body fails closed!
        def _leaky_mutation(
            _cur: psycopg.Cursor[Any],
        ) -> tuple[int, dict[str, Any], dict[str, str]]:
            return (200, {"access_token": "leaked-jwt"}, {})

        with pytest.raises(UnsafeReplayPayloadError):
            execute_idempotent_mutation(
                harness.conn_a,
                s,
                IdempotentRequestContext(
                    user_id=USER_A,
                    auth_epoch=1,
                    idempotency_key="idem-leaky-response",
                    operation="POST",
                    normalized_path="/api/v1/tasks",
                    payload={"title": "Leaky"},
                ),
                now=T0,
                mutation_fn=_leaky_mutation,
            )

        # Authorization checked BEFORE replay: stale auth_epoch -> rejected!
        with pytest.raises(UnauthorizedActorError):
            execute_idempotent_mutation(
                harness.conn_b,
                s,
                IdempotentRequestContext(
                    user_id=USER_A,
                    auth_epoch=999,
                    idempotency_key=raw_key,
                    operation="POST",
                    normalized_path="/api/v1/occurrences/detach",
                    target_id=_uuid(501),
                    payload={"title": "Clean task"},
                ),
                now=T0 + timedelta(minutes=1),
                mutation_fn=_detach_occurrence_mutation(
                    s,
                    user_id=USER_A,
                    title="Clean task",
                    occurrence_id=_uuid(501),
                    execution_counter=exec_counter,
                ),
            )

        # Deactivating account blocks replay even with previously valid epoch!
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "UPDATE {}.accounts SET is_active = FALSE WHERE user_id = %s"
                ).format(sql.Identifier(s)),
                (USER_A,),
            )
        harness.conn_a.commit()
        with pytest.raises(UnauthorizedActorError):
            execute_idempotent_mutation(
                harness.conn_b,
                s,
                ctx,
                now=T0 + timedelta(minutes=2),
                mutation_fn=_detach_occurrence_mutation(
                    s,
                    user_id=USER_A,
                    title="Clean task",
                    occurrence_id=_uuid(501),
                    execution_counter=exec_counter,
                ),
            )

        # Re-activate account and test documented 24h expiry policy:
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "UPDATE {}.accounts SET is_active = TRUE WHERE user_id = %s"
                ).format(sql.Identifier(s)),
                (USER_A,),
            )
        harness.conn_a.commit()

        after_ttl = T0 + timedelta(hours=24, seconds=1)
        with pytest.raises(IdempotencyKeyExpiredError):
            execute_idempotent_mutation(
                harness.conn_b,
                s,
                ctx,
                now=after_ttl,
                mutation_fn=_detach_occurrence_mutation(
                    s,
                    user_id=USER_A,
                    title="Clean task",
                    occurrence_id=_uuid(501),
                    execution_counter=exec_counter,
                ),
            )
        # Task count did NOT increase on expired key rejection!
        assert _task_count(harness.conn_b, s, USER_A) == 1

        # Batched SKIP LOCKED purge cleans expired key while leaving fresh keys
        fresh_ctx = IdempotentRequestContext(
            user_id=USER_A,
            auth_epoch=1,
            idempotency_key="idem-still-fresh",
            operation="POST",
            normalized_path="/api/v1/occurrences/detach",
            target_id=_uuid(502),
            payload={"title": "Fresh task"},
        )
        execute_idempotent_mutation(
            harness.conn_a,
            s,
            fresh_ctx,
            now=after_ttl,
            ttl=timedelta(hours=24),
            mutation_fn=_detach_occurrence_mutation(
                s,
                user_id=USER_A,
                title="Fresh task",
                occurrence_id=_uuid(502),
                execution_counter=exec_counter,
            ),
        )
        purged = purge_expired_idempotency_keys(
            harness.conn_b, s, now=after_ttl, batch_size=50
        )
        assert purged == 1
        assert harness.public_table_count() == 0
