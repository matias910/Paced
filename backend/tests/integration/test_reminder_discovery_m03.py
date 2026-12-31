"""Phase 06.5 M03 — Bounded authoritative reminder trigger discovery tests on
real PostgreSQL: completeness, batch cap, owner isolation, extreme offsets,
DST transitions, moved-in occurrences, fail-closed 503, zero materialization,
and EXPLAIN query-plan measurements.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.contrib.sessions.models import Session
from django.db import DatabaseError, connection
from rest_framework.test import APIClient

from apps.accounts.models import AuthenticatedSession, User
from apps.reminders.discovery import discover_upcoming_reminders
from apps.reminders.models import Reminder
from apps.reminders.tokens import verify_trigger_ref
from apps.tasks.models import (
    OccurrenceState,
    RecurrenceSegment,
    RecurringSeries,
    Task,
)
from apps.tasks.recurrence.calendar import derive_occurrence_id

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
            "password": "PacedM03StrongPassword!2026",
            "password_confirmation": "PacedM03StrongPassword!2026",
        },
        format="json",
        HTTP_X_CSRFTOKEN=csrf_token,
    )
    assert reg_resp.status_code == 201, reg_resp.content
    user = User.objects.get(email=email)
    auth_sess = AuthenticatedSession.objects.get(user=user)
    if valid_until is not None:
        Session.objects.filter(session_key=auth_sess.session_key).update(
            expire_date=valid_until + timedelta(days=1)
        )
        AuthenticatedSession.objects.filter(id=auth_sess.id).update(
            idle_expires_at=valid_until + timedelta(hours=12),
            absolute_expires_at=valid_until + timedelta(days=1),
        )
        auth_sess.refresh_from_db()
    csrf2 = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
    return csrf2, user, auth_sess


def test_discovery_completeness_extreme_offsets_batch_cap_and_owner_isolation() -> None:
    now = datetime(2027, 5, 10, 12, 0, 0, tzinfo=timezone.utc)
    client_a = APIClient()
    _, user_a, sess_a = _register_and_login(
        client_a, "m03-owner-a@example.com", valid_until=now
    )
    client_b = APIClient()
    _, _, sess_b = _register_and_login(
        client_b, "m03-owner-b@example.com", valid_until=now
    )

    # 1. Extreme offset = 1440m (1 day before start): start is 24h03m away,
    #    so trigger_at = now + 3m (INSIDE 5-min discovery window!)
    t_1d = Task.objects.create(
        user=user_a,
        title="Tomorrow launch",
        start_at=now + timedelta(days=1, minutes=3),
        due_at=now + timedelta(days=1, hours=1),
    )
    Reminder.objects.create(user=user_a, task=t_1d, offset_minutes=1440)

    # 2. Extreme offset = 0m (at start time): start is now + 2m (INSIDE window)
    t_0m = Task.objects.create(
        user=user_a,
        title="Immediate sync",
        start_at=now + timedelta(minutes=2),
        due_at=now + timedelta(minutes=32),
    )
    Reminder.objects.create(user=user_a, task=t_0m, offset_minutes=0)

    # 3. Standard 30m offset: start is now + 34m -> trigger_at = now + 4m (INSIDE)
    t_30m = Task.objects.create(
        user=user_a,
        title="Standup",
        start_at=now + timedelta(minutes=34),
        due_at=now + timedelta(minutes=64),
    )
    Reminder.objects.create(user=user_a, task=t_30m, offset_minutes=30)

    # 4. All-day task in America/New_York: 08:05 EDT = 12:05 UTC (on window_end)
    t_allday = Task.objects.create(
        user=user_a,
        title="All-day tax filing",
        all_day_date=date(2027, 5, 10),
    )
    Reminder.objects.create(user=user_a, task=t_allday, local_reminder_time=time(8, 5))

    # 5. Ineligible tasks that MUST NOT appear:
    #    a) Past/missed trigger (already due 10s ago — NO retrospective discovery!)
    t_past = Task.objects.create(
        user=user_a,
        title="Missed meeting",
        start_at=now + timedelta(minutes=29, seconds=50),
        due_at=now + timedelta(minutes=59),
    )
    Reminder.objects.create(user=user_a, task=t_past, offset_minutes=30)

    #    b) Disabled reminder (no Reminder row)
    Task.objects.create(
        user=user_a,
        title="No reminder task",
        start_at=now + timedelta(minutes=2),
        due_at=now + timedelta(minutes=32),
    )

    #    c) Completed task
    t_done = Task.objects.create(
        user=user_a,
        title="Completed task",
        status="completed",
        completed_at=now - timedelta(minutes=5),
        start_at=now + timedelta(minutes=2),
        due_at=now + timedelta(minutes=32),
    )
    Reminder.objects.create(user=user_a, task=t_done, offset_minutes=0)

    # Full discovery (limit=10) -> all 4 eligible, complete=True, sorted by trigger_at
    res_full = discover_upcoming_reminders(
        session_key=sess_a.session_key,
        timezone_name="America/New_York",
        display_tz=ZoneInfo("America/New_York"),
        limit=10,
        now_fn=lambda: now,
    )
    assert res_full["complete"] is True
    ids = [it["activity_id"] for it in res_full["items"]]
    assert ids == [str(t_0m.id), str(t_1d.id), str(t_30m.id), str(t_allday.id)]

    # Verify opaque trigger_ref verifies cleanly for owner A + session A
    v_ref = verify_trigger_ref(
        res_full["items"][0]["trigger_ref"],
        owner_id=user_a.id,
        session_id=sess_a.id,
        auth_epoch=sess_a.issued_auth_epoch,
        now=now,
    )
    assert v_ref.activity_id == t_0m.id

    # Bounded batch cap (limit=2) -> returns first 2 and honestly reports complete=False
    res_capped = discover_upcoming_reminders(
        session_key=sess_a.session_key,
        timezone_name="America/New_York",
        display_tz=ZoneInfo("America/New_York"),
        limit=2,
        now_fn=lambda: now,
    )
    assert res_capped["complete"] is False
    assert len(res_capped["items"]) == 2
    assert [it["activity_id"] for it in res_capped["items"]] == [
        str(t_0m.id),
        str(t_1d.id),
    ]

    # Owner isolation: User B discovers ZERO of User A's reminders
    res_b = discover_upcoming_reminders(
        session_key=sess_b.session_key,
        timezone_name="America/New_York",
        display_tz=ZoneInfo("America/New_York"),
        limit=100,
        now_fn=lambda: now,
    )
    assert res_b["complete"] is True
    assert res_b["items"] == []


def test_discovery_dst_moved_in_occurrences_and_zero_materialization() -> None:
    now_2027 = datetime(2027, 6, 1, 8, 44, 0, tzinfo=timezone.utc)
    client = APIClient()
    _, user, sess = _register_and_login(
        client, "m03-recur-dst@example.com", valid_until=now_2027
    )

    # 1. All-day DST spring-forward gap in America/New_York:
    #    2027-03-14 02:30 -> resolves to first valid instant 03:00 EDT = 07:00 UTC.
    t_gap = Task.objects.create(
        user=user,
        title="Spring-forward all-day",
        all_day_date=date(2027, 3, 14),
    )
    Reminder.objects.create(user=user, task=t_gap, local_reminder_time=time(2, 30))

    now_gap = datetime(2027, 3, 14, 6, 57, 0, tzinfo=timezone.utc)
    res_gap = discover_upcoming_reminders(
        session_key=sess.session_key,
        timezone_name="America/New_York",
        display_tz=ZoneInfo("America/New_York"),
        now_fn=lambda: now_gap,
    )
    assert len(res_gap["items"]) == 1
    assert res_gap["items"][0]["activity_id"] == str(t_gap.id)
    assert res_gap["items"][0]["trigger_at"] == "2027-03-14T07:00:00Z"

    # 2. Indefinite daily series starting in 2020 (2,500+ virtual slots!)
    #    Discovering in 2027 MUST materialize ZERO rows in occurrence_states.
    series = RecurringSeries.objects.create(user=user)
    seg = RecurrenceSegment.objects.create(
        user=user,
        series=series,
        active_order=0,
        title="Indefinite morning routine",
        frequency="daily",
        interval_step=1,
        anchor_date=date(2020, 1, 1),
        first_occurrence_date=date(2020, 1, 1),
        local_start_time=time(9, 0),
        duration_minutes=30,
        origin_timezone="UTC",
    )
    Reminder.objects.create(user=user, segment=seg, offset_minutes=15)

    # Also create a moved-in occurrence from 2027-07-10 moved into 2027-06-01 08:48 UTC
    # with a custom 0m reminder so its trigger_at = 08:48 UTC (inside [08:44, 08:49])!
    moved_occ_id = OccurrenceState.objects.create(
        occurrence_id=derive_occurrence_id(seg.id, date(2027, 7, 10)),
        user=user,
        series=series,
        origin_segment_id=seg.id,
        original_slot_date=date(2027, 7, 10),
        last_segment=seg,
        last_slot_index=(date(2027, 7, 10) - date(2020, 1, 1)).days,
        disposition="active",
        status="pending",
        override_mask=["schedule"],
        override_start_at=datetime(2027, 6, 1, 8, 48, 0, tzinfo=timezone.utc),
        override_due_at=datetime(2027, 6, 1, 9, 18, 0, tzinfo=timezone.utc),
        reminder_mode="custom",
    )
    Reminder.objects.create(user=user, occurrence=moved_occ_id, offset_minutes=0)

    count_before = OccurrenceState.objects.filter(series=series).count()
    assert count_before == 1

    now_2027 = datetime(2027, 6, 1, 8, 44, 0, tzinfo=timezone.utc)
    res_2027 = discover_upcoming_reminders(
        session_key=sess.session_key,
        timezone_name="UTC",
        display_tz=ZoneInfo("UTC"),
        now_fn=lambda: now_2027,
    )
    # Zero new occurrence_states materialized!
    assert OccurrenceState.objects.filter(series=series).count() == count_before

    # Both virtual 2027-06-01 slot (08:45) and moved-in slot (08:48) found!
    assert len(res_2027["items"]) == 2
    triggers = [it["trigger_at"] for it in res_2027["items"]]
    assert triggers == ["2027-06-01T08:45:00Z", "2027-06-01T08:48:00Z"]
    assert str(moved_occ_id.occurrence_id) in [
        it["activity_id"] for it in res_2027["items"]
    ]


def test_discovery_api_validation_fail_closed_503_and_query_plan() -> None:
    # Unauthenticated rejected 403
    anon = APIClient()
    assert (
        anon.get("/api/v1/reminder-delivery/upcoming/?timezone=UTC").status_code == 403
    )

    client = APIClient()
    _, user, _ = _register_and_login(client, "m03-api@example.com")

    # Invalid timezone & invalid limit rejected 400
    assert (
        client.get(
            "/api/v1/reminder-delivery/upcoming/?timezone=Not/A_Zone"
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/api/v1/reminder-delivery/upcoming/?timezone=UTC&limit=500"
        ).status_code
        == 400
    )

    # Valid GET returns 200 + Cache-Control: no-store
    ok_resp = client.get("/api/v1/reminder-delivery/upcoming/?timezone=UTC&limit=50")
    assert ok_resp.status_code == 200
    assert ok_resp["Cache-Control"] == "no-store"
    body = ok_resp.json()
    assert body["complete"] is True
    assert body["items"] == []

    # Fail closed with 503 when PostgreSQL raises DatabaseError
    with patch(
        "apps.reminders.discovery._discover_standalone_candidates",
        side_effect=DatabaseError("simulated db outage"),
    ):
        err_resp = client.get("/api/v1/reminder-delivery/upcoming/?timezone=UTC")
        assert err_resp.status_code == 503
        assert err_resp["Cache-Control"] == "no-store"
        assert err_resp.json()["code"] == "SERVICE_UNAVAILABLE"

    # Measure real PostgreSQL EXPLAIN plan for bounded timed discovery query
    with connection.cursor() as cur:
        cur.execute(
            """
            EXPLAIN (FORMAT JSON)
            SELECT t.id, t.start_at, r.offset_minutes
            FROM tasks t
            INNER JOIN reminders r ON r.task_id = t.id AND r.user_id = t.user_id
            WHERE t.user_id = %s
              AND t.status = 'pending'
              AND t.start_at > NOW()
              AND t.start_at <= NOW() + interval '1445 minutes'
              AND r.offset_minutes IS NOT NULL
            ORDER BY t.start_at, t.id
            LIMIT 100
            """,
            (user.id,),
        )
        plan_json = cur.fetchone()[0]
    assert isinstance(plan_json, list) and len(plan_json) == 1
    assert "Plan" in plan_json[0]
