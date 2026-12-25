"""Django native database session lifecycle and authorization fences (V19).

Verification-only module using real Django 5.2 database sessions
(`django.contrib.sessions.backends.db.SessionStore` and
`django.contrib.sessions.middleware.SessionMiddleware`) backed by real
PostgreSQL inside isolated ephemeral `verify_<hex>` schemas.

Leaves `config.settings.base`, `apps.get_models() == []`, and `public` schema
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
from django.db import connection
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
    """Base error for V19 Django session lifecycle & fence verification."""


class SessionAuthenticationError(SessionFenceError):
    """Raised when session mapping, native row, owner, or epoch fails validation."""


class SessionExpiredError(SessionAuthenticationError):
    """Raised when idle (7d) or absolute (30d) session deadline has passed."""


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
    apps_with_sessions = [*settings.INSTALLED_APPS, "django.contrib.sessions"]

    with override_settings(
        INSTALLED_APPS=apps_with_sessions,
        SESSION_ENGINE="django.contrib.sessions.backends.db",
        SESSION_COOKIE_NAME=SESSION_COOKIE_NAME,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_SAVE_EVERY_REQUEST=False,
    ):
        from django.contrib.sessions.backends.db import SessionStore

        session_model = SessionStore.get_model_class()
        connection.close()
        try:
            with connection.cursor() as dj_cur:
                dj_cur.execute(
                    sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name))
                )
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
) -> None:
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.users (id, email, is_active) VALUES (%s, %s, %s)"
            ).format(s=s),
            (user_id, email, is_active),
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
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    now: datetime,
    prior_session_store: Any | None = None,
) -> IssuedDjangoSession:
    """Issue a real native Django DB session + linked `authenticated_sessions` row.

    If `prior_session_store` is provided (e.g., an anonymous pre-login session),
    rotates the session key via real Django `cycle_key()` so the old session
    key is immediately invalidated and deleted from `django_session`.
    """
    from django.contrib.sessions.backends.db import SessionStore

    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        # Rank 1: Exclusive account-security fence while issuing session.
        cur.execute(
            sql.SQL(
                """
                SELECT u.is_active, sec.auth_epoch
                FROM {s}.users u
                JOIN {s}.account_security sec ON sec.user_id = u.id
                WHERE u.id = %s
                FOR UPDATE OF sec
                """
            ).format(s=s),
            (user_id,),
        )
        row = cur.fetchone()
        if row is None or not bool(row[0]):
            conn.rollback()
            raise SessionAuthenticationError("Account does not exist or is inactive.")
        auth_epoch = int(row[1])
        conn.commit()

    # Use REAL Django SessionStore backed by `verify_<hex>.django_session`!
    idle_exp = now + IDLE_SESSION_TTL
    abs_exp = now + ABSOLUTE_SESSION_TTL
    effective_exp = min(idle_exp, abs_exp)

    if prior_session_store is not None:
        store = prior_session_store
        store["auth_user_id"] = str(user_id)
        store["auth_epoch"] = auth_epoch
        store.set_expiry(effective_exp)
        # Real Django rotation: creates new key and deletes old native row!
        store.cycle_key()
    else:
        store = SessionStore()
        store["auth_user_id"] = str(user_id)
        store["auth_epoch"] = auth_epoch
        store.set_expiry(effective_exp)
        store.create()

    session_key = store.session_key
    assert session_key is not None

    mapping_id = uuid4()
    try:
        with conn.cursor() as cur:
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
        conn.commit()
    except Exception:
        conn.rollback()
        store.delete(session_key)
        raise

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


def _validate_session_under_fence(
    cur: psycopg.Cursor[Any],
    schema_name: str,
    *,
    session_key: str,
    now: datetime,
    lock_mode: str = "FOR SHARE",
) -> AuthorizedSessionContext:
    """Validate native `django_session` + `authenticated_sessions` +
    `account_security.auth_epoch` + idle/absolute expiry under canonical lock order:
      Rank 1: `account_security` (`FOR SHARE`)
      Rank 2: `authenticated_sessions` (`FOR SHARE` or `FOR UPDATE`)
    """
    s = sql.Identifier(schema_name)

    # Discover owner via mapping first without locking out of order, then
    # lock Rank 1 (`account_security`) -> Rank 2 (`authenticated_sessions`)
    # and revalidate mapping + native session row!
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

    mapping_id, uid, issued_epoch, idle_exp, abs_exp, _native_exp = sess_row
    if int(issued_epoch) != current_epoch:
        raise SessionAuthenticationError(
            f"Session auth_epoch {issued_epoch} revoked by current "
            f"account_security epoch {current_epoch}."
        )
    if now >= abs_exp:
        raise SessionExpiredError("Session exceeded 30-day absolute expiration.")
    if now >= idle_exp:
        raise SessionExpiredError("Session exceeded 7-day idle expiration.")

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

            # Rank 5: Lock owned task row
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

    Guarantees:
    - Never resurrects a revoked/deleted session mapping (`rowcount == 0`).
    - Never extends an already-expired (idle or absolute) or epoch-revoked session.
    - Monotonic (`GREATEST`) so out-of-order concurrent refreshes never regress
      `last_activity_at` or `idle_expires_at`, and strictly caps `idle_expires_at`
      at `absolute_expires_at`.
    - Keeps native `django_session.expire_date` aligned with `idle_expires_at`.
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
                    JOIN {s}.account_security sec ON sec.user_id = u.id
                    WHERE sess.session_key = %s
                      AND u.id = sess.user_id
                      AND u.is_active = TRUE
                      AND sess.issued_auth_epoch = sec.auth_epoch
                      AND sess.idle_expires_at > %s
                      AND sess.absolute_expires_at > %s
                    RETURNING sess.idle_expires_at
                    """
                ).format(s=s),
                (
                    activity_time,
                    activity_time,
                    session_key,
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
                    """
                ).format(s=s),
                (new_idle_exp, session_key),
            )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
