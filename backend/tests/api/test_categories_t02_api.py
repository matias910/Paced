"""Real PostgreSQL + DRF CSRF tests for Category PATCH & DELETE (T02 #183)."""

from __future__ import annotations

import threading
from uuid import uuid4

import pytest
from django.db import close_old_connections
from rest_framework.test import APIClient

from apps.accounts.services import create_account
from apps.accounts.sessions import issue_authenticated_session
from apps.categories.models import Category
from apps.categories.services import (
    CategoryVersionConflictError,
    create_owned_category,
    delete_owned_category,
    rename_owned_category,
)

HTTPS_HEADERS = {
    "HTTP_ORIGIN": "https://testserver",
    "HTTP_REFERER": "https://testserver/tasks",
}
VALID_PW = "t02-category-edit-passphrase-2026!"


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
def test_category_patch_version_check_duplicate_and_foreign_owner_404() -> None:
    client_a, csrf_a = _register_and_auth("t02-patch-a@example.com")
    client_b, csrf_b = _register_and_auth("t02-patch-b@example.com")

    c1 = client_a.post(
        "/api/v1/categories/",
        data={"name": "Work"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()
    client_a.post(
        "/api/v1/categories/",
        data={"name": "Personal"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )

    # Missing or invalid X-Expected-Version -> 400 EXPECTED_VERSION_REQUIRED
    for bad_ver in (None, "0", "-1", "abc", "1.5"):
        extra = {"HTTP_X_EXPECTED_VERSION": bad_ver} if bad_ver is not None else {}
        resp = client_a.patch(
            f"/api/v1/categories/{c1['id']}/",
            data={"name": "Deep Work"},
            format="json",
            secure=True,
            HTTP_X_CSRFTOKEN=csrf_a,
            **HTTPS_HEADERS,
            **extra,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "EXPECTED_VERSION_REQUIRED"

    # Valid rename bumps version 1 -> 2
    renamed = client_a.patch(
        f"/api/v1/categories/{c1['id']}/",
        data={"name": "  Deep Work  "},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="1",
        **HTTPS_HEADERS,
    )
    assert renamed.status_code == 200
    assert renamed["Cache-Control"] == "no-store"
    assert renamed.json() == {
        "id": c1["id"],
        "name": "Deep Work",
        "version": "2",
    }

    # Stale version "1" -> 409 VERSION_CONFLICT with current_version "2"
    stale = client_a.patch(
        f"/api/v1/categories/{c1['id']}/",
        data={"name": "Should Fail"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="1",
        **HTTPS_HEADERS,
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "VERSION_CONFLICT"
    assert stale.json()["details"] == {"current_version": "2"}

    # Duplicate case-insensitive name against another owned category -> 400
    dup = client_a.patch(
        f"/api/v1/categories/{c1['id']}/",
        data={"name": "personal"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="2",
        **HTTPS_HEADERS,
    )
    assert dup.status_code == 400
    assert dup.json()["code"] == "VALIDATION_ERROR"

    # Case-only rename on the SAME category succeeds (version 2 -> 3)
    case_only = client_a.patch(
        f"/api/v1/categories/{c1['id']}/",
        data={"name": "deep work"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="2",
        **HTTPS_HEADERS,
    )
    assert case_only.status_code == 200
    assert case_only.json()["version"] == "3"

    # Foreign owner PATCH -> 404 RESOURCE_NOT_FOUND (indistinguishable from absent)
    foreign = client_b.patch(
        f"/api/v1/categories/{c1['id']}/",
        data={"name": "Hijack"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_b,
        HTTP_X_EXPECTED_VERSION="3",
        **HTTPS_HEADERS,
    )
    absent = client_b.patch(
        f"/api/v1/categories/{uuid4()}/",
        data={"name": "Missing"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_b,
        HTTP_X_EXPECTED_VERSION="1",
        **HTTPS_HEADERS,
    )
    assert foreign.status_code == 404
    assert absent.status_code == 404
    assert foreign.json() == absent.json()
    assert foreign.json()["code"] == "RESOURCE_NOT_FOUND"


@pytest.mark.django_db(transaction=True)
def test_category_delete_idempotency_lost_response_stale_version_and_foreign_404() -> (
    None
):
    client_a, csrf_a = _register_and_auth("t02-del-a@example.com")
    client_b, csrf_b = _register_and_auth("t02-del-b@example.com")

    cat = client_a.post(
        "/api/v1/categories/",
        data={"name": "Temporary"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    ).json()

    # Foreign owner DELETE -> 404 RESOURCE_NOT_FOUND, category untouched
    foreign_del = client_b.delete(
        f"/api/v1/categories/{cat['id']}/",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_b,
        HTTP_X_EXPECTED_VERSION="1",
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    assert foreign_del.status_code == 404
    assert foreign_del.json()["code"] == "RESOURCE_NOT_FOUND"
    assert Category.objects.filter(id=cat["id"]).exists()

    # Stale version DELETE -> 409 VERSION_CONFLICT, category untouched
    stale_del = client_a.delete(
        f"/api/v1/categories/{cat['id']}/",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="99",
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    assert stale_del.status_code == 409
    assert stale_del.json()["code"] == "VERSION_CONFLICT"
    assert Category.objects.filter(id=cat["id"]).exists()

    # Valid DELETE -> 204 No Content
    del_key = str(uuid4())
    deleted = client_a.delete(
        f"/api/v1/categories/{cat['id']}/",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="1",
        HTTP_IDEMPOTENCY_KEY=del_key,
        **HTTPS_HEADERS,
    )
    assert deleted.status_code == 204
    assert deleted["Cache-Control"] == "no-store"
    assert not Category.objects.filter(id=cat["id"]).exists()

    # Lost-response retry with SAME Idempotency-Key & version -> replays 204!
    replay = client_a.delete(
        f"/api/v1/categories/{cat['id']}/",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="1",
        HTTP_IDEMPOTENCY_KEY=del_key,
        **HTTPS_HEADERS,
    )
    assert replay.status_code == 204

    # Same Idempotency-Key with different expected version -> 409 IDEMPOTENCY_KEY_REUSED
    mismatch = client_a.delete(
        f"/api/v1/categories/{cat['id']}/",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="2",
        HTTP_IDEMPOTENCY_KEY=del_key,
        **HTTPS_HEADERS,
    )
    assert mismatch.status_code == 409
    assert mismatch.json()["code"] == "IDEMPOTENCY_KEY_REUSED"

    # New Idempotency-Key on already-deleted category -> 404 RESOURCE_NOT_FOUND
    gone = client_a.delete(
        f"/api/v1/categories/{cat['id']}/",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="1",
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    assert gone.status_code == 404
    assert gone.json()["code"] == "RESOURCE_NOT_FOUND"


@pytest.mark.django_db(transaction=True)
def test_concurrent_rename_and_delete_serializes_under_rank4_lock() -> None:
    acc = create_account(email="t02-race@example.com", password=VALID_PW)
    sess = issue_authenticated_session(email=acc.user.email, password=VALID_PW)
    created = create_owned_category(
        session_key=sess.session_key,
        idempotency_key=str(uuid4()),
        name="Race Cat",
    )
    cat_id = created.body["id"]

    barrier = threading.Barrier(2)
    results: list[str] = []
    lock = threading.Lock()

    def _do_rename() -> None:
        close_old_connections()
        try:
            barrier.wait(timeout=5)
            rename_owned_category(
                session_key=sess.session_key,
                category_id=cat_id,
                expected_version=1,
                name="Renamed Race Cat",
            )
            with lock:
                results.append("renamed")
        except Exception as exc:  # noqa: BLE001
            with lock:
                results.append(type(exc).__name__)
        finally:
            close_old_connections()

    def _do_delete() -> None:
        close_old_connections()
        try:
            barrier.wait(timeout=5)
            delete_owned_category(
                session_key=sess.session_key,
                category_id=cat_id,
                expected_version=1,
                idempotency_key=str(uuid4()),
            )
            with lock:
                results.append("deleted")
        except CategoryVersionConflictError:
            with lock:
                results.append("CategoryVersionConflictError")
        except Exception as exc:  # noqa: BLE001
            with lock:
                results.append(type(exc).__name__)
        finally:
            close_old_connections()

    t1 = threading.Thread(target=_do_rename)
    t2 = threading.Thread(target=_do_delete)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    # Exactly one wins cleanly, and the other fails with conflict or not-found.
    assert sorted(results) in (
        ["CategoryVersionConflictError", "renamed"],
        ["CategoryNotFoundError", "deleted"],
    )
