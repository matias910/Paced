"""Server-side authenticated session issuance, validation, renewal, and revocation.

Implements Paced's approved PostgreSQL lock protocol on top of Django's native
database session backend (`django_session`) and `authenticated_sessions`.

Canonical lock order across all session lifecycle and native cleanup paths:
  Rank 1: `account_security`
  Rank 2a: `django_session` (locked BEFORE metadata so every lifecycle operation
           matches PostgreSQL's `ON DELETE CASCADE` order during `clearsessions`
           or raw native deletion: `django_session` -> `authenticated_sessions`)
  Rank 2b: `authenticated_sessions`

Lock modes by operation:
- Authorization:           Rank 1 FOR SHARE  -> Rank 2a FOR SHARE  -> Rank 2b FOR SHARE
- Activity renewal:        Rank 1 FOR SHARE  -> Rank 2a FOR UPDATE -> Rank 2b FOR UPDATE
- Current-session logout:  Rank 1 FOR SHARE  -> Rank 2a FOR UPDATE -> Rank 2b FOR UPDATE
- Session issuance:        Rank 1 FOR UPDATE -> native `SessionStore` + metadata
- Account-wide revocation: Rank 1 FOR UPDATE -> Rank 2a FOR UPDATE (sorted ASC)
                                             -> Rank 2b FOR UPDATE (sorted ASC)
- Native cleanup (`clearsessions`):
                           Rank 2a `django_session` DELETE
                           -> PostgreSQL `ON DELETE CASCADE` to `authenticated_sessions`

Note: `AuthenticatedSession.session` uses `on_delete=models.DO_NOTHING` with a
migration-managed PostgreSQL `ON DELETE CASCADE` FK so Django's `clearsessions`
(`Session.objects.filter(...).delete()`) executes a single `DELETE FROM django_session`
and lets PostgreSQL cascade in Rank 2a -> Rank 2b order instead of Django's ORM
collector deleting `authenticated_sessions` first in reverse order.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from typing import Any
from uuid import UUID

from django.conf import settings
from django.contrib.auth import (
    BACKEND_SESSION_KEY,
    HASH_SESSION_KEY,
    SESSION_KEY,
)
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.sessions.backends.db import SessionStore
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from apps.accounts.models import AccountSecurity, AuthenticatedSession, User
from apps.accounts.recovery import revoke_user_recovery_state_in_tx
from apps.accounts.services import (
    INITIAL_AUTH_EPOCH,
    PASSWORD_MAX_LENGTH,
    AccountError,
    AccountValidationError,
    DuplicateEmailError,
    canonicalize_email,
    is_email_uniqueness_violation,
    validate_email_address,
    validate_new_password,
    verify_account_password,
)

IDLE_SESSION_TTL = timedelta(days=7)
ABSOLUTE_SESSION_TTL = timedelta(days=30)
AUTH_EPOCH_SESSION_KEY = "_paced_auth_epoch"

_DUMMY_PASSWORD_HASH: str | None = None


def _get_dummy_password_hash() -> str:
    """Lazily compute a real Argon2id hash with the configured hasher for
    constant-work timing parity on absent or inactive accounts.
    """
    global _DUMMY_PASSWORD_HASH
    if _DUMMY_PASSWORD_HASH is None:
        _DUMMY_PASSWORD_HASH = make_password("paced-dummy-timing-parity-secret!")
    return _DUMMY_PASSWORD_HASH


class SessionError(AccountError):
    """Base error for server-side session lifecycle failures."""


class SessionAuthenticationError(SessionError):
    """Raised when credentials, account status, mapping, epoch, or payload fail."""


class SessionExpiredError(SessionAuthenticationError):
    """Raised when idle (7d), absolute (30d), or native session expiry elapsed."""


class InvalidCurrentPasswordError(AccountError):
    """Raised when the supplied current password does not match the account."""


@dataclass(frozen=True, slots=True)
class PasswordChangeResult:
    """Result of atomic password replacement and account-wide session revocation."""

    user_id: UUID
    new_auth_epoch: int
    revoked_session_count: int


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """Result of atomic native session and `AuthenticatedSession` creation."""

    session_id: UUID
    user_id: UUID
    session_key: str
    issued_auth_epoch: int
    issued_at: datetime
    last_activity_at: datetime
    idle_expires_at: datetime
    absolute_expires_at: datetime


@dataclass(frozen=True, slots=True)
class AuthorizedSession:
    """Validated session principal held under active PostgreSQL authorization locks."""

    session_id: UUID
    user_id: UUID
    session_key: str
    auth_epoch: int
    issued_at: datetime
    last_activity_at: datetime
    idle_expires_at: datetime
    absolute_expires_at: datetime


@dataclass(frozen=True, slots=True)
class RevocationResult:
    """Result of atomic account-wide epoch advancement and session destruction."""

    user_id: UUID
    new_auth_epoch: int
    revoked_session_count: int


@dataclass(frozen=True, slots=True)
class RegisteredAccountSession:
    """Result of atomic account registration, epoch creation, and session issuance."""

    user: User
    security: AccountSecurity
    session: IssuedSession


def _create_native_and_metadata_session_in_tx(
    *,
    user_id: UUID,
    password_hash: str,
    auth_epoch: int,
    now: datetime,
) -> IssuedSession:
    """Internal helper: create native Django session + `AuthenticatedSession`
    inside the caller's active outer transaction (never exposed as a public
    arbitrary-user-ID issuance endpoint).
    """
    absolute_expires_at = now + ABSOLUTE_SESSION_TTL
    idle_expires_at = min(now + IDLE_SESSION_TTL, absolute_expires_at)

    store = SessionStore()
    store[SESSION_KEY] = str(user_id)
    store[BACKEND_SESSION_KEY] = settings.AUTHENTICATION_BACKENDS[0]
    store[HASH_SESSION_KEY] = _expected_session_auth_hash(
        user_id=user_id,
        password_hash=password_hash,
    )
    store[AUTH_EPOCH_SESSION_KEY] = auth_epoch
    store.set_expiry(idle_expires_at)
    store.create()

    session_key = store.session_key
    if not session_key:
        raise SessionError("Django SessionStore did not assign a session key.")

    metadata = AuthenticatedSession.objects.create(
        user_id=user_id,
        session_id=session_key,
        issued_auth_epoch=auth_epoch,
        issued_at=now,
        last_activity_at=now,
        absolute_expires_at=absolute_expires_at,
        idle_expires_at=idle_expires_at,
    )

    return IssuedSession(
        session_id=metadata.id,
        user_id=user_id,
        session_key=session_key,
        issued_auth_epoch=auth_epoch,
        issued_at=now,
        last_activity_at=now,
        idle_expires_at=idle_expires_at,
        absolute_expires_at=absolute_expires_at,
    )


def _probe_session_owner(session_key: str | None) -> UUID | None:
    if not isinstance(session_key, str) or not session_key.strip():
        return None
    with connection.cursor() as cur:
        cur.execute(
            "SELECT user_id FROM authenticated_sessions WHERE session_key = %s",
            (session_key,),
        )
        row = cur.fetchone()
    return row[0] if row is not None else None


def _replace_prior_browser_session_in_tx(prior_session_key: str | None) -> None:
    """Delete a prior browser session (anonymous or authenticated) inside the
    active outer transaction using canonical Rank 2a -> Rank 2b lock order.

    Caller must already hold any required Rank 1 account_security locks.
    On outer rollback, the prior session is preserved untouched.
    """
    if not isinstance(prior_session_key, str) or not prior_session_key.strip():
        return
    with connection.cursor() as cur:
        # Rank 2a: lock native django_session row FIRST.
        cur.execute(
            """
            SELECT session_key
            FROM django_session
            WHERE session_key = %s
            FOR UPDATE
            """,
            (prior_session_key,),
        )
        native_present = cur.fetchone() is not None

        # Rank 2b: lock authenticated_sessions metadata SECOND.
        cur.execute(
            """
            SELECT id
            FROM authenticated_sessions
            WHERE session_key = %s
            FOR UPDATE
            """,
            (prior_session_key,),
        )
        meta_present = cur.fetchone() is not None

        if native_present:
            cur.execute(
                "DELETE FROM django_session WHERE session_key = %s",
                (prior_session_key,),
            )
        elif meta_present:
            cur.execute(
                "DELETE FROM authenticated_sessions WHERE session_key = %s",
                (prior_session_key,),
            )


def register_account_with_session(
    *,
    email: str,
    password: str,
    prior_session_key: str | None = None,
    now_fn: Callable[[], datetime] = timezone.now,
) -> RegisteredAccountSession:
    """Validate inputs, hash password outside locks, and atomically create
    `User`, `AccountSecurity(auth_epoch=1)`, native `django_session`, and
    `AuthenticatedSession` while safely replacing any prior browser session.
    """
    canonical_email = validate_email_address(email)
    raw_password = validate_new_password(password)

    user = User(
        email=canonical_email,
        is_active=True,
        is_staff=False,
        is_superuser=False,
    )
    # Perform Argon2id hashing outside DB locks.
    user.set_password(raw_password)

    prior_owner_id = _probe_session_owner(prior_session_key)

    with transaction.atomic():
        if prior_owner_id is not None:
            with connection.cursor() as cur:
                # Rank 1: Shared account-security fence for prior browser owner.
                cur.execute(
                    """
                    SELECT auth_epoch
                    FROM account_security
                    WHERE user_id = %s
                    FOR SHARE
                    """,
                    (prior_owner_id,),
                )

        # Replace prior browser session in canonical Rank 2a -> Rank 2b order
        # inside the same transaction so failure rolls back the deletion too.
        _replace_prior_browser_session_in_tx(prior_session_key)

        try:
            user.save()
        except IntegrityError as exc:
            if is_email_uniqueness_violation(exc):
                raise DuplicateEmailError(
                    "An account with this email already exists."
                ) from exc
            raise

        security = AccountSecurity.objects.create(
            user=user,
            auth_epoch=INITIAL_AUTH_EPOCH,
        )

        now = _require_utc_now(now_fn)
        issued = _create_native_and_metadata_session_in_tx(
            user_id=user.id,
            password_hash=user.password,
            auth_epoch=security.auth_epoch,
            now=now,
        )

    return RegisteredAccountSession(user=user, security=security, session=issued)


def _require_utc_now(now_fn: Callable[[], datetime]) -> datetime:
    now = now_fn()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Server session clock must return timezone-aware UTC time.")
    return now.astimezone(dt_timezone.utc)


def _expected_session_auth_hash(*, user_id: UUID, password_hash: str) -> str:
    return User(id=user_id, password=password_hash).get_session_auth_hash()


def _validate_native_session_payload(
    *,
    encoded_session_data: str,
    user_id: UUID,
    password_hash: str,
    current_epoch: int,
) -> None:
    try:
        decoded: dict[str, Any] = SessionStore().decode(encoded_session_data)
    except Exception as exc:
        raise SessionAuthenticationError(
            "Native session payload could not be decoded."
        ) from exc

    if not isinstance(decoded, dict):
        raise SessionAuthenticationError("Native session payload is malformed.")

    stored_user_id = decoded.get(SESSION_KEY)
    if stored_user_id != str(user_id):
        raise SessionAuthenticationError(
            "Native session user identifier does not match session owner."
        )

    stored_backend = decoded.get(BACKEND_SESSION_KEY)
    if (
        not isinstance(stored_backend, str)
        or stored_backend not in settings.AUTHENTICATION_BACKENDS
    ):
        raise SessionAuthenticationError(
            "Native session authentication backend is missing or untrusted."
        )

    stored_hash = decoded.get(HASH_SESSION_KEY)
    expected_hash = _expected_session_auth_hash(
        user_id=user_id,
        password_hash=password_hash,
    )
    if not isinstance(stored_hash, str) or not constant_time_compare(
        stored_hash, expected_hash
    ):
        raise SessionAuthenticationError(
            "Native session auth hash does not match current account credentials."
        )

    stored_epoch = decoded.get(AUTH_EPOCH_SESSION_KEY)
    if stored_epoch != current_epoch:
        raise SessionAuthenticationError(
            "Native session auth epoch does not match current account epoch."
        )


def _lock_and_validate_session(
    *,
    session_key: str,
    session_lock_mode: str,
    now_fn: Callable[[], datetime],
    account_lock_mode: str = "FOR SHARE",
) -> tuple[AuthorizedSession, datetime, str]:
    """Acquire locks in canonical order:
      Rank 1:  `account_security` (`FOR SHARE` or `FOR UPDATE OF sec, u`)
      Rank 2a: `django_session` (`FOR SHARE` or `FOR UPDATE`)
      Rank 2b: `authenticated_sessions` (`FOR SHARE` or `FOR UPDATE`)

    Re-reads authoritative native session and metadata rows after waiting on
    locks, captures fresh server UTC time after all locks are held, and
    validates all authorization and expiry invariants.
    """
    if not isinstance(session_key, str) or not session_key.strip():
        raise SessionAuthenticationError("Session key is missing or invalid.")

    if account_lock_mode == "FOR UPDATE":
        rank1_lock_sql = "FOR UPDATE OF sec, u"
    elif account_lock_mode == "FOR SHARE":
        rank1_lock_sql = "FOR SHARE OF sec"
    else:
        raise ValueError(f"Unsupported account lock mode: {account_lock_mode!r}")

    if session_lock_mode == "FOR UPDATE":
        rank2_lock_sql = "FOR UPDATE"
    elif session_lock_mode == "FOR SHARE":
        rank2_lock_sql = "FOR SHARE"
    else:
        raise ValueError(f"Unsupported session lock mode: {session_lock_mode!r}")

    with connection.cursor() as cur:
        cur.execute(
            "SELECT user_id FROM authenticated_sessions WHERE session_key = %s",
            (session_key,),
        )
        probe = cur.fetchone()
        if probe is None:
            raise SessionAuthenticationError(
                "Missing authenticated_sessions mapping (orphan or revoked session)."
            )
        candidate_user_id: UUID = probe[0]

        # Rank 1: Account-security fence.
        cur.execute(
            f"""
            SELECT u.is_active, u.password, sec.auth_epoch
            FROM users u
            JOIN account_security sec ON sec.user_id = u.id
            WHERE u.id = %s
            {rank1_lock_sql}
            """,
            (candidate_user_id,),
        )
        account_row = cur.fetchone()
        if account_row is None or not bool(account_row[0]):
            raise SessionAuthenticationError("Account does not exist or is inactive.")
        password_hash = str(account_row[1])
        current_epoch = int(account_row[2])

        # Rank 2a: Lock native django_session row FIRST (matches ON DELETE CASCADE).
        cur.execute(
            f"""
            SELECT expire_date, session_data
            FROM django_session
            WHERE session_key = %s
            {rank2_lock_sql}
            """,
            (session_key,),
        )
        native_row = cur.fetchone()
        if native_row is None:
            raise SessionAuthenticationError(
                "Native session was removed before authorization completed."
            )
        native_expire_date, encoded_session_data = native_row

        # Rank 2b: Lock authenticated_sessions metadata row SECOND.
        cur.execute(
            f"""
            SELECT id, user_id, issued_auth_epoch,
                   issued_at, last_activity_at,
                   idle_expires_at, absolute_expires_at
            FROM authenticated_sessions
            WHERE session_key = %s AND user_id = %s
            {rank2_lock_sql}
            """,
            (session_key, candidate_user_id),
        )
        sess_row = cur.fetchone()
        if sess_row is None:
            raise SessionAuthenticationError(
                "Session was revoked or deleted before authorization completed."
            )

    (
        mapping_id,
        uid,
        issued_epoch,
        issued_at,
        last_activity_at,
        idle_expires_at,
        absolute_expires_at,
    ) = sess_row

    # Capture fresh server UTC time strictly AFTER acquiring all locks.
    now = _require_utc_now(now_fn)

    if int(issued_epoch) != current_epoch:
        raise SessionAuthenticationError(
            "Session auth_epoch revoked by current account_security epoch."
        )

    _validate_native_session_payload(
        encoded_session_data=str(encoded_session_data),
        user_id=uid,
        password_hash=password_hash,
        current_epoch=current_epoch,
    )

    if now >= absolute_expires_at:
        raise SessionExpiredError("Session exceeded 30-day absolute expiration.")
    if now >= idle_expires_at:
        raise SessionExpiredError("Session exceeded 7-day idle expiration.")
    if now >= native_expire_date:
        raise SessionExpiredError("Native Django session expire_date has elapsed.")

    return (
        AuthorizedSession(
            session_id=mapping_id,
            user_id=uid,
            session_key=session_key,
            auth_epoch=current_epoch,
            issued_at=issued_at,
            last_activity_at=last_activity_at,
            idle_expires_at=idle_expires_at,
            absolute_expires_at=absolute_expires_at,
        ),
        now,
        str(encoded_session_data),
    )


def issue_authenticated_session(
    *,
    email: str,
    password: str,
    prior_session_key: str | None = None,
    update_last_login: bool = True,
    now_fn: Callable[[], datetime] = timezone.now,
) -> IssuedSession:
    """Verify credentials (strictly read-only before Rank 1, with comparable
    dummy Argon2id work for absent/inactive accounts), acquire deterministic
    Rank 1 locks, revalidate under lock, replace any prior browser session in
    Rank 2a -> 2b order, update `last_login`, and atomically create a fresh
    native Django session + `AuthenticatedSession` row.
    """
    try:
        canonical_email = canonicalize_email(email)
    except AccountValidationError as exc:
        raise SessionAuthenticationError("Invalid credentials.") from exc

    if (
        not canonical_email
        or not isinstance(password, str)
        or not password
        or "\x00" in password
        or len(password) > PASSWORD_MAX_LENGTH
    ):
        raise SessionAuthenticationError("Invalid credentials.")

    # Strictly read-only preliminary Argon2id verification outside the exclusive
    # DB lock (no automatic password rehash write). Run comparable dummy Argon2id
    # work on absent or inactive accounts to reduce timing-based enumeration.
    candidate = (
        User.objects.only("id", "password", "is_active")
        .filter(email=canonical_email)
        .first()
    )
    if candidate is None or not candidate.is_active:
        check_password(password, _get_dummy_password_hash())
        raise SessionAuthenticationError("Invalid credentials.")
    if not verify_account_password(user=candidate, raw_password=password):
        raise SessionAuthenticationError("Invalid credentials.")
    preliminary_password_hash = candidate.password

    prior_owner_id = _probe_session_owner(prior_session_key)

    with transaction.atomic():
        # Deterministic Rank 1 lock ordering across multi-owner account switches
        # (UUID ASC): FOR UPDATE for target account, FOR SHARE for prior owner.
        rank1_targets: list[tuple[UUID, bool]] = [(candidate.id, True)]
        if prior_owner_id is not None and prior_owner_id != candidate.id:
            rank1_targets.append((prior_owner_id, False))
        rank1_targets.sort(key=lambda item: item[0])

        target_row: tuple[Any, ...] | None = None
        with connection.cursor() as cur:
            for lock_uid, is_target in rank1_targets:
                if is_target:
                    cur.execute(
                        """
                        SELECT u.id, u.is_active, u.password, sec.auth_epoch
                        FROM users u
                        JOIN account_security sec ON sec.user_id = u.id
                        WHERE u.id = %s
                        FOR UPDATE OF sec, u
                        """,
                        (lock_uid,),
                    )
                    target_row = cur.fetchone()
                else:
                    cur.execute(
                        """
                        SELECT auth_epoch
                        FROM account_security
                        WHERE user_id = %s
                        FOR SHARE
                        """,
                        (lock_uid,),
                    )

            if target_row is None or not bool(target_row[1]):
                raise SessionAuthenticationError(
                    "Account does not exist or is inactive."
                )
            user_id: UUID = target_row[0]
            locked_password_hash = str(target_row[2])
            current_epoch = int(target_row[3])

        # If credentials rotated while waiting for the lock, reverify read-only.
        if locked_password_hash != preliminary_password_hash:
            if not check_password(password, locked_password_hash):
                raise SessionAuthenticationError(
                    "Credentials changed before session issuance completed."
                )

        # Replace prior browser session in canonical Rank 2a -> 2b order inside
        # the same outer transaction so failure rolls back the replacement too.
        _replace_prior_browser_session_in_tx(prior_session_key)

        # Fresh server UTC time captured under the exclusive account lock.
        now = _require_utc_now(now_fn)
        if update_last_login:
            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE users SET last_login = %s WHERE id = %s",
                    (now, user_id),
                )

        return _create_native_and_metadata_session_in_tx(
            user_id=user_id,
            password_hash=locked_password_hash,
            auth_epoch=current_epoch,
            now=now,
        )


@contextmanager
def authorized_session(
    *,
    session_key: str,
    now_fn: Callable[[], datetime] = timezone.now,
) -> Iterator[AuthorizedSession]:
    """Validate `session_key` and hold Rank 1 (`account_security` FOR SHARE),
    Rank 2a (`django_session` FOR SHARE), and Rank 2b (`authenticated_sessions`
    FOR SHARE) locks until protected work finishes and commits.
    """
    with transaction.atomic():
        auth_ctx, _, _ = _lock_and_validate_session(
            session_key=session_key,
            session_lock_mode="FOR SHARE",
            now_fn=now_fn,
        )
        yield auth_ctx


def validate_session(
    *,
    session_key: str,
    now_fn: Callable[[], datetime] = timezone.now,
) -> AuthorizedSession:
    """Validate `session_key` under shared locks and return its principal."""
    with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
        return auth_ctx


def renew_session_activity(
    *,
    session_key: str,
    now_fn: Callable[[], datetime] = timezone.now,
) -> AuthorizedSession | None:
    """Monotonically renew session activity under:
      Rank 1 (`account_security` FOR SHARE)
      -> Rank 2a (`django_session` FOR UPDATE)
      -> Rank 2b (`authenticated_sessions` FOR UPDATE).

    Never revives an expired, revoked, or deleted session. Returns the updated
    `AuthorizedSession` if renewed, or `None` otherwise.
    """
    with transaction.atomic():
        try:
            auth_ctx, now, encoded_session_data = _lock_and_validate_session(
                session_key=session_key,
                session_lock_mode="FOR UPDATE",
                now_fn=now_fn,
            )
        except SessionAuthenticationError:
            return None

        new_last_activity = max(auth_ctx.last_activity_at, now)
        new_idle_expires_at = min(
            new_last_activity + IDLE_SESSION_TTL,
            auth_ctx.absolute_expires_at,
        )

        # Keep Django's encoded `_session_expiry` inside `session_data` coherent
        # with the authoritative renewed deadline so any later SessionStore.save()
        # cannot regress `django_session.expire_date` back to a stale timestamp.
        store = SessionStore()
        decoded_payload = store.decode(encoded_session_data)
        decoded_payload["_session_expiry"] = new_idle_expires_at.isoformat()
        updated_session_data = store.encode(decoded_payload)

        with connection.cursor() as cur:
            cur.execute(
                """
                UPDATE django_session
                SET expire_date = %s,
                    session_data = %s
                WHERE session_key = %s
                """,
                (new_idle_expires_at, updated_session_data, session_key),
            )
            cur.execute(
                """
                UPDATE authenticated_sessions
                SET last_activity_at = %s,
                    idle_expires_at = %s
                WHERE id = %s
                """,
                (new_last_activity, new_idle_expires_at, auth_ctx.session_id),
            )

    return AuthorizedSession(
        session_id=auth_ctx.session_id,
        user_id=auth_ctx.user_id,
        session_key=auth_ctx.session_key,
        auth_epoch=auth_ctx.auth_epoch,
        issued_at=auth_ctx.issued_at,
        last_activity_at=new_last_activity,
        idle_expires_at=new_idle_expires_at,
        absolute_expires_at=auth_ctx.absolute_expires_at,
    )


def logout_current_session(
    *,
    session_key: str,
    now_fn: Callable[[], datetime] = timezone.now,
) -> bool:
    """Revalidate active user, epoch, native payload, and expiry under:
      Rank 1 (`account_security` FOR SHARE)
      -> Rank 2a (`django_session` FOR UPDATE)
      -> Rank 2b (`authenticated_sessions` FOR UPDATE)
    and atomically destroy ONLY the specified session while leaving sibling
    sessions untouched.

    Returns `True` only if a live, non-expired, non-revoked session was
    validated under lock and destroyed; returns `False` otherwise.
    """
    if not isinstance(session_key, str) or not session_key.strip():
        return False

    with transaction.atomic():
        try:
            _lock_and_validate_session(
                session_key=session_key,
                session_lock_mode="FOR UPDATE",
                now_fn=now_fn,
            )
        except SessionAuthenticationError:
            return False

        with connection.cursor() as cur:
            # Deleting django_session cascades authenticated_sessions in
            # Rank 2a -> 2b order via PostgreSQL ON DELETE CASCADE.
            cur.execute(
                "DELETE FROM django_session WHERE session_key = %s",
                (session_key,),
            )
            return True


def revoke_all_user_sessions(
    *,
    user_id: UUID,
    now_fn: Callable[[], datetime] = timezone.now,
) -> RevocationResult:
    """Advance `account_security.auth_epoch` and atomically destroy ALL
    authenticated sessions (and their native `django_session` rows) for
    `user_id` under canonical lock order:
      Rank 1:  `account_security` (`FOR UPDATE`)
      Rank 2a: `django_session` (`ORDER BY session_key ASC FOR UPDATE`)
      Rank 2b: `authenticated_sessions` (`ORDER BY session_key ASC FOR UPDATE`)
    """
    with transaction.atomic():
        with connection.cursor() as cur:
            # Rank 1: Exclusive account-security fence (prevents new issuance).
            cur.execute(
                """
                SELECT sec.auth_epoch
                FROM account_security sec
                JOIN users u ON u.id = sec.user_id
                WHERE sec.user_id = %s
                FOR UPDATE OF sec, u
                """,
                (user_id,),
            )
            if cur.fetchone() is None:
                raise SessionAuthenticationError("Account does not exist.")

            now = _require_utc_now(now_fn)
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

            # Revoke any active recovery challenges, reset grants, and outbox rows.
            revoke_user_recovery_state_in_tx(user_id=user_id, now=now)

            # Discover candidate session keys without locking metadata yet.
            # Rank 1 FOR UPDATE guarantees no new sessions can be issued for user_id.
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
            if not candidate_keys:
                return RevocationResult(
                    user_id=user_id,
                    new_auth_epoch=new_epoch,
                    revoked_session_count=0,
                )

            # Rank 2a: Lock native django_session rows FIRST in deterministic order.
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

            # Rank 2b: Lock surviving authenticated_sessions rows SECOND.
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

            # Delete native rows first (cascades mapped rows via ON DELETE CASCADE).
            if locked_native_keys:
                cur.execute(
                    "DELETE FROM django_session WHERE session_key = ANY(%s::varchar[])",
                    (locked_native_keys,),
                )
            if locked_meta_keys:
                cur.execute(
                    "DELETE FROM authenticated_sessions WHERE user_id = %s",
                    (user_id,),
                )

    return RevocationResult(
        user_id=user_id,
        new_auth_epoch=new_epoch,
        revoked_session_count=len(locked_meta_keys),
    )


def change_account_password(
    *,
    session_key: str,
    current_password: str,
    new_password: str,
    now_fn: Callable[[], datetime] = timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> PasswordChangeResult:
    """Atomically verify the caller's session and current password, replace the
    password hash, increment `account_security.auth_epoch`, and revoke ALL
    sessions for the account under canonical lock order:
      Rank 1:  `account_security` + `users` (`FOR UPDATE`)
      Rank 2a: `django_session` (`ORDER BY session_key ASC FOR UPDATE`)
      Rank 2b: `authenticated_sessions` (`ORDER BY session_key ASC FOR UPDATE`)

    Argon2id hashing for `new_password` runs outside database locks. Current
    password verification uses read-only `check_password` against the locked
    `users.password` so concurrent password changes cannot overwrite each other.
    """
    if (
        not isinstance(current_password, str)
        or not current_password
        or "\x00" in current_password
        or len(current_password) > PASSWORD_MAX_LENGTH
    ):
        raise InvalidCurrentPasswordError("Current password is incorrect.")

    validated_new_password = validate_new_password(new_password)
    if validated_new_password == current_password:
        raise AccountValidationError(
            "New password must be different from your current password."
        )

    # Pre-hash the new password outside DB locks.
    new_password_hash = make_password(validated_new_password)

    with transaction.atomic():
        # Rank 1 (FOR UPDATE OF sec, u) -> Rank 2a/2b (caller session FOR UPDATE).
        auth_ctx, _, _ = _lock_and_validate_session(
            session_key=session_key,
            session_lock_mode="FOR UPDATE",
            account_lock_mode="FOR UPDATE",
            now_fn=now_fn,
        )

        with connection.cursor() as cur:
            cur.execute(
                "SELECT password FROM users WHERE id = %s",
                (auth_ctx.user_id,),
            )
            pwd_row = cur.fetchone()
            if pwd_row is None:
                raise SessionAuthenticationError("Account does not exist.")
            locked_password_hash = str(pwd_row[0])

            # Read-only verification against the locked authoritative hash.
            if not check_password(current_password, locked_password_hash):
                raise InvalidCurrentPasswordError("Current password is incorrect.")

            # Replace password and bump auth_epoch atomically.
            now = _require_utc_now(now_fn)
            cur.execute(
                "UPDATE users SET password = %s WHERE id = %s",
                (new_password_hash, auth_ctx.user_id),
            )
            cur.execute(
                """
                UPDATE account_security
                SET auth_epoch = auth_epoch + 1,
                    updated_at = %s
                WHERE user_id = %s
                RETURNING auth_epoch
                """,
                (now, auth_ctx.user_id),
            )
            ep_row = cur.fetchone()
            assert ep_row is not None
            new_epoch = int(ep_row[0])

            # Revoke any active recovery challenges, reset grants, and outbox rows.
            revoke_user_recovery_state_in_tx(user_id=auth_ctx.user_id, now=now)

            # Discover ALL session keys for this account (Rank 1 FOR UPDATE prevents
            # concurrent issuance while we lock and revoke).
            cur.execute(
                """
                SELECT session_key
                FROM authenticated_sessions
                WHERE user_id = %s
                ORDER BY session_key ASC
                """,
                (auth_ctx.user_id,),
            )
            candidate_keys = [str(row[0]) for row in cur.fetchall()]

            locked_native_keys: list[str] = []
            locked_meta_keys: list[str] = []
            if candidate_keys:
                # Rank 2a: Lock all native django_session rows in ascending order.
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

                # Rank 2b: Lock all authenticated_sessions rows in ascending order.
                cur.execute(
                    """
                    SELECT session_key
                    FROM authenticated_sessions
                    WHERE user_id = %s
                    ORDER BY session_key ASC
                    FOR UPDATE
                    """,
                    (auth_ctx.user_id,),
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
                        (auth_ctx.user_id,),
                    )

        if before_commit_hook is not None:
            before_commit_hook()

    return PasswordChangeResult(
        user_id=auth_ctx.user_id,
        new_auth_epoch=new_epoch,
        revoked_session_count=len(locked_meta_keys),
    )


@dataclass(frozen=True, slots=True)
class AccountDeletionResult:
    """Result of atomic, irreversible account deletion."""

    deleted_user_id: UUID
    deleted_session_count: int


def delete_account_permanently(
    *,
    session_key: str,
    current_password: str,
    now_fn: Callable[[], datetime] = timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> AccountDeletionResult:
    """Atomically verify the caller's session and current password under an
    exclusive account-security fence, then irreversibly delete ALL currently
    existing owned records in canonical lock order:
      Rank 1:  `account_security` + `users` (`FOR UPDATE`)
      Rank 2a: `django_session` (`ORDER BY session_key ASC FOR UPDATE`)
      Rank 2b: `authenticated_sessions` (`ORDER BY session_key ASC FOR UPDATE`)

    Currently deleted tables (Phase 06.2 A09 scope):
      - `django_session` (all native sessions owned by `user_id`)
      - `authenticated_sessions`
      - `recovery_mail_outbox` (scrubbed & deleted for `user_id`'s challenges)
      - `reset_grants`
      - `recovery_challenges`
      - `auth_rate_buckets` (rows owned by `user_id`; shared IP buckets expire by TTL)
      - `account_security`
      - `users`

    Domain cleanup gate note:
      Future domain tables (categories, tasks, segments, reminders, idempotency
      introduced in Phase 06.3+) MUST register explicit owner-scoped deletion
      steps inside this transaction before shipping.
    """
    if (
        not isinstance(current_password, str)
        or not current_password
        or "\x00" in current_password
        or len(current_password) > PASSWORD_MAX_LENGTH
    ):
        raise InvalidCurrentPasswordError("Current password is incorrect.")

    with transaction.atomic():
        # Rank 1 (FOR UPDATE OF sec, u) -> Rank 2a/2b (caller session FOR UPDATE).
        auth_ctx, _, _ = _lock_and_validate_session(
            session_key=session_key,
            session_lock_mode="FOR UPDATE",
            account_lock_mode="FOR UPDATE",
            now_fn=now_fn,
        )
        user_id = auth_ctx.user_id

        with connection.cursor() as cur:
            cur.execute("SELECT password FROM users WHERE id = %s", (user_id,))
            pwd_row = cur.fetchone()
            if pwd_row is None:
                raise SessionAuthenticationError("Account does not exist.")
            locked_password_hash = str(pwd_row[0])

            # Read-only password check under exclusive account fence.
            if not check_password(current_password, locked_password_hash):
                raise InvalidCurrentPasswordError("Current password is incorrect.")

            # 1. Lock and delete ALL native + mapped sessions (Rank 2a -> Rank 2b).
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

            # 2. Delete owned recovery outbox, reset grants, and recovery challenges.
            cur.execute(
                """
                DELETE FROM recovery_mail_outbox o
                USING recovery_challenges c
                WHERE o.challenge_id = c.id AND c.user_id = %s
                """,
                (user_id,),
            )
            cur.execute("DELETE FROM reset_grants WHERE user_id = %s", (user_id,))
            cur.execute(
                "DELETE FROM recovery_challenges WHERE user_id = %s", (user_id,)
            )

            # 3. Delete Rank 3 idempotency ledger, Rank 6 reminder delivery technical
            #    tables & reminder configs, full recurrence lineage tables, Rank 5
            #    tasks (before Rank 4 categories due to ON DELETE RESTRICT), and
            #    categories in FK-safe order.
            cur.execute("DELETE FROM idempotency_ledger WHERE user_id = %s", (user_id,))
            cur.execute(
                "DELETE FROM reminder_observations WHERE owner_id = %s", (user_id,)
            )
            cur.execute(
                "DELETE FROM reminder_delivery_claims WHERE owner_id = %s", (user_id,)
            )
            cur.execute("DELETE FROM reminders WHERE user_id = %s", (user_id,))
            cur.execute("DELETE FROM occurrence_states WHERE user_id = %s", (user_id,))
            cur.execute(
                "DELETE FROM recurrence_exclusion_ranges WHERE user_id = %s",
                (user_id,),
            )
            cur.execute(
                "DELETE FROM recurrence_segment_sources WHERE user_id = %s",
                (user_id,),
            )
            cur.execute(
                "DELETE FROM recurrence_segments WHERE user_id = %s", (user_id,)
            )
            cur.execute("DELETE FROM recurring_series WHERE user_id = %s", (user_id,))
            cur.execute("DELETE FROM tasks WHERE user_id = %s", (user_id,))
            cur.execute("DELETE FROM categories WHERE user_id = %s", (user_id,))

            # 4. Delete directly account-linked rate buckets (IP buckets TTL out).
            cur.execute("DELETE FROM auth_rate_buckets WHERE user_id = %s", (user_id,))

            # 5. Delete account_security and finally users row.
            cur.execute("DELETE FROM account_security WHERE user_id = %s", (user_id,))
            cur.execute("DELETE FROM users WHERE id = %s", (user_id,))

        if before_commit_hook is not None:
            before_commit_hook()

    return AccountDeletionResult(
        deleted_user_id=user_id,
        deleted_session_count=len(locked_meta_keys),
    )
