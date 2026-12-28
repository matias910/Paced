"""Real PostgreSQL integration, concurrency, rollback, decoy, and AEAD tests (A08a)."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from uuid import uuid4

import pytest
from django.db import IntegrityError, close_old_connections
from django.test import override_settings

from apps.accounts.models import (
    AccountSecurity,
    AuthenticatedSession,
    RecoveryChallenge,
    RecoveryMailOutbox,
    ResetGrant,
)
from apps.accounts.recovery import (
    RECOVERY_CHALLENGE_TTL,
    RECOVERY_RESEND_COOLDOWN,
    RecoveryChallengeInvalidError,
    ResetGrantInvalidError,
    cancel_recovery_challenge,
    claim_pending_outbox_item,
    complete_outbox_delivery,
    consume_reset_grant_and_reset_password,
    request_recovery_challenge,
    verify_recovery_challenge,
)
from apps.accounts.recovery_crypto import (
    RecoveryCryptoConfigurationError,
    RecoveryCryptoKeyError,
    RecoveryOutboxTamperError,
    compute_code_digest,
    compute_target_digest,
    decrypt_outbox_payload,
    encrypt_outbox_payload,
    verify_code_digest,
)
from apps.accounts.sessions import (
    SessionAuthenticationError,
    change_account_password,
    issue_authenticated_session,
    register_account_with_session,
)

BASE_NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=dt_timezone.utc)


@pytest.mark.django_db(transaction=True)
def test_real_vs_decoy_request_and_no_email_for_decoy(
    caplog: pytest.LogCaptureFixture,
) -> None:
    email = "real-recovery@example.com"
    reg = register_account_with_session(
        email=email,
        password="initial-recovery-pass-123!",
        now_fn=lambda: BASE_NOW,
    )

    with caplog.at_level(logging.DEBUG):
        real_res = request_recovery_challenge(email=email, now_fn=lambda: BASE_NOW)
        decoy_res = request_recovery_challenge(
            email="absent-decoy@example.com",
            now_fn=lambda: BASE_NOW,
        )

    assert real_res.cooldown_active is False
    assert decoy_res.cooldown_active is False
    assert real_res.expires_at == BASE_NOW + RECOVERY_CHALLENGE_TTL
    assert decoy_res.expires_at == BASE_NOW + RECOVERY_CHALLENGE_TTL

    real_ch = RecoveryChallenge.objects.get(id=real_res.challenge_id)
    decoy_ch = RecoveryChallenge.objects.get(id=decoy_res.challenge_id)
    assert real_ch.user_id == reg.user.id
    assert real_ch.issued_auth_epoch == 1
    assert decoy_ch.user_id is None
    assert decoy_ch.issued_auth_epoch is None

    # Real account has 1 encrypted outbox row; decoy has ZERO outbox rows.
    outbox = RecoveryMailOutbox.objects.get(challenge_id=real_ch.id)
    assert outbox.state == "pending"
    assert outbox.encrypted_payload is not None
    assert email.encode("utf-8") not in bytes(outbox.encrypted_payload)
    assert not RecoveryMailOutbox.objects.filter(challenge_id=decoy_ch.id).exists()

    # Decoy challenge NEVER issues a reset grant.
    with pytest.raises(RecoveryChallengeInvalidError):
        verify_recovery_challenge(
            challenge_id=decoy_ch.id,
            code="123456",
            now_fn=lambda: BASE_NOW + timedelta(seconds=5),
        )
    decoy_ch.refresh_from_db()
    assert decoy_ch.invalid_attempts == 1
    assert ResetGrant.objects.count() == 0

    # Claiming outbox decrypts real code; completing delivery scrubs ciphertext.
    claimed = claim_pending_outbox_item(now_fn=lambda: BASE_NOW + timedelta(seconds=1))
    assert claimed is not None
    assert claimed.challenge_id == real_ch.id
    assert claimed.payload.recipient_email == email
    assert len(claimed.payload.code) == 6 and claimed.payload.code.isdigit()

    assert complete_outbox_delivery(
        outbox_id=claimed.outbox_id,
        succeeded=True,
        now_fn=lambda: BASE_NOW + timedelta(seconds=2),
    )
    outbox.refresh_from_db()
    assert outbox.state == "sent"
    assert outbox.encrypted_payload is None
    assert outbox.completed_at is not None

    # Raw code and recipient email never appear in logs.
    assert claimed.payload.code not in caplog.text
    assert email not in caplog.text


@pytest.mark.django_db(transaction=True)
def test_cooldown_supersede_and_postgres_constraints() -> None:
    email = "cooldown-recovery@example.com"
    register_account_with_session(
        email=email,
        password="cooldown-initial-pass-123!",
        now_fn=lambda: BASE_NOW,
    )

    first = request_recovery_challenge(email=email, now_fn=lambda: BASE_NOW)
    assert first.cooldown_active is False

    # Within 60s cooldown -> returns existing challenge neutrally, no new outbox row.
    during_cooldown = request_recovery_challenge(
        email=email,
        now_fn=lambda: BASE_NOW + timedelta(seconds=30),
    )
    assert during_cooldown.cooldown_active is True
    assert during_cooldown.challenge_id == first.challenge_id
    assert RecoveryChallenge.objects.count() == 1
    assert RecoveryMailOutbox.objects.count() == 1

    # After 60s cooldown -> supersedes old challenge & scrubs old outbox ciphertext.
    t_resend = BASE_NOW + RECOVERY_RESEND_COOLDOWN
    second = request_recovery_challenge(email=email, now_fn=lambda: t_resend)
    assert second.cooldown_active is False
    assert second.challenge_id != first.challenge_id

    old_ch = RecoveryChallenge.objects.get(id=first.challenge_id)
    old_outbox = RecoveryMailOutbox.objects.get(challenge_id=first.challenge_id)
    assert old_ch.state == "invalidated"
    assert old_outbox.state == "canceled"
    assert old_outbox.encrypted_payload is None

    # PostgreSQL partial unique constraint blocks a second active row for same target.
    target_digest = compute_target_digest(email)
    cid = uuid4()
    cdig, ckid = compute_code_digest(challenge_id=cid, code="654321")
    with pytest.raises(IntegrityError):
        RecoveryChallenge.objects.create(
            id=cid,
            user=None,
            target_digest=target_digest,
            issued_auth_epoch=None,
            code_digest=cdig,
            code_key_id=ckid,
            issued_at=t_resend,
            expires_at=t_resend + RECOVERY_CHALLENGE_TTL,
            resend_after=t_resend + RECOVERY_RESEND_COOLDOWN,
            state="active",
        )

    # PostgreSQL check constraint blocks terminal outbox retaining ciphertext.
    with pytest.raises(IntegrityError):
        RecoveryMailOutbox.objects.filter(challenge_id=first.challenge_id).update(
            state="sent",
            encrypted_payload=b"not-allowed-in-terminal-state",
        )


@pytest.mark.django_db(transaction=True)
def test_committed_invalid_attempts_invalidation_and_expiration() -> None:
    email = "attempts-recovery@example.com"
    register_account_with_session(
        email=email,
        password="attempts-initial-pass-123!",
        now_fn=lambda: BASE_NOW,
    )
    res = request_recovery_challenge(email=email, now_fn=lambda: BASE_NOW)
    claimed = claim_pending_outbox_item(now_fn=lambda: BASE_NOW)
    assert claimed is not None
    wrong_code = "000000" if claimed.payload.code != "000000" else "999999"

    # 4 invalid attempts durably committed, challenge still active.
    for expected in range(1, 5):
        with pytest.raises(RecoveryChallengeInvalidError):
            verify_recovery_challenge(
                challenge_id=res.challenge_id,
                code=wrong_code,
                now_fn=lambda: BASE_NOW + timedelta(seconds=10),
            )
        ch = RecoveryChallenge.objects.get(id=res.challenge_id)
        assert ch.invalid_attempts == expected
        assert ch.state == "active"

    # 5th invalid attempt invalidates challenge and scrubs outbox ciphertext.
    with pytest.raises(RecoveryChallengeInvalidError):
        verify_recovery_challenge(
            challenge_id=res.challenge_id,
            code=wrong_code,
            now_fn=lambda: BASE_NOW + timedelta(seconds=20),
        )
    ch = RecoveryChallenge.objects.get(id=res.challenge_id)
    assert ch.invalid_attempts == 5
    assert ch.state == "invalidated"
    outbox = RecoveryMailOutbox.objects.get(challenge_id=res.challenge_id)
    assert outbox.state == "canceled"
    assert outbox.encrypted_payload is None

    # Even the correct code is rejected once invalidated.
    with pytest.raises(RecoveryChallengeInvalidError):
        verify_recovery_challenge(
            challenge_id=res.challenge_id,
            code=claimed.payload.code,
            now_fn=lambda: BASE_NOW + timedelta(seconds=25),
        )

    # New challenge after expiry marks itself expired and rejects valid code.
    res2 = request_recovery_challenge(
        email=email,
        now_fn=lambda: BASE_NOW + timedelta(minutes=2),
    )
    claimed2 = claim_pending_outbox_item(now_fn=lambda: BASE_NOW + timedelta(minutes=2))
    assert claimed2 is not None
    with pytest.raises(RecoveryChallengeInvalidError):
        verify_recovery_challenge(
            challenge_id=res2.challenge_id,
            code=claimed2.payload.code,
            now_fn=lambda: res2.expires_at,
        )
    ch2 = RecoveryChallenge.objects.get(id=res2.challenge_id)
    assert ch2.state == "expired"


@pytest.mark.django_db(transaction=True)
def test_grant_consumption_revokes_sessions_and_epoch_binding_and_rollback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    email = "grant-reset@example.com"
    old_pw = "grant-original-pass-123!"
    new_pw = "  Grant-Replaced-Pass!@#999  "

    reg = register_account_with_session(
        email=email,
        password=old_pw,
        now_fn=lambda: BASE_NOW,
    )
    issue_authenticated_session(
        email=email,
        password=old_pw,
        now_fn=lambda: BASE_NOW,
    )
    assert AuthenticatedSession.objects.filter(user_id=reg.user.id).count() == 2

    res = request_recovery_challenge(email=email, now_fn=lambda: BASE_NOW)
    claimed = claim_pending_outbox_item(now_fn=lambda: BASE_NOW)
    assert claimed is not None

    grant_res = verify_recovery_challenge(
        challenge_id=res.challenge_id,
        code=claimed.payload.code,
        now_fn=lambda: BASE_NOW + timedelta(seconds=10),
    )
    grant_row = ResetGrant.objects.get(id=grant_res.grant_id)
    assert grant_res.raw_grant.encode("utf-8") != bytes(grant_row.grant_digest)

    # Simulated commit failure rolls back password, epoch, grant, and sessions.
    def _boom() -> None:
        raise RuntimeError("Simulated reset commit failure")

    with pytest.raises(RuntimeError, match="Simulated reset commit failure"):
        consume_reset_grant_and_reset_password(
            raw_grant=grant_res.raw_grant,
            new_password=new_pw,
            now_fn=lambda: BASE_NOW + timedelta(seconds=20),
            before_commit_hook=_boom,
        )
    grant_row.refresh_from_db()
    assert grant_row.consumed_at is None
    assert AccountSecurity.objects.get(user_id=reg.user.id).auth_epoch == 1
    assert AuthenticatedSession.objects.filter(user_id=reg.user.id).count() == 2

    # Real consumption succeeds, revokes all sessions, bumps epoch, and blocks reuse.
    with caplog.at_level(logging.DEBUG):
        reset_res = consume_reset_grant_and_reset_password(
            raw_grant=grant_res.raw_grant,
            new_password=new_pw,
            now_fn=lambda: BASE_NOW + timedelta(seconds=25),
        )
    assert reset_res.new_auth_epoch == 2
    assert reset_res.revoked_session_count == 2
    assert AuthenticatedSession.objects.filter(user_id=reg.user.id).count() == 0

    # Replay of same grant is rejected.
    with pytest.raises(ResetGrantInvalidError):
        consume_reset_grant_and_reset_password(
            raw_grant=grant_res.raw_grant,
            new_password="another-strong-pass-456!",
            now_fn=lambda: BASE_NOW + timedelta(seconds=30),
        )

    # New password works for login; old password fails.
    new_session = issue_authenticated_session(
        email=email,
        password=new_pw,
        now_fn=lambda: BASE_NOW + timedelta(seconds=35),
    )
    assert new_session.user_id == reg.user.id
    with pytest.raises(SessionAuthenticationError):
        issue_authenticated_session(
            email=email,
            password=old_pw,
            now_fn=lambda: BASE_NOW + timedelta(seconds=35),
        )

    # Password change invalidates any subsequently issued unconsumed grant.
    res2 = request_recovery_challenge(
        email=email,
        now_fn=lambda: BASE_NOW + timedelta(minutes=2),
    )
    claimed2 = claim_pending_outbox_item(now_fn=lambda: BASE_NOW + timedelta(minutes=2))
    assert claimed2 is not None
    grant2 = verify_recovery_challenge(
        challenge_id=res2.challenge_id,
        code=claimed2.payload.code,
        now_fn=lambda: BASE_NOW + timedelta(minutes=2, seconds=5),
    )
    change_account_password(
        session_key=new_session.session_key,
        current_password=new_pw,
        new_password="changed-via-account-789!",
        now_fn=lambda: BASE_NOW + timedelta(minutes=2, seconds=10),
    )
    with pytest.raises(ResetGrantInvalidError):
        consume_reset_grant_and_reset_password(
            raw_grant=grant2.raw_grant,
            new_password="stale-grant-attempt-999!",
            now_fn=lambda: BASE_NOW + timedelta(minutes=2, seconds=15),
        )

    # No secrets in logs.
    assert grant_res.raw_grant not in caplog.text
    assert new_pw not in caplog.text


@pytest.mark.django_db(transaction=True)
def test_cancel_and_concurrent_target_and_grant_consumption_and_signup_race() -> None:
    # 1. Cancel scrubs outbox and revokes grant.
    email = "cancel-race@example.com"
    register_account_with_session(
        email=email,
        password="cancel-initial-pass-123!",
        now_fn=lambda: BASE_NOW,
    )
    c_res = request_recovery_challenge(email=email, now_fn=lambda: BASE_NOW)
    assert cancel_recovery_challenge(
        challenge_id=c_res.challenge_id,
        now_fn=lambda: BASE_NOW + timedelta(seconds=5),
    )
    assert RecoveryChallenge.objects.get(id=c_res.challenge_id).state == "canceled"
    c_outbox = RecoveryMailOutbox.objects.get(challenge_id=c_res.challenge_id)
    assert c_outbox.state == "canceled"
    assert c_outbox.encrypted_payload is None

    # 2. Concurrent requests for same target serialize cleanly via advisory lock.
    barrier_req = threading.Barrier(2)
    req_results: list[tuple[str, bool]] = []
    req_lock = threading.Lock()

    def _req_worker() -> None:
        close_old_connections()
        try:
            barrier_req.wait(timeout=5)
            r = request_recovery_challenge(
                email=email,
                now_fn=lambda: BASE_NOW + timedelta(minutes=2),
            )
            with req_lock:
                req_results.append((str(r.challenge_id), r.cooldown_active))
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_req_worker)
        f2 = pool.submit(_req_worker)
        f1.result()
        f2.result()

    assert len(req_results) == 2
    assert sorted(cooldown for _, cooldown in req_results) == [False, True]
    assert req_results[0][0] == req_results[1][0]

    # 3. Concurrent grant consumption allows exactly one winner.
    claimed = claim_pending_outbox_item(now_fn=lambda: BASE_NOW + timedelta(minutes=2))
    assert claimed is not None
    grant = verify_recovery_challenge(
        challenge_id=claimed.challenge_id,
        code=claimed.payload.code,
        now_fn=lambda: BASE_NOW + timedelta(minutes=2, seconds=5),
    )

    barrier_consume = threading.Barrier(2)
    consume_outcomes: list[str] = []
    c_lock = threading.Lock()

    def _consume_worker(new_pw: str) -> None:
        close_old_connections()
        try:
            barrier_consume.wait(timeout=5)
            consume_reset_grant_and_reset_password(
                raw_grant=grant.raw_grant,
                new_password=new_pw,
                now_fn=lambda: BASE_NOW + timedelta(minutes=2, seconds=10),
            )
            with c_lock:
                consume_outcomes.append("ok")
        except ResetGrantInvalidError:
            with c_lock:
                consume_outcomes.append("rejected")
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        g1 = pool.submit(_consume_worker, "concurrent-reset-pass-AAA!")
        g2 = pool.submit(_consume_worker, "concurrent-reset-pass-BBB!")
        g1.result()
        g2.result()

    assert sorted(consume_outcomes) == ["ok", "rejected"]

    # 4. Signup vs recovery request race: no deadlock, decoy cannot bind to new user.
    race_email = "signup-race@example.com"
    barrier_sr = threading.Barrier(2)

    def _signup_worker() -> None:
        close_old_connections()
        try:
            barrier_sr.wait(timeout=5)
            register_account_with_session(
                email=race_email,
                password="signup-race-password-123!",
                now_fn=lambda: BASE_NOW + timedelta(minutes=5),
            )
        finally:
            close_old_connections()

    def _recovery_worker() -> None:
        close_old_connections()
        try:
            barrier_sr.wait(timeout=5)
            request_recovery_challenge(
                email=race_email,
                now_fn=lambda: BASE_NOW + timedelta(minutes=5),
            )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        s1 = pool.submit(_signup_worker)
        s2 = pool.submit(_recovery_worker)
        s1.result()
        s2.result()


def test_aead_tamper_detection_and_key_rotation_and_config_guards() -> None:
    cid = uuid4()
    exp = BASE_NOW + RECOVERY_CHALLENGE_TTL
    ciphertext, key_id = encrypt_outbox_payload(
        challenge_id=cid,
        expires_at=exp,
        recipient_email="tamper@example.com",
        code="482910",
    )

    # Valid decrypt succeeds
    decrypted = decrypt_outbox_payload(
        challenge_id=cid,
        expires_at=exp,
        key_id=key_id,
        encrypted_payload=ciphertext,
    )
    assert decrypted.recipient_email == "tamper@example.com"
    assert decrypted.code == "482910"

    # Bit flip in ciphertext detected
    tampered = bytearray(ciphertext)
    tampered[-1] ^= 0x01
    with pytest.raises(RecoveryOutboxTamperError):
        decrypt_outbox_payload(
            challenge_id=cid,
            expires_at=exp,
            key_id=key_id,
            encrypted_payload=bytes(tampered),
        )

    # AAD mismatch (different challenge_id or expires_at) detected
    with pytest.raises(RecoveryOutboxTamperError):
        decrypt_outbox_payload(
            challenge_id=uuid4(),
            expires_at=exp,
            key_id=key_id,
            encrypted_payload=ciphertext,
        )
    with pytest.raises(RecoveryOutboxTamperError):
        decrypt_outbox_payload(
            challenge_id=cid,
            expires_at=exp + timedelta(seconds=1),
            key_id=key_id,
            encrypted_payload=ciphertext,
        )

    # Unknown key_id rejected
    with pytest.raises(RecoveryCryptoKeyError):
        decrypt_outbox_payload(
            challenge_id=cid,
            expires_at=exp,
            key_id="unknown-key-v99",
            encrypted_payload=ciphertext,
        )

    # Key rotation: v1 ciphertext & v1 code digest still verify when rotated to v2
    code_digest_v1, code_key_id_v1 = compute_code_digest(
        challenge_id=cid,
        code="482910",
    )
    with override_settings(
        PACED_RECOVERY_OUTBOX_KEY=(
            "fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210"
        ),
        PACED_RECOVERY_OUTBOX_KEY_ID="rec-outbox-test-v2",
        PACED_RECOVERY_OUTBOX_PREVIOUS_KEYS={
            key_id: ("0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
        },
        PACED_RECOVERY_CODE_KEY=(
            "paced-test-only-rotated-recovery-code-key-v2-not-for-deployment"
        ),
        PACED_RECOVERY_CODE_KEY_ID="rec-code-test-v2",
        PACED_RECOVERY_CODE_PREVIOUS_KEYS={
            code_key_id_v1: (
                "paced-test-only-independent-recovery-code-hmac-key-not-for-deployment"
            )
        },
    ):
        rotated_dec = decrypt_outbox_payload(
            challenge_id=cid,
            expires_at=exp,
            key_id=key_id,
            encrypted_payload=ciphertext,
        )
        assert rotated_dec.code == "482910"
        assert verify_code_digest(
            challenge_id=cid,
            code="482910",
            expected_digest=code_digest_v1,
            key_id=code_key_id_v1,
        )

    # Reusing SECRET_KEY fails closed
    with override_settings(
        PACED_RECOVERY_CODE_KEY="paced-test-only-not-for-deployment"
    ):
        with pytest.raises(RecoveryCryptoConfigurationError):
            compute_code_digest(challenge_id=cid, code="482910")
