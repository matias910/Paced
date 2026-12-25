"""PostgreSQL atomic password recovery and encrypted outbox lifecycle (V21).

Verification-only module using isolated ephemeral schemas via
`PostgresVerificationHarness`. Implements and verifies Paced's candidate
password recovery and outbox delivery bridge
(`docs/architecture/security/security-architecture.md` §5 and
`security-data-model.md`) with zero actual email sending or external providers:
- CSPRNG 6-digit zero-padded recovery codes stored only as keyed HMAC-SHA256
  digests bound to `(challenge_id, code, code_key_id)`.
- 10-minute code & grant expiration, 60-second resend cooldown, atomic 5-attempt
  invalidation (attempt increments commit on failed verification).
- Identical neutral responses for real and decoy (nonexistent) accounts; decoy
  challenges queue zero outbox entries and can never issue valid reset grants.
- Atomic single-use 256-bit reset grants stored only as SHA-256 digests, bound
  to `(user_id, challenge_id, issued_auth_epoch)`, strictly isolated from
  normal domain session authentication.
- Authenticated outbox payload encryption (unique 128-bit nonce + AAD binding
  `challenge_id` & `expires_at`, key kept outside DB) and `SKIP LOCKED` worker
  claiming that automatically suppresses & scrubs expired/superseded/revoked
  messages before delivery.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

import psycopg
from django.contrib.auth.hashers import make_password
from psycopg import sql

CODE_TTL = timedelta(minutes=10)
RESEND_COOLDOWN = timedelta(seconds=60)
GRANT_TTL = timedelta(minutes=10)
MAX_INVALID_ATTEMPTS = 5
OUTBOX_CLAIM_LEASE = timedelta(seconds=30)

_TARGET_HMAC_KEY = b"paced-v21-target-digest-external-key"
_CODE_HMAC_KEY = b"paced-v21-code-digest-external-key"
_CODE_KEY_ID = "code-k1"
_OUTBOX_AEAD_KEY = b"paced-v21-outbox-aead-external-key-32b!"
_OUTBOX_KEY_ID = "outbox-k1"


class RecoveryError(RuntimeError):
    """Base error for V21 password recovery and outbox verification."""


class RecoveryCooldownError(RecoveryError):
    """Raised when a resend arrives before the 60-second cooldown elapses."""


class RecoveryVerificationFailedError(RecoveryError):
    """Raised on invalid, expired, consumed, or invalidated recovery code."""


class ResetGrantInvalidError(RecoveryError):
    """Raised when a reset grant is missing, expired, consumed, or revoked."""


class RecoveryPasswordPolicyError(RecoveryError):
    """Raised when the new password fails 15..128-char policy (grant preserved)."""


class DomainAuthorityDeniedError(RecoveryError):
    """Raised when a reset grant is presented to a normal domain endpoint."""


class OutboxIntegrityError(RecoveryError):
    """Raised when outbox ciphertext or AAD fails authentication."""


class RecoveryFailureStage(StrEnum):
    AFTER_CHALLENGE_INSERT = "after_challenge_insert"
    AFTER_GRANT_INSERT = "after_grant_insert"
    AFTER_PASSWORD_RESET_BEFORE_COMMIT = "after_password_reset_before_commit"


class InjectedRecoveryFailureError(RecoveryError):
    def __init__(self, stage: RecoveryFailureStage) -> None:
        self.stage = stage
        super().__init__(f"Injected recovery failure at {stage.value}.")


@dataclass(frozen=True, slots=True)
class RecoveryRequestResponse:
    """Neutral public response shaped identically for real and decoy accounts."""

    challenge_id: UUID
    accepted: bool
    resend_after_seconds: int


@dataclass(frozen=True, slots=True)
class RecoveryRequestDebugCapture:
    """Test-only capture of generated code (never persisted in plaintext)."""

    response: RecoveryRequestResponse
    issued_code_for_test: str | None
    is_decoy: bool


@dataclass(frozen=True, slots=True)
class RecoveryVerifyOutcome:
    challenge_id: UUID
    grant_id: UUID
    raw_grant_token: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class PasswordResetOutcome:
    user_id: UUID
    new_auth_epoch: int
    revoked_session_count: int


@dataclass(frozen=True, slots=True)
class ClaimedOutboxDelivery:
    outbox_id: UUID
    challenge_id: UUID
    recipient_email: str
    recovery_code: str


def compute_target_digest(email: str) -> bytes:
    normalized = email.strip().lower().encode("utf-8")
    return hmac.new(_TARGET_HMAC_KEY, normalized, hashlib.sha256).digest()


def compute_code_digest(
    challenge_id: UUID,
    code: str,
    *,
    key_id: str = _CODE_KEY_ID,
) -> bytes:
    msg = f"{key_id}:{challenge_id}:{code}".encode("utf-8")
    return hmac.new(_CODE_HMAC_KEY, msg, hashlib.sha256).digest()


def compute_grant_digest(raw_grant_token: str) -> bytes:
    return hashlib.sha256(
        f"paced-reset-grant:{raw_grant_token}".encode("utf-8")
    ).digest()


def _keystream_bytes(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(
            enc_key,
            nonce + counter.to_bytes(4, "big"),
            hashlib.sha256,
        ).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_outbox_payload(
    *,
    challenge_id: UUID,
    expires_at: datetime,
    recipient_email: str,
    recovery_code: str,
    key_id: str = _OUTBOX_KEY_ID,
) -> bytes:
    """Encrypt outbox payload using unique 128-bit nonce + Encrypt-then-MAC
    with AAD bound to `(key_id, challenge_id, expires_at)`.
    """
    enc_key = hmac.new(_OUTBOX_AEAD_KEY, b"enc", hashlib.sha256).digest()
    mac_key = hmac.new(_OUTBOX_AEAD_KEY, b"mac", hashlib.sha256).digest()
    nonce = secrets.token_bytes(16)
    plaintext = json.dumps(
        {"email": recipient_email, "code": recovery_code},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    stream = _keystream_bytes(enc_key, nonce, len(plaintext))
    ciphertext = bytes(a ^ b for a, b in zip(plaintext, stream, strict=True))
    aad = (
        f"{key_id}|{challenge_id}|{expires_at.astimezone(timezone.utc).isoformat()}"
    ).encode("utf-8")
    tag = hmac.new(mac_key, aad + nonce + ciphertext, hashlib.sha256).digest()
    return nonce + tag + ciphertext


def decrypt_outbox_payload(
    blob: bytes,
    *,
    challenge_id: UUID,
    expires_at: datetime,
    key_id: str = _OUTBOX_KEY_ID,
) -> tuple[str, str]:
    """Authenticate AAD + tag and decrypt outbox payload."""
    if len(blob) < 48:
        raise OutboxIntegrityError("Outbox ciphertext blob is truncated.")
    nonce = blob[:16]
    tag = blob[16:48]
    ciphertext = blob[48:]
    enc_key = hmac.new(_OUTBOX_AEAD_KEY, b"enc", hashlib.sha256).digest()
    mac_key = hmac.new(_OUTBOX_AEAD_KEY, b"mac", hashlib.sha256).digest()
    aad = (
        f"{key_id}|{challenge_id}|{expires_at.astimezone(timezone.utc).isoformat()}"
    ).encode("utf-8")
    expected_tag = hmac.new(mac_key, aad + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise OutboxIntegrityError("Outbox AEAD authentication tag mismatch.")
    stream = _keystream_bytes(enc_key, nonce, len(ciphertext))
    plaintext = bytes(a ^ b for a, b in zip(ciphertext, stream, strict=True))
    doc = json.loads(plaintext.decode("utf-8"))
    return str(doc["email"]), str(doc["code"])


def create_recovery_schema_objects(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> None:
    """Create disposable V21 recovery, grant, outbox, and session tables."""
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE {s}.users (
                    id UUID PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE
                );

                CREATE TABLE {s}.account_security (
                    user_id UUID PRIMARY KEY REFERENCES {s}.users (id),
                    auth_epoch BIGINT NOT NULL CHECK (auth_epoch >= 1),
                    updated_at TIMESTAMPTZ NOT NULL
                );

                CREATE TABLE {s}.django_session (
                    session_key VARCHAR(40) PRIMARY KEY,
                    session_data TEXT NOT NULL,
                    expire_date TIMESTAMPTZ NOT NULL
                );

                CREATE TABLE {s}.authenticated_sessions (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.users (id),
                    session_key VARCHAR(40) NOT NULL UNIQUE
                        REFERENCES {s}.django_session (session_key)
                        ON DELETE CASCADE,
                    issued_auth_epoch BIGINT NOT NULL CHECK (issued_auth_epoch >= 1)
                );

                CREATE TABLE {s}.recovery_challenges (
                    id UUID PRIMARY KEY,
                    user_id UUID NULL REFERENCES {s}.users (id),
                    target_digest BYTEA NOT NULL,
                    issued_auth_epoch BIGINT NULL CHECK (
                        (user_id IS NULL AND issued_auth_epoch IS NULL)
                        OR (user_id IS NOT NULL AND issued_auth_epoch >= 1)
                    ),
                    code_digest BYTEA NOT NULL,
                    code_key_id VARCHAR(64) NOT NULL,
                    issued_at TIMESTAMPTZ NOT NULL,
                    expires_at TIMESTAMPTZ NOT NULL CHECK (expires_at > issued_at),
                    resend_after TIMESTAMPTZ NOT NULL CHECK (
                        resend_after > issued_at
                    ),
                    invalid_attempts SMALLINT NOT NULL DEFAULT 0 CHECK (
                        invalid_attempts BETWEEN 0 AND 5
                    ),
                    state VARCHAR(16) NOT NULL CHECK (
                        state IN (
                            'active', 'verified', 'invalidated',
                            'expired', 'canceled'
                        )
                    )
                );

                CREATE UNIQUE INDEX recovery_active_target_uq
                    ON {s}.recovery_challenges (target_digest)
                    WHERE state = 'active';

                CREATE TABLE {s}.reset_grants (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.users (id),
                    challenge_id UUID NOT NULL UNIQUE
                        REFERENCES {s}.recovery_challenges (id),
                    issued_auth_epoch BIGINT NOT NULL CHECK (issued_auth_epoch >= 1),
                    grant_digest BYTEA NOT NULL UNIQUE,
                    issued_at TIMESTAMPTZ NOT NULL,
                    expires_at TIMESTAMPTZ NOT NULL CHECK (expires_at > issued_at),
                    consumed_at TIMESTAMPTZ NULL,
                    revoked_at TIMESTAMPTZ NULL,
                    CHECK (NOT (consumed_at IS NOT NULL AND revoked_at IS NOT NULL))
                );

                CREATE TABLE {s}.recovery_mail_outbox (
                    id UUID PRIMARY KEY,
                    challenge_id UUID NOT NULL UNIQUE
                        REFERENCES {s}.recovery_challenges (id),
                    encrypted_payload BYTEA NULL,
                    key_id VARCHAR(64) NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL,
                    expires_at TIMESTAMPTZ NOT NULL CHECK (expires_at > created_at),
                    state VARCHAR(16) NOT NULL CHECK (
                        state IN ('pending', 'claimed', 'sent', 'failed', 'canceled')
                    ),
                    attempts SMALLINT NOT NULL DEFAULT 0 CHECK (attempts >= 0),
                    claim_until TIMESTAMPTZ NULL,
                    completed_at TIMESTAMPTZ NULL,
                    CHECK (
                        (state IN ('pending', 'claimed')
                         AND encrypted_payload IS NOT NULL)
                        OR (state IN ('sent', 'failed', 'canceled')
                            AND encrypted_payload IS NULL)
                    )
                );
                """
            ).format(s=s)
        )
    conn.commit()


