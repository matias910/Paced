"""Phase 06.5 M04 — Real PostgreSQL tests for atomic observation renewal,
FR04 account-wide delivery claims, two-tab/two-timezone concurrent races,
A->B->A invalidation, grace boundaries, rollback, session revocation,
account deletion, and SKIP LOCKED retention cleanup.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from threading import Barrier
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from django.contrib.sessions.models import Session
from django.db import close_old_connections
from rest_framework.test import APIClient

from apps.accounts.models import AuthenticatedSession, User
from apps.accounts.sessions import (
    delete_account_permanently,
    revoke_all_user_sessions,
)
from apps.reminders.delivery import (
    ClaimDeniedError,
    claim_reminder_delivery,
    cleanup_expired_reminder_rows,
    observe_reminders,
)
from apps.reminders.discovery import discover_upcoming_reminders
from apps.reminders.models import (
    Reminder,
    ReminderDeliveryClaim,
    ReminderObservation,
)
from apps.tasks.models import Task
from apps.tasks.services import TaskReminderInput, edit_standalone_task

pytestmark = pytest.mark.django_db(transaction=True)


def _register_and_login(
    client: APIClient, email: str, *, valid_until: datetime | None = None
) -> tuple[str, User, AuthenticatedSession]:
    csrf_resp = client.get("/api/v1/auth/csrf/")
    csrf_token = csrf_resp.json()["csrf_token"]
    reg_resp = client.post(
        "/api/v1/auth/register/",
        data={
            "email": email,
            "password": "PacedM04StrongPassword!2026",
            "password_confirmation": "PacedM04StrongPassword!2026",
        },
        format="json",
        HTTP_X_CSRFTOKEN=csrf_token,
    )
    assert reg_resp.status_code == 201, reg_resp.content
    user = User.objects.get(email=email)
    auth_sess = AuthenticatedSession.objects.get(user=user)
    if valid_until is not None:
        Session.objects.filter(session_key=auth_sess.session_key).update(
            expire_date=valid_until + timedelta(days=2)
        )
        AuthenticatedSession.objects.filter(id=auth_sess.id).update(
            idle_expires_at=valid_until + timedelta(days=1),
            absolute_expires_at=valid_until + timedelta(days=2),
        )
        auth_sess.refresh_from_db()
    csrf2 = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
    return csrf2, user, auth_sess


def _login_second_session(email: str, *, valid_until: datetime) -> AuthenticatedSession:
    client = APIClient()
    csrf = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
    resp = client.post(
        "/api/v1/auth/login/",
        data={"email": email, "password": "PacedM04StrongPassword!2026"},
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert resp.status_code == 200, resp.content
    user = User.objects.get(email=email)
    sess = AuthenticatedSession.objects.filter(user=user).order_by("-issued_at").first()
    assert sess is not None
    Session.objects.filter(session_key=sess.session_key).update(
        expire_date=valid_until + timedelta(days=2)
    )
    AuthenticatedSession.objects.filter(id=sess.id).update(
        idle_expires_at=valid_until + timedelta(days=1),
        absolute_expires_at=valid_until + timedelta(days=2),
    )
    sess.refresh_from_db()
    return sess


# ---------------------------------------------------------------------------
# 1. Discover -> Observe -> Renew -> Claim -> Replay Denied + Grace Boundaries
# ---------------------------------------------------------------------------


def test_observe_renew_claim_no_replay_and_grace_boundaries() -> None:
    t_trig = datetime(2027, 5, 10, 14, 0, 0, tzinfo=timezone.utc)
    client = APIClient()
    _, user, sess = _register_and_login(
        client, "m04-lifecycle@example.com", valid_until=t_trig
    )
    task = Task.objects.create(
        user=user,
        title="Board demo",
        start_at=t_trig + timedelta(minutes=30),
        due_at=t_trig + timedelta(minutes=90),
    )
    Reminder.objects.create(user=user, task=task, offset_minutes=30)

    t_discover = t_trig - timedelta(seconds=40)
    up = discover_upcoming_reminders(
        session_key=sess.session_key,
        timezone_name="UTC",
        display_tz=ZoneInfo("UTC"),
        now_fn=lambda: t_discover,
    )
    assert len(up["items"]) == 1
    trig_ref = up["items"][0]["trigger_ref"]
    observer_id = uuid4()

    # Post-trigger first observation MUST be rejected (no retrospective evidence)
    late_obs = observe_reminders(
        session_key=sess.session_key,
        observer_id=observer_id,
        timezone_name="UTC",
        display_tz=ZoneInfo("UTC"),
        items=[(trig_ref, None)],
        now_fn=lambda: t_trig + timedelta(seconds=1),
    )
    assert late_obs["results"][0]["status"] == "rejected"
    assert late_obs["results"][0]["reason_code"] == "OBSERVATION_CONTINUITY_BROKEN"

    # First observation strictly before trigger (t_trig - 40s)
    obs1 = observe_reminders(
        session_key=sess.session_key,
        observer_id=observer_id,
        timezone_name="UTC",
        display_tz=ZoneInfo("UTC"),
        items=[(trig_ref, None)],
        now_fn=lambda: t_discover,
    )
    assert obs1["results"][0]["status"] == "accepted"
    obs_ref_1 = obs1["results"][0]["observation_ref"]

    # Renew observation at t_trig - 15s (contiguous inside 30s gap)
    obs2 = observe_reminders(
        session_key=sess.session_key,
        observer_id=observer_id,
        timezone_name="UTC",
        display_tz=ZoneInfo("UTC"),
        items=[(trig_ref, obs_ref_1)],
        now_fn=lambda: t_trig - timedelta(seconds=15),
    )
    assert obs2["results"][0]["status"] == "accepted"
    obs_ref_2 = obs2["results"][0]["observation_ref"]

    # Early claim (t_trig - 1s) rejected OUTSIDE_GRACE_WINDOW
    with pytest.raises(ClaimDeniedError) as exc_early:
        claim_reminder_delivery(
            session_key=sess.session_key,
            observer_id=observer_id,
            observation_ref=obs_ref_2,
            trigger_ref=trig_ref,
            timezone_name="UTC",
            display_tz=ZoneInfo("UTC"),
            channel="in_app",
            now_fn=lambda: t_trig - timedelta(seconds=1),
        )
    assert exc_early.value.code == "OUTSIDE_GRACE_WINDOW"

    # Late claim at exact grace end (t_trig + 60s) rejected
    with pytest.raises(ClaimDeniedError) as exc_late:
        claim_reminder_delivery(
            session_key=sess.session_key,
            observer_id=observer_id,
            observation_ref=obs_ref_2,
            trigger_ref=trig_ref,
            timezone_name="UTC",
            display_tz=ZoneInfo("UTC"),
            channel="in_app",
            now_fn=lambda: t_trig + timedelta(seconds=60),
        )
    assert exc_late.value.code in (
        "OUTSIDE_GRACE_WINDOW",
        "OBSERVATION_CONTINUITY_BROKEN",
    )

    # Valid claim at t_trig + 2s succeeds!
    grant = claim_reminder_delivery(
        session_key=sess.session_key,
        observer_id=observer_id,
        observation_ref=obs_ref_2,
        trigger_ref=trig_ref,
        timezone_name="UTC",
        display_tz=ZoneInfo("UTC"),
        channel="in_app",
        now_fn=lambda: t_trig + timedelta(seconds=2),
    )
    assert grant["activity_id"] == str(task.id)
    assert grant["channel"] == "in_app"
    assert grant["display"]["title"] == "Board demo"

    # Replay of exact same claim MUST be denied (REMINDER_ALREADY_CLAIMED)
    with pytest.raises(ClaimDeniedError) as exc_replay:
        claim_reminder_delivery(
            session_key=sess.session_key,
            observer_id=observer_id,
            observation_ref=obs_ref_2,
            trigger_ref=trig_ref,
            timezone_name="UTC",
            display_tz=ZoneInfo("UTC"),
            channel="in_app",
            now_fn=lambda: t_trig + timedelta(seconds=3),
        )
    assert exc_replay.value.code == "REMINDER_ALREADY_CLAIMED"
    assert ReminderDeliveryClaim.objects.filter(owner=user).count() == 1


# ---------------------------------------------------------------------------
# 2. Two-Tab Concurrent Race & Two-Timezone FR04 All-Day Concurrent Race
# ---------------------------------------------------------------------------


def test_two_tab_and_two_timezone_concurrent_postgres_races() -> None:
    # Two sessions in Etc/GMT-2 and Africa/Johannesburg (both UTC+2 on 2027-05-10)
    # racing simultaneously for the same FR04 all-day task!
    t_trig = datetime(2027, 5, 10, 7, 0, 0, tzinfo=timezone.utc)  # 09:00 UTC+2
    client = APIClient()
    _, user, sess_1 = _register_and_login(
        client, "m04-race@example.com", valid_until=t_trig
    )
    sess_2 = _login_second_session("m04-race@example.com", valid_until=t_trig)

    task = Task.objects.create(
        user=user,
        title="FR04 multi-zone all-day",
        all_day_date=date(2027, 5, 10),
    )
    Reminder.objects.create(user=user, task=task, local_reminder_time=time(9, 0))

    t_obs = t_trig - timedelta(seconds=10)
    obs_id_1 = uuid4()
    obs_id_2 = uuid4()

    up1 = discover_upcoming_reminders(
        session_key=sess_1.session_key,
        timezone_name="Etc/GMT-2",
        display_tz=ZoneInfo("Etc/GMT-2"),
        now_fn=lambda: t_obs,
    )
    up2 = discover_upcoming_reminders(
        session_key=sess_2.session_key,
        timezone_name="Africa/Johannesburg",
        display_tz=ZoneInfo("Africa/Johannesburg"),
        now_fn=lambda: t_obs,
    )
    ref1 = up1["items"][0]["trigger_ref"]
    ref2 = up2["items"][0]["trigger_ref"]

    o1 = observe_reminders(
        session_key=sess_1.session_key,
        observer_id=obs_id_1,
        timezone_name="Etc/GMT-2",
        display_tz=ZoneInfo("Etc/GMT-2"),
        items=[(ref1, None)],
        now_fn=lambda: t_obs,
    )["results"][0]["observation_ref"]
    o2 = observe_reminders(
        session_key=sess_2.session_key,
        observer_id=obs_id_2,
        timezone_name="Africa/Johannesburg",
        display_tz=ZoneInfo("Africa/Johannesburg"),
        items=[(ref2, None)],
        now_fn=lambda: t_obs,
    )["results"][0]["observation_ref"]

    barrier = Barrier(2)

    def _worker(s_key: str, o_id, o_ref: str, t_ref: str, tz_name: str, ch: str) -> str:
        close_old_connections()
        barrier.wait()
        try:
            claim_reminder_delivery(
                session_key=s_key,
                observer_id=o_id,
                observation_ref=o_ref,
                trigger_ref=t_ref,
                timezone_name=tz_name,
                display_tz=ZoneInfo(tz_name),
                channel=ch,
                now_fn=lambda: t_trig + timedelta(seconds=1),
            )
            return "ADMITTED"
        except ClaimDeniedError as exc:
            return exc.code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(
            _worker, sess_1.session_key, obs_id_1, o1, ref1, "Etc/GMT-2", "in_app"
        )
        f2 = pool.submit(
            _worker,
            sess_2.session_key,
            obs_id_2,
            o2,
            ref2,
            "Africa/Johannesburg",
            "desktop",
        )
        outcomes = sorted([f1.result(), f2.result()])

    assert outcomes == ["ADMITTED", "REMINDER_ALREADY_CLAIMED"]
    assert ReminderDeliveryClaim.objects.filter(owner=user).count() == 1


# ---------------------------------------------------------------------------
# 3. A -> B -> A Invalidation, Rollback, Revocation, Account Deletion & Cleanup
# ---------------------------------------------------------------------------


def test_aba_invalidation_rollback_revocation_deletion_and_cleanup() -> None:
    t_trig = datetime(2027, 5, 10, 15, 0, 0, tzinfo=timezone.utc)
    client = APIClient()
    _, user, sess = _register_and_login(
        client, "m04-aba@example.com", valid_until=t_trig
    )
    client_other = APIClient()
    _, user_other, _ = _register_and_login(
        client_other, "m04-survivor@example.com", valid_until=t_trig
    )

    task = Task.objects.create(
        user=user,
        title="Original title",
        start_at=t_trig + timedelta(minutes=30),
        due_at=t_trig + timedelta(minutes=90),
    )
    Reminder.objects.create(user=user, task=task, offset_minutes=30)

    t_obs = t_trig - timedelta(seconds=15)
    observer_id = uuid4()
    trig_ref = discover_upcoming_reminders(
        session_key=sess.session_key,
        timezone_name="UTC",
        display_tz=ZoneInfo("UTC"),
        now_fn=lambda: t_obs,
    )["items"][0]["trigger_ref"]
    obs_ref = observe_reminders(
        session_key=sess.session_key,
        observer_id=observer_id,
        timezone_name="UTC",
        display_tz=ZoneInfo("UTC"),
        items=[(trig_ref, None)],
        now_fn=lambda: t_obs,
    )["results"][0]["observation_ref"]

    # Irrelevant title edit MUST NOT invalidate observation!
    edit_standalone_task(
        session_key=sess.session_key,
        task_id=task.id,
        expected_version=1,
        title="Renamed title only",
        display_tz=ZoneInfo("UTC"),
        now_fn=lambda: t_obs + timedelta(seconds=1),
    )
    renew_ok = observe_reminders(
        session_key=sess.session_key,
        observer_id=observer_id,
        timezone_name="UTC",
        display_tz=ZoneInfo("UTC"),
        items=[(trig_ref, obs_ref)],
        now_fn=lambda: t_obs + timedelta(seconds=2),
    )
    assert renew_ok["results"][0]["status"] == "accepted"
    obs_ref = renew_ok["results"][0]["observation_ref"]

    # A -> B -> A reminder change (30 -> 15 -> 30) bumps reminder_semantic_generation!
    edit_standalone_task(
        session_key=sess.session_key,
        task_id=task.id,
        expected_version=2,
        reminder=TaskReminderInput(
            mode="custom", timing_kind="timed", offset_minutes=15
        ),
        display_tz=ZoneInfo("UTC"),
        now_fn=lambda: t_obs + timedelta(seconds=3),
    )
    edit_standalone_task(
        session_key=sess.session_key,
        task_id=task.id,
        expected_version=3,
        reminder=TaskReminderInput(
            mode="custom", timing_kind="timed", offset_minutes=30
        ),
        display_tz=ZoneInfo("UTC"),
        now_fn=lambda: t_obs + timedelta(seconds=4),
    )

    # Prior observation MUST now fail despite identical final timing (A -> B -> A)
    with pytest.raises(ClaimDeniedError) as exc_aba:
        claim_reminder_delivery(
            session_key=sess.session_key,
            observer_id=observer_id,
            observation_ref=obs_ref,
            trigger_ref=trig_ref,
            timezone_name="UTC",
            display_tz=ZoneInfo("UTC"),
            channel="in_app",
            now_fn=lambda: t_trig + timedelta(seconds=1),
        )
    assert exc_aba.value.code == "OBSERVATION_CONTINUITY_BROKEN"

    # Fresh observation at new semantic generation succeeds, then test ROLLBACK!
    fresh_obs_ref = observe_reminders(
        session_key=sess.session_key,
        observer_id=observer_id,
        timezone_name="UTC",
        display_tz=ZoneInfo("UTC"),
        items=[(trig_ref, None)],
        now_fn=lambda: t_trig - timedelta(seconds=5),
    )["results"][0]["observation_ref"]

    class _RollbackBoom(RuntimeError):
        pass

    def _boom() -> None:
        raise _RollbackBoom("simulated crash before commit")

    with pytest.raises(_RollbackBoom):
        claim_reminder_delivery(
            session_key=sess.session_key,
            observer_id=observer_id,
            observation_ref=fresh_obs_ref,
            trigger_ref=trig_ref,
            timezone_name="UTC",
            display_tz=ZoneInfo("UTC"),
            channel="in_app",
            now_fn=lambda: t_trig + timedelta(seconds=1),
            before_commit_hook=_boom,
        )
    # Zero claim persisted after rollback!
    assert ReminderDeliveryClaim.objects.filter(owner=user).count() == 0

    # Real claim commits cleanly
    claim_reminder_delivery(
        session_key=sess.session_key,
        observer_id=observer_id,
        observation_ref=fresh_obs_ref,
        trigger_ref=trig_ref,
        timezone_name="UTC",
        display_tz=ZoneInfo("UTC"),
        channel="in_app",
        now_fn=lambda: t_trig + timedelta(seconds=2),
    )
    assert ReminderDeliveryClaim.objects.filter(owner=user).count() == 1

    # Cleanup BEFORE 24h + 60s retention MUST NOT delete the claim!
    early_cleanup = cleanup_expired_reminder_rows(
        now_fn=lambda: t_trig + timedelta(hours=12)
    )
    assert early_cleanup["deleted_claims"] == 0
    assert ReminderDeliveryClaim.objects.filter(owner=user).count() == 1

    # Session revocation destroys observations via cascade
    revoke_all_user_sessions(user_id=user.id)
    assert ReminderObservation.objects.filter(owner=user).count() == 0

    # Cleanup AFTER 24h + 60s retention purges the expired claim cleanly
    late_cleanup = cleanup_expired_reminder_rows(
        now_fn=lambda: t_trig + timedelta(hours=25)
    )
    assert late_cleanup["deleted_claims"] == 1
    assert ReminderDeliveryClaim.objects.filter(owner=user).count() == 0

    # Account hard deletion purges user's claims & leaves other user intact
    ReminderDeliveryClaim.objects.create(
        owner=user,
        activity_kind="task",
        activity_id=task.id,
        trigger_digest=b"\x11" * 32,
        trigger_at=t_trig,
        admitted_at=t_trig + timedelta(seconds=1),
        grant_expires_at=t_trig + timedelta(seconds=15),
        expires_at=t_trig + timedelta(hours=25),
    )
    ReminderDeliveryClaim.objects.create(
        owner=user_other,
        activity_kind="task",
        activity_id=uuid4(),
        trigger_digest=b"\x22" * 32,
        trigger_at=t_trig,
        admitted_at=t_trig + timedelta(seconds=1),
        grant_expires_at=t_trig + timedelta(seconds=15),
        expires_at=t_trig + timedelta(hours=25),
    )
    fresh_sess = _login_second_session(
        "m04-aba@example.com", valid_until=t_trig + timedelta(hours=2)
    )
    delete_account_permanently(
        session_key=fresh_sess.session_key,
        current_password="PacedM04StrongPassword!2026",
        now_fn=lambda: t_trig + timedelta(hours=1),
    )
    assert ReminderDeliveryClaim.objects.filter(owner_id=user.id).count() == 0
    assert ReminderDeliveryClaim.objects.filter(owner_id=user_other.id).count() == 1


# ---------------------------------------------------------------------------
# 4. HTTP API contract checks (CSRF, 400 validation, 409 denial, no-store)
# ---------------------------------------------------------------------------


def test_observe_and_claim_http_endpoints_validation_csrf_and_denial() -> None:
    client = APIClient()
    csrf, user, _ = _register_and_login(client, "m04-http@example.com")

    # Validation error (400) on invalid channel
    bad_claim = client.post(
        "/api/v1/reminder-delivery/claim/",
        data={
            "observer_id": str(uuid4()),
            "observation_ref": "v1.invalid.ref",
            "trigger_ref": "v1.invalid.ref",
            "timezone": "UTC",
            "channel": "sms",
        },
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert bad_claim.status_code == 400

    # Fabricated trigger_ref on observe returns 200 with per-item INVALID_REFERENCE
    obs_bad = client.post(
        "/api/v1/reminder-delivery/observe/",
        data={
            "observer_id": str(uuid4()),
            "timezone": "UTC",
            "items": [
                {"trigger_ref": "v1.fabricated.signature", "observation_ref": None}
            ],
        },
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert obs_bad.status_code == 200
    assert obs_bad["Cache-Control"] == "no-store"
    assert obs_bad.json()["results"][0]["status"] == "rejected"
    assert obs_bad.json()["results"][0]["reason_code"] == "INVALID_REFERENCE"

    # Fabricated refs on claim return 409 structured denial + Cache-Control: no-store
    claim_bad = client.post(
        "/api/v1/reminder-delivery/claim/",
        data={
            "observer_id": str(uuid4()),
            "observation_ref": "v1.fabricated.obs",
            "trigger_ref": "v1.fabricated.trig",
            "timezone": "UTC",
            "channel": "in_app",
        },
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert claim_bad.status_code == 409
    assert claim_bad["Cache-Control"] == "no-store"
    assert claim_bad.json()["code"] == "ACTIVITY_NOT_ELIGIBLE"
