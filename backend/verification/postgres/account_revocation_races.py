"""PostgreSQL account destruction and password revocation races (V20).

Verification-only module using isolated ephemeral schemas via
`PostgresVerificationHarness`. Implements and verifies Paced's exclusive
account-security fence protocol (`docs/architecture/security/security-data-model.md`
and `docs/architecture/backend/backend-transaction-strategy.md`):
- Password change atomically verifies current password, updates password hash,
  increments `auth_epoch`, deletes ALL owned sessions (mapping + native
  `django_session`), revokes reset grants, invalidates recovery challenges, and
  cancels/scrubs recovery mail outbox rows.
- Account deletion acquires Rank 1 exclusive `account_security` fence + ordered
  domain locks and explicitly removes ALL owned domain & technical records
  (sessions + native `django_session`, recovery challenges/grants/outbox,
  account/target rate buckets, idempotency ledger, reminders, states,
  exclusions, provenance edges, segments, series, tasks, categories,
  account_security, user) in FK-safe order without touching unrelated accounts
  or shared IP aggregates.
- Concurrent writes, logins, recovery resets, and delayed operations cannot
  bypass revocation or resurrect a deleted account.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

import psycopg
from django.contrib.auth.hashers import check_password, make_password
from psycopg import sql
from psycopg.types.json import Jsonb

_TARGET_HMAC_KEY = b"paced-v20-verification-target-digest-key"


class AccountRevocationError(RuntimeError):
    """Base error for V20 account destruction and password revocation."""


class InvalidCredentialsError(AccountRevocationError):
    """Raised on invalid password, inactive account, or missing account."""


class SamePasswordError(AccountRevocationError):
    """Raised when a new password equals the current password."""


class PasswordPolicyError(AccountRevocationError):
    """Raised when a new password violates V1 15..128-character policy."""


class IrreversibleAcknowledgementRequiredError(AccountRevocationError):
    """Raised when account deletion lacks explicit irreversible acknowledgement."""


class RevokedAuthorityError(AccountRevocationError):
    """Raised when a session, grant, or account was revoked or deleted."""


class RevocationFailureStage(StrEnum):
    """Deterministic pre-commit failure injection stages for rollback proofs."""

    AFTER_PASSWORD_UPDATE = "after_password_update"
    AFTER_SESSION_REVOKE = "after_session_revoke"
    AFTER_IDEMPOTENCY_PURGE = "after_idempotency_purge"
    AFTER_DOMAIN_DELETE = "after_domain_delete"
    BEFORE_COMMIT = "before_commit"


class InjectedRevocationFailureError(AccountRevocationError):
    """Raised intentionally at a configured stage to verify full rollback."""

    def __init__(self, stage: RevocationFailureStage) -> None:
        self.stage = stage
        super().__init__(f"Injected revocation failure at {stage.value}.")


@dataclass(frozen=True, slots=True)
class PasswordChangeOutcome:
    user_id: UUID
    previous_epoch: int
    new_epoch: int
    revoked_session_count: int
    revoked_grant_count: int
    invalidated_challenge_count: int


@dataclass(frozen=True, slots=True)
class AccountDeletionOutcome:
    user_id: UUID
    deleted_sessions: int
    deleted_idempotency_rows: int
    deleted_tasks: int
    deleted_series: int
    deleted_categories: int


def compute_target_digest(email: str) -> bytes:
    normalized = email.strip().lower().encode("utf-8")
    return hmac.new(_TARGET_HMAC_KEY, normalized, hashlib.sha256).digest()


def create_account_revocation_schema_objects(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> None:
    """Create disposable V20 tables covering domain + security + idempotency.

    Intentionally avoids `ON DELETE CASCADE` on `users(id)` for owned domain
    and technical tables so tests prove explicit FK-ordered deletion works
    without hidden cascade reliance.
    """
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
                    issued_auth_epoch BIGINT NULL,
                    state TEXT NOT NULL CHECK (
                        state IN (
                            'active', 'verified', 'invalidated',
                            'expired', 'canceled'
                        )
                    )
                );

                CREATE TABLE {s}.reset_grants (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.users (id),
                    challenge_id UUID NOT NULL UNIQUE
                        REFERENCES {s}.recovery_challenges (id),
                    issued_auth_epoch BIGINT NOT NULL CHECK (issued_auth_epoch >= 1),
                    consumed_at TIMESTAMPTZ NULL,
                    revoked_at TIMESTAMPTZ NULL
                );

                CREATE TABLE {s}.recovery_mail_outbox (
                    id UUID PRIMARY KEY,
                    challenge_id UUID NOT NULL UNIQUE
                        REFERENCES {s}.recovery_challenges (id),
                    encrypted_payload BYTEA NULL,
                    state TEXT NOT NULL CHECK (
                        state IN ('pending', 'claimed', 'sent', 'failed', 'canceled')
                    ),
                    CHECK (
                        (state IN ('pending', 'claimed')
                         AND encrypted_payload IS NOT NULL)
                        OR state IN ('sent', 'failed', 'canceled')
                    )
                );

                CREATE TABLE {s}.auth_rate_buckets (
                    id UUID PRIMARY KEY,
                    user_id UUID NULL REFERENCES {s}.users (id),
                    target_digest BYTEA NULL,
                    scope_kind TEXT NOT NULL CHECK (
                        scope_kind IN ('account', 'email_digest', 'ip_digest')
                    ),
                    operation TEXT NOT NULL,
                    count INT NOT NULL CHECK (count >= 0)
                );

                CREATE TABLE {s}.idempotency_ledger (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.users (id),
                    key_digest BYTEA NOT NULL,
                    response_body JSONB NOT NULL,
                    UNIQUE (user_id, key_digest)
                );

                CREATE TABLE {s}.categories (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.users (id),
                    name TEXT NOT NULL,
                    UNIQUE (user_id, id)
                );

                CREATE TABLE {s}.recurring_series (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.users (id),
                    version BIGINT NOT NULL CHECK (version >= 1),
                    UNIQUE (user_id, id)
                );

                CREATE TABLE {s}.recurrence_segments (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    title TEXT NOT NULL,
                    category_id UUID NULL,
                    UNIQUE (user_id, series_id, id),
                    FOREIGN KEY (user_id, series_id)
                        REFERENCES {s}.recurring_series (user_id, id),
                    FOREIGN KEY (user_id, category_id)
                        REFERENCES {s}.categories (user_id, id)
                );

                CREATE TABLE {s}.recurrence_segment_sources (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    target_segment_id UUID NOT NULL,
                    source_segment_id UUID NOT NULL,
                    FOREIGN KEY (user_id, series_id, target_segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, series_id, id),
                    FOREIGN KEY (user_id, series_id, source_segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, series_id, id)
                );

                CREATE TABLE {s}.recurrence_exclusion_ranges (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    source_segment_id UUID NOT NULL,
                    start_index INT NOT NULL CHECK (start_index >= 0),
                    FOREIGN KEY (user_id, series_id, source_segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, series_id, id)
                );

                CREATE TABLE {s}.occurrence_states (
                    occurrence_id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    status TEXT NOT NULL,
                    FOREIGN KEY (user_id, series_id)
                        REFERENCES {s}.recurring_series (user_id, id)
                );

                CREATE TABLE {s}.reminders (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    offset_minutes INT NOT NULL,
                    FOREIGN KEY (user_id, series_id)
                        REFERENCES {s}.recurring_series (user_id, id)
                );

                CREATE TABLE {s}.tasks (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.users (id),
                    category_id UUID NULL,
                    title TEXT NOT NULL,
                    version BIGINT NOT NULL CHECK (version >= 1),
                    FOREIGN KEY (user_id, category_id)
                        REFERENCES {s}.categories (user_id, id)
                );
                """
            ).format(s=s)
        )
    conn.commit()


