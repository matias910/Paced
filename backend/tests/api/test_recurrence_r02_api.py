"""R02 real PostgreSQL API tests for recurrence preview, creation, and conversion."""

from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
from django.test import Client

from apps.accounts.services import create_account
from apps.categories.models import Category
from apps.core.models import IdempotencyLedger
from apps.reminders.models import Reminder
from apps.tasks.models import (
    OccurrenceState,
    RecurrenceSegment,
    RecurringSeries,
    Task,
)
from apps.tasks.recurrence.services import (
    PatternInput,
    RuleInput,
    convert_task_to_series,
    create_recurring_series,
)
from apps.tasks.services import TaskReminderInput

pytestmark = pytest.mark.django_db(transaction=True)


HTTPS_HEADERS = {
    "HTTP_ORIGIN": "https://testserver",
    "HTTP_REFERER": "https://testserver/tasks",
}


def _login_client(email: str) -> tuple[Client, str]:
    password = "StrongPassword!12345"
    create_account(email=email, password=password)
    client = Client(enforce_csrf_checks=True)
    csrf_resp = client.get("/api/v1/auth/csrf/", secure=True)
    assert csrf_resp.status_code == 200
    csrf_token = csrf_resp.json()["csrf_token"]

    login_resp = client.post(
        "/api/v1/auth/login/",
        data={"email": email, "password": password},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf_token,
        secure=True,
        **HTTPS_HEADERS,
    )
    assert login_resp.status_code == 200
    csrf_resp2 = client.get("/api/v1/auth/csrf/", secure=True)
    return client, csrf_resp2.json()["csrf_token"]


