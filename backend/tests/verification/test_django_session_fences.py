from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from typing import Any
from uuid import UUID

import psycopg
import pytest
from django.apps import apps
from django.contrib.sessions.exceptions import SessionInterrupted
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse
from django.test import RequestFactory
from psycopg import sql

from verification.postgres.django_session_fences import (
    SESSION_COOKIE_NAME,
    SessionAuthenticationError,
    SessionExpiredError,
    create_user_with_security,
    execute_authorized_task_mutation,
    issue_django_authenticated_session,
    logout_current_session,
    open_isolated_django_session_environment,
    refresh_session_activity_monotonically,
)
from verification.postgres.harness import open_postgres_verification_harness


def _uuid(n: int) -> UUID:
    return UUID(int=0xFA000000_0000_4000_8000_000000000000 + n)


USER_1 = _uuid(1)
T0 = datetime(2027, 3, 1, 12, 0, tzinfo=timezone.utc)


def _insert_task(
    conn: psycopg.Connection[Any],
    schema: str,
    *,
    task_id: UUID,
    user_id: UUID,
    title: str,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {}.tasks (id, user_id, title, version) "
                "VALUES (%s, %s, %s, 1)"
            ).format(sql.Identifier(schema)),
            (task_id, user_id, title),
        )
    conn.commit()


def _task_state(
    conn: psycopg.Connection[Any], schema: str, task_id: UUID
) -> tuple[str, int]:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT title, version FROM {}.tasks WHERE id = %s").format(
                sql.Identifier(schema)
            ),
            (task_id,),
        )
        row = cur.fetchone()
    conn.commit()
    assert row is not None
    return str(row[0]), int(row[1])


def test_native_django_sessions_rotation_scoped_logout_orphan_and_revoked_epoch(
    django_db_blocker: Any,
) -> None:
    """Verify real Django 5.2 database sessions inside verify_<hex>:
    - Pre-auth anonymous SessionStore rotated via cycle_key() invalidates old key.
    - Logout invalidates ONLY the affected session while sibling device stays live.
    - Orphan native django_session row (no authenticated_sessions mapping) rejected.
    - Revoked account_security auth_epoch rejects previously valid session.
    """
    with django_db_blocker.unblock(), open_postgres_verification_harness() as harness:
        with open_isolated_django_session_environment(harness) as s:
            from django.contrib.sessions.backends.db import SessionStore

            create_user_with_security(
                harness.conn_a,
                s,
                user_id=USER_1,
                email="alice@example.com",
                now=T0,
            )
            task_id = _uuid(10)
            _insert_task(
                harness.conn_a,
                s,
                task_id=task_id,
                user_id=USER_1,
                title="Initial task",
            )

            # 1. Pre-auth anonymous Django SessionStore rotated at login!
            anon_store = SessionStore()
            anon_store["pre_login_hint"] = "landing"
            anon_store.create()
            old_key = anon_store.session_key
            assert old_key is not None
            assert SessionStore().exists(old_key) is True

            sess_1 = issue_django_authenticated_session(
                harness.conn_a,
                s,
                user_id=USER_1,
                now=T0,
                prior_session_store=anon_store,
            )
            assert sess_1.session_key != old_key
            # Old key is GONE from real native django_session table!
            assert SessionStore().exists(old_key) is False
            assert SessionStore().exists(sess_1.session_key) is True
            # Real Django session decodes stored user_id & epoch!
            loaded = SessionStore(sess_1.session_key).load()
            assert loaded["auth_user_id"] == str(USER_1)
            assert loaded["auth_epoch"] == 1

            # Presenting rotated-out old key fails closed!
            with pytest.raises(SessionAuthenticationError):
                execute_authorized_task_mutation(
                    harness.conn_b,
                    s,
                    session_key=old_key,
                    task_id=task_id,
                    new_title="Stolen old key",
                    now=T0 + timedelta(minutes=1),
                )

            # 2. Issue second device session -> logout sess_1 invalidates ONLY sess_1!
            sess_2 = issue_django_authenticated_session(
                harness.conn_a, s, user_id=USER_1, now=T0 + timedelta(minutes=2)
            )
            logout_current_session(
                harness.conn_a,
                s,
                session_key=sess_1.session_key,
                now=T0 + timedelta(minutes=3),
            )
            assert SessionStore().exists(sess_1.session_key) is False
            assert SessionStore().exists(sess_2.session_key) is True

            # sess_1 rejected; sess_2 still succeeds!
            with pytest.raises(SessionAuthenticationError):
                execute_authorized_task_mutation(
                    harness.conn_b,
                    s,
                    session_key=sess_1.session_key,
                    task_id=task_id,
                    new_title="Logged out device",
                    now=T0 + timedelta(minutes=4),
                )
            v2 = execute_authorized_task_mutation(
                harness.conn_b,
                s,
                session_key=sess_2.session_key,
                task_id=task_id,
                new_title="Device 2 valid edit",
                now=T0 + timedelta(minutes=4),
            )
            assert v2 == 2

            # 3. Orphan native django_session row (no authenticated_sessions mapping)
            orphan_store = SessionStore()
            orphan_store["auth_user_id"] = str(USER_1)
            orphan_store["auth_epoch"] = 1
            orphan_store.create()
            orphan_key = orphan_store.session_key
            assert orphan_key is not None
            assert SessionStore().exists(orphan_key) is True

            with pytest.raises(SessionAuthenticationError, match="Missing"):
                execute_authorized_task_mutation(
                    harness.conn_b,
                    s,
                    session_key=orphan_key,
                    task_id=task_id,
                    new_title="Orphan native row attempt",
                    now=T0 + timedelta(minutes=5),
                )

            # 4. Revoked auth_epoch immediately invalidates sess_2!
            with harness.conn_a.cursor() as cur:
                cur.execute(
                    sql.SQL(
                        "UPDATE {}.account_security SET auth_epoch = auth_epoch + 1 "
                        "WHERE user_id = %s"
                    ).format(sql.Identifier(s)),
                    (USER_1,),
                )
            harness.conn_a.commit()

            with pytest.raises(SessionAuthenticationError, match="revoked"):
                execute_authorized_task_mutation(
                    harness.conn_b,
                    s,
                    session_key=sess_2.session_key,
                    task_id=task_id,
                    new_title="Stale epoch attempt",
                    now=T0 + timedelta(minutes=6),
                )

        assert harness.public_table_count() == 0
    assert list(apps.get_models()) == []


