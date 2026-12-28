"""Production password recovery challenge, reset grant, and outbox services (A08a).

Implements Paced's approved recovery persistence and concurrency protocol:
- Neutral real/decoy recovery requests (decoy rows have `user_id = NULL`,
  `issued_auth_epoch = NULL`, and NEVER enqueue outbox mail or issue reset grants).
- Per-target transactional advisory lock (`pg_advisory_xact_lock`) serializing
  concurrent requests/resends on the same canonical email without deadlocking
  with `account_security` locks or signup races.
- 6-digit CSPRNG codes, keyed HMAC digests, 10-minute TTL, 60-second resend
  cooldown, max 5 durably committed invalid attempts, single-use verification.
- Single-use 256-bit epoch-bound `ResetGrant` digests that atomically replace
  the password, bump `auth_epoch`, revoke all native/mapped sessions, and scrub
  recovery/outbox secrets under canonical Rank 1 -> Rank 2a -> Rank 2b locks.
- No live email provider delivery in A08a; outbox claim/complete helpers manage
  AEAD encryption, lease claiming, and terminal ciphertext scrubbing.
"""

from __future__ import annotations

import logging
import struct
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from uuid import UUID, uuid4

from django.contrib.auth.hashers import make_password
from django.db import connection, transaction
from django.utils import timezone

from apps.accounts.recovery_crypto import (
    RecoveryOutboxPayload,
    compute_code_digest,
    compute_grant_digest,
    compute_target_digest,
    decrypt_outbox_payload,
    encrypt_outbox_payload,
    generate_recovery_code,
    generate_reset_grant_token,
    verify_code_digest,
)
from apps.accounts.services import (
    AccountError,
    validate_email_address,
    validate_new_password,
)

RECOVERY_LOGGER_NAME = "paced.security.recovery"
_logger = logging.getLogger(RECOVERY_LOGGER_NAME)

RECOVERY_CHALLENGE_TTL = timedelta(minutes=10)
RECOVERY_RESEND_COOLDOWN = timedelta(seconds=60)
RECOVERY_MAX_INVALID_ATTEMPTS = 5
RESET_GRANT_TTL = timedelta(minutes=10)
OUTBOX_CLAIM_LEASE = timedelta(minutes=2)


class RecoveryError(AccountError):
    """Base error for password recovery operations."""


class RecoveryChallengeInvalidError(RecoveryError):
    """Raised when a challenge is missing, expired, invalidated, decoy, or wrong."""


class ResetGrantInvalidError(RecoveryError):
    """Raised when a reset grant is missing, expired, revoked, consumed, or stale."""


@dataclass(frozen=True, slots=True)
class RecoveryChallengeResult:
    """Neutral result returned for both real and decoy recovery requests."""

    challenge_id: UUID
    expires_at: datetime
    resend_after: datetime
    cooldown_active: bool


@dataclass(frozen=True, slots=True)
class ResetGrantIssueResult:
    """One-time raw reset grant returned only on verified real challenges."""

    grant_id: UUID
    raw_grant: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class PasswordResetResult:
    """Result of atomic password reset via a single-use `ResetGrant`."""

    user_id: UUID
    new_auth_epoch: int
    revoked_session_count: int


@dataclass(frozen=True, slots=True)
class ClaimedOutboxItem:
    """Decrypted outbox item claimed under a bounded lease (no live delivery)."""

    outbox_id: UUID
    challenge_id: UUID
    expires_at: datetime
    attempts: int
    payload: RecoveryOutboxPayload


def _require_utc_now(now_fn: Callable[[], datetime]) -> datetime:
    now = now_fn()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Server recovery clock must return timezone-aware UTC time.")
    return now.astimezone(dt_timezone.utc)


def _target_advisory_lock_key(target_digest: bytes) -> int:
    """Map the first 8 bytes of `target_digest` to a signed 64-bit PG lock key."""
    return int(struct.unpack(">q", target_digest[:8])[0])