def test_preview_zero_writes_clamping_reanchor_count_and_dst() -> None:
    client, csrf = _login_client(f"r02-prev-{uuid4().hex[:8]}@example.com")

    # 1. Monthly clamping on Jan 31 with count=4
    resp = client.post(
        "/api/v1/series/preview/",
        data={
            "pattern": {"kind": "all_day", "anchor_date": "2025-01-31"},
            "rule": {
                "frequency": "monthly",
                "interval": 1,
                "end": {"kind": "count", "count": 4},
            },
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        secure=True,
        **HTTPS_HEADERS,
    )
    assert resp.status_code == 200
    assert resp.headers.get("Cache-Control") == "no-store"
    body = resp.json()
    assert body["actual_first_date"] == "2025-01-31"
    assert [r["nominal_date"] for r in body["results"]] == [
        "2025-01-31",
        "2025-02-28",
        "2025-03-31",
        "2025-04-30",
    ]
    assert [r["clamped"] for r in body["results"]] == [False, True, False, True]
    assert [r["reanchored"] for r in body["results"]] == [False, False, False, False]

    # 2. Weekly re-anchoring (2026-01-07 is Wed=3, weekdays Mon=1, Fri=5 -> Fri Jan 9)
    resp2 = client.post(
        "/api/v1/series/preview/",
        data={
            "pattern": {"kind": "all_day", "anchor_date": "2026-01-07"},
            "rule": {
                "frequency": "weekly",
                "interval": 1,
                "weekdays": [1, 5],
                "end": {"kind": "never"},
            },
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        secure=True,
        **HTTPS_HEADERS,
    )
    assert resp2.status_code == 200
    b2 = resp2.json()
    assert b2["actual_first_date"] == "2026-01-09"
    assert len(b2["results"]) == 5
    assert b2["results"][0]["reanchored"] is True
    assert b2["results"][1]["reanchored"] is False

    # 3. DST spring-forward gap in America/New_York (2026-03-08 02:30 -> 07:00Z)
    resp3 = client.post(
        "/api/v1/series/preview/",
        data={
            "pattern": {
                "kind": "timed",
                "anchor_date": "2026-03-07",
                "local_start_time": "02:30",
                "duration_minutes": 60,
                "origin_timezone": "America/New_York",
            },
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 2},
            },
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        secure=True,
        **HTTPS_HEADERS,
    )
    assert resp3.status_code == 200
    b3 = resp3.json()
    assert (
        b3["results"][0]["effective_schedule"]["start_at"] == "2026-03-07T07:30:00.000Z"
    )
    assert (
        b3["results"][1]["effective_schedule"]["start_at"] == "2026-03-08T07:00:00.000Z"
    )
    assert (
        b3["results"][1]["effective_schedule"]["due_at"] == "2026-03-08T08:00:00.000Z"
    )

    # Zero database writes across all preview calls
    assert RecurringSeries.objects.count() == 0
    assert RecurrenceSegment.objects.count() == 0
    assert OccurrenceState.objects.count() == 0
    assert IdempotencyLedger.objects.count() == 0


def test_create_series_idempotency_ownership_and_no_materialization() -> None:
    email_a = f"r02-create-a-{uuid4().hex[:8]}@example.com"
    email_b = f"r02-create-b-{uuid4().hex[:8]}@example.com"
    client_a, csrf_a = _login_client(email_a)
    client_b, _ = _login_client(email_b)

    idem_key = f"idem-series-{uuid4().hex}"
    payload = {
        "title": "Weekly planning",
        "description": "Review priorities",
        "priority": "high",
        "effort": "medium",
        "pattern": {
            "kind": "timed",
            "anchor_date": "2026-01-05",
            "local_start_time": "09:00",
            "duration_minutes": 45,
            "origin_timezone": "America/New_York",
        },
        "rule": {
            "frequency": "weekly",
            "interval": 1,
            "weekdays": [1, 3, 5],
            "end": {"kind": "never"},
        },
        "reminder": {
            "mode": "custom",
            "timing": {"kind": "timed", "offset_minutes": 30},
        },
    }

    resp = client_a.post(
        "/api/v1/series/?timezone=America/New_York",
        data=payload,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=idem_key,
        secure=True,
        **HTTPS_HEADERS,
    )
    assert resp.status_code == 201
    created = resp.json()
    assert created["type"] == "recurring_occurrence"
    assert created["title"] == "Weekly planning"
    assert created["version"] == "1"
    assert created["status"] == "pending"
    assert created["recurrence"]["is_first_original_slot"] is True
    assert created["reminder"] == {
        "mode": "inherit",
        "effective_timing": {"kind": "timed", "offset_minutes": 30},
    }
    assert created["occurrence_ref"]

    # No future occurrence-state materialization
    assert RecurringSeries.objects.count() == 1
    assert RecurrenceSegment.objects.count() == 1
    assert OccurrenceState.objects.count() == 0
    assert Reminder.objects.count() == 1

    # Idempotent replay returns identical body without duplicating series
    replay = client_a.post(
        "/api/v1/series/?timezone=America/New_York",
        data=payload,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=idem_key,
        secure=True,
        **HTTPS_HEADERS,
    )
    assert replay.status_code == 201
    assert replay.json()["series_id"] == created["series_id"]
    assert RecurringSeries.objects.count() == 1

    # Same idempotency key with different payload -> 409 IDEMPOTENCY_KEY_REUSED
    conflict = client_a.post(
        "/api/v1/series/?timezone=America/New_York",
        data={**payload, "title": "Different title"},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=idem_key,
        secure=True,
        **HTTPS_HEADERS,
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "IDEMPOTENCY_KEY_REUSED"

    # GET /api/v1/series/{id}/ owner succeeds, non-owner gets 404
    series_id = created["series_id"]
    get_a = client_a.get(f"/api/v1/series/{series_id}/", secure=True)
    assert get_a.status_code == 200
    assert get_a.json() == {"id": series_id, "version": "1"}

    get_b = client_b.get(f"/api/v1/series/{series_id}/", secure=True)
    assert get_b.status_code == 404


def test_convert_standalone_task_atomic_and_fr02_completed_guard() -> None:
    email = f"r02-conv-{uuid4().hex[:8]}@example.com"
    client, csrf = _login_client(email)

    # Create a standalone task
    create_resp = client.post(
        "/api/v1/tasks/?timezone=UTC",
        data={
            "title": "Pay rent",
            "schedule": {"kind": "all_day", "date": "2026-01-31"},
            "reminder": {
                "mode": "custom",
                "timing": {"kind": "all_day", "local_time": "09:00"},
            },
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=f"idem-task-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert create_resp.status_code == 201
    task = create_resp.json()

    # Complete the task first -> FR02 must reject conversion with 400
    comp_resp = client.post(
        f"/api/v1/tasks/{task['id']}/complete/?timezone=UTC",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION=task["version"],
        secure=True,
        **HTTPS_HEADERS,
    )
    assert comp_resp.status_code == 200
    completed_task = comp_resp.json()

    convert_payload = {
        "pattern": {"kind": "all_day", "anchor_date": "2026-01-31"},
        "rule": {
            "frequency": "monthly",
            "interval": 1,
            "end": {"kind": "never"},
        },
        "changes": {"title": "Pay monthly rent"},
    }

    fr02_resp = client.post(
        f"/api/v1/tasks/{task['id']}/convert-to-series/?timezone=UTC",
        data=convert_payload,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION=completed_task["version"],
        HTTP_IDEMPOTENCY_KEY=f"idem-fr02-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert fr02_resp.status_code == 400
    assert Task.objects.filter(id=task["id"]).exists()
    assert RecurringSeries.objects.count() == 0

    # Explicitly reopen the task, then convert -> succeeds atomically!
    reopen_resp = client.post(
        f"/api/v1/tasks/{task['id']}/reopen/?timezone=UTC",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION=completed_task["version"],
        secure=True,
        **HTTPS_HEADERS,
    )
    assert reopen_resp.status_code == 200
    reopened_task = reopen_resp.json()

    # Stale version rejected with 409
    stale_resp = client.post(
        f"/api/v1/tasks/{task['id']}/convert-to-series/?timezone=UTC",
        data=convert_payload,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION="1",
        HTTP_IDEMPOTENCY_KEY=f"idem-stale-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert stale_resp.status_code == 409

    conv_resp = client.post(
        f"/api/v1/tasks/{task['id']}/convert-to-series/?timezone=UTC",
        data=convert_payload,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION=reopened_task["version"],
        HTTP_IDEMPOTENCY_KEY=f"idem-conv-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert conv_resp.status_code == 200
    occ = conv_resp.json()
    assert occ["type"] == "recurring_occurrence"
    assert occ["title"] == "Pay monthly rent"
    assert occ["reminder"] == {
        "mode": "inherit",
        "effective_timing": {"kind": "all_day", "local_time": "09:00"},
    }
    # Standalone task was atomically deleted; no second task left behind
    assert not Task.objects.filter(id=task["id"]).exists()
    assert RecurringSeries.objects.count() == 1
    assert OccurrenceState.objects.count() == 0


def test_series_create_and_convert_rollback_on_failure() -> None:
    email = f"r02-rb-{uuid4().hex[:8]}@example.com"
    client, _ = _login_client(email)
    session_key = client.cookies["__Host-paced_session"].value

    def _boom() -> None:
        raise RuntimeError("Simulated pre-commit failure")

    with pytest.raises(RuntimeError, match="Simulated pre-commit failure"):
        create_recurring_series(
            session_key=session_key,
            idempotency_key=f"rb-create-{uuid4().hex}",
            display_timezone="UTC",
            display_tz=timezone.utc,  # type: ignore[arg-type]
            raw_fingerprint_payload={"title": "Rollback test"},
            title="Rollback test",
            description=None,
            category_id=None,
            priority=None,
            effort=None,
            pattern=PatternInput(kind="all_day", anchor_date=date(2026, 1, 1)),
            rule=RuleInput(frequency="daily", interval=1, end_type="never"),
            reminder=TaskReminderInput(mode="off"),
            before_commit_hook=_boom,
        )

    assert RecurringSeries.objects.count() == 0
    assert RecurrenceSegment.objects.count() == 0

    # Rollback on convert preserves original standalone task
    user = Category._meta.get_field("user").related_model.objects.get(email=email)
    task = Task.objects.create(
        user=user,
        title="Keep me on rollback",
        all_day_date=date(2026, 1, 1),
        version=1,
    )
    with pytest.raises(RuntimeError, match="Simulated pre-commit failure"):
        convert_task_to_series(
            session_key=session_key,
            task_id=task.id,
            expected_version=1,
            idempotency_key=f"rb-conv-{uuid4().hex}",
            display_timezone="UTC",
            display_tz=timezone.utc,  # type: ignore[arg-type]
            raw_fingerprint_payload={"pattern": "all_day"},
            pattern=PatternInput(kind="all_day", anchor_date=date(2026, 1, 1)),
            rule=RuleInput(frequency="daily", interval=1, end_type="never"),
            changes={},
            before_commit_hook=_boom,
        )

    assert Task.objects.filter(id=task.id).exists()
    assert RecurringSeries.objects.count() == 0
    assert datetime.now(timezone.utc) is not None
