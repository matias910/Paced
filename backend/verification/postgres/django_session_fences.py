"""Django native database session lifecycle and authorization fences (V19 / #141).

Verification-only module using real Django 5.2 database sessions
(`django.contrib.sessions.backends.db.SessionStore` and
`django.contrib.sessions.middleware.SessionMiddleware`) backed by real
PostgreSQL inside isolated ephemeral `verify_<hex>` schemas.

Single-transaction atomicity (#141):
- Session issuance holds the Rank 1 exclusive `account_security FOR UPDATE`
  lock continuously inside ONE `django.db.transaction.atomic()` transaction
  across credential verification, native `SessionStore.create()` / `cycle_key()`,
  and `authenticated_sessions` insertion through commit.
- Native `django_session.expire_date` is enforced alongside server-side 7-day
  idle and 30-day absolute deadlines in both authorization checks and
  conditional monotonic activity refresh.
- Leaves `config.settings.base`, `apps.get_models() == []`, and `public` schema
  (0 tables) completely untouched outside the scoped verification context.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import connection, transaction
from django.test import override_settings
from psycopg import sql

from verification.postgres.harness import (
    PostgresVerificationHarness,
    validate_isolated_schema_name,
)

IDLE_SESSION_TTL = timedelta(days=7)
ABSOLUTE_SESSION_TTL = timedelta(days=30)
SESSION_COOKIE_NAME = "__Host-paced_session"


class SessionFenceError(RuntimeError):
    """Base error for V19/#141 Django session lifecycle & fence verification."""


class SessionAuthenticationError(SessionFenceError):
    """Raised when session mapping, native row, owner, or epoch fails validation."""


class SessionExpiredError(SessionAuthenticationError):
    """Raised when idle (7d), absolute (30d), or native session expiry elapsed."""


class InjectedSessionIssuanceError(SessionFenceError):
    """Raised intentionally before commit to verify atomic session rollback."""


@dataclass(frozen=True, slots=True)
class IssuedDjangoSession:
    mapping_id: UUID
    user_id: UUID
    session_key: str
    issued_auth_epoch: int
    issued_at: datetime
    last_activity_at: datetime
    idle_expires_at: datetime
    absolute_expires_at: datetime


@dataclass(frozen=True, slots=True)
class AuthorizedSessionContext:
    mapping_id: UUID
    user_id: UUID
    session_key: str
    auth_epoch: int
    idle_expires_at: datetime
    absolute_expires_at: datetime


def _ensure_django_connection_search_path(schema_name: str) -> None:
    """Ensure the current thread's Django connection targets `schema_name`."""
    validated = validate_isolated_schema_name(schema_name)
    with connection.cursor() as dj_cur:
        dj_cur.execute(
            sql.SQL("SET search_path TO {}").format(sql.Identifier(validated))
        )


def django_backend_pid() -> int:
    """Return PostgreSQL backend PID for the current thread's Django connection."""
    with connection.cursor() as dj_cur:
        dj_cur.execute("SELECT pg_backend_pid()")
        row = dj_cur.fetchone()
    assert row is not None
    return int(row[0])


@contextmanager
def open_isolated_django_session_environment(
    harness: PostgresVerificationHarness,
) -> Iterator[str]:
    """Enable real Django database sessions strictly inside `harness.schema_name`.

    Creates Django's native `django_session` table via Django's own
    `SchemaEditor.create_model(Session)` inside the isolated ephemeral schema,
    then creates Paced's candidate `users`, `account_security`,
    `authenticated_sessions`, and `tasks` verification tables.
    """
    schema_name = validate_isolated_schema_name(harness.schema_name)
    override_kwargs: dict[str, Any] = {
        "SESSION_ENGINE": "django.contrib.sessions.backends.db",
        "SESSION_COOKIE_NAME": SESSION_COOKIE_NAME,
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "SESSION_SAVE_EVERY_REQUEST": False,
    }
    if "django.contrib.sessions" not in settings.INSTALLED_APPS:
        override_kwargs["INSTALLED_APPS"] = [
            *settings.INSTALLED_APPS,
            "django.contrib.sessions",
        ]

    with override_settings(**override_kwargs):
        from django.contrib.sessions.backends.db import SessionStore

        session_model = SessionStore.get_model_class()
        connection.close()
        try:
            _ensure_django_connection_search_path(schema_name)
            # Create REAL native Django `django_session` table via Django itself!
            with connection.schema_editor() as editor:
                editor.create_model(session_model)

            _create_auth_fence_tables(harness.conn_a, schema_name)
            yield schema_name
        finally:
            try:
                if connection.connection is not None:
                    with connection.cursor() as dj_cur:
                        dj_cur.execute("SET search_path TO public")
            finally:
                connection.close()