def test_concurrent_logout_and_authorized_domain_mutations(
    django_db_blocker: Any,
) -> None:
    """Verify both deterministic lock orderings across two real PG connections:
    1. Authorized mutation holds session FOR SHARE -> logout waits on FOR UPDATE,
       lets the already-authorized mutation commit cleanly, then deletes session.
    2. Logout holds session FOR UPDATE -> mutation waits on FOR SHARE, wakes
       after logout commits, fails closed with SessionAuthenticationError.
    """
    with django_db_blocker.unblock(), open_postgres_verification_harness() as harness:
        with open_isolated_django_session_environment(harness) as s:
            create_user_with_security(
                harness.conn_a, s, user_id=USER_1, email="bob@example.com", now=T0
            )
            task_id = _uuid(20)
            _insert_task(
                harness.conn_a, s, task_id=task_id, user_id=USER_1, title="Base"
            )

            # Case 1: Domain mutation acquires session fence BEFORE logout
            sess_a = issue_django_authenticated_session(
                harness.conn_a, s, user_id=USER_1, now=T0
            )
            mut_fenced = Event()
            release_mut = Event()
            pid_b = harness.backend_pid(harness.conn_b)

            def _hold_mut(_ctx: Any) -> None:
                mut_fenced.set()
                assert release_mut.wait(timeout=3.0)

            with ThreadPoolExecutor(max_workers=2) as pool:
                fut_mut = pool.submit(
                    execute_authorized_task_mutation,
                    harness.conn_a,
                    s,
                    session_key=sess_a.session_key,
                    task_id=task_id,
                    new_title="Committed before logout",
                    now=T0 + timedelta(minutes=1),
                    after_session_fence_hook=_hold_mut,
                )
                assert mut_fenced.wait(timeout=3.0)

                fut_logout = pool.submit(
                    logout_current_session,
                    harness.conn_b,
                    s,
                    session_key=sess_a.session_key,
                    now=T0 + timedelta(minutes=1),
                )
                assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

                release_mut.set()
                new_ver = fut_mut.result(timeout=3.0)
                fut_logout.result(timeout=3.0)

            assert new_ver == 2
            assert _task_state(harness.conn_a, s, task_id) == (
                "Committed before logout",
                2,
            )

            # Case 2: Logout acquires FOR UPDATE BEFORE domain mutation
            sess_b = issue_django_authenticated_session(
                harness.conn_a, s, user_id=USER_1, now=T0 + timedelta(minutes=5)
            )
            logout_locked = Event()
            release_logout = Event()

            def _hold_logout(_ctx: Any) -> None:
                logout_locked.set()
                assert release_logout.wait(timeout=3.0)

            with ThreadPoolExecutor(max_workers=2) as pool:
                fut_lo = pool.submit(
                    logout_current_session,
                    harness.conn_a,
                    s,
                    session_key=sess_b.session_key,
                    now=T0 + timedelta(minutes=6),
                    after_session_lock_hook=_hold_logout,
                )
                assert logout_locked.wait(timeout=3.0)

                fut_blocked_mut = pool.submit(
                    execute_authorized_task_mutation,
                    harness.conn_b,
                    s,
                    session_key=sess_b.session_key,
                    task_id=task_id,
                    new_title="Must be rejected after logout",
                    now=T0 + timedelta(minutes=6),
                )
                assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

                release_logout.set()
                fut_lo.result(timeout=3.0)
                with pytest.raises(SessionAuthenticationError):
                    fut_blocked_mut.result(timeout=3.0)

            # Task remained completely untouched at version 2!
            assert _task_state(harness.conn_a, s, task_id) == (
                "Committed before logout",
                2,
            )


