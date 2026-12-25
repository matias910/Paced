from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from typing import Any
from uuid import UUID

import psycopg
import pytest
from django.contrib.auth.hashers import check_password, make_password
from psycopg import sql

from verification.postgres.harness import open_postgres_verification_harness
from verification.postgres.recovery_outbox import (
    DomainAuthorityDeniedError,
    InjectedRecoveryFailureError,
    OutboxIntegrityError,
    RecoveryCooldownError,
    RecoveryFailureStage,
    RecoveryPasswordPolicyError,
    RecoveryVerificationFailedError,
    ResetGrantInvalidError,
    assert_token_cannot_authorize_domain_request,
    cancel_recovery_challenge,
    claim_next_outbox_message,
    consume_reset_grant_and_reset_password,
    create_recovery_schema_objects,
    decrypt_outbox_payload,
    encrypt_outbox_payload,
    request_password_recovery,
    verify_recovery_code,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0xFD000000_0000_4000_8000_000000000000 + n)


USER_1 = _uuid(1)
T0 = datetime(2027, 5, 1, 12, 0, tzinfo=timezone.utc)
PW_OLD = "recovery-original-password-2027!"
PW_NEW = "recovery-fresh-new-password-2027!"


def _seed_user_with_sessions(
    conn: psycopg.Connection[Any],
    schema: str,
    *,
    user_id: UUID,
    email: str,
    raw_password: str,
) -> tuple[str, str]:
    s = sql.Identifier(schema)
    sk1, sk2 = f"rec_sess_1_{user_id.hex[:8]}", f"rec_sess_2_{user_id.hex[:8]}"
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.users (id, email, password_hash, is_active) "
                "VALUES (%s, %s, %s, TRUE)"
            ).format(s=s),
            (user_id, email, make_password(raw_password)),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.account_security (user_id, auth_epoch, updated_at) "
                "VALUES (%s, 1, %s)"
            ).format(s=s),
            (user_id, T0),
        )
        for idx, sk in enumerate((sk1, sk2), start=1):
            cur.execute(
                sql.SQL(
                    "INSERT INTO {s}.django_session "
                    "(session_key, session_data, expire_date) VALUES (%s, %s, %s)"
                ).format(s=s),
                (sk, f"data:{user_id}", T0 + timedelta(days=7)),
            )
            cur.execute(
                sql.SQL(
                    "INSERT INTO {s}.authenticated_sessions "
                    "(id, user_id, session_key, issued_auth_epoch) "
                    "VALUES (%s, %s, %s, 1)"
                ).format(s=s),
                (_uuid(50 + idx), user_id, sk),
            )
    conn.commit()
    return sk1, sk2