def request_password_recovery(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    email: str,
    now: datetime,
    fail_at: RecoveryFailureStage | None = None,
) -> RecoveryRequestDebugCapture:
    """Create or resend a password recovery challenge for real or decoy target.

    - Real active user: binds challenge to `(user_id, auth_epoch)`, enqueues
      encrypted outbox entry in the same transaction.
    - Nonexistent/inactive user (decoy): creates decoy challenge (`user_id=NULL`),
      queues ZERO outbox rows, returns identical neutral public response shape.
    - Resending before `resend_after` (60s) raises `RecoveryCooldownError`.
    - Resending after 60s atomically invalidates prior active/verified challenge,
      revokes prior unconsumed grant, and cancels/scrubs pending outbox row.
    """
    normalized_email = email.strip().lower()
    target_digest = compute_target_digest(normalized_email)
    s = sql.Identifier(schema_name)

    try:
        with conn.cursor() as cur:
            # Resolve real user (if any) and acquire Rank 1 shared fence first.
            cur.execute(
                sql.SQL(
                    """
                    SELECT u.id, u.is_active, sec.auth_epoch
                    FROM {s}.users u
                    JOIN {s}.account_security sec ON sec.user_id = u.id
                    WHERE lower(u.email) = %s
                    FOR SHARE OF sec
                    """
                ).format(s=s),
                (normalized_email,),
            )
            u_row = cur.fetchone()
            real_user_id: UUID | None = None
            real_epoch: int | None = None
            if u_row is not None and bool(u_row[1]):
                real_user_id = u_row[0]
                real_epoch = int(u_row[2])

            # Lock existing active/verified challenges for this target_digest.
            cur.execute(
                sql.SQL(
                    """
                    SELECT id, state, resend_after, expires_at
                    FROM {s}.recovery_challenges
                    WHERE target_digest = %s
                      AND state IN ('active', 'verified')
                    ORDER BY issued_at DESC
                    FOR UPDATE
                    """
                ).format(s=s),
                (target_digest,),
            )
            existing_rows = cur.fetchall()
            for _ex_id, ex_state, ex_resend_after, ex_expires_at in existing_rows:
                if (
                    ex_state == "active"
                    and now < ex_resend_after
                    and now < ex_expires_at
                ):
                    raise RecoveryCooldownError(
                        "60-second recovery resend cooldown has not elapsed."
                    )

            # Invalidate prior active/verified challenges, revoke prior grants,
            # and cancel/scrub pending outbox messages for this target!
            if existing_rows:
                old_ids = [r[0] for r in existing_rows]
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.recovery_mail_outbox
                        SET state = 'canceled',
                            encrypted_payload = NULL,
                            completed_at = %s
                        WHERE challenge_id = ANY(%s::UUID[])
                          AND state IN ('pending', 'claimed')
                        """
                    ).format(s=s),
                    (now, old_ids),
                )
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.reset_grants
                        SET revoked_at = %s
                        WHERE challenge_id = ANY(%s::UUID[])
                          AND consumed_at IS NULL
                          AND revoked_at IS NULL
                        """
                    ).format(s=s),
                    (now, old_ids),
                )
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.recovery_challenges
                        SET state = CASE
                            WHEN expires_at <= %s THEN 'expired'
                            ELSE 'invalidated'
                        END
                        WHERE id = ANY(%s::UUID[])
                        """
                    ).format(s=s),
                    (now, old_ids),
                )

            challenge_id = uuid4()
            code = f"{secrets.randbelow(1_000_000):06d}"
            code_digest = compute_code_digest(challenge_id, code)
            expires_at = now + CODE_TTL
            resend_after = now + RESEND_COOLDOWN

            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recovery_challenges (
                        id, user_id, target_digest, issued_auth_epoch,
                        code_digest, code_key_id, issued_at, expires_at,
                        resend_after, invalid_attempts, state
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, 0, 'active'
                    )
                    """
                ).format(s=s),
                (
                    challenge_id,
                    real_user_id,
                    target_digest,
                    real_epoch,
                    code_digest,
                    _CODE_KEY_ID,
                    now,
                    expires_at,
                    resend_after,
                ),
            )

            if fail_at is RecoveryFailureStage.AFTER_CHALLENGE_INSERT:
                raise InjectedRecoveryFailureError(fail_at)

            # Enqueue encrypted outbox entry ONLY for real active accounts!
            if real_user_id is not None:
                ciphertext = encrypt_outbox_payload(
                    challenge_id=challenge_id,
                    expires_at=expires_at,
                    recipient_email=normalized_email,
                    recovery_code=code,
                )
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {s}.recovery_mail_outbox (
                            id, challenge_id, encrypted_payload, key_id,
                            created_at, expires_at, state, attempts
                        ) VALUES (%s, %s, %s, %s, %s, %s, 'pending', 0)
                        """
                    ).format(s=s),
                    (
                        uuid4(),
                        challenge_id,
                        ciphertext,
                        _OUTBOX_KEY_ID,
                        now,
                        expires_at,
                    ),
                )

        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return RecoveryRequestDebugCapture(
        response=RecoveryRequestResponse(
            challenge_id=challenge_id,
            accepted=True,
            resend_after_seconds=int(RESEND_COOLDOWN.total_seconds()),
        ),
        issued_code_for_test=code if real_user_id is not None else None,
        is_decoy=real_user_id is None,
    )


def verify_recovery_code(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    challenge_id: UUID,
    code: str,
    now: datetime,
    fail_at: RecoveryFailureStage | None = None,
) -> RecoveryVerifyOutcome:
    """Atomically verify a 6-digit code and issue a single-use 256-bit grant.

    - Invalid attempts increment `invalid_attempts` and COMMIT (never rolled
      back with the rejection); reaching 5 invalidates the challenge atomically.
    - Decoy challenges (`user_id IS NULL`) can NEVER issue a grant.
    - Concurrent verifications serialize on `recovery_challenges FOR UPDATE`
      so strictly ONE succeeds and consumes the challenge.
    """
    s = sql.Identifier(schema_name)
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    SELECT user_id, issued_auth_epoch, code_digest, code_key_id,
                           expires_at, invalid_attempts, state
                    FROM {s}.recovery_challenges
                    WHERE id = %s
                    FOR UPDATE
                    """
                ).format(s=s),
                (challenge_id,),
            )
            row = cur.fetchone()
            if row is None:
                conn.rollback()
                raise RecoveryVerificationFailedError("Invalid recovery code.")
            (
                user_id,
                issued_epoch,
                stored_digest,
                code_key_id,
                expires_at,
                attempts,
                state,
            ) = row

            if state != "active":
                conn.rollback()
                raise RecoveryVerificationFailedError(
                    "Recovery challenge is no longer active."
                )

            if now >= expires_at:
                cur.execute(
                    sql.SQL(
                        "UPDATE {s}.recovery_challenges SET state = 'expired' "
                        "WHERE id = %s"
                    ).format(s=s),
                    (challenge_id,),
                )
                conn.commit()
                raise RecoveryVerificationFailedError("Recovery code has expired.")

            candidate_digest = compute_code_digest(
                challenge_id, code, key_id=str(code_key_id)
            )
            code_matches = hmac.compare_digest(bytes(stored_digest), candidate_digest)

            # Decoy challenge NEVER succeeds regardless of code!
            if user_id is None or not code_matches:
                new_attempts = int(attempts) + 1
                new_state = (
                    "invalidated" if new_attempts >= MAX_INVALID_ATTEMPTS else "active"
                )
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.recovery_challenges
                        SET invalid_attempts = %s, state = %s
                        WHERE id = %s
                        """
                    ).format(s=s),
                    (new_attempts, new_state, challenge_id),
                )
                if new_state == "invalidated":
                    cur.execute(
                        sql.SQL(
                            """
                            UPDATE {s}.recovery_mail_outbox
                            SET state = 'canceled',
                                encrypted_payload = NULL,
                                completed_at = %s
                            WHERE challenge_id = %s
                              AND state IN ('pending', 'claimed')
                            """
                        ).format(s=s),
                        (now, challenge_id),
                    )
                conn.commit()
                raise RecoveryVerificationFailedError("Invalid recovery code.")

            # Recheck live account epoch (reject if password already rotated!)
            cur.execute(
                sql.SQL(
                    """
                    SELECT u.is_active, sec.auth_epoch
                    FROM {s}.users u
                    JOIN {s}.account_security sec ON sec.user_id = u.id
                    WHERE u.id = %s
                    FOR SHARE OF sec
                    """
                ).format(s=s),
                (user_id,),
            )
            acc = cur.fetchone()
            if acc is None or not bool(acc[0]) or int(acc[1]) != int(issued_epoch):
                cur.execute(
                    sql.SQL(
                        "UPDATE {s}.recovery_challenges SET state = 'invalidated' "
                        "WHERE id = %s"
                    ).format(s=s),
                    (challenge_id,),
                )
                conn.commit()
                raise RecoveryVerificationFailedError(
                    "Recovery challenge superseded by account change."
                )

            raw_grant = secrets.token_urlsafe(32)
            grant_digest = compute_grant_digest(raw_grant)
            grant_id = uuid4()
            grant_expires = now + GRANT_TTL

            cur.execute(
                sql.SQL(
                    "UPDATE {s}.recovery_challenges SET state = 'verified' "
                    "WHERE id = %s"
                ).format(s=s),
                (challenge_id,),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.reset_grants (
                        id, user_id, challenge_id, issued_auth_epoch,
                        grant_digest, issued_at, expires_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """
                ).format(s=s),
                (
                    grant_id,
                    user_id,
                    challenge_id,
                    int(issued_epoch),
                    grant_digest,
                    now,
                    grant_expires,
                ),
            )
            if fail_at is RecoveryFailureStage.AFTER_GRANT_INSERT:
                raise InjectedRecoveryFailureError(fail_at)

        conn.commit()
        return RecoveryVerifyOutcome(
            challenge_id=challenge_id,
            grant_id=grant_id,
            raw_grant_token=raw_grant,
            expires_at=grant_expires,
        )
    except RecoveryVerificationFailedError:
        raise
    except Exception:
        conn.rollback()
        raise


