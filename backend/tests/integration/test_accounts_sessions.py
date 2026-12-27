"""Production PostgreSQL integration & concurrency tests for Phase 06.2 A02 (#161).

Covers all 14 acceptance checklist items:
- `authenticated_sessions` schema, indexes, and PostgreSQL CHECK constraints
- Database-level `ON DELETE CASCADE` FK to `django_session` and `clearsessions`
- Atomic issuance and rollback on injected metadata failure
- Invalid, tampered, inactive, and orphaned native session rejection
- 7-day idle and 30-day absolute expiration boundaries
- Monotonic activity renewal (never extends absolute, never revives expired/revoked)
- Current-session logout isolation and account-wide revocation
- Delayed Django `SessionMiddleware` writes cannot resurrect revoked access
- Real multi-connection PostgreSQL concurrency races:
  - Authorization vs logout
  - Renewal vs account-wide revocation (both orderings)
  - Issuance vs account-wide revocation (both orderings)
"""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from typing import Any

import pytest
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.contrib.auth.hashers import Argon2PasswordHasher, make_password
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.exceptions import SessionInterrupted
from django.contrib.sessions.middleware import SessionMiddleware
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.http import HttpResponse
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts.models import AccountSecurity, AuthenticatedSession, User
from apps.accounts.services import create_account, verify_account_password
from apps.accounts.sessions import (
    ABSOLUTE_SESSION_TTL,
    AUTH_EPOCH_SESSION_KEY,
    IDLE_SESSION_TTL,
    SessionAuthenticationError,
    SessionExpiredError,
    authorized_session,
    issue_authenticated_session,
    logout_current_session,
    renew_session_activity,
    revoke_all_user_sessions,
    validate_session,
)

VALID_PASSWORD = "correct-horse-battery-staple!"
T0 = datetime(2027, 4, 1, 12, 0, tzinfo=dt_timezone.utc)


def _fixed_clock(moment: datetime):
    return lambda: moment


def _wait_for_lock_waiter(
    *, min_waiters: int = 1, timeout_seconds: float = 3.0
) -> bool:
    """Deterministically observe PostgreSQL lock contention via pg_stat_activity."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*)
                FROM pg_stat_activity
                WHERE datname = current_database()
                  AND pid <> pg_backend_pid()
                  AND wait_event_type = 'Lock'
                """
            )
            row = cur.fetchone()
        if row is not None and int(row[0]) >= min_waiters:
            return True
        time.sleep(0.02)
    return False