def _create_auth_fence_tables(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> None:
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE {s}.users (
                    id UUID PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NULL,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE
                );

                CREATE TABLE {s}.account_security (
                    user_id UUID PRIMARY KEY
                        REFERENCES {s}.users (id) ON DELETE CASCADE,
                    auth_epoch BIGINT NOT NULL CHECK (auth_epoch >= 1),
                    created_at TIMESTAMPTZ NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL
                );

                CREATE TABLE {s}.authenticated_sessions (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL
                        REFERENCES {s}.users (id) ON DELETE CASCADE,
                    session_key VARCHAR(40) NOT NULL UNIQUE
                        REFERENCES {s}.django_session (session_key)
                        ON DELETE CASCADE,
                    issued_auth_epoch BIGINT NOT NULL CHECK (issued_auth_epoch >= 1),
                    issued_at TIMESTAMPTZ NOT NULL,
                    last_activity_at TIMESTAMPTZ NOT NULL,
                    absolute_expires_at TIMESTAMPTZ NOT NULL,
                    idle_expires_at TIMESTAMPTZ NOT NULL,
                    CHECK (last_activity_at >= issued_at),
                    CHECK (absolute_expires_at > issued_at),
                    CHECK (
                        idle_expires_at > issued_at
                        AND idle_expires_at <= absolute_expires_at
                    )
                );

                CREATE INDEX auth_sessions_user_idx
                    ON {s}.authenticated_sessions (user_id);

                CREATE TABLE {s}.tasks (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL
                        REFERENCES {s}.users (id) ON DELETE CASCADE,
                    title TEXT NOT NULL CHECK (
                        char_length(btrim(title)) BETWEEN 1 AND 200
                    ),
                    version BIGINT NOT NULL CHECK (version >= 1)
                );
                """
            ).format(s=s)
        )
    conn.commit()


def create_user_with_security(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    email: str,
    now: datetime,
    is_active: bool = True,
    auth_epoch: int = 1,
    raw_password: str | None = None,
) -> None:
    s = sql.Identifier(schema_name)
    pw_hash = make_password(raw_password) if raw_password is not None else None
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.users (id, email, password_hash, is_active) "
                "VALUES (%s, %s, %s, %s)"
            ).format(s=s),
            (user_id, email, pw_hash, is_active),
        )
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {s}.account_security (
                    user_id, auth_epoch, created_at, updated_at
                ) VALUES (%s, %s, %s, %s)
                """
            ).format(s=s),
            (user_id, auth_epoch, now, now),
        )
    conn.commit()


