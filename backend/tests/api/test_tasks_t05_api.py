"""Real PostgreSQL + DRF CSRF tests for T05 task deletion & category detachment."""

from __future__ import annotations

import threading
from datetime import datetime
from datetime import timezone as dt_timezone
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from django.db import close_old_connections
from rest_framework.test import APIClient

from apps.accounts.services import create_account
from apps.accounts.sessions import issue_authenticated_session
from apps.categories.models import Category
from apps.categories.services import create_owned_category, delete_owned_category
from apps.core.models import IdempotencyLedger
from apps.reminders.models import Reminder
from apps.tasks.models import Task
from apps.tasks.services import (
    TaskScheduleInput,
    create_standalone_task,
    delete_standalone_task,
    edit_standalone_task,
)

HTTPS_HEADERS = {
    "HTTP_ORIGIN": "https://testserver",
    "HTTP_REFERER": "https://testserver/tasks",
}
VALID_PW = "t05-deletion-passphrase-2026!"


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
def test_hard_task_delete_replay_rollback_version_and_foreign_owner() -> None:
    owner_client, owner_csrf = _register_and_auth("t05-owner@example.com")
    other_client, other_csrf = _register_and_auth("t05-other@example.com")

    # Create a timed task with custom reminder
    create_resp = owner_client.post(
        "/api/v1/tasks/?timezone=UTC",
        data={
            "title": "Delete me",
            "schedule": {
                "kind": "timed",
                "start_at": "2027-01-10T10:00:00Z",
                "due_at": "2027-01-10T11:00:00Z",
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
    )
    assert create_resp.status_code == 201, create_resp.content
    task_id = create_resp.json()["id"]
    assert Reminder.objects.filter(task_id=task_id).count() == 1

    # Foreign owner gets 404 RESOURCE_NOT_FOUND
    foreign_resp = other_client.delete(
        f"/api/v1/tasks/{task_id}/",
        secure=True,
        HTTP_X_CSRFTOKEN=other_csrf,
        HTTP_X_EXPECTED_VERSION="1",
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    assert foreign_resp.status_code == 404
    assert foreign_resp.json()["code"] == "RESOURCE_NOT_FOUND"
    assert Task.objects.filter(id=task_id).exists()

    # Stale version gets 409 VERSION_CONFLICT
    stale_resp = owner_client.delete(
        f"/api/v1/tasks/{task_id}/",
        secure=True,
        HTTP_X_CSRFTOKEN=owner_csrf,
        HTTP_X_EXPECTED_VERSION="99",
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    assert stale_resp.status_code == 409
    assert stale_resp.json()["code"] == "VERSION_CONFLICT"
    assert Task.objects.filter(id=task_id).exists()

    # Real DELETE succeeds with 204 and cascades reminder removal
    del_key = str(uuid4())
    del_resp = owner_client.delete(
        f"/api/v1/tasks/{task_id}/",
        secure=True,
        HTTP_X_CSRFTOKEN=owner_csrf,
        HTTP_X_EXPECTED_VERSION="1",
        HTTP_IDEMPOTENCY_KEY=del_key,
        **HTTPS_HEADERS,
    )
    assert del_resp.status_code == 204
    assert del_resp["Cache-Control"] == "no-store"
    assert not Task.objects.filter(id=task_id).exists()
    assert Reminder.objects.filter(task_id=task_id).count() == 0

    # Idempotent retry with same key replays 204 cleanly even though row is gone
    replay_resp = owner_client.delete(
        f"/api/v1/tasks/{task_id}/",
        secure=True,
        HTTP_X_CSRFTOKEN=owner_csrf,
        HTTP_X_EXPECTED_VERSION="1",
        HTTP_IDEMPOTENCY_KEY=del_key,
        **HTTPS_HEADERS,
    )
    assert replay_resp.status_code == 204

    # Fresh key after delete returns 404
    after_resp = owner_client.delete(
        f"/api/v1/tasks/{task_id}/",
        secure=True,
        HTTP_X_CSRFTOKEN=owner_csrf,
        HTTP_X_EXPECTED_VERSION="1",
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    assert after_resp.status_code == 404


@pytest.mark.django_db(transaction=True)
def test_hard_task_delete_rollback_leaves_task_and_ledger_clean() -> None:
    created_acc = create_account(email="t05-rollback@example.com", password=VALID_PW)
    sess = issue_authenticated_session(email=created_acc.user.email, password=VALID_PW)
    created = create_standalone_task(
        session_key=sess.session_key,
        idempotency_key=str(uuid4()),
        display_timezone="UTC",
        display_tz=ZoneInfo("UTC"),
        raw_fingerprint_payload={"title": "Rollback task"},
        title="Rollback task",
        description=None,
        category_id=None,
        priority=None,
        effort=None,
        schedule=TaskScheduleInput(kind="unscheduled"),
    )
    task_id = UUID(created.body["id"])

    def _boom() -> None:
        raise RuntimeError("simulated crash before commit")

    with pytest.raises(RuntimeError, match="simulated crash"):
        delete_standalone_task(
            session_key=sess.session_key,
            task_id=task_id,
            expected_version=1,
            idempotency_key=str(uuid4()),
            before_commit_hook=_boom,
        )

    assert Task.objects.filter(id=task_id).exists()
    # Only the create idempotency key should exist; rolled-back delete must not persist
    assert IdempotencyLedger.objects.filter(user_id=created_acc.user.id).count() == 1


@pytest.mark.django_db(transaction=True)
def test_category_deletion_atomically_detaches_pending_and_completed_tasks() -> None:
    client, csrf = _register_and_auth("t05-cat-detach@example.com")

    cat_a = client.post(
        "/api/v1/categories/",
        data={"name": "Work"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()
    cat_b = client.post(
        "/api/v1/categories/",
        data={"name": "Personal"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()

    t_pending = client.post(
        "/api/v1/tasks/?timezone=UTC",
        data={
            "title": "Pending Work",
            "category_id": cat_a["id"],
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()
    t_completed = client.post(
        "/api/v1/tasks/?timezone=UTC",
        data={
            "title": "Completed Work",
            "category_id": cat_a["id"],
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()
    t_other = client.post(
        "/api/v1/tasks/?timezone=UTC",
        data={
            "title": "Personal Task",
            "category_id": cat_b["id"],
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()

    completed_ts = datetime(2026, 12, 30, 12, 0, 0, tzinfo=dt_timezone.utc)
    Task.objects.filter(id=t_completed["id"]).update(
        status="completed", completed_at=completed_ts, version=3
    )

    del_resp = client.delete(
        f"/api/v1/categories/{cat_a['id']}/",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION=cat_a["version"],
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    assert del_resp.status_code == 204
    assert not Category.objects.filter(id=cat_a["id"]).exists()

    # Pending Work task: detached (category_id=NULL), version incremented 1 -> 2
    row_pending = Task.objects.get(id=t_pending["id"])
    assert row_pending.category_id is None
    assert row_pending.version == 2
    assert row_pending.status == "pending"

    # Completed Work task: preserved, detached (NULL), version 3 -> 4
    row_completed = Task.objects.get(id=t_completed["id"])
    assert row_completed.category_id is None
    assert row_completed.version == 4
    assert row_completed.status == "completed"
    assert row_completed.completed_at == completed_ts

    # Unaffected Personal task: untouched (category intact, version still 1)
    row_other = Task.objects.get(id=t_other["id"])
    assert str(row_other.category_id) == cat_b["id"]
    assert row_other.version == 1

    # API wire check: detached task returns explicit null category
    wire_pending = client.get(
        f"/api/v1/tasks/{t_pending['id']}/?timezone=UTC",
        secure=True,
    ).json()
    assert wire_pending["category"] is None
    assert wire_pending["version"] == "2"


@pytest.mark.django_db(transaction=True)
def test_category_delete_races_cleanly_with_concurrent_task_assignment() -> None:
    """Rank 4 -> 5 locking serializes category delete vs task assignment."""
    created_acc = create_account(email="t05-race@example.com", password=VALID_PW)
    sess = issue_authenticated_session(email=created_acc.user.email, password=VALID_PW)
    cat_out = create_owned_category(
        session_key=sess.session_key,
        idempotency_key=str(uuid4()),
        name="Racing Cat",
    )
    cat_id = UUID(cat_out.body["id"])
    task_out = create_standalone_task(
        session_key=sess.session_key,
        idempotency_key=str(uuid4()),
        display_timezone="UTC",
        display_tz=ZoneInfo("UTC"),
        raw_fingerprint_payload={"title": "Racing Task"},
        title="Racing Task",
        description=None,
        category_id=None,
        priority=None,
        effort=None,
        schedule=TaskScheduleInput(kind="unscheduled"),
    )
    task_id = UUID(task_out.body["id"])

    barrier = threading.Barrier(2)
    results: dict[str, str] = {}

    def _run_delete() -> None:
        close_old_connections()
        try:
            barrier.wait(timeout=5)
            delete_owned_category(
                session_key=sess.session_key,
                category_id=cat_id,
                expected_version=1,
                idempotency_key=str(uuid4()),
            )
            results["delete"] = "ok"
        except Exception as exc:  # pragma: no cover
            results["delete"] = f"err:{type(exc).__name__}:{exc}"
        finally:
            close_old_connections()

    def _run_assign() -> None:
        close_old_connections()
        try:
            barrier.wait(timeout=5)
            edit_standalone_task(
                session_key=sess.session_key,
                task_id=task_id,
                expected_version=1,
                display_tz=ZoneInfo("UTC"),
                category_id=cat_id,
            )
            results["assign"] = "ok"
        except Exception as exc:
            results["assign"] = f"err:{type(exc).__name__}"
        finally:
            close_old_connections()

    t1 = threading.Thread(target=_run_delete)
    t2 = threading.Thread(target=_run_assign)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert results["delete"] == "ok"
    assert results["assign"] in {"ok", "err:TaskValidationError"}

    # Category is gone, task exists, and NEVER holds an orphaned category_id.
    assert not Category.objects.filter(id=cat_id).exists()
    final_task = Task.objects.get(id=task_id)
    assert final_task.category_id is None
    if results["assign"] == "ok":
        assert final_task.version == 3
    else:
        assert final_task.version == 1