def test_seven_day_idle_thirty_day_absolute_and_activity_refresh_guards(
    django_db_blocker: Any,
) -> None:
    """Verify:
    - 7-day idle expiration enforced strictly server-side even before cleanup.
    - 30-day absolute expiration enforced even with continuous activity refresh.
    - Concurrent/late activity refresh NEVER resurrects expired or logged-out
      sessions, and monotonic GREATEST never regresses timestamps.
    """
    with django_db_blocker.unblock(), open_postgres_verification_harness() as harness:
        with open_isolated_django_session_environment(harness) as s:
            create_user_with_security(
                harness.conn_a, s, user_id=USER_1, email="carol@example.com", now=T0
            )
            task_id = _uuid(30)
            _insert_task(
                harness.conn_a, s, task_id=task_id, user_id=USER_1, title="Timers"
            )

            # 1. 7-day idle expiration (no activity refresh)
            idle_sess = issue_django_authenticated_session(
                harness.conn_a, s, user_id=USER_1, now=T0
            )
            # 6d 23h 59m -> STILL VALID
            v2 = execute_authorized_task_mutation(
                harness.conn_b,
                s,
                session_key=idle_sess.session_key,
                task_id=task_id,
                new_title="Just before 7d idle",
                now=T0 + timedelta(days=6, hours=23, minutes=59),
            )
            assert v2 == 2

            # Exactly 7d 0s -> REJECTED (idle expired!)
            at_7d = T0 + timedelta(days=7)
            with pytest.raises(SessionExpiredError, match="7-day idle"):
                execute_authorized_task_mutation(
                    harness.conn_b,
                    s,
                    session_key=idle_sess.session_key,
                    task_id=task_id,
                    new_title="Expired at 7d",
                    now=at_7d,
                )
            # Late activity refresh CANNOT resurrect idle-expired session!
            assert (
                refresh_session_activity_monotonically(
                    harness.conn_a,
                    s,
                    session_key=idle_sess.session_key,
                    activity_time=at_7d,
                )
                is False
            )

            # 2. 30-day absolute expiration despite regular activity every 5 days
            abs_sess = issue_django_authenticated_session(
                harness.conn_a, s, user_id=USER_1, now=T0
            )
            for day in (5, 10, 15, 20, 25, 29):
                refreshed = refresh_session_activity_monotonically(
                    harness.conn_a,
                    s,
                    session_key=abs_sess.session_key,
                    activity_time=T0 + timedelta(days=day),
                )
                assert refreshed is True

            # Out-of-order older refresh (day 22 after day 29) does NOT regress!
            assert (
                refresh_session_activity_monotonically(
                    harness.conn_b,
                    s,
                    session_key=abs_sess.session_key,
                    activity_time=T0 + timedelta(days=22),
                )
                is True
            )
            with harness.conn_a.cursor() as cur:
                cur.execute(
                    sql.SQL(
                        "SELECT last_activity_at, idle_expires_at, "
                        "absolute_expires_at "
                        "FROM {}.authenticated_sessions WHERE session_key = %s"
                    ).format(sql.Identifier(s)),
                    (abs_sess.session_key,),
                )
                row = cur.fetchone()
            harness.conn_a.commit()
            assert row is not None
            assert row[0] == T0 + timedelta(days=29)
            # idle_expires_at is clamped strictly to absolute_expires_at (day 30)!
            assert row[1] == row[2] == T0 + timedelta(days=30)

            # At day 29 23:59 -> STILL VALID
            v3 = execute_authorized_task_mutation(
                harness.conn_b,
                s,
                session_key=abs_sess.session_key,
                task_id=task_id,
                new_title="Before 30d absolute",
                now=T0 + timedelta(days=29, hours=23, minutes=59),
            )
            assert v3 == 3

            # At day 30 00:00 -> REJECTED (absolute expired!)
            at_30d = T0 + timedelta(days=30)
            with pytest.raises(SessionExpiredError, match="30-day absolute"):
                execute_authorized_task_mutation(
                    harness.conn_b,
                    s,
                    session_key=abs_sess.session_key,
                    task_id=task_id,
                    new_title="Expired at 30d",
                    now=at_30d,
                )
            # Late activity refresh CANNOT resurrect absolute-expired session!
            assert (
                refresh_session_activity_monotonically(
                    harness.conn_a,
                    s,
                    session_key=abs_sess.session_key,
                    activity_time=at_30d,
                )
                is False
            )

            # 3. Activity refresh after logout returns False and NEVER recreates row
            lo_sess = issue_django_authenticated_session(
                harness.conn_a, s, user_id=USER_1, now=T0
            )
            logout_current_session(
                harness.conn_a,
                s,
                session_key=lo_sess.session_key,
                now=T0 + timedelta(minutes=1),
            )
            assert (
                refresh_session_activity_monotonically(
                    harness.conn_b,
                    s,
                    session_key=lo_sess.session_key,
                    activity_time=T0 + timedelta(minutes=2),
                )
                is False
            )


