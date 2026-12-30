"""Real PostgreSQL + DRF CSRF tests for Categories list/create API (T01 #182)."""

from __future__ import annotations

from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from apps.categories.models import Category
from apps.core.models import IdempotencyLedger

HTTPS_HEADERS = {
    "HTTP_ORIGIN": "https://testserver",
    "HTTP_REFERER": "https://testserver/tasks",
}
VALID_PW = "t01-categories-passphrase-2026!"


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
def test_categories_auth_csrf_and_idempotency_key_requirements() -> None:
    anon = APIClient(enforce_csrf_checks=True)
    assert anon.get("/api/v1/categories/", secure=True).status_code == 403
    assert (
        anon.get("/api/v1/categories/", secure=True).json()["code"]
        == "AUTHENTICATION_REQUIRED"
    )

    client, csrf, _ = _register_and_auth("cat-guards@example.com")

    # Missing CSRF -> 403 CSRF_FAILED
    no_csrf = client.post(
        "/api/v1/categories/",
        data={"name": "Work"},
        format="json",
        secure=True,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    assert no_csrf.status_code == 403
    assert no_csrf.json()["code"] == "CSRF_FAILED"

    # Missing / blank / oversized Idempotency-Key -> 400 IDEMPOTENCY_KEY_REQUIRED
    for bad_key in (None, "   ", "x" * 129):
        extra = {"HTTP_IDEMPOTENCY_KEY": bad_key} if bad_key is not None else {}
        resp = client.post(
            "/api/v1/categories/",
            data={"name": "Work"},
            format="json",
            secure=True,
            HTTP_X_CSRFTOKEN=csrf,
            **HTTPS_HEADERS,
            **extra,
        )
        assert resp.status_code == 400
        assert resp["Cache-Control"] == "no-store"
        assert resp.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"


@pytest.mark.django_db(transaction=True)
def test_categories_create_list_ordering_normalization_uniqueness_and_isolation() -> (
    None
):
    client_a, csrf_a, user_a_id = _register_and_auth("cat-owner-a@example.com")
    client_b, csrf_b, user_b_id = _register_and_auth("cat-owner-b@example.com")

    # Initial list is empty with exact wire contract.
    empty = client_a.get("/api/v1/categories/", secure=True)
    assert empty.status_code == 200
    assert empty["Cache-Control"] == "no-store"
    assert empty.json() == {"results": []}

    # Validation failures: blank, >50 chars, reserved "Uncategorized", unknown field.
    for payload in (
        {"name": "   "},
        {"name": "a" * 51},
        {"name": "  Uncategorized  "},
        {"name": "Work", "color": "#fff"},
        {},
    ):
        bad = client_a.post(
            "/api/v1/categories/",
            data=payload,
            format="json",
            secure=True,
            HTTP_X_CSRFTOKEN=csrf_a,
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            **HTTPS_HEADERS,
        )
        assert bad.status_code == 400
        assert bad.json()["code"] == "VALIDATION_ERROR"

    # Create categories with leading/trailing spaces -> trimmed and version "1".
    idem_key = str(uuid4())
    created_z = client_a.post(
        "/api/v1/categories/",
        data={"name": "  Zebra  "},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=idem_key,
        **HTTPS_HEADERS,
    )
    assert created_z.status_code == 201
    assert created_z["Cache-Control"] == "no-store"
    z_body = created_z.json()
    assert set(z_body.keys()) == {"id", "name", "version"}
    assert z_body["name"] == "Zebra"
    assert z_body["version"] == "1"

    # Exact retry replays 201 with identical ID and creates no duplicate row.
    replay = client_a.post(
        "/api/v1/categories/",
        data={"name": "Zebra"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=idem_key,
        **HTTPS_HEADERS,
    )
    assert replay.status_code == 201
    assert replay.json() == z_body

    # Same key with different payload -> 409 IDEMPOTENCY_KEY_REUSED.
    mismatch = client_a.post(
        "/api/v1/categories/",
        data={"name": "Other"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=idem_key,
        **HTTPS_HEADERS,
    )
    assert mismatch.status_code == 409
    assert mismatch.json()["code"] == "IDEMPOTENCY_KEY_REUSED"

    # Case-insensitive duplicate rejected for same owner (does not burn new key).
    dup_key = str(uuid4())
    dup = client_a.post(
        "/api/v1/categories/",
        data={"name": "zebra"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=dup_key,
        **HTTPS_HEADERS,
    )
    assert dup.status_code == 400
    assert dup.json()["code"] == "VALIDATION_ERROR"
    assert "name" in dup.json()["details"]

    # Create additional categories to verify deterministic case-insensitive ordering.
    for name in ("beta", "Alpha"):
        resp = client_a.post(
            "/api/v1/categories/",
            data={"name": name},
            format="json",
            secure=True,
            HTTP_X_CSRFTOKEN=csrf_a,
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            **HTTPS_HEADERS,
        )
        assert resp.status_code == 201

    list_a = client_a.get("/api/v1/categories/", secure=True).json()["results"]
    assert [c["name"] for c in list_a] == ["Alpha", "beta", "Zebra"]

    # Owner B can create "Zebra" independently and never sees Owner A's categories.
    b_create = client_b.post(
        "/api/v1/categories/",
        data={"name": "Zebra"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_b,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        **HTTPS_HEADERS,
    )
    assert b_create.status_code == 201
    list_b = client_b.get("/api/v1/categories/", secure=True).json()["results"]
    assert [c["name"] for c in list_b] == ["Zebra"]
    assert list_b[0]["id"] != z_body["id"]

    # Database-level CHECK constraints enforce trimmed, reserved, and version>=1.
    for bad_kwargs in (
        {"user_id": user_a_id, "name": " Untrimmed", "version": 1},
        {"user_id": user_a_id, "name": "Uncategorized", "version": 1},
        {"user_id": user_a_id, "name": "ZeroVer", "version": 0},
    ):
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                Category.objects.create(**bad_kwargs)

    # Deleting Owner A atomically removes Owner A's categories & idempotency rows
    # while preserving Owner B's rows.
    del_a = client_a.post(
        "/api/v1/account/delete/",
        data={"current_password": VALID_PW, "confirm_irreversible": True},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_a,
        **HTTPS_HEADERS,
    )
    assert del_a.status_code == 204
    assert Category.objects.filter(user_id=user_a_id).count() == 0
    assert IdempotencyLedger.objects.filter(user_id=user_a_id).count() == 0
    assert Category.objects.filter(user_id=user_b_id).count() == 1
    assert IdempotencyLedger.objects.filter(user_id=user_b_id).count() == 1