def consume_reset_grant_and_reset_password(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    raw_grant_token: str,
    new_password: str,
    now: datetime,
    fail_at: RecoveryFailureStage | None = None,
) -> PasswordResetOutcome:
    """Atomically validate & consume single-use reset grant under Rank 1
    exclusive account_security fence, replace password, increment auth_epoch,
    and revoke ALL existing sessions & recovery records.

    Password policy validation happens BEFORE consuming the grant so a typo
    does not burn the user's grant.
    """
    if not (15 <= len(new_password) <= 128) or "\x00" in new_password:
        raise RecoveryPasswordPolicyError(
            "New password must be 15..128 characters without NUL."
        )

    grant_digest = compute_grant_digest(raw_grant_token)
    s = sql.Identifier(schema_name)

    try:
        with conn.cursor() as cur:
            # Resolve owner from grant digest first, then acquire Rank 1
            # exclusive account_security fence BEFORE locking grant row!
            cur.execute(
                sql.SQL(
                    "SELECT id, user_id FROM {s}.reset_grants WHERE grant_digest = %s"
                ).format(s=s),
                (grant_digest,),
            )
            probe = cur.fetchone()
            if probe is None:
                raise ResetGrantInvalidError("Invalid reset grant.")
            grant_id, user_id = probe[0], probe[1]

            # Rank 1: Exclusive account-security fence + user lock
            cur.execute(
                sql.SQL(
                    """
                    SELECT u.is_active, sec.auth_epoch
                    FROM {s}.account_security sec
                    JOIN {s}.users u ON u.id = sec.user_id
                    WHERE sec.user_id = %s
                    FOR UPDATE OF sec, u
                    """
                ).format(s=s),
                (user_id,),
            )
            acc = cur.fetchone()
            if acc is None or not bool(acc[0]):
                raise ResetGrantInvalidError("Account is inactive or absent.")
            current_epoch = int(acc[1])

            # Lock and revalidate grant row under exclusive account fence!
            cur.execute(
                sql.SQL(
                    """
                    SELECT issued_auth_epoch, expires_at, consumed_at, revoked_at
                    FROM {s}.reset_grants
                    WHERE id = %s AND user_id = %s
                    FOR UPDATE
                    """
                ).format(s=s),
                (grant_id, user_id),
            )
            g = cur.fetchone()
            if g is None:
                raise ResetGrantInvalidError("Invalid reset grant.")
            g_epoch, g_expires, g_consumed, g_revoked = g
            if (
                g_consumed is not None
                or g_revoked is not None
                or now >= g_expires
                or int(g_epoch) != current_epoch
            ):
                raise ResetGrantInvalidError(
                    "Reset grant is expired, already consumed, or revoked."
                )

            # Update password, consume grant, bump auth_epoch!
            cur.execute(
                sql.SQL("UPDATE {s}.users SET password_hash = %s WHERE id = %s").format(
                    s=s
                ),
                (make_password(new_password), user_id),
            )
            cur.execute(
                sql.SQL(
                    "UPDATE {s}.reset_grants SET consumed_at = %s WHERE id = %s"
                ).format(s=s),
                (now, grant_id),
            )
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.account_security
                    SET auth_epoch = auth_epoch + 1, updated_at = %s
                    WHERE user_id = %s
                    RETURNING auth_epoch
                    """
                ).format(s=s),
                (now, user_id),
            )
            ep_row = cur.fetchone()
            assert ep_row is not None
            new_epoch = int(ep_row[0])

            # Revoke ALL existing sessions (mapping + native django_session)!
            cur.execute(
                sql.SQL(
                    "SELECT session_key FROM {s}.authenticated_sessions "
                    "WHERE user_id = %s ORDER BY session_key ASC FOR UPDATE"
                ).format(s=s),
                (user_id,),
            )
            session_keys = [r[0] for r in cur.fetchall()]
            if session_keys:
                cur.execute(
                    sql.SQL(
                        "DELETE FROM {s}.authenticated_sessions WHERE user_id = %s"
                    ).format(s=s),
                    (user_id,),
                )
                cur.execute(
                    sql.SQL(
                        "DELETE FROM {s}.django_session "
                        "WHERE session_key = ANY(%s::VARCHAR[])"
                    ).format(s=s),
                    (session_keys,),
                )

            # Revoke any other recovery artifacts & scrub pending outbox rows.
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.recovery_mail_outbox mo
                    SET state = 'canceled',
                        encrypted_payload = NULL,
                        completed_at = %s
                    FROM {s}.recovery_challenges rc
                    WHERE mo.challenge_id = rc.id
                      AND rc.user_id = %s
                      AND mo.state IN ('pending', 'claimed')
                    """
                ).format(s=s),
                (now, user_id),
            )
            cur.execute(
                sql.SQL(
                    "UPDATE {s}.recovery_challenges SET state = 'invalidated' "
                    "WHERE user_id = %s AND state IN ('active', 'verified')"
                ).format(s=s),
                (user_id,),
            )

            if fail_at is RecoveryFailureStage.AFTER_PASSWORD_RESET_BEFORE_COMMIT:
                raise InjectedRecoveryFailureError(fail_at)

        conn.commit()
        return PasswordResetOutcome(
            user_id=user_id,
            new_auth_epoch=new_epoch,
            revoked_session_count=len(session_keys),
        )
    except Exception:
        conn.rollback()
        raise


