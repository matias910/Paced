"""Real PostgreSQL + DRF CSRF tests for standalone tasks T03 (Issue #184)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from datetime import timezone as dt_timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from apps.accounts.services import create_account
from apps.accounts.sessions import issue_authenticated_session
from apps.categories.models import Category
from apps.core.models import IdempotencyLedger
from apps.tasks.models import Task
from apps.tasks.services import TaskScheduleInput, create_standalone_task

HTTPS_HEADERS = {
    "HTTP_ORIGIN": "https://testserver",
    "HTTP_REFERER": "https://testserver/tasks",
}
VALID_PW = "t03-tasks-foundation-passphrase-2026!"


class _InjectedTaskFailure(RuntimeError):
    pass


def _register_and_auth(email: str) -> tuple[APIClient, str, str]:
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
    data = reg.json()
    return client, data["csrf_token"], data["account"]["id"]


@pytest.mark.django_db(transaction=True)
def test_tasks_create_read_inbox_category_isolation_and_missing_vs_null() -> None:
    client_a, csrf_a, user_a_id = _register_and_auth("t03-owner-a@example.com")
    client_b, csrf_b, user_b_id = _register_and_auth("t03-owner-b@example.com")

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
        data={"name": "Secret B"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_b,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()

    # 1. Create unscheduled task with owned category
    idem_key = str(uuid4())
    create_resp = client_a.post(
        "/api/v1/tasks/?timezone=America/Bogota",
        data={
            "title": "  Draft Q1 roadmap  ",
            "description": "Focus on milestones",
            "category_id": cat_a["id"],
            "priority": "high",
            "effort": "medium",
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=idem_key,
        **HTTPS_HEADERS,
    )
    assert create_resp.status_code == 201
    assert create_resp["Cache-Control"] == "no-store"
    task_body = create_resp.json()
    assert task_body == {
        "id": task_body["id"],
        "title": "Draft Q1 roadmap",
        "description": "Focus on milestones",
        "category": cat_a,
        "priority": "high",
        "effort": "medium",
        "status": "pending",
        "completed_at": None,
        "is_overdue": False,
        "reminder": {"mode": "off", "effective_timing": None},
        "version": "1",
        "type": "task",
        "schedule": {"kind": "unscheduled"},
    }

    # 2. Exact retry replays 201 with identical UUID and 1 DB row
    replay = client_a.post(
        "/api/v1/tasks/?timezone=America/Bogota",
        data={
            "title": "Draft Q1 roadmap",
            "description": "Focus on milestones",
            "category_id": cat_a["id"],
            "priority": "high",
            "effort": "medium",
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=idem_key,
        **HTTPS_HEADERS,
    )
    assert replay.status_code == 201
    assert replay.json() == task_body
    assert Task.objects.filter(user_id=user_a_id).count() == 1

    # 3. Missing vs explicit null distinction in idempotency fingerprint!
    null_key = str(uuid4())
    omitted_resp = client_a.post(
        "/api/v1/tasks/?timezone=UTC",
        data={
            "title": "Inbox item",
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=null_key,
        **HTTPS_HEADERS,
    )
    assert omitted_resp.status_code == 201
    assert omitted_resp.json()["description"] is None
    assert omitted_resp.json()["category"] is None

    explicit_null_mismatch = client_a.post(
        "/api/v1/tasks/?timezone=UTC",
        data={
            "title": "Inbox item",
            "description": None,
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=null_key,
        **HTTPS_HEADERS,
    )
    assert explicit_null_mismatch.status_code == 409
    assert explicit_null_mismatch.json()["code"] == "IDEMPOTENCY_KEY_REUSED"

    # 4. Foreign-owner category assignment rejected identically to missing category
    foreign_cat = client_a.post(
        "/api/v1/tasks/?timezone=UTC",
        data={
            "title": "Cross-owner attempt",
            "category_id": cat_b["id"],
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    missing_cat = client_a.post(
        "/api/v1/tasks/?timezone=UTC",
        data={
            "title": "Missing cat attempt",
            "category_id": str(uuid4()),
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    assert foreign_cat.status_code == 400
    assert missing_cat.status_code == 400
    assert foreign_cat.json() == missing_cat.json()

    # 5. Unscheduled task with custom reminder rejected -> 400 REMINDER_INCOMPATIBLE
    bad_rem = client_a.post(
        "/api/v1/tasks/?timezone=UTC",
        data={
            "title": "No reminder allowed",
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "custom"},
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    assert bad_rem.status_code == 400
    assert bad_rem.json()["code"] == "REMINDER_INCOMPATIBLE"

    # 6. GET /api/v1/tasks/{id}/ — owner succeeds; foreign owner gets 404
    get_own = client_a.get(
        f"/api/v1/tasks/{task_body['id']}/?timezone=UTC", secure=True
    )
    assert get_own.status_code == 200
    assert get_own["Cache-Control"] == "no-store"
    assert get_own.json() == task_body

    get_foreign = client_b.get(
        f"/api/v1/tasks/{task_body['id']}/?timezone=UTC", secure=True
    )
    get_absent = client_b.get(f"/api/v1/tasks/{uuid4()}/?timezone=UTC", secure=True)
    assert get_foreign.status_code == 404
    assert get_absent.status_code == 404
    assert get_foreign.json() == get_absent.json()

    # 7. GET /api/v1/inbox/ returns owner's unscheduled pending tasks only
    inbox_a = client_a.get("/api/v1/inbox/?timezone=America/Bogota", secure=True)
    assert inbox_a.status_code == 200
    assert inbox_a["Cache-Control"] == "no-store"
    inbox_data = inbox_a.json()
    assert inbox_data["display_timezone"] == "America/Bogota"
    assert inbox_data["as_of"].endswith("Z")
    assert len(inbox_data["results"]) == 2
    assert {item["title"] for item in inbox_data["results"]} == {
        "Draft Q1 roadmap",
        "Inbox item",
    }

    inbox_b = client_b.get("/api/v1/inbox/?timezone=UTC", secure=True).json()
    assert inbox_b["results"] == []

    # 8. Account deletion atomically removes owned tasks, categories & ledger rows
    del_a = client_a.post(
        "/api/v1/account/delete/",
        data={"current_password": VALID_PW, "confirm_irreversible": True},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        **HTTPS_HEADERS,
    )
    assert del_a.status_code == 204
    assert Task.objects.filter(user_id=user_a_id).count() == 0
    assert Category.objects.filter(user_id=user_a_id).count() == 0
    assert IdempotencyLedger.objects.filter(user_id=user_a_id).count() == 0
    assert Category.objects.filter(user_id=user_b_id).count() == 1


@pytest.mark.django_db(transaction=True)
def test_task_db_constraints_and_idempotency_rollback() -> None:
    acc_a = create_account(email="t03-db-a@example.com", password=VALID_PW)
    acc_b = create_account(email="t03-db-b@example.com", password=VALID_PW)
    sess_a = issue_authenticated_session(email=acc_a.user.email, password=VALID_PW)
    cat_b = Category.objects.create(user_id=acc_b.user.id, name="B Cat", version=1)

    t0 = datetime(2026, 12, 31, 10, 0, tzinfo=dt_timezone.utc)
    invalid_rows = [
        # Cross-owner category FK violation at PostgreSQL level!
        {"user_id": acc_a.user.id, "category_id": cat_b.id, "title": "Cross FK"},
        # Blank title
        {"user_id": acc_a.user.id, "title": "   "},
        # Invalid status/completed_at pairing
        {"user_id": acc_a.user.id, "title": "Bad status", "status": "completed"},
        {
            "user_id": acc_a.user.id,
            "title": "Bad pending",
            "status": "pending",
            "completed_at": t0,
        },
        # Invalid schedule: due_at <= start_at
        {
            "user_id": acc_a.user.id,
            "title": "Bad timed",
            "start_at": t0,
            "due_at": t0,
        },
        # Invalid schedule: > 23h59m
        {
            "user_id": acc_a.user.id,
            "title": "Too long",
            "start_at": t0,
            "due_at": t0 + timedelta(hours=24),
        },
        # Invalid schedule: mixed all_day_date and start_at
        {
            "user_id": acc_a.user.id,
            "title": "Mixed schedule",
            "all_day_date": date(2026, 12, 31),
            "start_at": t0,
            "due_at": t0 + timedelta(hours=1),
        },
        # Invalid version
        {"user_id": acc_a.user.id, "title": "Zero ver", "version": 0},
    ]
    for kwargs in invalid_rows:
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                Task.objects.create(**kwargs)

    # Idempotency rollback: injected failure before commit rolls back task + ledger
    key = f"task-rollback-{uuid4()}"

    def _boom() -> None:
        raise _InjectedTaskFailure("Crash before commit")

    with pytest.raises(_InjectedTaskFailure):
        create_standalone_task(
            session_key=sess_a.session_key,
            idempotency_key=key,
            display_timezone="UTC",
            display_tz=ZoneInfo("UTC"),
            raw_fingerprint_payload={
                "title": "Retryable",
                "schedule": {"kind": "unscheduled"},
                "reminder": {"mode": "off"},
            },
            title="Retryable",
            description=None,
            category_id=None,
            priority=None,
            effort=None,
            schedule=TaskScheduleInput(kind="unscheduled"),
            before_commit_hook=_boom,
        )

    assert Task.objects.filter(user_id=acc_a.user.id).count() == 0
    assert IdempotencyLedger.objects.filter(user_id=acc_a.user.id).count() == 0

    retry = create_standalone_task(
        session_key=sess_a.session_key,
        idempotency_key=key,
        display_timezone="UTC",
        display_tz=ZoneInfo("UTC"),
        raw_fingerprint_payload={
            "title": "Retryable",
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "off"},
        },
        title="Retryable",
        description=None,
        category_id=None,
        priority=None,
        effort=None,
        schedule=TaskScheduleInput(kind="unscheduled"),
    )
    assert retry.replayed is False
    assert retry.status_code == 201
    assert Task.objects.filter(user_id=acc_a.user.id, title="Retryable").count() == 1