def snapshot_all_tables(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> dict[str, tuple[tuple[Any, ...], ...]]:
    """Capture an ordered full snapshot across all 17 V20 tables."""
    s = sql.Identifier(schema_name)
    table_order_cols = (
        ("users", "id"),
        ("account_security", "user_id"),
        ("django_session", "session_key"),
        ("authenticated_sessions", "id"),
        ("recovery_challenges", "id"),
        ("reset_grants", "id"),
        ("recovery_mail_outbox", "id"),
        ("auth_rate_buckets", "id"),
        ("idempotency_ledger", "id"),
        ("categories", "id"),
        ("recurring_series", "id"),
        ("recurrence_segments", "id"),
        ("recurrence_segment_sources", "id"),
        ("recurrence_exclusion_ranges", "id"),
        ("occurrence_states", "occurrence_id"),
        ("reminders", "id"),
        ("tasks", "id"),
    )
    snap: dict[str, tuple[tuple[Any, ...], ...]] = {}
    with conn.cursor() as cur:
        for tbl, pk in table_order_cols:
            cur.execute(
                sql.SQL("SELECT * FROM {s}.{t} ORDER BY {pk} ASC").format(
                    s=s, t=sql.Identifier(tbl), pk=sql.Identifier(pk)
                )
            )
            snap[tbl] = tuple(cur.fetchall())
    conn.commit()
    return snap


def seed_full_account_footprint(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    email: str,
    raw_password: str,
    now: datetime,
    id_base: int,
) -> dict[str, Any]:
    """Seed a complete account across all domain, session, recovery, rate,
    and idempotency tables for V20 verification.
    """

    def _u(offset: int) -> UUID:
        return UUID(int=0xFB000000_0000_4000_8000_000000000000 + id_base + offset)

    s = sql.Identifier(schema_name)
    pw_hash = make_password(raw_password)
    t_digest = compute_target_digest(email)
    sk_1 = f"sess_{id_base}_device_1"
    sk_2 = f"sess_{id_base}_device_2"
    chal_id = _u(10)
    grant_id = _u(11)
    outbox_id = _u(12)
    cat_id = _u(20)
    ser_id = _u(30)
    seg_root = _u(31)
    seg_child = _u(32)
    task_id = _u(40)
    occ_id = _u(41)
    rem_id = _u(42)
    idem_id = _u(50)

    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.users (id, email, password_hash, is_active) "
                "VALUES (%s, %s, %s, TRUE)"
            ).format(s=s),
            (user_id, email, pw_hash),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.account_security (user_id, auth_epoch, updated_at) "
                "VALUES (%s, 1, %s)"
            ).format(s=s),
            (user_id, now),
        )
        for idx, sk in enumerate((sk_1, sk_2), start=1):
            cur.execute(
                sql.SQL(
                    "INSERT INTO {s}.django_session "
                    "(session_key, session_data, expire_date) VALUES (%s, %s, %s)"
                ).format(s=s),
                (sk, f"encoded:{user_id}", now + timedelta(days=7)),
            )
            cur.execute(
                sql.SQL(
                    "INSERT INTO {s}.authenticated_sessions "
                    "(id, user_id, session_key, issued_auth_epoch) "
                    "VALUES (%s, %s, %s, 1)"
                ).format(s=s),
                (_u(idx), user_id, sk),
            )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.recovery_challenges "
                "(id, user_id, target_digest, issued_auth_epoch, state) "
                "VALUES (%s, %s, %s, 1, 'verified')"
            ).format(s=s),
            (chal_id, user_id, t_digest),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.reset_grants "
                "(id, user_id, challenge_id, issued_auth_epoch) "
                "VALUES (%s, %s, %s, 1)"
            ).format(s=s),
            (grant_id, user_id, chal_id),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.recovery_mail_outbox "
                "(id, challenge_id, encrypted_payload, state) "
                "VALUES (%s, %s, %s, 'pending')"
            ).format(s=s),
            (outbox_id, chal_id, b"aead-ciphertext-bytes"),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.auth_rate_buckets "
                "(id, user_id, target_digest, scope_kind, operation, count) "
                "VALUES (%s, %s, NULL, 'account', 'change_password', 1), "
                "(%s, NULL, %s, 'email_digest', 'login', 2)"
            ).format(s=s),
            (_u(60), user_id, _u(61), t_digest),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.idempotency_ledger "
                "(id, user_id, key_digest, response_body) "
                "VALUES (%s, %s, %s, %s)"
            ).format(s=s),
            (
                idem_id,
                user_id,
                hashlib.sha256(f"k:{user_id}".encode()).digest(),
                Jsonb({"task_id": str(task_id)}),
            ),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.categories (id, user_id, name) VALUES (%s, %s, 'Work')"
            ).format(s=s),
            (cat_id, user_id),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.recurring_series (id, user_id, version) "
                "VALUES (%s, %s, 1)"
            ).format(s=s),
            (ser_id, user_id),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.recurrence_segments "
                "(id, user_id, series_id, title, category_id) "
                "VALUES (%s, %s, %s, 'Root', %s), (%s, %s, %s, 'Child', %s)"
            ).format(s=s),
            (seg_root, user_id, ser_id, cat_id, seg_child, user_id, ser_id, cat_id),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.recurrence_segment_sources "
                "(id, user_id, series_id, target_segment_id, source_segment_id) "
                "VALUES (%s, %s, %s, %s, %s)"
            ).format(s=s),
            (_u(33), user_id, ser_id, seg_child, seg_root),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.recurrence_exclusion_ranges "
                "(id, user_id, series_id, source_segment_id, start_index) "
                "VALUES (%s, %s, %s, %s, 0)"
            ).format(s=s),
            (_u(34), user_id, ser_id, seg_root),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.occurrence_states "
                "(occurrence_id, user_id, series_id, status) "
                "VALUES (%s, %s, %s, 'completed')"
            ).format(s=s),
            (occ_id, user_id, ser_id),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.reminders (id, user_id, series_id, offset_minutes) "
                "VALUES (%s, %s, %s, 15)"
            ).format(s=s),
            (rem_id, user_id, ser_id),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.tasks (id, user_id, category_id, title, version) "
                "VALUES (%s, %s, %s, 'Owned task', 1)"
            ).format(s=s),
            (task_id, user_id, cat_id),
        )
    conn.commit()
    return {
        "user_id": user_id,
        "email": email,
        "target_digest": t_digest,
        "session_keys": (sk_1, sk_2),
        "challenge_id": chal_id,
        "grant_id": grant_id,
        "outbox_id": outbox_id,
        "category_id": cat_id,
        "series_id": ser_id,
        "task_id": task_id,
        "idempotency_id": idem_id,
    }