def test_six_digit_code_expiry_cooldown_five_attempts_and_real_vs_decoy() -> None:
    """Verify:
    - 6-digit zero-padded code, 60-second resend cooldown, 10-minute code expiry.
    - 5 invalid attempts atomically invalidate the challenge (even the correct
      code fails on attempt 6!).
    - Real vs decoy accounts return identical neutral response shapes; decoy
      queues ZERO outbox messages and can never issue a valid reset grant.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_recovery_schema_objects(harness.conn_a, s)
        _seed_user_with_sessions(
            harness.conn_a,
            s,
            user_id=USER_1,
            email="alice@example.com",
            raw_password=PW_OLD,
        )

        # 1. Real account recovery request
        real_cap = request_password_recovery(
            harness.conn_a, s, email="Alice@Example.com", now=T0
        )
        assert real_cap.is_decoy is False
        assert real_cap.response.accepted is True
        assert real_cap.response.resend_after_seconds == 60
        assert real_cap.issued_code_for_test is not None
        assert len(real_cap.issued_code_for_test) == 6
        assert real_cap.issued_code_for_test.isdigit()

        # 2. Decoy (nonexistent email) returns IDENTICAL neutral response shape
        #    and queues ZERO outbox entries!
        decoy_cap = request_password_recovery(
            harness.conn_a, s, email="nonexistent@example.com", now=T0
        )
        assert decoy_cap.is_decoy is True
        assert decoy_cap.response.accepted == real_cap.response.accepted
        assert (
            decoy_cap.response.resend_after_seconds
            == real_cap.response.resend_after_seconds
        )
        with harness.conn_b.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT COUNT(*) FROM {}.recovery_mail_outbox "
                    "WHERE challenge_id = %s"
                ).format(sql.Identifier(s)),
                (decoy_cap.response.challenge_id,),
            )
            assert cur.fetchone() == (0,)
        harness.conn_b.commit()

        # Decoy challenge can NEVER issue a valid grant!
        with pytest.raises(RecoveryVerificationFailedError):
            verify_recovery_code(
                harness.conn_b,
                s,
                challenge_id=decoy_cap.response.challenge_id,
                code="000000",
                now=T0 + timedelta(seconds=5),
            )

        # 3. 60-second resend cooldown enforced (59s fails; 60s succeeds and
        #    invalidates old challenge + cancels old outbox!)
        with pytest.raises(RecoveryCooldownError):
            request_password_recovery(
                harness.conn_a,
                s,
                email="alice@example.com",
                now=T0 + timedelta(seconds=59),
            )

        resent = request_password_recovery(
            harness.conn_a,
            s,
            email="alice@example.com",
            now=T0 + timedelta(seconds=60),
        )
        assert resent.response.challenge_id != real_cap.response.challenge_id
        # Old challenge & its code are invalidated immediately!
        with pytest.raises(RecoveryVerificationFailedError):
            verify_recovery_code(
                harness.conn_b,
                s,
                challenge_id=real_cap.response.challenge_id,
                code=real_cap.issued_code_for_test,
                now=T0 + timedelta(seconds=61),
            )

        # 4. Five invalid attempts atomically invalidate the active challenge!
        wrong_code = "000000" if resent.issued_code_for_test != "000000" else "999999"
        for attempt_num in range(1, 6):
            with pytest.raises(RecoveryVerificationFailedError):
                verify_recovery_code(
                    harness.conn_b,
                    s,
                    challenge_id=resent.response.challenge_id,
                    code=wrong_code,
                    now=T0 + timedelta(seconds=60 + attempt_num),
                )
        # Attempt 6 with the ACTUAL correct code fails closed (invalidated)!
        assert resent.issued_code_for_test is not None
        with pytest.raises(RecoveryVerificationFailedError, match="no longer active"):
            verify_recovery_code(
                harness.conn_b,
                s,
                challenge_id=resent.response.challenge_id,
                code=resent.issued_code_for_test,
                now=T0 + timedelta(seconds=70),
            )

        # 5. Ten-minute code expiration!
        exp_cap = request_password_recovery(
            harness.conn_a,
            s,
            email="alice@example.com",
            now=T0 + timedelta(minutes=2),
        )
        assert exp_cap.issued_code_for_test is not None
        with pytest.raises(RecoveryVerificationFailedError, match="expired"):
            verify_recovery_code(
                harness.conn_b,
                s,
                challenge_id=exp_cap.response.challenge_id,
                code=exp_cap.issued_code_for_test,
                now=T0 + timedelta(minutes=12),
            )


def test_concurrent_verification_single_use_grant_session_revocation_and_rollback() -> (  # noqa: E501
    None
):
    """Verify:
    - Barrier-synchronized concurrent code verification on 2 real PG connections
      issues strictly ONE valid grant (zero duplicate grants!).
    - Reset grant cannot authorize normal domain routes.
    - Password policy failure does NOT burn the grant; rollback on injected
      failure leaves password, grant, and sessions completely untouched.
    - Concurrent reset consumption executes strictly ONCE and revokes ALL
      existing sessions (authenticated_sessions + native django_session).
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_recovery_schema_objects(harness.conn_a, s)
        _seed_user_with_sessions(
            harness.conn_a,
            s,
            user_id=USER_1,
            email="bob@example.com",
            raw_password=PW_OLD,
        )

        # Rollback on request failure leaves zero challenges & zero outbox rows!
        with pytest.raises(InjectedRecoveryFailureError):
            request_password_recovery(
                harness.conn_a,
                s,
                email="bob@example.com",
                now=T0,
                fail_at=RecoveryFailureStage.AFTER_CHALLENGE_INSERT,
            )
        with harness.conn_b.cursor() as cur:
            cur.execute(
                sql.SQL("SELECT COUNT(*) FROM {}.recovery_challenges").format(
                    sql.Identifier(s)
                )
            )
            assert cur.fetchone() == (0,)
        harness.conn_b.commit()

        cap = request_password_recovery(
            harness.conn_a, s, email="bob@example.com", now=T0
        )
        assert cap.issued_code_for_test is not None

        # Rollback on verify failure leaves challenge active & 0 grants!
        with pytest.raises(InjectedRecoveryFailureError):
            verify_recovery_code(
                harness.conn_a,
                s,
                challenge_id=cap.response.challenge_id,
                code=cap.issued_code_for_test,
                now=T0 + timedelta(seconds=10),
                fail_at=RecoveryFailureStage.AFTER_GRANT_INSERT,
            )
        with harness.conn_b.cursor() as cur:
            cur.execute(
                sql.SQL("SELECT COUNT(*) FROM {}.reset_grants").format(
                    sql.Identifier(s)
                )
            )
            assert cur.fetchone() == (0,)
        harness.conn_b.commit()

        # 1. Concurrent verification race -> strictly ONE valid grant issued!
        verify_barrier = Barrier(2)

        def _verify_worker(conn: psycopg.Connection[Any]) -> tuple[str, Any]:
            verify_barrier.wait(timeout=3.0)
            try:
                out = verify_recovery_code(
                    conn,
                    s,
                    challenge_id=cap.response.challenge_id,
                    code=cap.issued_code_for_test or "",
                    now=T0 + timedelta(seconds=15),
                )
                return ("issued", out)
            except RecoveryVerificationFailedError as exc:
                return ("rejected", exc)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_verify_worker, harness.conn_a)
            f2 = pool.submit(_verify_worker, harness.conn_b)
            outcomes = [f1.result(timeout=3.0), f2.result(timeout=3.0)]

        issued_list = [p for st, p in outcomes if st == "issued"]
        rejected_list = [p for st, p in outcomes if st == "rejected"]
        assert len(issued_list) == 1
        assert len(rejected_list) == 1
        grant_token = issued_list[0].raw_grant_token

        # 2. Reset grant CANNOT authorize normal domain requests!
        with pytest.raises(DomainAuthorityDeniedError):
            assert_token_cannot_authorize_domain_request(
                harness.conn_a, s, presented_token=grant_token
            )

        # 3. Password validation failure does NOT consume the grant!
        with pytest.raises(RecoveryPasswordPolicyError):
            consume_reset_grant_and_reset_password(
                harness.conn_a,
                s,
                raw_grant_token=grant_token,
                new_password="short",
                now=T0 + timedelta(seconds=20),
            )

        # 4. Injected mid-reset failure rolls back password, grant, and sessions!
        with pytest.raises(InjectedRecoveryFailureError):
            consume_reset_grant_and_reset_password(
                harness.conn_a,
                s,
                raw_grant_token=grant_token,
                new_password=PW_NEW,
                now=T0 + timedelta(seconds=25),
                fail_at=RecoveryFailureStage.AFTER_PASSWORD_RESET_BEFORE_COMMIT,
            )
        with harness.conn_b.cursor() as cur:
            cur.execute(
                sql.SQL("SELECT password_hash FROM {}.users WHERE id = %s").format(
                    sql.Identifier(s)
                ),
                (USER_1,),
            )
            pw_row = cur.fetchone()
            assert pw_row is not None and check_password(PW_OLD, pw_row[0])
            cur.execute(
                sql.SQL("SELECT COUNT(*) FROM {}.authenticated_sessions").format(
                    sql.Identifier(s)
                )
            )
            assert cur.fetchone() == (2,)
        harness.conn_b.commit()

        # 5. Concurrent single-use grant consumption race -> strictly ONE succeeds!
        reset_barrier = Barrier(2)

        def _reset_worker(
            conn: psycopg.Connection[Any], new_pw: str
        ) -> tuple[str, Any]:
            reset_barrier.wait(timeout=3.0)
            try:
                res = consume_reset_grant_and_reset_password(
                    conn,
                    s,
                    raw_grant_token=grant_token,
                    new_password=new_pw,
                    now=T0 + timedelta(seconds=30),
                )
                return ("ok", res)
            except ResetGrantInvalidError as exc:
                return ("rejected", exc)

        with ThreadPoolExecutor(max_workers=2) as pool:
            r1 = pool.submit(_reset_worker, harness.conn_a, PW_NEW)
            r2 = pool.submit(
                _reset_worker, harness.conn_b, "recovery-second-competitor-2027!"
            )
            reset_outcomes = [r1.result(timeout=3.0), r2.result(timeout=3.0)]

        ok_resets = [p for st, p in reset_outcomes if st == "ok"]
        rej_resets = [p for st, p in reset_outcomes if st == "rejected"]
        assert len(ok_resets) == 1
        assert len(rej_resets) == 1
        assert ok_resets[0].new_auth_epoch == 2
        assert ok_resets[0].revoked_session_count == 2

        # All previous sessions (mapping + native django_session) are GONE!
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL("SELECT COUNT(*) FROM {}.authenticated_sessions").format(
                    sql.Identifier(s)
                )
            )
            assert cur.fetchone() == (0,)
            cur.execute(
                sql.SQL("SELECT COUNT(*) FROM {}.django_session").format(
                    sql.Identifier(s)
                )
            )
            assert cur.fetchone() == (0,)
        harness.conn_a.commit()