def issue_django_authenticated_session(
    _unused_conn: psycopg.Connection[Any] | None,
    schema_name: str,
    *,
    user_id: UUID,
    now: datetime,
    prior_session_store: Any | None = None,
    raw_password: str | None = None,
    before_lock_pid_hook: Callable[[int], None] | None = None,
    after_exclusive_fence_hook: Callable[[int], None] | None = None,
    fail_before_commit: bool = False,
    close_thread_connection: bool = False,
) -> IssuedDjangoSession:
    """Atomically issue a real native Django DB session + `authenticated_sessions`
    row inside ONE PostgreSQL transaction under Rank 1 `account_security FOR UPDATE`.

    Guarantees (#141):
    - Rank 1 exclusive `account_security` lock is held continuously from
      active/credential/epoch verification through `SessionStore.create()` /
      `cycle_key()` AND `authenticated_sessions` insertion until commit.
    - Eliminates any gap where a concurrent password revocation could bump
      `auth_epoch` between reading epoch and inserting the session.
    - Any pre-commit failure rolls back BOTH `django_session` (including any
      rotated-out old key deletion) AND `authenticated_sessions` atomically.
    """
    from django.contrib.sessions.backends.db import SessionStore

    validated_schema = validate_isolated_schema_name(schema_name)
    s = sql.Identifier(validated_schema)
    _ensure_django_connection_search_path(validated_schema)
    if before_lock_pid_hook is not None:
        before_lock_pid_hook(django_backend_pid())

    idle_exp = now + IDLE_SESSION_TTL
    abs_exp = now + ABSOLUTE_SESSION_TTL
    effective_exp = min(idle_exp, abs_exp)
    mapping_id = uuid4()

    try:
        with transaction.atomic():
            with connection.cursor() as cur:
                # Rank 1: Exclusive account-security fence HELD UNTIL COMMIT!
                cur.execute(
                    sql.SQL(
                        """
                        SELECT u.is_active, u.password_hash, sec.auth_epoch
                        FROM {s}.users u
                        JOIN {s}.account_security sec ON sec.user_id = u.id
                        WHERE u.id = %s
                        FOR UPDATE OF sec, u
                        """
                    ).format(s=s),
                    (user_id,),
                )
                row = cur.fetchone()
                if row is None or not bool(row[0]):
                    raise SessionAuthenticationError(
                        "Account does not exist or is inactive."
                    )
                stored_hash, auth_epoch = row[1], int(row[2])

                if after_exclusive_fence_hook is not None:
                    after_exclusive_fence_hook(auth_epoch)

                if raw_password is not None:
                    if stored_hash is None or not check_password(
                        raw_password, str(stored_hash)
                    ):
                        raise SessionAuthenticationError(
                            "Invalid credentials under account-security fence."
                        )

            # Real Django SessionStore participates in the SAME outer transaction
            # via nested savepoint while Rank 1 lock remains held!
            if prior_session_store is not None:
                store = prior_session_store
                store["auth_user_id"] = str(user_id)
                store["auth_epoch"] = auth_epoch
                store.set_expiry(effective_exp)
                store.cycle_key()
            else:
                store = SessionStore()
                store["auth_user_id"] = str(user_id)
                store["auth_epoch"] = auth_epoch
                store.set_expiry(effective_exp)
                store.create()

            session_key = store.session_key
            assert session_key is not None

            with connection.cursor() as cur:
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {s}.authenticated_sessions (
                            id, user_id, session_key, issued_auth_epoch,
                            issued_at, last_activity_at,
                            absolute_expires_at, idle_expires_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """
                    ).format(s=s),
                    (
                        mapping_id,
                        user_id,
                        session_key,
                        auth_epoch,
                        now,
                        now,
                        abs_exp,
                        effective_exp,
                    ),
                )

            if fail_before_commit:
                raise InjectedSessionIssuanceError(
                    "Injected pre-commit failure after native + mapping insert."
                )
    finally:
        if close_thread_connection:
            connection.close()

    return IssuedDjangoSession(
        mapping_id=mapping_id,
        user_id=user_id,
        session_key=session_key,
        issued_auth_epoch=auth_epoch,
        issued_at=now,
        last_activity_at=now,
        idle_expires_at=effective_exp,
        absolute_expires_at=abs_exp,
    )


def revoke_all_sessions_and_rotate_password(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    new_password: str,
    now: datetime,
    after_exclusive_fence_hook: Callable[[int], None] | None = None,
) -> tuple[int, int]:
    """Atomically rotate password, bump `auth_epoch`, and delete ALL owned
    sessions (both `authenticated_sessions` and native `django_session`) under
    Rank 1 exclusive `account_security FOR UPDATE`.

    Returns `(new_auth_epoch, deleted_session_count)`.
    """
    s = sql.Identifier(schema_name)
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    SELECT sec.auth_epoch
                    FROM {s}.account_security sec
                    JOIN {s}.users u ON u.id = sec.user_id
                    WHERE sec.user_id = %s
                    FOR UPDATE OF sec, u
                    """
                ).format(s=s),
                (user_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise SessionAuthenticationError("Account does not exist.")
            prev_epoch = int(row[0])

            if after_exclusive_fence_hook is not None:
                after_exclusive_fence_hook(prev_epoch)

            cur.execute(
                sql.SQL("UPDATE {s}.users SET password_hash = %s WHERE id = %s").format(
                    s=s
                ),
                (make_password(new_password), user_id),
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
            keys = [r[0] for r in cur.fetchall()]
            if keys:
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
                    (keys,),
                )
        conn.commit()
        return new_epoch, len(keys)
    except Exception:
        conn.rollback()
        raise


def _validate_session_under_fence(
    cur: psycopg.Cursor[Any],
    schema_name: str,
    *,
    session_key: str,
    now: datetime,
    lock_mode: str = "FOR SHARE",
) -> AuthorizedSessionContext:
    """Validate native `django_session` (including `expire_date`) +
    `authenticated_sessions` + `account_security.auth_epoch` + idle/absolute
    expiry under canonical lock order:
      Rank 1: `account_security` (`FOR SHARE`)
      Rank 2: `authenticated_sessions` (`FOR SHARE` or `FOR UPDATE`)
    """
    s = sql.Identifier(schema_name)

    cur.execute(
        sql.SQL(
            "SELECT user_id FROM {s}.authenticated_sessions WHERE session_key = %s"
        ).format(s=s),
        (session_key,),
    )
    probe = cur.fetchone()
    if probe is None:
        raise SessionAuthenticationError(
            "Missing authenticated_sessions mapping (orphan or revoked session)."
        )
    candidate_user_id = probe[0]

    # Rank 1: Shared account-security fence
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
        (candidate_user_id,),
    )
    acc_row = cur.fetchone()
    if acc_row is None or not bool(acc_row[0]):
        raise SessionAuthenticationError("Account is inactive or absent.")
    current_epoch = int(acc_row[1])

    # Rank 2: Lock authenticated_sessions mapping and join native django_session
    lock_clause = (
        sql.SQL("FOR UPDATE OF sess")
        if lock_mode == "FOR UPDATE"
        else sql.SQL("FOR SHARE OF sess")
    )
    cur.execute(
        sql.SQL(
            """
            SELECT sess.id, sess.user_id, sess.issued_auth_epoch,
                   sess.idle_expires_at, sess.absolute_expires_at,
                   ds.expire_date
            FROM {s}.authenticated_sessions sess
            JOIN {s}.django_session ds ON ds.session_key = sess.session_key
            WHERE sess.session_key = %s AND sess.user_id = %s
            """
        ).format(s=s)
        + lock_clause,
        (session_key, candidate_user_id),
    )
    sess_row = cur.fetchone()
    if sess_row is None:
        raise SessionAuthenticationError(
            "Session was revoked or deleted before authorization completed."
        )

    mapping_id, uid, issued_epoch, idle_exp, abs_exp, native_exp = sess_row
    if int(issued_epoch) != current_epoch:
        raise SessionAuthenticationError(
            f"Session auth_epoch {issued_epoch} revoked by current "
            f"account_security epoch {current_epoch}."
        )
    if now >= abs_exp:
        raise SessionExpiredError("Session exceeded 30-day absolute expiration.")
    if now >= idle_exp:
        raise SessionExpiredError("Session exceeded 7-day idle expiration.")
    if now >= native_exp:
        raise SessionExpiredError("Native Django session expire_date has elapsed.")

    return AuthorizedSessionContext(
        mapping_id=mapping_id,
        user_id=uid,
        session_key=session_key,
        auth_epoch=current_epoch,
        idle_expires_at=idle_exp,
        absolute_expires_at=abs_exp,
    )