def _maybe_fail(
    fail_at: RevocationFailureStage | None,
    stage: RevocationFailureStage,
) -> None:
    if fail_at is stage:
        raise InjectedRevocationFailureError(stage)


def change_password_atomically(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    current_password: str,
    new_password: str,
    now: datetime,
    after_exclusive_fence_hook: Callable[[], None] | None = None,
    fail_at: RevocationFailureStage | None = None,
) -> PasswordChangeOutcome:
    """Change password under Rank 1 exclusive account-security fence.

    Atomically verifies current password, updates hash, increments auth_epoch,
    deletes ALL owned sessions + native django_session rows, and revokes all
    recovery grants/challenges/outbox items.
    """
    if not (15 <= len(new_password) <= 128) or "\x00" in new_password:
        raise PasswordPolicyError("New password must be 15..128 chars without NUL.")

    s = sql.Identifier(schema_name)
    try:
        with conn.cursor() as cur:
            # Rank 1: Exclusive account-security fence + user lock
            cur.execute(
                sql.SQL(
                    """
                    SELECT u.password_hash, u.is_active, sec.auth_epoch
                    FROM {s}.account_security sec
                    JOIN {s}.users u ON u.id = sec.user_id
                    WHERE sec.user_id = %s
                    FOR UPDATE OF sec, u
                    """
                ).format(s=s),
                (user_id,),
            )
            row = cur.fetchone()
            if row is None or not bool(row[1]):
                raise InvalidCredentialsError("Invalid credentials.")
            stored_hash, prev_epoch = str(row[0]), int(row[2])

            if after_exclusive_fence_hook is not None:
                after_exclusive_fence_hook()

            if not check_password(current_password, stored_hash):
                raise InvalidCredentialsError("Current password is incorrect.")
            if current_password == new_password:
                raise SamePasswordError("New password must differ from current.")

            new_hash = make_password(new_password)
            cur.execute(
                sql.SQL("UPDATE {s}.users SET password_hash = %s WHERE id = %s").format(
                    s=s
                ),
                (new_hash, user_id),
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

            _maybe_fail(fail_at, RevocationFailureStage.AFTER_PASSWORD_UPDATE)

            # Revoke ALL sessions (mapping + native django_session rows!)
            cur.execute(
                sql.SQL(
                    """
                    SELECT session_key
                    FROM {s}.authenticated_sessions
                    WHERE user_id = %s
                    ORDER BY session_key ASC
                    FOR UPDATE
                    """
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

            _maybe_fail(fail_at, RevocationFailureStage.AFTER_SESSION_REVOKE)

            # Revoke all unconsumed reset grants, challenges, and pending outbox!
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.reset_grants
                    SET revoked_at = %s
                    WHERE user_id = %s
                      AND consumed_at IS NULL
                      AND revoked_at IS NULL
                    """
                ).format(s=s),
                (now, user_id),
            )
            revoked_grants = cur.rowcount

            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.recovery_mail_outbox mo
                    SET state = 'canceled', encrypted_payload = NULL
                    FROM {s}.recovery_challenges rc
                    WHERE mo.challenge_id = rc.id
                      AND rc.user_id = %s
                      AND mo.state IN ('pending', 'claimed')
                    """
                ).format(s=s),
                (user_id,),
            )

            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.recovery_challenges
                    SET state = 'invalidated'
                    WHERE user_id = %s AND state IN ('active', 'verified')
                    """
                ).format(s=s),
                (user_id,),
            )
            inv_challenges = cur.rowcount

            _maybe_fail(fail_at, RevocationFailureStage.BEFORE_COMMIT)

        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return PasswordChangeOutcome(
        user_id=user_id,
        previous_epoch=prev_epoch,
        new_epoch=new_epoch,
        revoked_session_count=len(session_keys),
        revoked_grant_count=int(revoked_grants),
        invalidated_challenge_count=int(inv_challenges),
    )


def delete_account_atomically(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    current_password: str,
    acknowledge_irreversible: bool,
    after_exclusive_fence_hook: Callable[[], None] | None = None,
    fail_at: RevocationFailureStage | None = None,
) -> AccountDeletionOutcome:
    """Atomically destroy an account and ALL owned domain & technical records
    under Rank 1 exclusive account-security fence + canonical domain lock order.
    """
    if not acknowledge_irreversible:
        raise IrreversibleAcknowledgementRequiredError(
            "Explicit irreversible acknowledgement is required."
        )

    s = sql.Identifier(schema_name)
    try:
        with conn.cursor() as cur:
            # Rank 1: Exclusive account-security fence + user lock
            cur.execute(
                sql.SQL(
                    """
                    SELECT u.email, u.password_hash, u.is_active
                    FROM {s}.account_security sec
                    JOIN {s}.users u ON u.id = sec.user_id
                    WHERE sec.user_id = %s
                    FOR UPDATE OF sec, u
                    """
                ).format(s=s),
                (user_id,),
            )
            row = cur.fetchone()
            if row is None or not bool(row[2]):
                raise InvalidCredentialsError("Invalid credentials.")
            email, stored_hash = str(row[0]), str(row[1])
            target_digest = compute_target_digest(email)

            if after_exclusive_fence_hook is not None:
                after_exclusive_fence_hook()

            if not check_password(current_password, stored_hash):
                raise InvalidCredentialsError("Current password is incorrect.")

            # Rank 2: Lock & remove ALL owned sessions + native django_session rows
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

            _maybe_fail(fail_at, RevocationFailureStage.AFTER_SESSION_REVOKE)

            # Purge owned recovery outbox, grants, challenges, rate buckets,
            # and idempotency ledger rows!
            cur.execute(
                sql.SQL(
                    """
                    DELETE FROM {s}.recovery_mail_outbox mo
                    USING {s}.recovery_challenges rc
                    WHERE mo.challenge_id = rc.id
                      AND (rc.user_id = %s OR rc.target_digest = %s)
                    """
                ).format(s=s),
                (user_id, target_digest),
            )
            cur.execute(
                sql.SQL("DELETE FROM {s}.reset_grants WHERE user_id = %s").format(s=s),
                (user_id,),
            )
            cur.execute(
                sql.SQL(
                    "DELETE FROM {s}.recovery_challenges "
                    "WHERE user_id = %s OR target_digest = %s"
                ).format(s=s),
                (user_id, target_digest),
            )
            cur.execute(
                sql.SQL(
                    """
                    DELETE FROM {s}.auth_rate_buckets
                    WHERE user_id = %s
                       OR (scope_kind = 'email_digest' AND target_digest = %s)
                    """
                ).format(s=s),
                (user_id, target_digest),
            )
            cur.execute(
                sql.SQL("DELETE FROM {s}.idempotency_ledger WHERE user_id = %s").format(
                    s=s
                ),
                (user_id,),
            )
            deleted_idem = cur.rowcount

            _maybe_fail(fail_at, RevocationFailureStage.AFTER_IDEMPOTENCY_PURGE)

            # Canonical domain lock order (Ranks 4 -> 5): categories -> series -> tasks
            cur.execute(
                sql.SQL(
                    "SELECT id FROM {s}.categories WHERE user_id = %s "
                    "ORDER BY id ASC FOR UPDATE"
                ).format(s=s),
                (user_id,),
            )
            cur.execute(
                sql.SQL(
                    "SELECT id FROM {s}.recurring_series WHERE user_id = %s "
                    "ORDER BY id ASC FOR UPDATE"
                ).format(s=s),
                (user_id,),
            )
            cur.execute(
                sql.SQL(
                    "SELECT id FROM {s}.tasks WHERE user_id = %s "
                    "ORDER BY id ASC FOR UPDATE"
                ).format(s=s),
                (user_id,),
            )

            # FK-safe bottom-up domain deletion
            for child_table in (
                "reminders",
                "occurrence_states",
                "recurrence_exclusion_ranges",
                "recurrence_segment_sources",
                "recurrence_segments",
            ):
                cur.execute(
                    sql.SQL("DELETE FROM {s}.{t} WHERE user_id = %s").format(
                        s=s, t=sql.Identifier(child_table)
                    ),
                    (user_id,),
                )

            cur.execute(
                sql.SQL("DELETE FROM {s}.recurring_series WHERE user_id = %s").format(
                    s=s
                ),
                (user_id,),
            )
            deleted_series = cur.rowcount

            cur.execute(
                sql.SQL("DELETE FROM {s}.tasks WHERE user_id = %s").format(s=s),
                (user_id,),
            )
            deleted_tasks = cur.rowcount

            cur.execute(
                sql.SQL("DELETE FROM {s}.categories WHERE user_id = %s").format(s=s),
                (user_id,),
            )
            deleted_cats = cur.rowcount

            _maybe_fail(fail_at, RevocationFailureStage.AFTER_DOMAIN_DELETE)

            # Delete account_security, then users root LAST!
            cur.execute(
                sql.SQL("DELETE FROM {s}.account_security WHERE user_id = %s").format(
                    s=s
                ),
                (user_id,),
            )
            cur.execute(
                sql.SQL("DELETE FROM {s}.users WHERE id = %s").format(s=s),
                (user_id,),
            )

            _maybe_fail(fail_at, RevocationFailureStage.BEFORE_COMMIT)

        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return AccountDeletionOutcome(
        user_id=user_id,
        deleted_sessions=len(session_keys),
        deleted_idempotency_rows=int(deleted_idem),
        deleted_tasks=int(deleted_tasks),
        deleted_series=int(deleted_series),
        deleted_categories=int(deleted_cats),
    )


def attempt_fenced_domain_write(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    session_key: str,
    task_id: UUID,
    new_title: str,
) -> int:
    """Attempt an authenticated task update under Rank 1 shared fence."""
    s = sql.Identifier(schema_name)
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    SELECT u.is_active, sec.auth_epoch
                    FROM {s}.account_security sec
                    JOIN {s}.users u ON u.id = sec.user_id
                    WHERE sec.user_id = %s
                    FOR SHARE OF sec
                    """
                ).format(s=s),
                (user_id,),
            )
            acc = cur.fetchone()
            if acc is None or not bool(acc[0]):
                raise RevokedAuthorityError("Account does not exist or is inactive.")
            current_epoch = int(acc[1])

            cur.execute(
                sql.SQL(
                    """
                    SELECT sess.issued_auth_epoch
                    FROM {s}.authenticated_sessions sess
                    JOIN {s}.django_session ds ON ds.session_key = sess.session_key
                    WHERE sess.session_key = %s AND sess.user_id = %s
                    FOR SHARE OF sess
                    """
                ).format(s=s),
                (session_key, user_id),
            )
            s_row = cur.fetchone()
            if s_row is None or int(s_row[0]) != current_epoch:
                raise RevokedAuthorityError("Session is missing or epoch-revoked.")

            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.tasks
                    SET title = %s, version = version + 1
                    WHERE id = %s AND user_id = %s
                    RETURNING version
                    """
                ).format(s=s),
                (new_title, task_id, user_id),
            )
            t_row = cur.fetchone()
            if t_row is None:
                raise RevokedAuthorityError("Target task no longer exists.")
            new_ver = int(t_row[0])
        conn.commit()
        return new_ver
    except Exception:
        conn.rollback()
        raise


def attempt_fenced_login(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    raw_password: str,
    now: datetime,
) -> str:
    """Attempt login & session issuance under Rank 1 exclusive account fence."""
    s = sql.Identifier(schema_name)
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    SELECT u.password_hash, u.is_active, sec.auth_epoch
                    FROM {s}.account_security sec
                    JOIN {s}.users u ON u.id = sec.user_id
                    WHERE sec.user_id = %s
                    FOR UPDATE OF sec
                    """
                ).format(s=s),
                (user_id,),
            )
            row = cur.fetchone()
            if row is None or not bool(row[1]):
                raise InvalidCredentialsError("Invalid credentials.")
            if not check_password(raw_password, str(row[0])):
                raise InvalidCredentialsError("Invalid credentials.")
            epoch = int(row[2])

            new_sk = f"login_{uuid4().hex[:24]}"
            cur.execute(
                sql.SQL(
                    "INSERT INTO {s}.django_session "
                    "(session_key, session_data, expire_date) VALUES (%s, %s, %s)"
                ).format(s=s),
                (new_sk, f"encoded:{user_id}", now + timedelta(days=7)),
            )
            cur.execute(
                sql.SQL(
                    "INSERT INTO {s}.authenticated_sessions "
                    "(id, user_id, session_key, issued_auth_epoch) "
                    "VALUES (%s, %s, %s, %s)"
                ).format(s=s),
                (uuid4(), user_id, new_sk, epoch),
            )
        conn.commit()
        return new_sk
    except Exception:
        conn.rollback()
        raise