def test_encrypted_outbox_integrity_expired_suppression_and_cancellation() -> None:
    """Verify:
    - Raw outbox database bytes contain ZERO plaintext email or 6-digit code.
    - Tampering with ciphertext or AAD raises OutboxIntegrityError.
    - Claiming an active outbox message decrypts exact recipient + code and
      scrubs `encrypted_payload` to NULL on terminal state `'sent'`.
    - Expired or canceled outbox messages are suppressed & scrubbed (never sent).
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_recovery_schema_objects(harness.conn_a, s)
        _seed_user_with_sessions(
            harness.conn_a,
            s,
            user_id=USER_1,
            email="carol@example.com",
            raw_password=PW_OLD,
        )

        # 1. Verify raw DB outbox payload is encrypted (no plaintext email/code!)
        cap_1 = request_password_recovery(
            harness.conn_a, s, email="carol@example.com", now=T0
        )
        assert cap_1.issued_code_for_test is not None
        with harness.conn_b.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT encrypted_payload, expires_at "
                    "FROM {}.recovery_mail_outbox WHERE challenge_id = %s"
                ).format(sql.Identifier(s)),
                (cap_1.response.challenge_id,),
            )
            row = cur.fetchone()
        harness.conn_b.commit()
        assert row is not None
        raw_blob = bytes(row[0])
        assert b"carol@example.com" not in raw_blob
        assert cap_1.issued_code_for_test.encode("utf-8") not in raw_blob

        # Tampered ciphertext or mismatched AAD fails AEAD verification!
        tampered = raw_blob[:-1] + bytes([raw_blob[-1] ^ 0xFF])
        with pytest.raises(OutboxIntegrityError):
            decrypt_outbox_payload(
                tampered,
                challenge_id=cap_1.response.challenge_id,
                expires_at=row[1],
            )
        with pytest.raises(OutboxIntegrityError):
            decrypt_outbox_payload(
                raw_blob,
                challenge_id=_uuid(999),
                expires_at=row[1],
            )
        # Sanity check unique nonce on repeated encryption
        b1 = encrypt_outbox_payload(
            challenge_id=cap_1.response.challenge_id,
            expires_at=row[1],
            recipient_email="carol@example.com",
            recovery_code=cap_1.issued_code_for_test,
        )
        b2 = encrypt_outbox_payload(
            challenge_id=cap_1.response.challenge_id,
            expires_at=row[1],
            recipient_email="carol@example.com",
            recovery_code=cap_1.issued_code_for_test,
        )
        assert b1 != b2

        # 2. Eligible outbox claim delivers exact payload & scrubs ciphertext!
        claimed = claim_next_outbox_message(
            harness.conn_b, s, now=T0 + timedelta(seconds=5)
        )
        assert claimed is not None
        assert claimed.recipient_email == "carol@example.com"
        assert claimed.recovery_code == cap_1.issued_code_for_test
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT state, encrypted_payload "
                    "FROM {}.recovery_mail_outbox WHERE id = %s"
                ).format(sql.Identifier(s)),
                (claimed.outbox_id,),
            )
            assert cur.fetchone() == ("sent", None)
        harness.conn_a.commit()

        # 3. Expired message is automatically suppressed & scrubbed (NEVER sent!)
        cap_exp = request_password_recovery(
            harness.conn_a,
            s,
            email="carol@example.com",
            now=T0 + timedelta(minutes=2),
        )
        suppressed = claim_next_outbox_message(
            harness.conn_b, s, now=T0 + timedelta(minutes=13)
        )
        assert suppressed is None
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT state, encrypted_payload "
                    "FROM {}.recovery_mail_outbox WHERE challenge_id = %s"
                ).format(sql.Identifier(s)),
                (cap_exp.response.challenge_id,),
            )
            assert cur.fetchone() == ("canceled", None)
        harness.conn_a.commit()

        # 4. Neutral cancel invalidates active challenge, revokes issued grant,
        #    and scrubs outbox; absent challenge cancels neutrally without error!
        cap_can = request_password_recovery(
            harness.conn_a,
            s,
            email="carol@example.com",
            now=T0 + timedelta(minutes=15),
        )
        assert cap_can.issued_code_for_test is not None
        ver = verify_recovery_code(
            harness.conn_a,
            s,
            challenge_id=cap_can.response.challenge_id,
            code=cap_can.issued_code_for_test,
            now=T0 + timedelta(minutes=15, seconds=10),
        )
        cancel_recovery_challenge(
            harness.conn_b,
            s,
            challenge_id=cap_can.response.challenge_id,
            now=T0 + timedelta(minutes=15, seconds=20),
        )
        # Neutral idempotent cancel for unknown UUID succeeds without error
        cancel_recovery_challenge(
            harness.conn_b,
            s,
            challenge_id=_uuid(8888),
            now=T0 + timedelta(minutes=15, seconds=21),
        )
        # Canceled grant is rejected!
        with pytest.raises(ResetGrantInvalidError):
            consume_reset_grant_and_reset_password(
                harness.conn_a,
                s,
                raw_grant_token=ver.raw_grant_token,
                new_password=PW_NEW,
                now=T0 + timedelta(minutes=15, seconds=25),
            )
        assert harness.public_table_count() == 0