def assert_token_cannot_authorize_domain_request(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    presented_token: str,
) -> None:
    """Verify domain session authorization strictly rejects reset grant tokens."""
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT 1 FROM {s}.authenticated_sessions WHERE session_key = %s"
            ).format(s=s),
            (presented_token[:40],),
        )
        found = cur.fetchone() is not None
    conn.commit()
    if not found:
        raise DomainAuthorityDeniedError(
            "Reset grant token cannot authorize normal authenticated domain routes."
        )


def cancel_recovery_challenge(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    challenge_id: UUID,
    now: datetime,
) -> None:
    """Neutral idempotent cancel: invalidates challenge, revokes any issued
    grant, and cancels/scrubs outbox payload (succeeds neutrally even if absent).
    """
    s = sql.Identifier(schema_name)
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT id FROM {s}.recovery_challenges WHERE id = %s FOR UPDATE"
                ).format(s=s),
                (challenge_id,),
            )
            if cur.fetchone() is not None:
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.recovery_challenges
                        SET state = 'canceled'
                        WHERE id = %s AND state IN ('active', 'verified')
                        """
                    ).format(s=s),
                    (challenge_id,),
                )
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.reset_grants
                        SET revoked_at = %s
                        WHERE challenge_id = %s
                          AND consumed_at IS NULL
                          AND revoked_at IS NULL
                        """
                    ).format(s=s),
                    (now, challenge_id),
                )
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.recovery_mail_outbox
                        SET state = 'canceled',
                            encrypted_payload = NULL,
                            completed_at = %s
                        WHERE challenge_id = %s
                          AND state IN ('pending', 'claimed')
                        """
                    ).format(s=s),
                    (now, challenge_id),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def claim_next_outbox_message(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    now: datetime,
) -> ClaimedOutboxDelivery | None:
    """Atomically claim the next eligible pending outbox message via
    `FOR UPDATE SKIP LOCKED`, suppressing & scrubbing expired, superseded,
    or epoch-revoked messages so stale emails are NEVER delivered.
    """
    s = sql.Identifier(schema_name)
    try:
        while True:
            with conn.cursor() as cur:
                cur.execute(
                    sql.SQL(
                        """
                        SELECT mo.id, mo.challenge_id, mo.encrypted_payload,
                               mo.key_id, mo.expires_at,
                               rc.state AS challenge_state,
                               rc.user_id, rc.issued_auth_epoch,
                               u.is_active, sec.auth_epoch
                        FROM {s}.recovery_mail_outbox mo
                        JOIN {s}.recovery_challenges rc ON rc.id = mo.challenge_id
                        LEFT JOIN {s}.users u ON u.id = rc.user_id
                        LEFT JOIN {s}.account_security sec ON sec.user_id = u.id
                        WHERE mo.state = 'pending'
                        ORDER BY mo.created_at ASC
                        LIMIT 1
                        FOR UPDATE OF mo SKIP LOCKED
                        """
                    ).format(s=s)
                )
                row = cur.fetchone()
                if row is None:
                    conn.commit()
                    return None

                (
                    outbox_id,
                    challenge_id,
                    blob,
                    key_id,
                    expires_at,
                    ch_state,
                    user_id,
                    ch_epoch,
                    is_active,
                    live_epoch,
                ) = row

                is_suppressed = (
                    now >= expires_at
                    or ch_state != "active"
                    or user_id is None
                    or not bool(is_active)
                    or live_epoch is None
                    or int(ch_epoch) != int(live_epoch)
                )
                if is_suppressed:
                    cur.execute(
                        sql.SQL(
                            """
                            UPDATE {s}.recovery_mail_outbox
                            SET state = 'canceled',
                                encrypted_payload = NULL,
                                completed_at = %s
                            WHERE id = %s
                            """
                        ).format(s=s),
                        (now, outbox_id),
                    )
                    conn.commit()
                    continue

                recipient, code = decrypt_outbox_payload(
                    bytes(blob),
                    challenge_id=challenge_id,
                    expires_at=expires_at,
                    key_id=str(key_id),
                )
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.recovery_mail_outbox
                        SET state = 'sent',
                            encrypted_payload = NULL,
                            attempts = attempts + 1,
                            completed_at = %s
                        WHERE id = %s
                        """
                    ).format(s=s),
                    (now, outbox_id),
                )
            conn.commit()
            return ClaimedOutboxDelivery(
                outbox_id=outbox_id,
                challenge_id=challenge_id,
                recipient_email=recipient,
                recovery_code=code,
            )
    except Exception:
        conn.rollback()
        raise