def attempt_fenced_recovery_reset(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    grant_id: UUID,
    new_password: str,
    now: datetime,
) -> int:
    """Attempt password reset using a recovery grant under Rank 1 exclusive fence."""
    s = sql.Identifier(schema_name)
    try:
        with conn.cursor() as cur:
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
                raise RevokedAuthorityError("Account does not exist or is inactive.")
            current_epoch = int(acc[1])

            cur.execute(
                sql.SQL(
                    """
                    SELECT issued_auth_epoch, consumed_at, revoked_at
                    FROM {s}.reset_grants
                    WHERE id = %s AND user_id = %s
                    FOR UPDATE
                    """
                ).format(s=s),
                (grant_id, user_id),
            )
            g = cur.fetchone()
            if (
                g is None
                or g[1] is not None
                or g[2] is not None
                or int(g[0]) != current_epoch
            ):
                raise RevokedAuthorityError(
                    "Recovery grant was revoked, consumed, or bound to stale epoch."
                )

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
                    "UPDATE {s}.account_security "
                    "SET auth_epoch = auth_epoch + 1, updated_at = %s "
                    "WHERE user_id = %s RETURNING auth_epoch"
                ).format(s=s),
                (now, user_id),
            )
            ep_row = cur.fetchone()
            assert ep_row is not None
            new_epoch = int(ep_row[0])
        conn.commit()
        return new_epoch
    except Exception:
        conn.rollback()
        raise
