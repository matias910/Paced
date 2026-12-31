"""Real PostgreSQL + DRF CSRF tests for T06 complete/reopen & duplicate-draft."""

from __future__ import annotations

from uuid import uuid4

import pytest
from rest_framework.test import APIClient

from apps.tasks.models import Task

HTTPS_HEADERS = {
    "HTTP_ORIGIN": "https://testserver",
    "HTTP_REFERER": "https://testserver/tasks",
}
VALID_PW = "t06-lifecycle-passphrase-2026!"


def _register_and_auth(email: str) -> tuple[APIClient, str]:
    client = APIClient(enforce_csrf_checks=True)
    csrf = client.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    reg = client.post(
        "/api/v1/auth/register/",
        data={"email": email, "password": VALID_PW, "password_confirmation": VALID_PW},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        **HTTPS_HEADERS,
    )
    assert reg.status_code == 201, reg.content
    csrf2 = client.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    return client, csrf2


@pytest.mark.django_db(transaction=True)
def test_complete_and_reopen_preserve_schedule_and_enforce_versions_and_owner() -> None:
    owner_client, owner_csrf = _register_and_auth("t06-owner@example.com")
    other_client, other_csrf = _register_and_auth("t06-other@example.com")

    cat = owner_client.post(
        "/api/v1/categories/",
        data={"name": "Sprint"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=owner_csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()

    # Create an overdue timed task with reminder
    created = owner_client.post(
        "/api/v1/tasks/?timezone=UTC",
        data={
            "title": "Ship release",
            "description": "Verify checklist",
            "category_id": cat["id"],
            "priority": "high",
            "effort": "medium",
            "schedule": {
                "kind": "timed",
                "start_at": "2020-01-01T09:00:00Z",
                "due_at": "2020-01-01T10:00:00Z",
            },
            "reminder": {
                "mode": "custom",
                "timing": {"kind": "timed", "offset_minutes": 15},
            },
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=owner_csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()
    task_id = created["id"]
    assert created["status"] == "pending"
    assert created["completed_at"] is None
    assert created["is_overdue"] is True

    # Foreign owner gets 404 on complete & reopen
    for action in ("complete", "reopen"):
        f_resp = other_client.post(
            f"/api/v1/tasks/{task_id}/{action}/?timezone=UTC",
            secure=True,
            HTTP_X_CSRFTOKEN=other_csrf,
            HTTP_X_EXPECTED_VERSION="1",
            **HTTPS_HEADERS,
        )
        assert f_resp.status_code == 404
        assert f_resp.json()["code"] == "RESOURCE_NOT_FOUND"

    # Stale version gets 409
    stale = owner_client.post(
        f"/api/v1/tasks/{task_id}/complete/?timezone=UTC",
        secure=True,
        HTTP_X_CSRFTOKEN=owner_csrf,
        HTTP_X_EXPECTED_VERSION="99",
        **HTTPS_HEADERS,
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "VERSION_CONFLICT"

    # Complete succeeds: sets completed_at, bumps version, clears is_overdue,
    # and preserves schedule & reminder
    comp_resp = owner_client.post(
        f"/api/v1/tasks/{task_id}/complete/?timezone=UTC",
        secure=True,
        HTTP_X_CSRFTOKEN=owner_csrf,
        HTTP_X_EXPECTED_VERSION="1",
        **HTTPS_HEADERS,
    )
    assert comp_resp.status_code == 200, comp_resp.content
    assert comp_resp["Cache-Control"] == "no-store"
    comp = comp_resp.json()
    assert comp["status"] == "completed"
    assert comp["completed_at"] is not None
    assert comp["is_overdue"] is False
    assert comp["version"] == "2"
    assert comp["schedule"] == created["schedule"]
    assert comp["reminder"] == created["reminder"]

    # Reopen succeeds: clears completed_at, bumps version, preserves schedule,
    # and restores overdue evaluation
    reopen_resp = owner_client.post(
        f"/api/v1/tasks/{task_id}/reopen/?timezone=UTC",
        secure=True,
        HTTP_X_CSRFTOKEN=owner_csrf,
        HTTP_X_EXPECTED_VERSION="2",
        **HTTPS_HEADERS,
    )
    assert reopen_resp.status_code == 200, reopen_resp.content
    reopened = reopen_resp.json()
    assert reopened["status"] == "pending"
    assert reopened["completed_at"] is None
    assert reopened["is_overdue"] is True
    assert reopened["version"] == "3"
    assert reopened["schedule"] == created["schedule"]
    assert reopened["reminder"] == created["reminder"]


@pytest.mark.django_db(transaction=True)
def test_duplicate_draft_is_read_only_and_saves_as_independent_task() -> None:
    owner_client, owner_csrf = _register_and_auth("t06-dup@example.com")
    other_client, _ = _register_and_auth("t06-dup-other@example.com")

    cat = owner_client.post(
        "/api/v1/categories/",
        data={"name": "Planning"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=owner_csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()

    created = owner_client.post(
        "/api/v1/tasks/?timezone=UTC",
        data={
            "title": "Quarterly review",
            "description": "Bring metrics",
            "category_id": cat["id"],
            "priority": "medium",
            "effort": "high",
            "schedule": {"kind": "all_day", "date": "2027-03-15"},
            "reminder": {
                "mode": "custom",
                "timing": {"kind": "all_day", "local_time": "09:30"},
            },
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=owner_csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()
    task_id = created["id"]

    # Complete the source task first to prove duplicate resets status
    owner_client.post(
        f"/api/v1/tasks/{task_id}/complete/?timezone=UTC",
        secure=True,
        HTTP_X_CSRFTOKEN=owner_csrf,
        HTTP_X_EXPECTED_VERSION="1",
        **HTTPS_HEADERS,
    )
    assert Task.objects.count() == 1

    # Foreign owner gets 404 on duplicate-draft
    f_resp = other_client.get(
        f"/api/v1/tasks/{task_id}/duplicate-draft/?timezone=UTC",
        secure=True,
    )
    assert f_resp.status_code == 404
    assert f_resp.json()["code"] == "RESOURCE_NOT_FOUND"

    # Owner GET duplicate-draft performs zero writes and omits id/status/version
    draft_resp = owner_client.get(
        f"/api/v1/tasks/{task_id}/duplicate-draft/?timezone=UTC",
        secure=True,
    )
    assert draft_resp.status_code == 200, draft_resp.content
    assert draft_resp["Cache-Control"] == "no-store"
    assert Task.objects.count() == 1  # Strictly read-only!

    draft = draft_resp.json()
    assert set(draft.keys()) == {"task"}
    t = draft["task"]
    assert "id" not in t
    assert "status" not in t
    assert "completed_at" not in t
    assert "version" not in t
    assert t["title"] == "Quarterly review"
    assert t["description"] == "Bring metrics"
    assert t["category_id"] == cat["id"]
    assert t["priority"] == "medium"
    assert t["effort"] == "high"
    assert t["schedule"] == {"kind": "all_day", "date": "2027-03-15"}
    assert t["reminder"] == {
        "mode": "custom",
        "timing": {"kind": "all_day", "local_time": "09:30"},
    }

    # Saving duplicate via POST /api/v1/tasks/ creates independent pending task
    t["title"] = "Quarterly review (Copy)"
    saved_dup = owner_client.post(
        "/api/v1/tasks/?timezone=UTC",
        data=t,
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=owner_csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    assert saved_dup.status_code == 201, saved_dup.content
    dup_body = saved_dup.json()
    assert dup_body["id"] != task_id
    assert dup_body["status"] == "pending"
    assert dup_body["completed_at"] is None
    assert Task.objects.count() == 2

    # Original task was never mutated
    orig = Task.objects.get(id=task_id)
    assert orig.title == "Quarterly review"
    assert orig.status == "completed"