def test_delayed_django_middleware_saves_cannot_restore_revoked_auth(
    django_db_blocker: Any,
) -> None:
    """Verify real Django `SessionMiddleware` delayed response saves:
    1. Request loads valid session -> concurrent logout deletes native row +
       mapping -> view modifies request.session -> SessionMiddleware's
       process_response raises `SessionInterrupted` (no resurrection!).
    2. Even if a rogue delayed write re-inserts a native `django_session` row
       with `save(must_create=True)` carrying the old session key and user_id,
       the server-side authorization fence STILL rejects it fail-closed because
       the `authenticated_sessions` mapping is gone!
    """
    with django_db_blocker.unblock(), open_postgres_verification_harness() as harness:
        with open_isolated_django_session_environment(harness) as s:
            from django.contrib.sessions.backends.db import SessionStore

            create_user_with_security(
                harness.conn_a, s, user_id=USER_1, email="dave@example.com", now=T0
            )
            task_id = _uuid(40)
            _insert_task(
                harness.conn_a,
                s,
                task_id=task_id,
                user_id=USER_1,
                title="Middleware test",
            )
            sess = issue_django_authenticated_session(
                harness.conn_a, s, user_id=USER_1, now=T0
            )

            factory = RequestFactory()
            req = factory.post("/api/v1/tasks/")
            req.COOKIES[SESSION_COOKIE_NAME] = sess.session_key

            def _view_with_concurrent_logout(request: Any) -> HttpResponse:
                # 1. Request reads its native Django session (valid at start).
                assert request.session["auth_user_id"] == str(USER_1)
                # 2. Concurrent logout deletes BOTH mapping & native row on conn_b!
                logout_current_session(
                    harness.conn_b,
                    s,
                    session_key=sess.session_key,
                    now=T0 + timedelta(minutes=1),
                )
                # 3. View mutates session, triggering delayed SessionMiddleware save.
                request.session["delayed_touch"] = "late-write"
                return HttpResponse("ok", status=200)

            mw = SessionMiddleware(_view_with_concurrent_logout)
            # Real Django SessionMiddleware detects deleted row -> SessionInterrupted!
            with pytest.raises(SessionInterrupted):
                mw(req)
            assert SessionStore().exists(sess.session_key) is False

            # Worst-case defense-in-depth: even if a buggy delayed save forces
            # `save(must_create=True)` re-inserting the old native django_session row,
            # authorization STILL fails closed because mapping is absent!
            req.session.save(must_create=True)
            assert SessionStore().exists(sess.session_key) is True

            with pytest.raises(SessionAuthenticationError, match="Missing"):
                execute_authorized_task_mutation(
                    harness.conn_b,
                    s,
                    session_key=sess.session_key,
                    task_id=task_id,
                    new_title="Delayed middleware resurrection attempt",
                    now=T0 + timedelta(minutes=2),
                )
            assert _task_state(harness.conn_a, s, task_id) == ("Middleware test", 1)
        assert harness.public_table_count() == 0
    assert list(apps.get_models()) == []