def revoke_user_recovery_state_in_tx(
    *,
    user_id: UUID,
    now: datetime,
    exclude_grant_id: UUID | None = None,
) -> None:
    """Invalidate all active challenges, unconsumed grants, and non-terminal outbox
    rows for `user_id` inside an active transaction holding Rank 1 `FOR UPDATE`.
    """
    with connection.cursor() as cur:
        cur.execute(
            """
            UPDATE recovery_challenges
            SET state = 'invalidated'
            WHERE user_id = %s AND state = 'active'
            """,
            (user_id,),
        )
        if exclude_grant_id is not None:
            cur.execute(
                """
                UPDATE reset_grants
                SET revoked_at = %s
                WHERE user_id = %s
                  AND consumed_at IS NULL
                  AND revoked_at IS NULL
                  AND id <> %s
                """,
                (now, user_id, exclude_grant_id),
            )
        else:
            cur.execute(
                """
                UPDATE reset_grants
                SET revoked_at = %s
                WHERE user_id = %s
                  AND consumed_at IS NULL
                  AND revoked_at IS NULL
                """,
                (now, user_id),
            )
        cur.execute(
            """
            UPDATE recovery_mail_outbox o
            SET state = 'canceled',
                encrypted_payload = NULL,
                claim_until = NULL,
                completed_at = %s
            FROM recovery_challenges c
            WHERE o.challenge_id = c.id
              AND c.user_id = %s
              AND o.state IN ('pending', 'claimed')
            """,
            (now, user_id),
        )


