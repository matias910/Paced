from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from uuid import UUID

import pytest
from django.contrib.auth.hashers import check_password
from psycopg import sql

from verification.postgres.account_revocation_races import (
    InjectedRevocationFailureError,
    InvalidCredentialsError,
    IrreversibleAcknowledgementRequiredError,
    PasswordPolicyError,
    RevocationFailureStage,
    RevokedAuthorityError,
    SamePasswordError,
    attempt_fenced_domain_write,
    attempt_fenced_login,
    attempt_fenced_recovery_reset,
    change_password_atomically,
    create_account_revocation_schema_objects,
    delete_account_atomically,
    seed_full_account_footprint,
    snapshot_all_tables,
)
from verification.postgres.harness import open_postgres_verification_harness


def _uuid(n: int) -> UUID:
    return UUID(int=0xFC000000_0000_4000_8000_000000000000 + n)


USER_A = _uuid(1)
USER_B = _uuid(2)
T0 = datetime(2027, 4, 1, 12, 0, tzinfo=timezone.utc)
PW_A_OLD = "alpha-original-passphrase-2027!"
PW_A_NEW = "alpha-rotated-passphrase-2027!!"
PW_B = "beta-untouched-passphrase-2027!"


def test_password_change_revokes_all_sessions_rejects_invalid_and_rolls_back() -> None:
    """Verify:
    - Invalid password / same password / short password leave ALL 17 tables unchanged.
    - Mid-operation failures roll back completely across all tables.
    - Successful password change atomically updates hash, increments auth_epoch,
      deletes ALL owned sessions + native django_session rows, revokes recovery
      grants/challenges/outbox, and leaves User B 100% untouched.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_account_revocation_schema_objects(harness.conn_a, s)
        fp_a = seed_full_account_footprint(
            harness.conn_a,
            s,
            user_id=USER_A,
            email="alice@example.com",
            raw_password=PW_A_OLD,
            now=T0,
            id_base=100,
        )
        fp_b = seed_full_account_footprint(
            harness.conn_a,
            s,
            user_id=USER_B,
            email="bob@example.com",
            raw_password=PW_B,
            now=T0,
            id_base=200,
        )
        baseline = snapshot_all_tables(harness.conn_b, s)

        # 1. Invalid password, identical password, and policy violations -> 0 changes
        with pytest.raises(InvalidCredentialsError):
            change_password_atomically(
                harness.conn_a,
                s,
                user_id=USER_A,
                current_password="wrong-current-password!",
                new_password=PW_A_NEW,
                now=T0,
            )
        with pytest.raises(SamePasswordError):
            change_password_atomically(
                harness.conn_a,
                s,
                user_id=USER_A,
                current_password=PW_A_OLD,
                new_password=PW_A_OLD,
                now=T0,
            )
        with pytest.raises(PasswordPolicyError):
            change_password_atomically(
                harness.conn_a,
                s,
                user_id=USER_A,
                current_password=PW_A_OLD,
                new_password="too-short",
                now=T0,
            )
        assert snapshot_all_tables(harness.conn_b, s) == baseline

        # 2. Mid-operation failures roll back completely
        for stage in (
            RevocationFailureStage.AFTER_PASSWORD_UPDATE,
            RevocationFailureStage.AFTER_SESSION_REVOKE,
            RevocationFailureStage.BEFORE_COMMIT,
        ):
            with pytest.raises(InjectedRevocationFailureError):
                change_password_atomically(
                    harness.conn_a,
                    s,
                    user_id=USER_A,
                    current_password=PW_A_OLD,
                    new_password=PW_A_NEW,
                    now=T0,
                    fail_at=stage,
                )
            assert snapshot_all_tables(harness.conn_b, s) == baseline

        # 3. Successful password change revokes ALL of User A's sessions & recovery
        out = change_password_atomically(
            harness.conn_a,
            s,
            user_id=USER_A,
            current_password=PW_A_OLD,
            new_password=PW_A_NEW,
            now=T0 + timedelta(minutes=1),
        )
        assert (out.previous_epoch, out.new_epoch) == (1, 2)
        assert out.revoked_session_count == 2
        assert out.revoked_grant_count == 1
        assert out.invalidated_challenge_count == 1

        after = snapshot_all_tables(harness.conn_b, s)
        # User A password hash rotated; old password rejected, new password accepted
        user_hashes = {r[0]: r[2] for r in after["users"]}
        assert check_password(PW_A_NEW, user_hashes[USER_A]) is True
        assert check_password(PW_A_OLD, user_hashes[USER_A]) is False
        assert check_password(PW_B, user_hashes[USER_B]) is True

        # User A has ZERO sessions in authenticated_sessions & django_session;
        # User B still has both sessions intact!
        assert {r[1] for r in after["authenticated_sessions"]} == {USER_B}
        assert {r[0] for r in after["django_session"]} == set(fp_b["session_keys"])

        # User A's recovery grant revoked, challenge invalidated, outbox scrubbed
        outbox_by_id = {r[0]: (r[2], r[3]) for r in after["recovery_mail_outbox"]}
        assert outbox_by_id[fp_a["outbox_id"]] == (None, "canceled")
        assert outbox_by_id[fp_b["outbox_id"]] == (
            b"aead-ciphertext-bytes",
            "pending",
        )

        # User A's prior sessions and pre-change grant are rejected; User B works!
        for old_sk in fp_a["session_keys"]:
            with pytest.raises(RevokedAuthorityError):
                attempt_fenced_domain_write(
                    harness.conn_b,
                    s,
                    user_id=USER_A,
                    session_key=old_sk,
                    task_id=fp_a["task_id"],
                    new_title="Stale session write",
                )
        with pytest.raises(RevokedAuthorityError):
            attempt_fenced_recovery_reset(
                harness.conn_b,
                s,
                user_id=USER_A,
                grant_id=fp_a["grant_id"],
                new_password="hijack-after-change-2027!",
                now=T0 + timedelta(minutes=2),
            )
        assert (
            attempt_fenced_domain_write(
                harness.conn_b,
                s,
                user_id=USER_B,
                session_key=fp_b["session_keys"][0],
                task_id=fp_b["task_id"],
                new_title="Bob unaffected",
            )
            == 2
        )


def test_account_deletion_purges_all_records_rolls_back_and_blocks_resurrection() -> (
    None
):
    """Verify:
    - Invalid password or missing acknowledgement leaves all state unchanged.
    - Mid-operation deletion failures roll back completely across all 17 tables.
    - Successful account deletion removes EVERY owned domain & technical row
      including native django_session and idempotency_ledger, preserves User B
      and shared IP rate buckets untouched.
    - Delayed native session writes / logins / domain writes / recovery resets
      cannot resurrect the deleted account.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_account_revocation_schema_objects(harness.conn_a, s)
        fp_a = seed_full_account_footprint(
            harness.conn_a,
            s,
            user_id=USER_A,
            email="alice@example.com",
            raw_password=PW_A_OLD,
            now=T0,
            id_base=300,
        )
        fp_b = seed_full_account_footprint(
            harness.conn_a,
            s,
            user_id=USER_B,
            email="bob@example.com",
            raw_password=PW_B,
            now=T0,
            id_base=400,
        )
        # Add a shared IP aggregate rate bucket (NOT owned by User A -> survives!)
        shared_ip_bucket_id = _uuid(777)
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "INSERT INTO {}.auth_rate_buckets "
                    "(id, user_id, target_digest, scope_kind, operation, count) "
                    "VALUES (%s, NULL, %s, 'ip_digest', 'login', 3)"
                ).format(sql.Identifier(s)),
                (shared_ip_bucket_id, b"shared-ip-digest"),
            )
        harness.conn_a.commit()
        baseline = snapshot_all_tables(harness.conn_b, s)

        # 1. Wrong password & missing acknowledgement -> 0 changes
        with pytest.raises(InvalidCredentialsError):
            delete_account_atomically(
                harness.conn_a,
                s,
                user_id=USER_A,
                current_password="wrong-password!",
                acknowledge_irreversible=True,
            )
        with pytest.raises(IrreversibleAcknowledgementRequiredError):
            delete_account_atomically(
                harness.conn_a,
                s,
                user_id=USER_A,
                current_password=PW_A_OLD,
                acknowledge_irreversible=False,
            )
        assert snapshot_all_tables(harness.conn_b, s) == baseline

        # 2. Mid-operation injected failures roll back EVERY table cleanly!
        for stage in (
            RevocationFailureStage.AFTER_SESSION_REVOKE,
            RevocationFailureStage.AFTER_IDEMPOTENCY_PURGE,
            RevocationFailureStage.AFTER_DOMAIN_DELETE,
            RevocationFailureStage.BEFORE_COMMIT,
        ):
            with pytest.raises(InjectedRevocationFailureError):
                delete_account_atomically(
                    harness.conn_a,
                    s,
                    user_id=USER_A,
                    current_password=PW_A_OLD,
                    acknowledge_irreversible=True,
                    fail_at=stage,
                )
            assert snapshot_all_tables(harness.conn_b, s) == baseline

        # 3. Successful deletion removes EVERY owned row for User A!
        del_out = delete_account_atomically(
            harness.conn_a,
            s,
            user_id=USER_A,
            current_password=PW_A_OLD,
            acknowledge_irreversible=True,
        )
        assert del_out.deleted_sessions == 2
        assert del_out.deleted_idempotency_rows == 1
        assert del_out.deleted_tasks == 1
        assert del_out.deleted_series == 1
        assert del_out.deleted_categories == 1

        after = snapshot_all_tables(harness.conn_b, s)
        # ZERO rows remain for USER_A anywhere (including idempotency & sessions!)
        assert [r[0] for r in after["users"]] == [USER_B]
        assert [r[0] for r in after["account_security"]] == [USER_B]
        assert {r[0] for r in after["django_session"]} == set(fp_b["session_keys"])
        assert {r[1] for r in after["authenticated_sessions"]} == {USER_B}
        assert {r[1] for r in after["idempotency_ledger"]} == {USER_B}
        assert {r[1] for r in after["categories"]} == {USER_B}
        assert {r[1] for r in after["recurring_series"]} == {USER_B}
        assert {r[1] for r in after["recurrence_segments"]} == {USER_B}
        assert {r[1] for r in after["recurrence_segment_sources"]} == {USER_B}
        assert {r[1] for r in after["recurrence_exclusion_ranges"]} == {USER_B}
        assert {r[1] for r in after["occurrence_states"]} == {USER_B}
        assert {r[1] for r in after["reminders"]} == {USER_B}
        assert {r[1] for r in after["tasks"]} == {USER_B}
        assert {r[1] for r in after["recovery_challenges"]} == {USER_B}
        assert {r[1] for r in after["reset_grants"]} == {USER_B}
        assert [r[0] for r in after["recovery_mail_outbox"]] == [fp_b["outbox_id"]]
        # User A's account & email rate buckets purged; User B + shared IP survive!
        remaining_buckets = {r[0] for r in after["auth_rate_buckets"]}
        assert shared_ip_bucket_id in remaining_buckets
        assert all(r[1] != USER_A for r in after["auth_rate_buckets"])
        assert all(r[2] != fp_a["target_digest"] for r in after["auth_rate_buckets"])

        # 4. Delayed operations CANNOT resurrect the deleted account:
        #    - Delayed native django_session save carrying old key
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "INSERT INTO {}.django_session "
                    "(session_key, session_data, expire_date) VALUES (%s, %s, %s)"
                ).format(sql.Identifier(s)),
                (
                    fp_a["session_keys"][0],
                    f"delayed:{USER_A}",
                    T0 + timedelta(days=7),
                ),
            )
        harness.conn_a.commit()

        with pytest.raises(RevokedAuthorityError):
            attempt_fenced_domain_write(
                harness.conn_b,
                s,
                user_id=USER_A,
                session_key=fp_a["session_keys"][0],
                task_id=fp_a["task_id"],
                new_title="Resurrection write",
            )
        with pytest.raises(InvalidCredentialsError):
            attempt_fenced_login(
                harness.conn_b,
                s,
                user_id=USER_A,
                raw_password=PW_A_OLD,
                now=T0 + timedelta(minutes=5),
            )
        with pytest.raises(RevokedAuthorityError):
            attempt_fenced_recovery_reset(
                harness.conn_b,
                s,
                user_id=USER_A,
                grant_id=fp_a["grant_id"],
                new_password="resurrect-account-2027!!",
                now=T0 + timedelta(minutes=5),
            )
        # User B's account remains 100% healthy!
        assert (
            attempt_fenced_login(
                harness.conn_b,
                s,
                user_id=USER_B,
                raw_password=PW_B,
                now=T0 + timedelta(minutes=5),
            )
            is not None
        )