def execute_authorized_task_mutation(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    session_key: str,
    task_id: UUID,
    new_title: str,
    now: datetime,
    after_session_fence_hook: Callable[[AuthorizedSessionContext], None] | None = None,
) -> int:
    """Execute a domain mutation guarded by Rank 1 -> Rank 2 -> Rank 5 locks."""
    s = sql.Identifier(schema_name)
    try:
        with conn.cursor() as cur:
            auth_ctx = _validate_session_under_fence(
                cur,
                schema_name,
                session_key=session_key,
                now=now,
                lock_mode="FOR SHARE",
            )
            if after_session_fence_hook is not None:
                after_session_fence_hook(auth_ctx)

            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.tasks
                    SET title = %s, version = version + 1
                    WHERE id = %s AND user_id = %s
                    RETURNING version
                    """
                ).format(s=s),
                (new_title, task_id, auth_ctx.user_id),
            )
            row = cur.fetchone()
            if row is None:
                raise SessionAuthenticationError("Target task not owned by actor.")
            new_ver = int(row[0])
        conn.commit()
        return new_ver
    except Exception:
        conn.rollback()
        raise


def logout_current_session(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    session_key: str,
    now: datetime,
    after_session_lock_hook: Callable[[AuthorizedSessionContext], None] | None = None,
) -> None:
    """Logout ONLY the specified session under Rank 1 (FOR SHARE) + Rank 2
    (FOR UPDATE), deleting both `authenticated_sessions` and native
    `django_session` atomically.
    """
    s = sql.Identifier(schema_name)
    try:
        with conn.cursor() as cur:
            auth_ctx = _validate_session_under_fence(
                cur,
                schema_name,
                session_key=session_key,
                now=now,
                lock_mode="FOR UPDATE",
            )
            if after_session_lock_hook is not None:
                after_session_lock_hook(auth_ctx)

            cur.execute(
                sql.SQL(
                    "DELETE FROM {s}.authenticated_sessions WHERE session_key = %s"
                ).format(s=s),
                (session_key,),
            )
            cur.execute(
                sql.SQL("DELETE FROM {s}.django_session WHERE session_key = %s").format(
                    s=s
                ),
                (session_key,),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def refresh_session_activity_monotonically(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    session_key: str,
    activity_time: datetime,
) -> bool:
    """Separate short conditional monotonic activity refresh.

    Guarantees (#141):
    - Never resurrects a revoked/deleted session mapping (`rowcount == 0`).
    - Never extends an already-expired session — checks server-side idle,
      absolute, AND native `django_session.expire_date` deadlines!
    - Monotonic (`GREATEST`) so out-of-order concurrent refreshes never regress
      `last_activity_at` or `idle_expires_at`, and strictly caps `idle_expires_at`
      at `absolute_expires_at`.
    """
    s = sql.Identifier(schema_name)
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.authenticated_sessions sess
                    SET last_activity_at = GREATEST(sess.last_activity_at, %s),
                        idle_expires_at = LEAST(
                            GREATEST(sess.last_activity_at, %s)
                            + INTERVAL '7 days',
                            sess.absolute_expires_at
                        )
                    FROM {s}.users u
                    JOIN {s}.account_security sec ON sec.user_id = u.id,
                         {s}.django_session ds
                    WHERE sess.session_key = %s
                      AND u.id = sess.user_id
                      AND ds.session_key = sess.session_key
                      AND u.is_active = TRUE
                      AND sess.issued_auth_epoch = sec.auth_epoch
                      AND sess.idle_expires_at > %s
                      AND sess.absolute_expires_at > %s
                      AND ds.expire_date > %s
                    RETURNING sess.idle_expires_at
                    """
                ).format(s=s),
                (
                    activity_time,
                    activity_time,
                    session_key,
                    activity_time,
                    activity_time,
                    activity_time,
                ),
            )
            row = cur.fetchone()
            if row is None:
                conn.commit()
                return False
            new_idle_exp = row[0]
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.django_session
                    SET expire_date = GREATEST(expire_date, %s)
                    WHERE session_key = %s
                      AND expire_date > %s
                    """
                ).format(s=s),
                (new_idle_exp, session_key, activity_time),
            )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
