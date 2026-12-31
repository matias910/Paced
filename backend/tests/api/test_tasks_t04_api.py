"""Real PostgreSQL + DRF CSRF tests for Task PATCH & Scheduling T04 (Issue #185)."""

from __future__ import annotations

import threading
from datetime import datetime
from datetime import timezone as dt_timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from django.db import close_old_connections
from rest_framework.test import APIClient

from apps.accounts.services import create_account
from apps.accounts.sessions import issue_authenticated_session
from apps.reminders.models import Reminder
from apps.tasks.models import Task
from apps.tasks.services import (
    TaskScheduleInput,
    TaskVersionConflictError,
    create_standalone_task,
    edit_standalone_task,
    get_owned_task,
)

HTTPS_HEADERS = {
    "HTTP_ORIGIN": "https://testserver",
    "HTTP_REFERER": "https://testserver/tasks",
}
VALID_PW = "t04-scheduling-passphrase-2026!"


def _register_and_auth(email: str) -> tuple[APIClient, str]:
    client = APIClient(enforce_csrf_checks=True)
    csrf = client.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    reg = client.post(
        "/api/v1/auth/register/",
        data={
            "email": email,
            "password": VALID_PW,
            "password_confirmation": VALID_PW,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        **HTTPS_HEADERS,
    )
    assert reg.status_code == 201
    return client, reg.json()["csrf_token"]


@pytest.mark.django_db(transaction=True)
def test_timed_dst_spring_forward_fall_back_and_invalid_schedules() -> None:
    client, csrf = _register_and_auth("t04-dst@example.com")

    # 1. US DST Spring-Forward (2026-03-08 01:30 EST -> 03:30 EDT = 1h elapsed UTC)
    spring = client.post(
        "/api/v1/tasks/?timezone=America/New_York",
        data={
            "title": "Spring DST shift",
            "schedule": {
                "kind": "timed",
                "start_at": "2026-03-08T01:30:00-05:00",
                "due_at": "2026-03-08T03:30:00-04:00",
            },
            "reminder": {
                "mode": "custom",
                "timing": {"kind": "timed", "offset_minutes": 30},
            },
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    assert spring.status_code == 201
    spring_body = spring.json()
    assert spring_body["schedule"] == {
        "kind": "timed",
        "start_at": "2026-03-08T06:30:00.000Z",
        "due_at": "2026-03-08T07:30:00.000Z",
    }
    assert spring_body["reminder"] == {
        "mode": "custom",
        "effective_timing": {"kind": "timed", "offset_minutes": 30},
    }

    # Viewing from Tokyo or Honolulu NEVER shifts the stored UTC instants.
    for viewer_tz in ("Asia/Tokyo", "Pacific/Honolulu", "Pacific/Kiritimati"):
        viewed = client.get(
            f"/api/v1/tasks/{spring_body['id']}/?timezone={viewer_tz}",
            secure=True,
        )
        assert viewed.status_code == 200
        assert viewed.json()["schedule"] == spring_body["schedule"]

    # 2. US DST Fall-Back fold (2026-11-01 01:30 EDT -> 01:30 EST = 1h elapsed UTC)
    fall = client.post(
        "/api/v1/tasks/?timezone=America/New_York",
        data={
            "title": "Fall DST fold",
            "schedule": {
                "kind": "timed",
                "start_at": "2026-11-01T01:30:00-04:00",
                "due_at": "2026-11-01T01:30:00-05:00",
            },
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    assert fall.status_code == 201
    assert fall.json()["schedule"] == {
        "kind": "timed",
        "start_at": "2026-11-01T05:30:00.000Z",
        "due_at": "2026-11-01T06:30:00.000Z",
    }

    # 3. Invalid schedules rejected cleanly (400 VALIDATION_ERROR)
    for bad_schedule in (
        {
            "kind": "timed",
            "start_at": "2026-06-01T10:00:00Z",
            "due_at": "2026-06-01T10:00:00Z",
        },
        {
            "kind": "timed",
            "start_at": "2026-06-01T10:00:00Z",
            "due_at": "2026-06-02T10:00:00Z",  # 24h > 23h59m
        },
        {
            "kind": "timed",
            "start_at": "2026-06-01T10:00:00",  # missing offset
            "due_at": "2026-06-01T11:00:00Z",
        },
        {"kind": "all_day", "date": "2026-02-30"},
    ):
        resp = client.post(
            "/api/v1/tasks/?timezone=UTC",
            data={
                "title": "Invalid schedule",
                "schedule": bad_schedule,
                "reminder": {"mode": "off"},
            },
            format="json",
            secure=True,
            HTTP_X_CSRFTOKEN=csrf,
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            **HTTPS_HEADERS,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "VALIDATION_ERROR"


@pytest.mark.django_db(transaction=True)
def test_all_day_floating_date_and_cross_day_timezone_overdue() -> None:
    acc = create_account(email="t04-allday@example.com", password=VALID_PW)
    sess = issue_authenticated_session(email=acc.user.email, password=VALID_PW)

    created = create_standalone_task(
        session_key=sess.session_key,
        idempotency_key=str(uuid4()),
        display_timezone="UTC",
        display_tz=ZoneInfo("UTC"),
        raw_fingerprint_payload={
            "title": "Floating day",
            "schedule": {"kind": "all_day", "date": "2026-12-30"},
            "reminder": {"mode": "off"},
        },
        title="Floating day",
        description=None,
        category_id=None,
        priority=None,
        effort=None,
        schedule=TaskScheduleInput(
            kind="all_day",
            all_day_date=datetime(2026, 12, 30, tzinfo=dt_timezone.utc).date(),
        ),
    )
    task_id = created.body["id"]

    # Fixed UTC instant: 2026-12-30 15:00Z
    # - In Pacific/Kiritimati (UTC+14): local date is 2026-12-31 -> overdue!
    # - In America/Bogota (UTC-5): local date is 2026-12-30 -> NOT overdue!
    fixed_now = datetime(2026, 12, 30, 15, 0, tzinfo=dt_timezone.utc)

    in_kiritimati = get_owned_task(
        session_key=sess.session_key,
        task_id=task_id,
        display_tz=ZoneInfo("Pacific/Kiritimati"),
        now_fn=lambda: fixed_now,
    )
    assert in_kiritimati["schedule"] == {"kind": "all_day", "date": "2026-12-30"}
    assert in_kiritimati["is_overdue"] is True

    in_bogota = get_owned_task(
        session_key=sess.session_key,
        task_id=task_id,
        display_tz=ZoneInfo("America/Bogota"),
        now_fn=lambda: fixed_now,
    )
    assert in_bogota["schedule"] == {"kind": "all_day", "date": "2026-12-30"}
    assert in_bogota["is_overdue"] is False


@pytest.mark.django_db(transaction=True)
def test_task_patch_version_conflicts_and_schedule_transitions() -> None:
    client_a, csrf_a = _register_and_auth("t04-patch-a@example.com")
    client_b, csrf_b = _register_and_auth("t04-patch-b@example.com")

    cat_a = client_a.post(
        "/api/v1/categories/",
        data={"name": "Work"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()
    cat_b = client_b.post(
        "/api/v1/categories/",
        data={"name": "Other B"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_b,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()

    created = client_a.post(
        "/api/v1/tasks/?timezone=UTC",
        data={
            "title": "Initial task",
            "description": "Original note",
            "priority": "low",
            "effort": "low",
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()
    task_id = created["id"]

    # 1. Missing X-Expected-Version -> 400 EXPECTED_VERSION_REQUIRED
    no_ver = client_a.patch(
        f"/api/v1/tasks/{task_id}/?timezone=UTC",
        data={"title": "No version"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        **HTTPS_HEADERS,
    )
    assert no_ver.status_code == 400
    assert no_ver.json()["code"] == "EXPECTED_VERSION_REQUIRED"

    # 2. Unrelated metadata edit bumps version 1->2, keeps semantic gen=1
    edit1 = client_a.patch(
        f"/api/v1/tasks/{task_id}/?timezone=UTC",
        data={
            "title": "Renamed task",
            "category_id": cat_a["id"],
            "priority": "high",
            "effort": None,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="1",
        **HTTPS_HEADERS,
    )
    assert edit1.status_code == 200
    assert edit1.json()["version"] == "2"
    assert edit1.json()["title"] == "Renamed task"
    assert edit1.json()["description"] == "Original note"  # omitted field preserved!
    assert edit1.json()["category"] == cat_a
    assert edit1.json()["priority"] == "high"
    assert edit1.json()["effort"] is None  # explicit null cleared!
    assert Task.objects.get(id=task_id).reminder_semantic_generation == 1

    # 3. Stale version "1" rejected with 409 VERSION_CONFLICT (0 mutations)
    stale = client_a.patch(
        f"/api/v1/tasks/{task_id}/?timezone=UTC",
        data={"title": "Stale overwrite"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="1",
        **HTTPS_HEADERS,
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "VERSION_CONFLICT"
    assert stale.json()["details"] == {"current_version": "2"}
    assert Task.objects.get(id=task_id).title == "Renamed task"

    # 4. Schedule unscheduled -> timed + custom timed reminder bumps semantic gen 1->2
    edit2 = client_a.patch(
        f"/api/v1/tasks/{task_id}/?timezone=UTC",
        data={
            "schedule": {
                "kind": "timed",
                "start_at": "2026-12-31T14:00:00Z",
                "due_at": "2026-12-31T15:00:00Z",
            },
            "reminder": {
                "mode": "custom",
                "timing": {"kind": "timed", "offset_minutes": 15},
            },
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="2",
        **HTTPS_HEADERS,
    )
    assert edit2.status_code == 200
    assert edit2.json()["version"] == "3"
    assert edit2.json()["reminder"] == {
        "mode": "custom",
        "effective_timing": {"kind": "timed", "offset_minutes": 15},
    }
    assert Task.objects.get(id=task_id).reminder_semantic_generation == 2
    assert Reminder.objects.filter(task_id=task_id, offset_minutes=15).exists()

    # Now task is scheduled -> no longer in /inbox/, but present in /activities/
    assert (
        client_a.get("/api/v1/inbox/?timezone=UTC", secure=True).json()["results"] == []
    )
    acts = client_a.get("/api/v1/activities/?timezone=UTC", secure=True).json()
    assert len(acts["results"]) == 1

    # 5. Unscheduling WITHOUT clearing active reminder -> 400 REMINDER_INCOMPATIBLE
    incompat = client_a.patch(
        f"/api/v1/tasks/{task_id}/?timezone=UTC",
        data={"schedule": {"kind": "unscheduled"}},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="3",
        **HTTPS_HEADERS,
    )
    assert incompat.status_code == 400
    assert incompat.json()["code"] == "REMINDER_INCOMPATIBLE"

    # 6. Unscheduling WITH reminder="off" succeeds, deletes Reminder row
    unsched = client_a.patch(
        f"/api/v1/tasks/{task_id}/?timezone=UTC",
        data={
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="3",
        **HTTPS_HEADERS,
    )
    assert unsched.status_code == 200
    assert unsched.json()["version"] == "4"
    assert unsched.json()["schedule"] == {"kind": "unscheduled"}
    assert unsched.json()["reminder"] == {"mode": "off", "effective_timing": None}
    assert not Reminder.objects.filter(task_id=task_id).exists()
    assert (
        len(client_a.get("/api/v1/inbox/?timezone=UTC", secure=True).json()["results"])
        == 1
    )

    # 7. Foreign-owner category rejected (400) & foreign-owner task PATCH -> 404
    bad_cat = client_a.patch(
        f"/api/v1/tasks/{task_id}/?timezone=UTC",
        data={"category_id": cat_b["id"]},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="4",
        **HTTPS_HEADERS,
    )
    assert bad_cat.status_code == 400
    assert bad_cat.json()["code"] == "VALIDATION_ERROR"

    foreign_patch = client_b.patch(
        f"/api/v1/tasks/{task_id}/?timezone=UTC",
        data={"title": "Hijack"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_b,
        HTTP_X_EXPECTED_VERSION="4",
        **HTTPS_HEADERS,
    )
    assert foreign_patch.status_code == 404
    assert foreign_patch.json()["code"] == "RESOURCE_NOT_FOUND"


@pytest.mark.django_db(transaction=True)
def test_concurrent_task_patch_prevents_silent_overwrite() -> None:
    acc = create_account(email="t04-race@example.com", password=VALID_PW)
    sess = issue_authenticated_session(email=acc.user.email, password=VALID_PW)
    created = create_standalone_task(
        session_key=sess.session_key,
        idempotency_key=str(uuid4()),
        display_timezone="UTC",
        display_tz=ZoneInfo("UTC"),
        raw_fingerprint_payload={
            "title": "Race task",
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "off"},
        },
        title="Race task",
        description=None,
        category_id=None,
        priority=None,
        effort=None,
        schedule=TaskScheduleInput(kind="unscheduled"),
    )
    task_id = created.body["id"]

    barrier = threading.Barrier(2)
    outcomes: list[str] = []
    lock = threading.Lock()

    def _worker(new_title: str) -> None:
        close_old_connections()
        try:
            barrier.wait(timeout=5)
            edit_standalone_task(
                session_key=sess.session_key,
                task_id=task_id,
                expected_version=1,
                display_tz=ZoneInfo("UTC"),
                title=new_title,
            )
            with lock:
                outcomes.append("updated")
        except TaskVersionConflictError:
            with lock:
                outcomes.append("conflict")
        finally:
            close_old_connections()

    t1 = threading.Thread(target=_worker, args=("Edit A",))
    t2 = threading.Thread(target=_worker, args=("Edit B",))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert sorted(outcomes) == ["conflict", "updated"]
    assert Task.objects.get(id=task_id).version == 2