def test_concurrent_writes_login_and_recovery_cannot_bypass_revocation_or_deletion() -> (  # noqa: E501
    None
):
    """Real dual-connection PostgreSQL concurrency races:
    1. Password change holding exclusive account_security fence vs concurrent
       domain write -> domain write blocks on FOR SHARE, wakes after commit,
       fails closed with RevokedAuthorityError.
    2. Password change holding exclusive fence vs concurrent recovery reset
       using pre-change grant -> reset blocks on FOR UPDATE, wakes after commit,
       fails closed with RevokedAuthorityError.
    3. Account deletion holding exclusive fence vs concurrent login with old
       valid password -> login blocks on FOR UPDATE, wakes after deletion,
       fails closed with InvalidCredentialsError (0 new sessions created).
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_account_revocation_schema_objects(harness.conn_a, s)
        fp_a = seed_full_account_footprint(
            harness.conn_a,
            s,
            user_id=USER_A,
            email="alice@example.com",
            raw_password=PW_A_OLD,
            now=T0,
            id_base=500,
        )
        pid_b = harness.backend_pid(harness.conn_b)

        # Race 1: Password change vs concurrent domain write
        fenced_1 = Event()
        release_1 = Event()

        def _hold_1() -> None:
            fenced_1.set()
            assert release_1.wait(timeout=3.0)

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_pw = pool.submit(
                change_password_atomically,
                harness.conn_a,
                s,
                user_id=USER_A,
                current_password=PW_A_OLD,
                new_password=PW_A_NEW,
                now=T0 + timedelta(minutes=1),
                after_exclusive_fence_hook=_hold_1,
            )
            assert fenced_1.wait(timeout=3.0)

            fut_write = pool.submit(
                attempt_fenced_domain_write,
                harness.conn_b,
                s,
                user_id=USER_A,
                session_key=fp_a["session_keys"][0],
                task_id=fp_a["task_id"],
                new_title="Race bypass write",
            )
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

            release_1.set()
            pw_out = fut_pw.result(timeout=3.0)
            with pytest.raises(RevokedAuthorityError):
                fut_write.result(timeout=3.0)

        assert pw_out.new_epoch == 2

        # Race 2: Second password change vs concurrent recovery reset on epoch 2!
        # Seed a fresh epoch-2 grant, then race password change against reset.
        chal_2 = _uuid(810)
        grant_2 = _uuid(811)
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "INSERT INTO {}.recovery_challenges "
                    "(id, user_id, target_digest, issued_auth_epoch, state) "
                    "VALUES (%s, %s, %s, 2, 'verified')"
                ).format(sql.Identifier(s)),
                (chal_2, USER_A, fp_a["target_digest"]),
            )
            cur.execute(
                sql.SQL(
                    "INSERT INTO {}.reset_grants "
                    "(id, user_id, challenge_id, issued_auth_epoch) "
                    "VALUES (%s, %s, %s, 2)"
                ).format(sql.Identifier(s)),
                (grant_2, USER_A, chal_2),
            )
        harness.conn_a.commit()

        pw_3 = "alpha-third-passphrase-2027!!!!"
        fenced_2 = Event()
        release_2 = Event()

        def _hold_2() -> None:
            fenced_2.set()
            assert release_2.wait(timeout=3.0)

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_pw2 = pool.submit(
                change_password_atomically,
                harness.conn_a,
                s,
                user_id=USER_A,
                current_password=PW_A_NEW,
                new_password=pw_3,
                now=T0 + timedelta(minutes=2),
                after_exclusive_fence_hook=_hold_2,
            )
            assert fenced_2.wait(timeout=3.0)

            fut_reset = pool.submit(
                attempt_fenced_recovery_reset,
                harness.conn_b,
                s,
                user_id=USER_A,
                grant_id=grant_2,
                new_password="stale-grant-override-2027!!",
                now=T0 + timedelta(minutes=2),
            )
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

            release_2.set()
            pw2_out = fut_pw2.result(timeout=3.0)
            with pytest.raises(RevokedAuthorityError):
                fut_reset.result(timeout=3.0)

        assert pw2_out.new_epoch == 3

        # Race 3: Account deletion vs concurrent login with valid password pw_3!
        fenced_3 = Event()
        release_3 = Event()

        def _hold_3() -> None:
            fenced_3.set()
            assert release_3.wait(timeout=3.0)

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_del = pool.submit(
                delete_account_atomically,
                harness.conn_a,
                s,
                user_id=USER_A,
                current_password=pw_3,
                acknowledge_irreversible=True,
                after_exclusive_fence_hook=_hold_3,
            )
            assert fenced_3.wait(timeout=3.0)

            fut_login = pool.submit(
                attempt_fenced_login,
                harness.conn_b,
                s,
                user_id=USER_A,
                raw_password=pw_3,
                now=T0 + timedelta(minutes=3),
            )
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

            release_3.set()
            fut_del.result(timeout=3.0)
            with pytest.raises(InvalidCredentialsError):
                fut_login.result(timeout=3.0)

        # ZERO users and ZERO sessions left behind after deletion!
        final = snapshot_all_tables(harness.conn_a, s)
        assert final["users"] == ()
        assert final["authenticated_sessions"] == ()
        assert final["django_session"] == ()
        assert harness.public_schema_unchanged()