@pytest.mark.django_db
def test_authenticated_session_schema_indexes_and_check_constraints() -> None:
    assert AuthenticatedSession._meta.db_table == "authenticated_sessions"
    concrete_columns = {
        field.column for field in AuthenticatedSession._meta.concrete_fields
    }
    assert concrete_columns == {
        "id",
        "user_id",
        "session_key",
        "issued_auth_epoch",
        "issued_at",
        "last_activity_at",
        "absolute_expires_at",
        "idle_expires_at",
    }

    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT indexname
            FROM pg_indexes
            WHERE schemaname = 'public' AND tablename = 'authenticated_sessions'
            """
        )
        index_names = {row[0] for row in cur.fetchall()}
        assert {
            "auth_sessions_user_idx",
            "auth_sessions_idle_exp_idx",
            "auth_sessions_abs_exp_idx",
        }.issubset(index_names)

        cur.execute(
            """
            SELECT conname
            FROM pg_constraint
            WHERE conrelid = 'public.authenticated_sessions'::regclass
              AND contype = 'c'
            """
        )
        check_names = {row[0] for row in cur.fetchall()}
        assert {
            "auth_sessions_epoch_positive",
            "auth_sessions_activity_gte_issued",
            "auth_sessions_abs_exp_gt_issued",
            "auth_sessions_idle_exp_bounds",
        }.issubset(check_names)

    created = create_account(email="constraints@example.com", password=VALID_PASSWORD)
    issued = issue_authenticated_session(
        email="constraints@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )

    invalid_updates = [
        ({"issued_auth_epoch": 0}, "auth_sessions_epoch_positive"),
        ({"issued_auth_epoch": -3}, "auth_sessions_epoch_positive"),
        (
            {"last_activity_at": T0 - timedelta(seconds=1)},
            "auth_sessions_activity_gte_issued",
        ),
        (
            {
                "absolute_expires_at": T0,
                "idle_expires_at": T0,
            },
            "auth_sessions_abs_exp_gt_issued",
        ),
        (
            {"idle_expires_at": T0},
            "auth_sessions_idle_exp_bounds",
        ),
        (
            {"idle_expires_at": T0 + ABSOLUTE_SESSION_TTL + timedelta(seconds=1)},
            "auth_sessions_idle_exp_bounds",
        ),
    ]
    for fields, constraint_name in invalid_updates:
        with pytest.raises(IntegrityError) as exc_info:
            with transaction.atomic():
                AuthenticatedSession.objects.filter(id=issued.session_id).update(
                    **fields
                )
        assert constraint_name in str(exc_info.value)

    assert created.user.authenticated_sessions.count() == 1


@pytest.mark.django_db
def test_native_session_fk_postgres_on_delete_cascade_and_clearsessions() -> None:
    # Verify PostgreSQL catalog has EXACTLY ONE FK to django_session and it is CASCADE.
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT c.conname, c.confdeltype
            FROM pg_constraint c
            WHERE c.conrelid = 'public.authenticated_sessions'::regclass
              AND c.contype = 'f'
              AND c.confrelid = 'public.django_session'::regclass
            """
        )
        fk_rows = cur.fetchall()
    assert fk_rows == [("authenticated_sessions_session_key_cascade_fk", "c")]

    create_account(email="cascade@example.com", password=VALID_PASSWORD)

    # 1. Raw SQL DELETE on django_session cascades to authenticated_sessions.
    s_raw = issue_authenticated_session(
        email="cascade@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )
    with connection.cursor() as cur:
        cur.execute(
            "DELETE FROM django_session WHERE session_key = %s",
            (s_raw.session_key,),
        )
    assert not AuthenticatedSession.objects.filter(id=s_raw.session_id).exists()

    # 2. Django `clearsessions` removes expired native sessions and cascades metadata,
    #    while keeping non-expired sessions intact.
    past = datetime(2020, 1, 1, 0, 0, tzinfo=dt_timezone.utc)
    future = datetime(2099, 1, 1, 0, 0, tzinfo=dt_timezone.utc)
    s_expired = issue_authenticated_session(
        email="cascade@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(past),
    )
    s_live = issue_authenticated_session(
        email="cascade@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(future),
    )

    with CaptureQueriesContext(connection) as captured:
        call_command("clearsessions")

    # With on_delete=DO_NOTHING + PostgreSQL ON DELETE CASCADE, clearsessions
    # deletes ONLY from django_session (never reverse-order ORM delete of
    # authenticated_sessions first), letting PostgreSQL cascade Rank 2a -> 2b.
    assert not any(
        "DELETE FROM" in q["sql"] and "authenticated_sessions" in q["sql"]
        for q in captured
    )

    assert not Session.objects.filter(session_key=s_expired.session_key).exists()
    assert not AuthenticatedSession.objects.filter(id=s_expired.session_id).exists()
    assert Session.objects.filter(session_key=s_live.session_key).exists()
    assert AuthenticatedSession.objects.filter(id=s_live.session_id).exists()


@pytest.mark.django_db(transaction=True)
def test_atomic_session_issuance_and_rollback_on_metadata_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = create_account(email="issue@example.com", password=VALID_PASSWORD)

    # Invalid credentials / inactive user rejected with 0 sessions created.
    with pytest.raises(SessionAuthenticationError):
        issue_authenticated_session(
            email="issue@example.com",
            password="wrong-password-12345!",
        )
    with pytest.raises(SessionAuthenticationError):
        issue_authenticated_session(
            email="nonexistent@example.com",
            password=VALID_PASSWORD,
        )
    assert Session.objects.count() == 0
    assert AuthenticatedSession.objects.count() == 0

    # Successful issuance creates framework-compatible native session + metadata.
    issued = issue_authenticated_session(
        email="  ISSUE@Example.COM ",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )
    assert isinstance(issued.session_id, uuid.UUID)
    assert issued.session_id.version == 4
    assert issued.user_id == created.user.id
    assert issued.issued_auth_epoch == 1
    assert issued.issued_at == T0
    assert issued.last_activity_at == T0
    assert issued.idle_expires_at == T0 + IDLE_SESSION_TTL
    assert issued.absolute_expires_at == T0 + ABSOLUTE_SESSION_TTL

    native_data = SessionStore(issued.session_key).load()
    assert native_data[SESSION_KEY] == str(created.user.id)
    assert native_data[HASH_SESSION_KEY] == created.user.get_session_auth_hash()
    assert native_data[AUTH_EPOCH_SESSION_KEY] == 1
    assert BACKEND_SESSION_KEY in native_data

    # Clean up before testing injected failure rollback.
    logout_current_session(session_key=issued.session_key)
    assert Session.objects.count() == 0
    assert AuthenticatedSession.objects.count() == 0

    def _boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("Injected metadata failure")

    monkeypatch.setattr(AuthenticatedSession.objects, "create", _boom)

    with pytest.raises(RuntimeError, match="Injected metadata failure"):
        issue_authenticated_session(
            email="issue@example.com",
            password=VALID_PASSWORD,
            now_fn=_fixed_clock(T0),
        )

    # BOTH native django_session and authenticated_sessions rolled back!
    assert Session.objects.count() == 0
    assert AuthenticatedSession.objects.count() == 0


@pytest.mark.django_db
def test_invalid_orphaned_tampered_inactive_and_revoked_sessions_rejected() -> None:
    alice = create_account(email="alice@example.com", password=VALID_PASSWORD)
    bob = create_account(email="bob@example.com", password=VALID_PASSWORD)

    # 1. Missing / blank session keys rejected.
    for bad_key in ("", "   ", "nonexistent-session-key"):
        with pytest.raises(SessionAuthenticationError):
            validate_session(session_key=bad_key, now_fn=_fixed_clock(T0))

    # 2. Orphan native django_session (no authenticated_sessions mapping) rejected.
    orphan = SessionStore()
    orphan[SESSION_KEY] = str(alice.user.id)
    orphan[BACKEND_SESSION_KEY] = "django.contrib.auth.backends.ModelBackend"
    orphan[HASH_SESSION_KEY] = alice.user.get_session_auth_hash()
    orphan[AUTH_EPOCH_SESSION_KEY] = 1
    orphan.set_expiry(T0 + IDLE_SESSION_TTL)
    orphan.create()
    assert orphan.session_key is not None
    with pytest.raises(SessionAuthenticationError, match="Missing"):
        validate_session(session_key=orphan.session_key, now_fn=_fixed_clock(T0))

    # 3. Tampered native session payload (mismatched user id) rejected.
    issued = issue_authenticated_session(
        email="alice@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )
    tampered = SessionStore(issued.session_key)
    tampered[SESSION_KEY] = str(bob.user.id)
    tampered.save()
    with pytest.raises(SessionAuthenticationError, match="user identifier"):
        validate_session(
            session_key=issued.session_key,
            now_fn=_fixed_clock(T0 + timedelta(minutes=1)),
        )

    # Restore user id, but rotate password hash directly -> hash mismatch rejected.
    tampered[SESSION_KEY] = str(alice.user.id)
    tampered.save()
    alice.user.set_password("different-strong-password-123!")
    alice.user.save(update_fields=["password"])
    with pytest.raises(SessionAuthenticationError, match="auth hash"):
        validate_session(
            session_key=issued.session_key,
            now_fn=_fixed_clock(T0 + timedelta(minutes=2)),
        )

    # 4. Inactive account rejected on both validation and issuance.
    s_bob = issue_authenticated_session(
        email="bob@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )
    User.objects.filter(id=bob.user.id).update(is_active=False)
    with pytest.raises(SessionAuthenticationError, match="inactive"):
        validate_session(
            session_key=s_bob.session_key,
            now_fn=_fixed_clock(T0 + timedelta(minutes=1)),
        )
    with pytest.raises(SessionAuthenticationError):
        issue_authenticated_session(
            email="bob@example.com",
            password=VALID_PASSWORD,
            now_fn=_fixed_clock(T0 + timedelta(minutes=1)),
        )


@pytest.mark.django_db
def test_idle_and_absolute_expiration_boundaries_and_monotonic_renewal() -> None:
    create_account(email="expiry@example.com", password=VALID_PASSWORD)

    # 1. 7-day idle boundary without activity renewal.
    s_idle = issue_authenticated_session(
        email="expiry@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )
    ctx = validate_session(
        session_key=s_idle.session_key,
        now_fn=_fixed_clock(T0 + timedelta(days=7) - timedelta(seconds=1)),
    )
    assert ctx.session_key == s_idle.session_key

    at_7d = T0 + timedelta(days=7)
    with pytest.raises(SessionExpiredError, match="7-day idle"):
        validate_session(session_key=s_idle.session_key, now_fn=_fixed_clock(at_7d))
    # Expired session can NEVER be revived by activity renewal.
    assert (
        renew_session_activity(
            session_key=s_idle.session_key,
            now_fn=_fixed_clock(at_7d),
        )
        is None
    )

    # 2. 30-day absolute boundary despite continuous activity renewals every 5 days.
    s_abs = issue_authenticated_session(
        email="expiry@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )
    for day in (5, 10, 15, 20, 25, 29):
        renewed = renew_session_activity(
            session_key=s_abs.session_key,
            now_fn=_fixed_clock(T0 + timedelta(days=day)),
        )
        assert renewed is not None
        assert renewed.absolute_expires_at == T0 + timedelta(days=30)

    # Out-of-order older renewal (day 22 after day 29) MUST NOT regress timestamps.
    non_regressing = renew_session_activity(
        session_key=s_abs.session_key,
        now_fn=_fixed_clock(T0 + timedelta(days=22)),
    )
    assert non_regressing is not None
    assert non_regressing.last_activity_at == T0 + timedelta(days=29)
    assert non_regressing.idle_expires_at == T0 + timedelta(days=30)

    # Native django_session.expire_date also clamped to absolute deadline.
    native_row = Session.objects.get(session_key=s_abs.session_key)
    assert native_row.expire_date == T0 + timedelta(days=30)

    # Still valid 1 second before 30d; rejected at exactly 30d.
    validate_session(
        session_key=s_abs.session_key,
        now_fn=_fixed_clock(T0 + timedelta(days=30) - timedelta(seconds=1)),
    )
    at_30d = T0 + timedelta(days=30)
    with pytest.raises(SessionExpiredError, match="30-day absolute"):
        validate_session(session_key=s_abs.session_key, now_fn=_fixed_clock(at_30d))
    assert (
        renew_session_activity(
            session_key=s_abs.session_key,
            now_fn=_fixed_clock(at_30d),
        )
        is None
    )

    # 3. Shortened native django_session.expire_date enforced independently.
    s_native = issue_authenticated_session(
        email="expiry@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )
    cutoff = T0 + timedelta(hours=2)
    Session.objects.filter(session_key=s_native.session_key).update(expire_date=cutoff)
    with pytest.raises(SessionExpiredError, match="Native Django session"):
        validate_session(session_key=s_native.session_key, now_fn=_fixed_clock(cutoff))
    assert (
        renew_session_activity(
            session_key=s_native.session_key,
            now_fn=_fixed_clock(cutoff),
        )
        is None
    )


@pytest.mark.django_db
def test_current_session_logout_isolation_and_account_wide_revocation() -> None:
    alice = create_account(email="alice2@example.com", password=VALID_PASSWORD)
    bob = create_account(email="bob2@example.com", password=VALID_PASSWORD)

    s_a1 = issue_authenticated_session(
        email="alice2@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )
    s_a2 = issue_authenticated_session(
        email="alice2@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0 + timedelta(minutes=1)),
    )
    s_b1 = issue_authenticated_session(
        email="bob2@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0 + timedelta(minutes=2)),
    )

    # Logout Device A1 destroys ONLY A1; A2 and Bob's B1 stay live.
    assert logout_current_session(session_key=s_a1.session_key) is True
    assert logout_current_session(session_key=s_a1.session_key) is False
    assert not Session.objects.filter(session_key=s_a1.session_key).exists()
    assert not AuthenticatedSession.objects.filter(id=s_a1.session_id).exists()
    with pytest.raises(SessionAuthenticationError):
        validate_session(
            session_key=s_a1.session_key,
            now_fn=_fixed_clock(T0 + timedelta(minutes=3)),
        )
    assert (
        renew_session_activity(
            session_key=s_a1.session_key,
            now_fn=_fixed_clock(T0 + timedelta(minutes=3)),
        )
        is None
    )
    assert (
        validate_session(
            session_key=s_a2.session_key,
            now_fn=_fixed_clock(T0 + timedelta(minutes=3)),
        ).user_id
        == alice.user.id
    )

    # Issue a third session for Alice, then revoke ALL of Alice's sessions.
    s_a3 = issue_authenticated_session(
        email="alice2@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0 + timedelta(minutes=4)),
    )
    revoked = revoke_all_user_sessions(
        user_id=alice.user.id,
        now_fn=_fixed_clock(T0 + timedelta(minutes=5)),
    )
    assert revoked.user_id == alice.user.id
    assert revoked.new_auth_epoch == 2
    assert revoked.revoked_session_count == 2
    assert AccountSecurity.objects.get(user=alice.user).auth_epoch == 2

    for key in (s_a2.session_key, s_a3.session_key):
        assert not Session.objects.filter(session_key=key).exists()
        with pytest.raises(SessionAuthenticationError):
            validate_session(
                session_key=key,
                now_fn=_fixed_clock(T0 + timedelta(minutes=6)),
            )

    # Bob's epoch and session are completely unaffected.
    assert AccountSecurity.objects.get(user=bob.user).auth_epoch == 1
    assert (
        validate_session(
            session_key=s_b1.session_key,
            now_fn=_fixed_clock(T0 + timedelta(minutes=6)),
        ).user_id
        == bob.user.id
    )


@pytest.mark.django_db
def test_delayed_django_middleware_writes_cannot_restore_revoked_access() -> None:
    alice = create_account(email="mw@example.com", password=VALID_PASSWORD)
    issued = issue_authenticated_session(
        email="mw@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )

    from django.conf import settings

    factory = RequestFactory()
    request = factory.post("/api/v1/protected/")
    request.COOKIES[settings.SESSION_COOKIE_NAME] = issued.session_key

    def _view(req: Any) -> HttpResponse:
        assert req.session[SESSION_KEY] == str(alice.user.id)
        assert logout_current_session(session_key=issued.session_key) is True
        req.session["late_write"] = "delayed-touch"
        return HttpResponse("ok", status=200)

    middleware = SessionMiddleware(_view)
    with pytest.raises(SessionInterrupted):
        middleware(request)
    assert not Session.objects.filter(session_key=issued.session_key).exists()

    # Defense-in-depth: even if a rogue write re-inserts the native django_session
    # row with the old key and valid auth payload, authorization STILL fails closed!
    request.session.save(must_create=True)
    assert Session.objects.filter(session_key=issued.session_key).exists()
    with pytest.raises(SessionAuthenticationError, match="Missing"):
        validate_session(
            session_key=issued.session_key,
            now_fn=_fixed_clock(T0 + timedelta(minutes=1)),
        )
    assert (
        renew_session_activity(
            session_key=issued.session_key,
            now_fn=_fixed_clock(T0 + timedelta(minutes=1)),
        )
        is None
    )


@pytest.mark.django_db(transaction=True)
def test_concurrent_authorization_vs_logout() -> None:
    create_account(email="race-auth-logout@example.com", password=VALID_PASSWORD)
    sess = issue_authenticated_session(
        email="race-auth-logout@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )

    # Case 1: Authorized work holds Rank 1 + Rank 2 FOR SHARE -> logout blocks on
    # Rank 2 FOR UPDATE until protected work commits, then deletes the session.
    auth_acquired = threading.Event()
    release_auth = threading.Event()
    completed_work: list[str] = []

    def _run_protected_work() -> None:
        try:
            with authorized_session(
                session_key=sess.session_key,
                now_fn=_fixed_clock(T0 + timedelta(minutes=1)),
            ) as ctx:
                auth_acquired.set()
                assert release_auth.wait(timeout=3.0)
                completed_work.append(ctx.session_key)
        finally:
            close_old_connections()

    def _run_logout() -> bool:
        try:
            return logout_current_session(session_key=sess.session_key)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_auth = pool.submit(_run_protected_work)
        assert auth_acquired.wait(timeout=3.0)

        fut_logout = pool.submit(_run_logout)
        assert _wait_for_lock_waiter(timeout_seconds=3.0) is True
        assert completed_work == []

        release_auth.set()
        fut_auth.result(timeout=3.0)
        assert fut_logout.result(timeout=3.0) is True

    assert completed_work == [sess.session_key]
    with pytest.raises(SessionAuthenticationError):
        validate_session(
            session_key=sess.session_key,
            now_fn=_fixed_clock(T0 + timedelta(minutes=2)),
        )

    # Case 2: Exclusive session lock (logout) held first -> authorized_session blocks
    # on FOR SHARE, wakes after deletion commits, and fails closed!
    sess_2 = issue_authenticated_session(
        email="race-auth-logout@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0 + timedelta(minutes=3)),
    )
    logout_locked = threading.Event()
    release_logout = threading.Event()

    def _run_blocking_logout() -> None:
        try:
            with transaction.atomic():
                with connection.cursor() as cur:
                    cur.execute(
                        """
                        SELECT auth_epoch FROM account_security
                        WHERE user_id = %s FOR SHARE
                        """,
                        (sess_2.user_id,),
                    )
                    # Canonical Rank 2a -> 2b order matching logout_current_session.
                    cur.execute(
                        """
                        SELECT session_key FROM django_session
                        WHERE session_key = %s FOR UPDATE
                        """,
                        (sess_2.session_key,),
                    )
                    cur.execute(
                        """
                        SELECT id FROM authenticated_sessions
                        WHERE session_key = %s FOR UPDATE
                        """,
                        (sess_2.session_key,),
                    )
                    logout_locked.set()
                    assert release_logout.wait(timeout=3.0)
                    cur.execute(
                        "DELETE FROM django_session WHERE session_key = %s",
                        (sess_2.session_key,),
                    )
        finally:
            close_old_connections()

    def _run_blocked_auth() -> None:
        try:
            validate_session(
                session_key=sess_2.session_key,
                now_fn=_fixed_clock(T0 + timedelta(minutes=4)),
            )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_lo = pool.submit(_run_blocking_logout)
        assert logout_locked.wait(timeout=3.0)

        fut_auth2 = pool.submit(_run_blocked_auth)
        assert _wait_for_lock_waiter(timeout_seconds=3.0) is True

        release_logout.set()
        fut_lo.result(timeout=3.0)
        with pytest.raises(SessionAuthenticationError):
            fut_auth2.result(timeout=3.0)


@pytest.mark.django_db(transaction=True)
def test_concurrent_renewal_vs_account_wide_revocation_both_orderings() -> None:
    created = create_account(
        email="race-renew-revoke@example.com",
        password=VALID_PASSWORD,
    )

    # Ordering 1: Renewal acquires Rank 1 FOR SHARE + Rank 2 FOR UPDATE first ->
    # account-wide revocation blocks on Rank 1 FOR UPDATE, then bumps epoch & deletes!
    s1 = issue_authenticated_session(
        email="race-renew-revoke@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )
    renew_locked = threading.Event()
    release_renew = threading.Event()

    def _pause_in_renew() -> datetime:
        renew_locked.set()
        assert release_renew.wait(timeout=3.0)
        return T0 + timedelta(days=2)

    def _worker_renew():
        try:
            return renew_session_activity(
                session_key=s1.session_key,
                now_fn=_pause_in_renew,
            )
        finally:
            close_old_connections()

    def _worker_revoke():
        try:
            return revoke_all_user_sessions(
                user_id=created.user.id,
                now_fn=_fixed_clock(T0 + timedelta(days=2, seconds=1)),
            )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_renew = pool.submit(_worker_renew)
        assert renew_locked.wait(timeout=3.0)

        fut_revoke = pool.submit(_worker_revoke)
        assert _wait_for_lock_waiter(timeout_seconds=3.0) is True

        release_renew.set()
        renewed = fut_renew.result(timeout=3.0)
        revoked = fut_revoke.result(timeout=3.0)

    assert renewed is not None
    assert revoked.new_auth_epoch == 2
    assert revoked.revoked_session_count == 1
    assert AuthenticatedSession.objects.count() == 0
    assert Session.objects.count() == 0

    # Ordering 2: Revocation acquires Rank 1 FOR UPDATE first -> renewal blocks on
    # Rank 1 FOR SHARE, wakes after revocation commits, returns None (no revival!).
    s2 = issue_authenticated_session(
        email="race-renew-revoke@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0 + timedelta(days=3)),
    )
    rev_locked = threading.Event()
    release_rev = threading.Event()

    def _pause_in_revoke() -> datetime:
        rev_locked.set()
        assert release_rev.wait(timeout=3.0)
        return T0 + timedelta(days=3, minutes=1)

    def _worker_revoke2():
        try:
            return revoke_all_user_sessions(
                user_id=created.user.id,
                now_fn=_pause_in_revoke,
            )
        finally:
            close_old_connections()

    def _worker_renew2():
        try:
            return renew_session_activity(
                session_key=s2.session_key,
                now_fn=_fixed_clock(T0 + timedelta(days=3, minutes=2)),
            )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_rev2 = pool.submit(_worker_revoke2)
        assert rev_locked.wait(timeout=3.0)

        fut_ren2 = pool.submit(_worker_renew2)
        assert _wait_for_lock_waiter(timeout_seconds=3.0) is True

        release_rev.set()
        rev2 = fut_rev2.result(timeout=3.0)
        ren2 = fut_ren2.result(timeout=3.0)

    assert rev2.new_auth_epoch == 3
    assert rev2.revoked_session_count == 1
    assert ren2 is None
    assert AuthenticatedSession.objects.count() == 0
    assert Session.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_concurrent_issuance_vs_account_wide_revocation_both_orderings() -> None:
    created = create_account(
        email="race-issue-revoke@example.com",
        password=VALID_PASSWORD,
    )

    # Ordering 1: Issuance holds Rank 1 FOR UPDATE first -> revocation blocks until
    # issuance commits, then bumps epoch (1 -> 2) and destroys the just-issued session!
    issue_locked = threading.Event()
    release_issue = threading.Event()

    def _pause_in_issue() -> datetime:
        issue_locked.set()
        assert release_issue.wait(timeout=3.0)
        return T0

    def _worker_issue():
        try:
            return issue_authenticated_session(
                email="race-issue-revoke@example.com",
                password=VALID_PASSWORD,
                now_fn=_pause_in_issue,
            )
        finally:
            close_old_connections()

    def _worker_revoke():
        try:
            return revoke_all_user_sessions(
                user_id=created.user.id,
                now_fn=_fixed_clock(T0 + timedelta(seconds=1)),
            )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_issue = pool.submit(_worker_issue)
        assert issue_locked.wait(timeout=3.0)

        fut_revoke = pool.submit(_worker_revoke)
        assert _wait_for_lock_waiter(timeout_seconds=3.0) is True

        release_issue.set()
        issued = fut_issue.result(timeout=3.0)
        revoked = fut_revoke.result(timeout=3.0)

    assert issued.issued_auth_epoch == 1
    assert revoked.new_auth_epoch == 2
    assert revoked.revoked_session_count == 1
    assert AuthenticatedSession.objects.count() == 0
    assert Session.objects.count() == 0
    with pytest.raises(SessionAuthenticationError):
        validate_session(
            session_key=issued.session_key,
            now_fn=_fixed_clock(T0 + timedelta(seconds=2)),
        )

    # Ordering 2: Revocation holds Rank 1 FOR UPDATE first -> issuance blocks until
    # revocation commits (epoch 2 -> 3), then binds new session to fresh epoch 3!
    rev_locked = threading.Event()
    release_rev = threading.Event()

    def _pause_in_revoke2() -> datetime:
        rev_locked.set()
        assert release_rev.wait(timeout=3.0)
        return T0 + timedelta(seconds=5)

    def _worker_revoke2():
        try:
            return revoke_all_user_sessions(
                user_id=created.user.id,
                now_fn=_pause_in_revoke2,
            )
        finally:
            close_old_connections()

    def _worker_issue2():
        try:
            return issue_authenticated_session(
                email="race-issue-revoke@example.com",
                password=VALID_PASSWORD,
                now_fn=_fixed_clock(T0 + timedelta(seconds=6)),
            )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_rev2 = pool.submit(_worker_revoke2)
        assert rev_locked.wait(timeout=3.0)

        fut_iss2 = pool.submit(_worker_issue2)
        assert _wait_for_lock_waiter(timeout_seconds=3.0) is True

        release_rev.set()
        rev2 = fut_rev2.result(timeout=3.0)
        iss2 = fut_iss2.result(timeout=3.0)

    assert rev2.new_auth_epoch == 3
    assert iss2.issued_auth_epoch == 3
    validated = validate_session(
        session_key=iss2.session_key,
        now_fn=_fixed_clock(T0 + timedelta(seconds=7)),
    )
    assert validated.auth_epoch == 3
    assert validated.user_id == created.user.id


@pytest.mark.django_db(transaction=True)
def test_concurrent_clearsessions_and_native_deletion_vs_renewal_both_orderings() -> (
    None
):
    """A02-F1 (#163): Verify Rank 2a (`django_session`) -> Rank 2b
    (`authenticated_sessions`) eliminates deadlock between renewal and
    `clearsessions` / native deletion in both lock orderings.
    """
    create_account(email="race-cleanup-renew@example.com", password=VALID_PASSWORD)

    # Ordering 1: Renewal acquires Rank 2a `django_session` FOR UPDATE first ->
    # actual `call_command("clearsessions")` blocks on `django_session`, wakes
    # after renewal extends expire_date past NOW(), and preserves the renewed session!
    real_now = timezone.now()
    issued_past = real_now - timedelta(days=7, minutes=5)
    sess_1 = issue_authenticated_session(
        email="race-cleanup-renew@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(issued_past),
    )
    renew_locked = threading.Event()
    release_renew = threading.Event()
    renew_time = issued_past + timedelta(days=6, hours=23)

    def _pause_in_renew() -> datetime:
        renew_locked.set()
        assert release_renew.wait(timeout=3.0)
        return renew_time

    def _worker_renew():
        try:
            return renew_session_activity(
                session_key=sess_1.session_key,
                now_fn=_pause_in_renew,
            )
        finally:
            close_old_connections()

    def _worker_clearsessions() -> None:
        try:
            call_command("clearsessions")
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_renew = pool.submit(_worker_renew)
        assert renew_locked.wait(timeout=3.0)

        fut_clear = pool.submit(_worker_clearsessions)
        assert _wait_for_lock_waiter(timeout_seconds=3.0) is True

        release_renew.set()
        renewed = fut_renew.result(timeout=3.0)
        fut_clear.result(timeout=3.0)

    assert renewed is not None
    assert renewed.idle_expires_at == renew_time + IDLE_SESSION_TTL
    assert Session.objects.filter(session_key=sess_1.session_key).exists()
    assert AuthenticatedSession.objects.filter(id=sess_1.session_id).exists()

    # Ordering 2: Native deletion holds `django_session` first (cascading
    # `authenticated_sessions`) -> renewal blocks on Rank 2a `django_session`,
    # wakes after deletion commits, and returns None without reviving anything!
    sess_2 = issue_authenticated_session(
        email="race-cleanup-renew@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )
    delete_locked = threading.Event()
    release_delete = threading.Event()

    def _worker_native_delete() -> None:
        try:
            with transaction.atomic():
                with connection.cursor() as cur:
                    cur.execute(
                        "DELETE FROM django_session WHERE session_key = %s",
                        (sess_2.session_key,),
                    )
                    delete_locked.set()
                    assert release_delete.wait(timeout=3.0)
        finally:
            close_old_connections()

    def _worker_blocked_renew():
        try:
            return renew_session_activity(
                session_key=sess_2.session_key,
                now_fn=_fixed_clock(T0 + timedelta(hours=1)),
            )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_del = pool.submit(_worker_native_delete)
        assert delete_locked.wait(timeout=3.0)

        fut_ren2 = pool.submit(_worker_blocked_renew)
        assert _wait_for_lock_waiter(timeout_seconds=3.0) is True

        release_delete.set()
        fut_del.result(timeout=3.0)
        assert fut_ren2.result(timeout=3.0) is None

    assert not Session.objects.filter(session_key=sess_2.session_key).exists()
    assert not AuthenticatedSession.objects.filter(id=sess_2.session_id).exists()


@pytest.mark.django_db(transaction=True)
def test_concurrent_cleanup_vs_revocation_and_renewal_vs_logout() -> None:
    """A02-F1 (#163): Verify cleanup vs account-wide revocation and renewal vs
    current-session logout serialize cleanly with zero deadlocks.
    """
    created = create_account(
        email="race-cleanup-revoke@example.com",
        password=VALID_PASSWORD,
    )

    # 1. Native deletion holds `django_session` first -> `revoke_all_user_sessions`
    #    blocks on Rank 2a `django_session`, wakes cleanly after deletion commits,
    #    advances auth_epoch, and leaves 0 sessions.
    s_clean = issue_authenticated_session(
        email="race-cleanup-revoke@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )
    del_locked = threading.Event()
    release_del = threading.Event()

    def _worker_del() -> None:
        try:
            with transaction.atomic():
                with connection.cursor() as cur:
                    cur.execute(
                        "DELETE FROM django_session WHERE session_key = %s",
                        (s_clean.session_key,),
                    )
                    del_locked.set()
                    assert release_del.wait(timeout=3.0)
        finally:
            close_old_connections()

    def _worker_rev():
        try:
            return revoke_all_user_sessions(
                user_id=created.user.id,
                now_fn=_fixed_clock(T0 + timedelta(minutes=1)),
            )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_del = pool.submit(_worker_del)
        assert del_locked.wait(timeout=3.0)

        fut_rev = pool.submit(_worker_rev)
        assert _wait_for_lock_waiter(timeout_seconds=3.0) is True

        release_del.set()
        fut_del.result(timeout=3.0)
        rev_res = fut_rev.result(timeout=3.0)

    assert rev_res.new_auth_epoch == 2
    assert rev_res.revoked_session_count == 0
    assert Session.objects.count() == 0
    assert AuthenticatedSession.objects.count() == 0

    # 2. Barrier-synchronized `clearsessions` vs `revoke_all_user_sessions` across
    #    multiple expired sessions completes cleanly with zero deadlocks.
    expired_time = timezone.now() - timedelta(days=10)
    for _ in range(4):
        issue_authenticated_session(
            email="race-cleanup-revoke@example.com",
            password=VALID_PASSWORD,
            now_fn=_fixed_clock(expired_time),
        )
    barrier = threading.Barrier(2)

    def _barrier_clear() -> None:
        try:
            barrier.wait(timeout=3.0)
            call_command("clearsessions")
        finally:
            close_old_connections()

    def _barrier_revoke():
        try:
            barrier.wait(timeout=3.0)
            return revoke_all_user_sessions(user_id=created.user.id)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_clear = pool.submit(_barrier_clear)
        f_rev = pool.submit(_barrier_revoke)
        f_clear.result(timeout=5.0)
        res_b = f_rev.result(timeout=5.0)

    assert res_b.new_auth_epoch == 3
    assert Session.objects.count() == 0
    assert AuthenticatedSession.objects.count() == 0

    # 3. Renewal vs current-session logout: renewal holds Rank 2a/2b FOR UPDATE ->
    #    logout blocks on Rank 2a `django_session` FOR UPDATE, commits deletion cleanly.
    s_rl = issue_authenticated_session(
        email="race-cleanup-revoke@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )
    rl_locked = threading.Event()
    release_rl = threading.Event()

    def _pause_rl() -> datetime:
        rl_locked.set()
        assert release_rl.wait(timeout=3.0)
        return T0 + timedelta(days=1)

    def _worker_rl_renew():
        try:
            return renew_session_activity(
                session_key=s_rl.session_key,
                now_fn=_pause_rl,
            )
        finally:
            close_old_connections()

    def _worker_rl_logout() -> bool:
        try:
            return logout_current_session(session_key=s_rl.session_key)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_ren = pool.submit(_worker_rl_renew)
        assert rl_locked.wait(timeout=3.0)

        f_lo = pool.submit(_worker_rl_logout)
        assert _wait_for_lock_waiter(timeout_seconds=3.0) is True

        release_rl.set()
        assert f_ren.result(timeout=3.0) is not None
        assert f_lo.result(timeout=3.0) is True

    assert Session.objects.count() == 0
    assert AuthenticatedSession.objects.count() == 0


class _EarlierArgon2Hasher(Argon2PasswordHasher):
    """Valid OWASP-minimum Argon2id parameter set (19 MiB, t=2, p=1) weaker than
    Django 5.2's default (100 MiB, t=2, p=8) so `must_update()` is True.
    """

    time_cost = 2
    memory_cost = 19 * 1024
    parallelism = 1


@pytest.mark.django_db(transaction=True)
def test_readonly_pre_fence_verification_and_concurrent_password_replacement() -> None:
    """A02-F1 (#163):
    1. Preliminary credential verification is strictly read-only even when the
       stored hash uses an earlier Argon2id parameter set (`must_update() == True`).
    2. Under a concurrent password replacement + epoch bump holding Rank 1
       exclusive lock, stale-password issuance fails closed, leaves the new
       password hash untouched (never overwritten by an unguarded rehash), and
       creates zero sessions. Valid new credentials succeed at the new epoch.
    """
    pw_old = "legacy-argon2-old-password-2027!"
    pw_new = "rotated-strong-new-password-2027!"

    created = create_account(email="rehash-race@example.com", password=pw_old)
    legacy_hasher = _EarlierArgon2Hasher()
    legacy_hash = legacy_hasher.encode(pw_old, legacy_hasher.salt())
    assert Argon2PasswordHasher().must_update(legacy_hash) is True

    User.objects.filter(id=created.user.id).update(password=legacy_hash)
    created.user.refresh_from_db()

    # 1. `verify_account_password` executes ZERO SQL queries and never mutates hash.
    with CaptureQueriesContext(connection) as queries:
        assert verify_account_password(user=created.user, raw_password=pw_old) is True
    assert len(queries) == 0
    assert created.user.password == legacy_hash
    assert User.objects.get(id=created.user.id).password == legacy_hash

    # 2. Concurrent password replacement under Rank 1 FOR UPDATE vs stale issuance.
    new_hash = make_password(pw_new)
    change_locked = threading.Event()
    release_change = threading.Event()

    def _worker_password_change() -> None:
        try:
            with transaction.atomic():
                with connection.cursor() as cur:
                    cur.execute(
                        """
                        SELECT sec.auth_epoch
                        FROM account_security sec
                        JOIN users u ON u.id = sec.user_id
                        WHERE sec.user_id = %s
                        FOR UPDATE OF sec, u
                        """,
                        (created.user.id,),
                    )
                    assert cur.fetchone() == (1,)
                    change_locked.set()
                    assert release_change.wait(timeout=3.0)
                    cur.execute(
                        "UPDATE users SET password = %s WHERE id = %s",
                        (new_hash, created.user.id),
                    )
                    cur.execute(
                        """
                        UPDATE account_security
                        SET auth_epoch = auth_epoch + 1, updated_at = %s
                        WHERE user_id = %s
                        """,
                        (T0, created.user.id),
                    )
        finally:
            close_old_connections()

    def _worker_stale_issuance():
        try:
            return issue_authenticated_session(
                email="rehash-race@example.com",
                password=pw_old,
                now_fn=_fixed_clock(T0 + timedelta(seconds=1)),
            )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_change = pool.submit(_worker_password_change)
        assert change_locked.wait(timeout=3.0)

        fut_stale = pool.submit(_worker_stale_issuance)
        assert _wait_for_lock_waiter(timeout_seconds=3.0) is True

        release_change.set()
        fut_change.result(timeout=3.0)
        with pytest.raises(SessionAuthenticationError):
            fut_stale.result(timeout=3.0)

    # New password hash is untouched (NOT overwritten by legacy rehash!) and
    # ZERO sessions were created for the stale credentials.
    assert User.objects.get(id=created.user.id).password == new_hash
    assert AccountSecurity.objects.get(user_id=created.user.id).auth_epoch == 2
    assert Session.objects.count() == 0
    assert AuthenticatedSession.objects.count() == 0

    # Positive control: new credentials succeed and bind to auth_epoch == 2.
    fresh = issue_authenticated_session(
        email="rehash-race@example.com",
        password=pw_new,
        now_fn=_fixed_clock(T0 + timedelta(seconds=2)),
    )
    assert fresh.issued_auth_epoch == 2
    assert (
        validate_session(
            session_key=fresh.session_key,
            now_fn=_fixed_clock(T0 + timedelta(seconds=3)),
        ).auth_epoch
        == 2
    )


@pytest.mark.django_db
def test_logout_revalidates_expiry_and_epoch_under_exclusive_lock() -> None:
    """A06a backend guard #1: logout must revalidate epoch & expiry under
    Rank 2a/2b FOR UPDATE rather than falsely succeeding on expired/revoked rows.
    """
    created = create_account(email="logout-guard@example.com", password=VALID_PASSWORD)

    # 1. Expired session cannot be logged out with False-positive success.
    s_exp = issue_authenticated_session(
        email="logout-guard@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )
    assert (
        logout_current_session(
            session_key=s_exp.session_key,
            now_fn=_fixed_clock(T0 + timedelta(days=7)),
        )
        is False
    )

    # 2. Epoch-revoked session (stale epoch while mapping row still exists)
    #    is rejected by locked logout revalidation.
    s_stale = issue_authenticated_session(
        email="logout-guard@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )
    AccountSecurity.objects.filter(user=created.user).update(auth_epoch=2)
    assert (
        logout_current_session(
            session_key=s_stale.session_key,
            now_fn=_fixed_clock(T0 + timedelta(minutes=1)),
        )
        is False
    )


@pytest.mark.django_db
def test_renewal_updates_native_encoded_expiry_preventing_delayed_regression() -> None:
    """A06a backend guard #3: renew_session_activity keeps `_session_expiry` inside
    `django_session.session_data` coherent with `idle_expires_at`, so a delayed
    `SessionStore.save()` cannot regress `expire_date` back to the pre-renewal value.
    """
    create_account(email="renew-coherent@example.com", password=VALID_PASSWORD)
    issued = issue_authenticated_session(
        email="renew-coherent@example.com",
        password=VALID_PASSWORD,
        now_fn=_fixed_clock(T0),
    )

    renew_at = T0 + timedelta(days=3)
    renewed = renew_session_activity(
        session_key=issued.session_key,
        now_fn=_fixed_clock(renew_at),
    )
    assert renewed is not None
    expected_exp = renew_at + IDLE_SESSION_TTL
    assert renewed.idle_expires_at == expected_exp

    # Load native SessionStore, touch a key, and save(): expire_date MUST stay
    # at expected_exp (NOT regress to T0 + 7d!).
    store = SessionStore(issued.session_key)
    assert store.get_expiry_date() == expected_exp
    store["delayed_touch"] = "ok"
    store.save()

    native_after = Session.objects.get(session_key=issued.session_key)
    assert native_after.expire_date == expected_exp