def request_recovery_challenge(
    *,
    email: str,
    now_fn: Callable[[], datetime] = timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> RecoveryChallengeResult:
    """Create or supersede a recovery challenge neutrally for real or absent emails.

    - Enforces 60-second resend cooldown per target without disclosing existence.
    - Supersedes expired or post-cooldown active challenges, revoking prior grants
      and scrubbing prior outbox ciphertexts.
    - Enqueues an AEAD-encrypted outbox row ONLY for active real accounts; decoys
      never enqueue email delivery.
    """
    canonical_email = validate_email_address(email)
    target_digest = compute_target_digest(canonical_email)
    advisory_key = _target_advisory_lock_key(target_digest)

    with transaction.atomic():
        with connection.cursor() as cur:
            # Serialize concurrent requests/resends for the same normalized target.
            cur.execute("SELECT pg_advisory_xact_lock(%s)", (advisory_key,))

            now = _require_utc_now(now_fn)

            # Check for an existing active challenge on this target.
            cur.execute(
                """
                SELECT id, expires_at, resend_after
                FROM recovery_challenges
                WHERE target_digest = %s AND state = 'active'
                FOR UPDATE
                """,
                (target_digest,),
            )
            active_row = cur.fetchone()
            if active_row is not None:
                existing_id: UUID = active_row[0]
                existing_expires_at: datetime = active_row[1]
                existing_resend_after: datetime = active_row[2]

                if now < existing_expires_at and now < existing_resend_after:
                    return RecoveryChallengeResult(
                        challenge_id=existing_id,
                        expires_at=existing_expires_at,
                        resend_after=existing_resend_after,
                        cooldown_active=True,
                    )

                new_old_state = (
                    "expired" if now >= existing_expires_at else "invalidated"
                )
                cur.execute(
                    """
                    UPDATE recovery_challenges
                    SET state = %s
                    WHERE id = %s
                    """,
                    (new_old_state, existing_id),
                )
                cur.execute(
                    """
                    UPDATE recovery_mail_outbox
                    SET state = 'canceled',
                        encrypted_payload = NULL,
                        claim_until = NULL,
                        completed_at = %s
                    WHERE challenge_id = %s
                      AND state IN ('pending', 'claimed')
                    """,
                    (now, existing_id),
                )

            # Revoke previously verified unconsumed grants for this target on reissue.
            cur.execute(
                """
                UPDATE reset_grants g
                SET revoked_at = %s
                FROM recovery_challenges c
                WHERE g.challenge_id = c.id
                  AND c.target_digest = %s
                  AND g.consumed_at IS NULL
                  AND g.revoked_at IS NULL
                """,
                (now, target_digest),
            )

            # Lookup active account; acquire Rank 1 FOR SHARE if present.
            cur.execute(
                """
                SELECT u.id, sec.auth_epoch
                FROM users u
                JOIN account_security sec ON sec.user_id = u.id
                WHERE LOWER(u.email) = %s AND u.is_active = TRUE
                FOR SHARE OF sec
                """,
                (canonical_email,),
            )
            user_row = cur.fetchone()
            user_id: UUID | None = user_row[0] if user_row is not None else None
            issued_epoch: int | None = (
                int(user_row[1]) if user_row is not None else None
            )

            challenge_id = uuid4()
            expires_at = now + RECOVERY_CHALLENGE_TTL
            resend_after = now + RECOVERY_RESEND_COOLDOWN

            raw_code = generate_recovery_code()
            code_digest, code_key_id = compute_code_digest(
                challenge_id=challenge_id,
                code=raw_code,
            )

            cur.execute(
                """
                INSERT INTO recovery_challenges (
                    id,
                    user_id,
                    target_digest,
                    issued_auth_epoch,
                    code_digest,
                    code_key_id,
                    issued_at,
                    expires_at,
                    resend_after,
                    invalid_attempts,
                    state
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 0, 'active')
                """,
                (
                    challenge_id,
                    user_id,
                    target_digest,
                    issued_epoch,
                    code_digest,
                    code_key_id,
                    now,
                    expires_at,
                    resend_after,
                ),
            )

            # Enqueue AEAD-encrypted outbox row ONLY for real active accounts.
            if user_id is not None:
                ciphertext, outbox_key_id = encrypt_outbox_payload(
                    challenge_id=challenge_id,
                    expires_at=expires_at,
                    recipient_email=canonical_email,
                    code=raw_code,
                )
                cur.execute(
                    """
                    INSERT INTO recovery_mail_outbox (
                        id,
                        challenge_id,
                        encrypted_payload,
                        key_id,
                        created_at,
                        expires_at,
                        state,
                        attempts,
                        next_attempt_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, 'pending', 0, %s)
                    """,
                    (
                        uuid4(),
                        challenge_id,
                        ciphertext,
                        outbox_key_id,
                        now,
                        expires_at,
                        now,
                    ),
                )

        if before_commit_hook is not None:
            before_commit_hook()

    _logger.info(
        "recovery_challenge_issued challenge_id=%s",
        challenge_id,
    )
    return RecoveryChallengeResult(
        challenge_id=challenge_id,
        expires_at=expires_at,
        resend_after=resend_after,
        cooldown_active=False,
    )


def verify_recovery_challenge(
    *,
    challenge_id: UUID,
    code: str,
    now_fn: Callable[[], datetime] = timezone.now,
) -> ResetGrantIssueResult:
    """Verify a 6-digit recovery code and issue a single-use epoch-bound `ResetGrant`.

    - Invalid attempts and expirations are committed durably to PostgreSQL before
      raising `RecoveryChallengeInvalidError`.
    - Reaching 5 invalid attempts permanently invalidates the challenge and scrubs
      any pending outbox ciphertext.
    - Decoy challenges (`user_id IS NULL`) never issue a reset grant.
    """
    failure_error: RecoveryChallengeInvalidError | None = None
    issued_result: ResetGrantIssueResult | None = None

    with transaction.atomic():
        with connection.cursor() as cur:
            # Probe owner first so Rank 1 is acquired before the challenge lock.
            cur.execute(
                "SELECT user_id FROM recovery_challenges WHERE id = %s",
                (challenge_id,),
            )
            probe = cur.fetchone()
            if probe is None:
                raise RecoveryChallengeInvalidError("Invalid or expired recovery code.")
            probe_user_id: UUID | None = probe[0]

            current_epoch: int | None = None
            user_active = False
            if probe_user_id is not None:
                # Rank 1: Shared account-security fence.
                cur.execute(
                    """
                    SELECT u.is_active, sec.auth_epoch
                    FROM users u
                    JOIN account_security sec ON sec.user_id = u.id
                    WHERE u.id = %s
                    FOR SHARE OF sec
                    """,
                    (probe_user_id,),
                )
                acct_row = cur.fetchone()
                if acct_row is not None:
                    user_active = bool(acct_row[0])
                    current_epoch = int(acct_row[1])

            cur.execute(
                """
                SELECT user_id, issued_auth_epoch, code_digest, code_key_id,
                       expires_at, invalid_attempts, state
                FROM recovery_challenges
                WHERE id = %s
                FOR UPDATE
                """,
                (challenge_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise RecoveryChallengeInvalidError("Invalid or expired recovery code.")

            (
                row_user_id,
                issued_epoch,
                code_digest,
                code_key_id,
                expires_at,
                invalid_attempts,
                state,
            ) = row

            now = _require_utc_now(now_fn)

            if state != "active":
                raise RecoveryChallengeInvalidError("Invalid or expired recovery code.")

            if now >= expires_at:
                cur.execute(
                    "UPDATE recovery_challenges SET state = 'expired' WHERE id = %s",
                    (challenge_id,),
                )
                cur.execute(
                    """
                    UPDATE recovery_mail_outbox
                    SET state = 'canceled',
                        encrypted_payload = NULL,
                        claim_until = NULL,
                        completed_at = %s
                    WHERE challenge_id = %s AND state IN ('pending', 'claimed')
                    """,
                    (now, challenge_id),
                )
                failure_error = RecoveryChallengeInvalidError(
                    "Invalid or expired recovery code."
                )
            else:
                code_matches = verify_code_digest(
                    challenge_id=challenge_id,
                    code=code,
                    expected_digest=bytes(code_digest),
                    key_id=str(code_key_id),
                )
                is_valid_real_account = (
                    row_user_id is not None
                    and user_active
                    and current_epoch is not None
                    and issued_epoch == current_epoch
                )

                if not code_matches or not is_valid_real_account:
                    next_attempts = int(invalid_attempts) + 1
                    next_state = (
                        "invalidated"
                        if next_attempts >= RECOVERY_MAX_INVALID_ATTEMPTS
                        else "active"
                    )
                    cur.execute(
                        """
                        UPDATE recovery_challenges
                        SET invalid_attempts = %s,
                            state = %s
                        WHERE id = %s
                        """,
                        (next_attempts, next_state, challenge_id),
                    )
                    if next_state == "invalidated":
                        cur.execute(
                            """
                            UPDATE recovery_mail_outbox
                            SET state = 'canceled',
                                encrypted_payload = NULL,
                                claim_until = NULL,
                                completed_at = %s
                            WHERE challenge_id = %s AND state IN ('pending', 'claimed')
                            """,
                            (now, challenge_id),
                        )
                    failure_error = RecoveryChallengeInvalidError(
                        "Invalid or expired recovery code."
                    )
                else:
                    # Code matched for an active real account with matching epoch.
                    cur.execute(
                        """
                        UPDATE recovery_challenges
                        SET state = 'verified'
                        WHERE id = %s
                        """,
                        (challenge_id,),
                    )
                    cur.execute(
                        """
                        UPDATE recovery_mail_outbox
                        SET state = 'canceled',
                            encrypted_payload = NULL,
                            claim_until = NULL,
                            completed_at = %s
                        WHERE challenge_id = %s AND state IN ('pending', 'claimed')
                        """,
                        (now, challenge_id),
                    )

                    grant_id = uuid4()
                    raw_grant = generate_reset_grant_token()
                    grant_digest = compute_grant_digest(raw_grant)
                    grant_expires_at = now + RESET_GRANT_TTL

                    cur.execute(
                        """
                        INSERT INTO reset_grants (
                            id,
                            user_id,
                            challenge_id,
                            issued_auth_epoch,
                            grant_digest,
                            issued_at,
                            expires_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            grant_id,
                            row_user_id,
                            challenge_id,
                            current_epoch,
                            grant_digest,
                            now,
                            grant_expires_at,
                        ),
                    )
                    issued_result = ResetGrantIssueResult(
                        grant_id=grant_id,
                        raw_grant=raw_grant,
                        expires_at=grant_expires_at,
                    )

    if failure_error is not None:
        raise failure_error
    assert issued_result is not None
    return issued_result


def consume_reset_grant_and_reset_password(
    *,
    raw_grant: str,
    new_password: str,
    now_fn: Callable[[], datetime] = timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> PasswordResetResult:
    """Atomically consume a single-use epoch-bound `ResetGrant`, replace the
    password, bump `auth_epoch`, revoke ALL sessions, and scrub recovery state.
    """
    if not isinstance(raw_grant, str) or not raw_grant.strip():
        raise ResetGrantInvalidError("Reset grant is invalid or expired.")

    validated_new_password = validate_new_password(new_password)
    # Pre-hash Argon2id outside DB locks.
    new_password_hash = make_password(validated_new_password)
    grant_digest = compute_grant_digest(raw_grant)

    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(
                "SELECT id, user_id FROM reset_grants WHERE grant_digest = %s",
                (grant_digest,),
            )
            probe = cur.fetchone()
            if probe is None:
                raise ResetGrantInvalidError("Reset grant is invalid or expired.")
            grant_id: UUID = probe[0]
            user_id: UUID = probe[1]

            # Rank 1: Exclusive account-security + users fence.
            cur.execute(
                """
                SELECT u.is_active, sec.auth_epoch
                FROM users u
                JOIN account_security sec ON sec.user_id = u.id
                WHERE u.id = %s
                FOR UPDATE OF sec, u
                """,
                (user_id,),
            )
            acct_row = cur.fetchone()
            if acct_row is None or not bool(acct_row[0]):
                raise ResetGrantInvalidError("Reset grant is invalid or expired.")
            current_epoch = int(acct_row[1])

            # Lock the grant and parent challenge.
            cur.execute(
                """
                SELECT g.issued_auth_epoch, g.expires_at, g.consumed_at, g.revoked_at,
                       c.state
                FROM reset_grants g
                JOIN recovery_challenges c ON c.id = g.challenge_id
                WHERE g.id = %s
                FOR UPDATE OF g, c
                """,
                (grant_id,),
            )
            grant_row = cur.fetchone()
            if grant_row is None:
                raise ResetGrantInvalidError("Reset grant is invalid or expired.")

            issued_epoch, expires_at, consumed_at, revoked_at, challenge_state = (
                grant_row
            )
            now = _require_utc_now(now_fn)

            if (
                consumed_at is not None
                or revoked_at is not None
                or now >= expires_at
                or int(issued_epoch) != current_epoch
                or challenge_state != "verified"
            ):
                raise ResetGrantInvalidError("Reset grant is invalid or expired.")

            # Replace password, bump auth_epoch, and mark grant consumed.
            cur.execute(
                "UPDATE users SET password = %s WHERE id = %s",
                (new_password_hash, user_id),
            )
            cur.execute(
                """
                UPDATE account_security
                SET auth_epoch = auth_epoch + 1,
                    updated_at = %s
                WHERE user_id = %s
                RETURNING auth_epoch
                """,
                (now, user_id),
            )
            ep_row = cur.fetchone()
            assert ep_row is not None
            new_epoch = int(ep_row[0])

            cur.execute(
                "UPDATE reset_grants SET consumed_at = %s WHERE id = %s",
                (now, grant_id),
            )

            # Invalidate all remaining recovery challenges, grants, and outbox rows.
            revoke_user_recovery_state_in_tx(
                user_id=user_id,
                now=now,
                exclude_grant_id=grant_id,
            )

            # Revoke ALL sessions in canonical Rank 2a -> Rank 2b order.
            cur.execute(
                """
                SELECT session_key
                FROM authenticated_sessions
                WHERE user_id = %s
                ORDER BY session_key ASC
                """,
                (user_id,),
            )
            candidate_keys = [str(row[0]) for row in cur.fetchall()]
            locked_meta_keys: list[str] = []
            if candidate_keys:
                cur.execute(
                    """
                    SELECT session_key
                    FROM django_session
                    WHERE session_key = ANY(%s::varchar[])
                    ORDER BY session_key ASC
                    FOR UPDATE
                    """,
                    (candidate_keys,),
                )
                locked_native_keys = [str(row[0]) for row in cur.fetchall()]

                cur.execute(
                    """
                    SELECT session_key
                    FROM authenticated_sessions
                    WHERE user_id = %s
                    ORDER BY session_key ASC
                    FOR UPDATE
                    """,
                    (user_id,),
                )
                locked_meta_keys = [str(row[0]) for row in cur.fetchall()]

                if locked_native_keys:
                    cur.execute(
                        (
                            "DELETE FROM django_session "
                            "WHERE session_key = ANY(%s::varchar[])"
                        ),
                        (locked_native_keys,),
                    )
                if locked_meta_keys:
                    cur.execute(
                        "DELETE FROM authenticated_sessions WHERE user_id = %s",
                        (user_id,),
                    )

        if before_commit_hook is not None:
            before_commit_hook()

    _logger.info("password_reset_completed user_id=%s", user_id)
    return PasswordResetResult(
        user_id=user_id,
        new_auth_epoch=new_epoch,
        revoked_session_count=len(locked_meta_keys),
    )


def cancel_recovery_challenge(
    *,
    challenge_id: UUID,
    now_fn: Callable[[], datetime] = timezone.now,
) -> bool:
    """Cancel a challenge, revoke any associated grant, and scrub its outbox row."""
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT state
                FROM recovery_challenges
                WHERE id = %s
                FOR UPDATE
                """,
                (challenge_id,),
            )
            row = cur.fetchone()
            if row is None:
                return False

            now = _require_utc_now(now_fn)
            if row[0] in ("active", "verified"):
                cur.execute(
                    "UPDATE recovery_challenges SET state = 'canceled' WHERE id = %s",
                    (challenge_id,),
                )
            cur.execute(
                """
                UPDATE reset_grants
                SET revoked_at = %s
                WHERE challenge_id = %s
                  AND consumed_at IS NULL
                  AND revoked_at IS NULL
                """,
                (now, challenge_id),
            )
            cur.execute(
                """
                UPDATE recovery_mail_outbox
                SET state = 'canceled',
                    encrypted_payload = NULL,
                    claim_until = NULL,
                    completed_at = %s
                WHERE challenge_id = %s
                  AND state IN ('pending', 'claimed')
                """,
                (now, challenge_id),
            )
            return True


def claim_pending_outbox_item(
    *,
    now_fn: Callable[[], datetime] = timezone.now,
) -> ClaimedOutboxItem | None:
    """Claim one eligible pending (or lease-expired) outbox item using
    `FOR UPDATE SKIP LOCKED`, recheck challenge liveness & auth_epoch, and
    decrypt its AEAD payload. Stale/expired items are canceled and scrubbed.
    """
    with transaction.atomic():
        with connection.cursor() as cur:
            now = _require_utc_now(now_fn)
            cur.execute(
                """
                SELECT o.id, o.challenge_id, o.encrypted_payload, o.key_id,
                       o.expires_at, o.attempts,
                       c.state, c.expires_at, c.user_id, c.issued_auth_epoch
                FROM recovery_mail_outbox o
                JOIN recovery_challenges c ON c.id = o.challenge_id
                WHERE (
                    o.state = 'pending'
                    AND (o.next_attempt_at IS NULL OR o.next_attempt_at <= %s)
                ) OR (
                    o.state = 'claimed'
                    AND o.claim_until IS NOT NULL
                    AND o.claim_until <= %s
                )
                ORDER BY o.created_at ASC
                FOR UPDATE OF o SKIP LOCKED
                LIMIT 1
                """,
                (now, now),
            )
            row = cur.fetchone()
            if row is None:
                return None

            (
                outbox_id,
                challenge_id,
                encrypted_payload,
                key_id,
                outbox_expires_at,
                attempts,
                challenge_state,
                challenge_expires_at,
                user_id,
                issued_epoch,
            ) = row

            is_live = (
                challenge_state == "active"
                and now < outbox_expires_at
                and now < challenge_expires_at
                and user_id is not None
                and encrypted_payload is not None
            )
            if is_live:
                cur.execute(
                    """
                    SELECT u.is_active, sec.auth_epoch
                    FROM users u
                    JOIN account_security sec ON sec.user_id = u.id
                    WHERE u.id = %s
                    """,
                    (user_id,),
                )
                acct_row = cur.fetchone()
                if (
                    acct_row is None
                    or not bool(acct_row[0])
                    or int(acct_row[1]) != int(issued_epoch)
                ):
                    is_live = False

            if not is_live:
                cur.execute(
                    """
                    UPDATE recovery_mail_outbox
                    SET state = 'canceled',
                        encrypted_payload = NULL,
                        claim_until = NULL,
                        completed_at = %s
                    WHERE id = %s
                    """,
                    (now, outbox_id),
                )
                return None

            payload = decrypt_outbox_payload(
                challenge_id=challenge_id,
                expires_at=outbox_expires_at,
                key_id=str(key_id),
                encrypted_payload=bytes(encrypted_payload),
            )
            next_attempts = int(attempts) + 1
            cur.execute(
                """
                UPDATE recovery_mail_outbox
                SET state = 'claimed',
                    attempts = %s,
                    claim_until = %s
                WHERE id = %s
                """,
                (next_attempts, now + OUTBOX_CLAIM_LEASE, outbox_id),
            )
            return ClaimedOutboxItem(
                outbox_id=outbox_id,
                challenge_id=challenge_id,
                expires_at=outbox_expires_at,
                attempts=next_attempts,
                payload=payload,
            )


def complete_outbox_delivery(
    *,
    outbox_id: UUID,
    succeeded: bool,
    now_fn: Callable[[], datetime] = timezone.now,
) -> bool:
    """Mark a claimed outbox row terminal (`sent` or `failed`) and scrub ciphertext."""
    target_state = "sent" if succeeded else "failed"
    with transaction.atomic():
        with connection.cursor() as cur:
            now = _require_utc_now(now_fn)
            cur.execute(
                """
                UPDATE recovery_mail_outbox
                SET state = %s,
                    encrypted_payload = NULL,
                    claim_until = NULL,
                    completed_at = %s
                WHERE id = %s AND state IN ('pending', 'claimed')
                """,
                (target_state, now, outbox_id),
            )
            return cur.rowcount == 1
