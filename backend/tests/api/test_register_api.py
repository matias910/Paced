"""End-to-end DRF & PostgreSQL tests for Phase 06.2 A04 Registration (Issue #170)."""

from __future__ import annotations

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.conf import settings
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.db import close_old_connections
from django.test import Client, override_settings
from rest_framework.test import APIClient

from apps.accounts.models import AccountSecurity, AuthenticatedSession, User
from apps.accounts.services import create_account, verify_account_password
from apps.accounts.sessions import (
    SessionAuthenticationError,
    issue_authenticated_session,
    validate_session,
)

VALID_PASSWORD = "  P@ss w0rd! #€—🚀  "


def _bootstrap_csrf(client: APIClient) -> str:
    boot = client.get("/api/v1/auth/csrf/", secure=True)
    assert boot.status_code == 200
    return str(boot.json()["csrf_token"])


@pytest.mark.django_db(transaction=True)
def test_register_success_auto_authenticates_rotates_csrf_and_sets_secure_cookie() -> (
    None
):
    client = APIClient(enforce_csrf_checks=True)
    old_csrf = _bootstrap_csrf(client)
    old_csrf_cookie = client.cookies[settings.CSRF_COOKIE_NAME].value

    resp = client.post(
        "/api/v1/auth/register/",
        data={
            "email": "  Matias+Test@Example.COM ",
            "password": VALID_PASSWORD,
            "password_confirmation": VALID_PASSWORD,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=old_csrf,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/auth",
        REMOTE_ADDR="203.0.113.5",
    )

    assert resp.status_code == 201
    assert resp["Cache-Control"] == "no-store"
    body = resp.json()
    assert set(body.keys()) == {"account", "csrf_token"}
    assert set(body["account"].keys()) == {"id", "email"}
    assert body["account"]["email"] == "matias+test@example.com"
    parsed_id = uuid.UUID(body["account"]["id"])
    assert parsed_id.version == 4
    new_csrf = body["csrf_token"]
    assert isinstance(new_csrf, str) and len(new_csrf) >= 32

    # Session cookie set with approved attributes; CSRF cookie rotated.
    session_cookie = resp.cookies[settings.SESSION_COOKIE_NAME]
    assert session_cookie["secure"] is True
    assert session_cookie["httponly"] is True
    assert session_cookie["samesite"] == "Lax"
    assert session_cookie["path"] == "/"
    assert session_cookie["domain"] == ""
    new_session_key = session_cookie.value

    new_csrf_cookie = resp.cookies[settings.CSRF_COOKIE_NAME].value
    assert new_csrf_cookie != old_csrf_cookie

    # No password, hash, epoch, or session key leaked in JSON response.
    raw_body = resp.content.decode()
    assert VALID_PASSWORD not in raw_body
    assert new_session_key not in raw_body
    assert "argon2" not in raw_body

    # Persisted User + AccountSecurity + AuthenticatedSession + verbatim password.
    user = User.objects.get(id=parsed_id)
    assert user.email == "matias+test@example.com"
    assert verify_account_password(user=user, raw_password=VALID_PASSWORD) is True
    assert verify_account_password(user=user, raw_password=VALID_PASSWORD.strip()) is (
        False
    )
    assert AccountSecurity.objects.get(user=user).auth_epoch == 1
    auth_ctx = validate_session(session_key=new_session_key)
    assert auth_ctx.user_id == user.id
    assert auth_ctx.auth_epoch == 1

    # Old masked CSRF token with new CSRF cookie MUST fail!
    stale_csrf = client.post(
        "/api/v1/auth/register/",
        data={
            "email": "second@example.com",
            "password": VALID_PASSWORD,
            "password_confirmation": VALID_PASSWORD,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=old_csrf,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/auth",
        REMOTE_ADDR="203.0.113.6",
    )
    assert stale_csrf.status_code == 403
    assert stale_csrf["Cache-Control"] == "no-store"
    assert stale_csrf.json()["code"] == "CSRF_FAILED"


@pytest.mark.django_db(transaction=True)
def test_register_replaces_prior_browser_session_without_revoking_siblings() -> None:
    # 1. Anonymous prior session replaced cleanly.
    anon_store = SessionStore()
    anon_store["pre_auth"] = "landing"
    anon_store.create()
    anon_key = anon_store.session_key
    assert anon_key is not None

    client = APIClient(enforce_csrf_checks=True)
    csrf = _bootstrap_csrf(client)
    client.cookies[settings.SESSION_COOKIE_NAME] = anon_key

    r1 = client.post(
        "/api/v1/auth/register/",
        data={
            "email": "fresh1@example.com",
            "password": VALID_PASSWORD,
            "password_confirmation": VALID_PASSWORD,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/",
        REMOTE_ADDR="203.0.113.11",
    )
    assert r1.status_code == 201
    assert not Session.objects.filter(session_key=anon_key).exists()

    # 2. Previously authenticated User A (Device 1 + sibling Device 2) registers User B:
    #    Device 1 is invalidated, Device 2 stays live!
    create_account(email="user-a@example.com", password=VALID_PASSWORD)
    dev1 = issue_authenticated_session(
        email="user-a@example.com", password=VALID_PASSWORD
    )
    dev2 = issue_authenticated_session(
        email="user-a@example.com", password=VALID_PASSWORD
    )

    c2 = APIClient(enforce_csrf_checks=True)
    csrf2 = _bootstrap_csrf(c2)
    c2.cookies[settings.SESSION_COOKIE_NAME] = dev1.session_key

    # Failed registration (duplicate email) preserves Device 1!
    dup = c2.post(
        "/api/v1/auth/register/",
        data={
            "email": "USER-A@example.com",
            "password": VALID_PASSWORD,
            "password_confirmation": VALID_PASSWORD,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf2,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/",
        REMOTE_ADDR="203.0.113.12",
    )
    assert dup.status_code == 400
    assert dup["Cache-Control"] == "no-store"
    assert dup.json()["code"] == "REGISTRATION_REJECTED"
    assert settings.SESSION_COOKIE_NAME not in dup.cookies
    assert (
        validate_session(session_key=dev1.session_key).session_key == dev1.session_key
    )

    # Successful registration of User B replaces Device 1 while keeping Device 2 alive!
    r2 = c2.post(
        "/api/v1/auth/register/",
        data={
            "email": "user-b@example.com",
            "password": VALID_PASSWORD,
            "password_confirmation": VALID_PASSWORD,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf2,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/",
        REMOTE_ADDR="203.0.113.13",
    )
    assert r2.status_code == 201
    with pytest.raises(SessionAuthenticationError):
        validate_session(session_key=dev1.session_key)
    assert (
        validate_session(session_key=dev2.session_key).session_key == dev2.session_key
    )

    # 3. Stale/invalid session cookie still allows registration.
    c3 = APIClient(enforce_csrf_checks=True)
    csrf3 = _bootstrap_csrf(c3)
    c3.cookies[settings.SESSION_COOKIE_NAME] = "nonexistent-stale-cookie-key"
    r3 = c3.post(
        "/api/v1/auth/register/",
        data={
            "email": "user-c@example.com",
            "password": VALID_PASSWORD,
            "password_confirmation": VALID_PASSWORD,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf3,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/",
        REMOTE_ADDR="203.0.113.14",
    )
    assert r3.status_code == 201


@pytest.mark.django_db
def test_register_validation_csrf_hostile_origin_and_oversized_body() -> None:
    client = APIClient(enforce_csrf_checks=True)
    csrf = _bootstrap_csrf(client)

    invalid_payloads = [
        {
            "email": "bad-email",
            "password": VALID_PASSWORD,
            "password_confirmation": VALID_PASSWORD,
        },
        {
            "email": "a@example.com",
            "password": "short",
            "password_confirmation": "short",
        },
        {
            "email": "a@example.com",
            "password": "x" * 129,
            "password_confirmation": "x" * 129,
        },
        {
            "email": "a@example.com",
            "password": VALID_PASSWORD,
            "password_confirmation": "mismatch-password-123",
        },
        {
            "email": "a@example.com",
            "password": "valid-pw-\x00-123456",
            "password_confirmation": "valid-pw-\x00-123456",
        },
        {
            "email": 123,
            "password": VALID_PASSWORD,
            "password_confirmation": VALID_PASSWORD,
        },
        {"email": "a@example.com", "password": VALID_PASSWORD},
        {
            "email": "a@example.com",
            "password": VALID_PASSWORD,
            "password_confirmation": VALID_PASSWORD,
            "is_superuser": True,
        },
        {
            "email": "a@example.com",
            "password": VALID_PASSWORD,
            "password_confirmation": VALID_PASSWORD,
            "unknown_field": "x",
        },
    ]
    for payload in invalid_payloads:
        resp = client.post(
            "/api/v1/auth/register/",
            data=payload,
            format="json",
            secure=True,
            HTTP_X_CSRFTOKEN=csrf,
            HTTP_ORIGIN="https://testserver",
            HTTP_REFERER="https://testserver/",
            REMOTE_ADDR="203.0.113.20",
        )
        assert resp.status_code == 400
        assert resp["Cache-Control"] == "no-store"
        assert resp.json()["code"] == "VALIDATION_ERROR"
        assert VALID_PASSWORD not in resp.content.decode()

    # Oversized body (> 4096 bytes) rejected before hashing.
    huge = client.post(
        "/api/v1/auth/register/",
        data=json.dumps(
            {
                "email": "a@example.com",
                "password": VALID_PASSWORD,
                "password_confirmation": VALID_PASSWORD,
                "pad": "x" * 5000,
            }
        ),
        content_type="application/json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/",
        REMOTE_ADDR="203.0.113.20",
    )
    assert huge.status_code == 400
    assert huge["Cache-Control"] == "no-store"
    assert huge.json()["code"] == "VALIDATION_ERROR"

    # Missing CSRF and hostile Origin rejected with 403 CSRF_FAILED.
    django_client = Client(enforce_csrf_checks=True)
    dj_csrf = django_client.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    no_csrf = django_client.post(
        "/api/v1/auth/register/",
        data=json.dumps(
            {
                "email": "nocsrf@example.com",
                "password": VALID_PASSWORD,
                "password_confirmation": VALID_PASSWORD,
            }
        ),
        content_type="application/json",
        secure=True,
        REMOTE_ADDR="203.0.113.21",
    )
    assert no_csrf.status_code == 403
    assert no_csrf["Cache-Control"] == "no-store"
    assert no_csrf.json()["code"] == "CSRF_FAILED"

    hostile = django_client.post(
        "/api/v1/auth/register/",
        data=json.dumps(
            {
                "email": "hostile@example.com",
                "password": VALID_PASSWORD,
                "password_confirmation": VALID_PASSWORD,
            }
        ),
        content_type="application/json",
        secure=True,
        HTTP_X_CSRFTOKEN=dj_csrf,
        HTTP_ORIGIN="https://evil.example",
        REMOTE_ADDR="203.0.113.22",
    )
    assert hostile.status_code == 403
    assert hostile["Cache-Control"] == "no-store"
    assert hostile.json()["code"] == "CSRF_FAILED"

    assert User.objects.count() == 0
    assert AccountSecurity.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_register_rate_limit_before_hashing_and_rollback_on_session_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Missing rate-limit key fails closed with 503 DATA_UNAVAILABLE.
    client = APIClient(enforce_csrf_checks=True)
    csrf = _bootstrap_csrf(client)
    with override_settings(PACED_RATE_LIMIT_KEY=""):
        unavail = client.post(
            "/api/v1/auth/register/",
            data={
                "email": "nokey@example.com",
                "password": VALID_PASSWORD,
                "password_confirmation": VALID_PASSWORD,
            },
            format="json",
            secure=True,
            HTTP_X_CSRFTOKEN=csrf,
            HTTP_ORIGIN="https://testserver",
            HTTP_REFERER="https://testserver/",
            REMOTE_ADDR="203.0.113.30",
        )
    assert unavail.status_code == 503
    assert unavail["Cache-Control"] == "no-store"
    assert unavail.json()["code"] == "DATA_UNAVAILABLE"

    # 2. Rate limit 3/hour email enforced BEFORE Argon2id hashing!
    hash_calls = 0
    orig_set_password = User.set_password

    def _spy_set_password(self: User, raw_password: str | None) -> None:
        nonlocal hash_calls
        hash_calls += 1
        orig_set_password(self, raw_password)

    monkeypatch.setattr(User, "set_password", _spy_set_password)

    for idx in range(3):
        c = APIClient(enforce_csrf_checks=True)
        tok = _bootstrap_csrf(c)
        r = c.post(
            "/api/v1/auth/register/",
            data={
                "email": "ratelimited@example.com",
                "password": VALID_PASSWORD,
                "password_confirmation": VALID_PASSWORD,
            },
            format="json",
            secure=True,
            HTTP_X_CSRFTOKEN=tok,
            HTTP_ORIGIN="https://testserver",
            HTTP_REFERER="https://testserver/",
            REMOTE_ADDR=f"203.0.113.{31 + idx}",
        )
        assert r.status_code == (201 if idx == 0 else 400)

    calls_before_429 = hash_calls
    c4 = APIClient(enforce_csrf_checks=True)
    tok4 = _bootstrap_csrf(c4)
    limited = c4.post(
        "/api/v1/auth/register/",
        data={
            "email": "RATELIMITED@example.com",
            "password": VALID_PASSWORD,
            "password_confirmation": VALID_PASSWORD,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=tok4,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/",
        REMOTE_ADDR="203.0.113.39",
    )
    assert limited.status_code == 429
    assert limited["Cache-Control"] == "no-store"
    assert limited.json()["code"] == "RATE_LIMIT_EXCEEDED"
    assert int(limited["Retry-After"]) >= 1
    assert hash_calls == calls_before_429

    # 3. Injected failure after User + native Session insert rolls back EVERYTHING
    #    and preserves any prior browser session!
    existing = create_account(email="keep-me@example.com", password=VALID_PASSWORD)
    prior = issue_authenticated_session(
        email="keep-me@example.com", password=VALID_PASSWORD
    )

    def _boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("Injected session metadata failure")

    monkeypatch.setattr(AuthenticatedSession.objects, "create", _boom)

    c_fail = APIClient(enforce_csrf_checks=True)
    tok_fail = _bootstrap_csrf(c_fail)
    c_fail.cookies[settings.SESSION_COOKIE_NAME] = prior.session_key

    with pytest.raises(RuntimeError, match="Injected session metadata failure"):
        c_fail.post(
            "/api/v1/auth/register/",
            data={
                "email": "rollback-reg@example.com",
                "password": VALID_PASSWORD,
                "password_confirmation": VALID_PASSWORD,
            },
            format="json",
            secure=True,
            HTTP_X_CSRFTOKEN=tok_fail,
            HTTP_ORIGIN="https://testserver",
            HTTP_REFERER="https://testserver/",
            REMOTE_ADDR="203.0.113.40",
        )

    assert not User.objects.filter(email="rollback-reg@example.com").exists()
    assert validate_session(session_key=prior.session_key).user_id == existing.user.id


@pytest.mark.django_db(transaction=True)
def test_concurrent_normalized_duplicate_registrations_create_exactly_one_account() -> (
    None
):
    barrier = threading.Barrier(2)
    statuses: list[int] = []
    codes: list[str] = []
    lock = threading.Lock()

    def _worker(email_variant: str, remote_ip: str) -> None:
        try:
            c = APIClient(enforce_csrf_checks=True)
            tok = _bootstrap_csrf(c)
            barrier.wait(timeout=5.0)
            resp = c.post(
                "/api/v1/auth/register/",
                data={
                    "email": email_variant,
                    "password": VALID_PASSWORD,
                    "password_confirmation": VALID_PASSWORD,
                },
                format="json",
                secure=True,
                HTTP_X_CSRFTOKEN=tok,
                HTTP_ORIGIN="https://testserver",
                HTTP_REFERER="https://testserver/",
                REMOTE_ADDR=remote_ip,
            )
            with lock:
                statuses.append(resp.status_code)
                if resp.status_code != 201:
                    codes.append(resp.json()["code"])
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_worker, "  RaceDup@Example.COM ", "203.0.113.51")
        f2 = pool.submit(_worker, "racedup@example.com", "203.0.113.52")
        f1.result(timeout=10.0)
        f2.result(timeout=10.0)

    assert sorted(statuses) == [201, 400]
    assert codes == ["REGISTRATION_REJECTED"]
    assert User.objects.filter(email="racedup@example.com").count() == 1
    assert AccountSecurity.objects.count() == 1
    assert AuthenticatedSession.objects.count() == 1
    assert Session.objects.count() == 1
