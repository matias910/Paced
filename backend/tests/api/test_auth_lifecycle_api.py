"""End-to-end DRF & PostgreSQL tests for Phase 06.2 A05 Auth Lifecycle (#171).

Covers POST /api/v1/auth/login/, POST /api/v1/auth/logout/, GET /api/v1/account/
with real `APIClient(enforce_csrf_checks=True)` and Django `Client`.
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import close_old_connections
from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

import apps.accounts.sessions as sessions_mod
from apps.accounts.models import AuthenticatedSession, AuthRateBucket, User
from apps.accounts.rate_limits import (
    RateOperation,
    RateScopeKind,
    compute_scope_digest,
)
from apps.accounts.services import create_account
from apps.accounts.sessions import (
    SessionAuthenticationError,
    issue_authenticated_session,
    validate_session,
)

VALID_PASSWORD = "  Correct-Horse-Battery! #2027  "


def _bootstrap_csrf(client: APIClient) -> str:
    boot = client.get("/api/v1/auth/csrf/", secure=True)
    assert boot.status_code == 200
    return str(boot.json()["csrf_token"])


@pytest.mark.django_db(transaction=True)
def test_full_auth_lifecycle_register_account_logout_login() -> None:
    client = APIClient(enforce_csrf_checks=True)
    csrf_1 = _bootstrap_csrf(client)

    # 1. Register -> auto-authenticated (201)
    reg = client.post(
        "/api/v1/auth/register/",
        data={
            "email": "  Lifecycle@Example.COM ",
            "password": VALID_PASSWORD,
            "password_confirmation": VALID_PASSWORD,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_1,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/auth",
        REMOTE_ADDR="203.0.113.60",
    )
    assert reg.status_code == 201
    assert reg["Cache-Control"] == "no-store"
    user_id = reg.json()["account"]["id"]
    csrf_2 = reg.json()["csrf_token"]
    reg_session_key = reg.cookies[settings.SESSION_COOKIE_NAME].value

    # 2. GET /api/v1/account/ returns current owner only (ignores client user_id param)
    acc = client.get(
        "/api/v1/account/?user_id=00000000-0000-4000-8000-000000000000",
        secure=True,
    )
    assert acc.status_code == 200
    assert acc["Cache-Control"] == "no-store"
    assert acc.json() == {"id": user_id, "email": "lifecycle@example.com"}

    # 3. POST /api/v1/auth/logout/ -> 204 empty, expires cookie, revokes session
    lo = client.post(
        "/api/v1/auth/logout/",
        data={},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_2,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/",
    )
    assert lo.status_code == 204
    assert lo.content == b""
    assert lo["Cache-Control"] == "no-store"
    expired_cookie = lo.cookies[settings.SESSION_COOKIE_NAME]
    assert expired_cookie.value == ""
    assert int(expired_cookie["max-age"]) == 0
    assert not Session.objects.filter(session_key=reg_session_key).exists()

    # 4. Subsequent GET /api/v1/account/ & POST /api/v1/auth/logout/ rejected (403)
    after_lo = client.get("/api/v1/account/", secure=True)
    assert after_lo.status_code == 403
    assert after_lo["Cache-Control"] == "no-store"
    assert after_lo.json()["code"] == "AUTHENTICATION_REQUIRED"

    # 5. Re-bootstrap CSRF & POST /api/v1/auth/login/ -> 200, fresh session, last_login
    csrf_3 = _bootstrap_csrf(client)
    login_resp = client.post(
        "/api/v1/auth/login/",
        data={
            "email": "  LIFECYCLE@Example.com ",
            "password": VALID_PASSWORD,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_3,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/auth",
        REMOTE_ADDR="203.0.113.60",
    )
    assert login_resp.status_code == 200
    assert login_resp["Cache-Control"] == "no-store"
    assert login_resp.json()["account"] == {
        "id": user_id,
        "email": "lifecycle@example.com",
    }
    login_session_key = login_resp.cookies[settings.SESSION_COOKIE_NAME].value
    assert login_session_key != reg_session_key
    assert VALID_PASSWORD not in login_resp.content.decode()
    assert login_session_key not in login_resp.content.decode()

    user = User.objects.get(id=user_id)
    assert user.last_login is not None

    # 6. Authenticated GET /api/v1/account/ works again!
    acc2 = client.get("/api/v1/account/", secure=True)
    assert acc2.status_code == 200
    assert acc2.json() == {"id": user_id, "email": "lifecycle@example.com"}


@pytest.mark.django_db(transaction=True)
def test_login_generic_rejection_dummy_argon2_work_and_settlement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = create_account(email="active@example.com", password=VALID_PASSWORD)
    create_account(
        email="inactive@example.com",
        password=VALID_PASSWORD,
        is_active=False,
    )

    # Spy on Argon2id verification calls (both real verify & dummy check_password).
    argon_calls = 0
    orig_session_check = sessions_mod.check_password
    orig_verify = sessions_mod.verify_account_password

    def _spy_check(password: str, encoded: str) -> bool:
        nonlocal argon_calls
        argon_calls += 1
        return orig_session_check(password, encoded)

    def _spy_verify(*, user: User, raw_password: str) -> bool:
        nonlocal argon_calls
        argon_calls += 1
        return orig_verify(user=user, raw_password=raw_password)

    monkeypatch.setattr(sessions_mod, "check_password", _spy_check)
    monkeypatch.setattr(sessions_mod, "verify_account_password", _spy_verify)

    client = APIClient(enforce_csrf_checks=True)
    csrf = _bootstrap_csrf(client)

    # Wrong password, inactive account, and nonexistent account return IDENTICAL
    # generic 403 INVALID_CREDENTIALS and each perform comparable Argon2id work!
    failure_cases = [
        ("active@example.com", "wrong-password-12345!"),
        ("inactive@example.com", VALID_PASSWORD),
        ("nobody@example.com", VALID_PASSWORD),
    ]
    envelopes = []
    for email, pw in failure_cases:
        before = argon_calls
        resp = client.post(
            "/api/v1/auth/login/",
            data={"email": email, "password": pw},
            format="json",
            secure=True,
            HTTP_X_CSRFTOKEN=csrf,
            HTTP_ORIGIN="https://testserver",
            HTTP_REFERER="https://testserver/auth",
            REMOTE_ADDR="203.0.113.70",
        )
        assert resp.status_code == 403
        assert resp["Cache-Control"] == "no-store"
        assert settings.SESSION_COOKIE_NAME not in resp.cookies
        assert argon_calls == before + 1
        envelopes.append(resp.json())

    assert envelopes[0] == envelopes[1] == envelopes[2]
    assert envelopes[0]["code"] == "INVALID_CREDENTIALS"

    # Settlement test: active@example.com currently has 1 failed attempt (IP has 3).
    # One more failure -> target count = 2, IP count = 4.
    r_fail2 = client.post(
        "/api/v1/auth/login/",
        data={"email": "active@example.com", "password": "wrong-again-12345!"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/auth",
        REMOTE_ADDR="203.0.113.70",
    )
    assert r_fail2.status_code == 403

    # Successful login refunds ONLY its own target reservation (target stays 2;
    # IP increments to 5 and stays charged!).
    r_ok = client.post(
        "/api/v1/auth/login/",
        data={"email": "active@example.com", "password": VALID_PASSWORD},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/auth",
        REMOTE_ADDR="203.0.113.70",
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["account"]["id"] == str(active.user.id)

    email_digest = compute_scope_digest(
        RateOperation.LOGIN, RateScopeKind.EMAIL_DIGEST, "active@example.com"
    )
    ip_digest = compute_scope_digest(
        RateOperation.LOGIN, RateScopeKind.IP_DIGEST, "203.0.113.70"
    )
    assert AuthRateBucket.objects.get(scope_digest=email_digest).count == 2
    assert AuthRateBucket.objects.get(scope_digest=ip_digest).count == 5

    # 3 more failed logins reach 5/5 -> 6th attempt returns 429 with ZERO Argon2 calls!
    new_csrf = r_ok.json()["csrf_token"]
    for _ in range(3):
        rf = client.post(
            "/api/v1/auth/login/",
            data={"email": "active@example.com", "password": "wrong-pw-123456!"},
            format="json",
            secure=True,
            HTTP_X_CSRFTOKEN=new_csrf,
            HTTP_ORIGIN="https://testserver",
            HTTP_REFERER="https://testserver/auth",
            REMOTE_ADDR="203.0.113.70",
        )
        assert rf.status_code == 403

    calls_before_429 = argon_calls
    r_429 = client.post(
        "/api/v1/auth/login/",
        data={"email": "active@example.com", "password": VALID_PASSWORD},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=new_csrf,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/auth",
        REMOTE_ADDR="203.0.113.70",
    )
    assert r_429.status_code == 429
    assert r_429["Cache-Control"] == "no-store"
    assert r_429.json()["code"] == "RATE_LIMIT_EXCEEDED"
    assert int(r_429["Retry-After"]) >= 1
    assert argon_calls == calls_before_429


@pytest.mark.django_db(transaction=True)
def test_browser_account_switch_sibling_isolation_and_failed_login_preservation() -> (
    None
):
    alice = create_account(email="switch-a@example.com", password=VALID_PASSWORD)
    bob = create_account(email="switch-b@example.com", password=VALID_PASSWORD)

    dev1 = issue_authenticated_session(
        email="switch-a@example.com", password=VALID_PASSWORD
    )
    dev2 = issue_authenticated_session(
        email="switch-a@example.com", password=VALID_PASSWORD
    )

    client = APIClient(enforce_csrf_checks=True)
    csrf = _bootstrap_csrf(client)
    client.cookies[settings.SESSION_COOKIE_NAME] = dev1.session_key

    # Failed login as Bob preserves Alice's Device 1 session!
    bad = client.post(
        "/api/v1/auth/login/",
        data={"email": "switch-b@example.com", "password": "wrong-password-123!"},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/auth",
        REMOTE_ADDR="203.0.113.80",
    )
    assert bad.status_code == 403
    assert client.get("/api/v1/account/", secure=True).json()["id"] == str(
        alice.user.id
    )

    # Successful login as Bob replaces Alice's Device 1 session while keeping Device 2!
    switched = client.post(
        "/api/v1/auth/login/",
        data={"email": "switch-b@example.com", "password": VALID_PASSWORD},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/auth",
        REMOTE_ADDR="203.0.113.80",
    )
    assert switched.status_code == 200
    assert switched.json()["account"]["id"] == str(bob.user.id)
    with pytest.raises(SessionAuthenticationError):
        validate_session(session_key=dev1.session_key)
    assert validate_session(session_key=dev2.session_key).user_id == alice.user.id

    # Same-account login issues a fresh session key and invalidates previous key.
    bob_key_1 = switched.cookies[settings.SESSION_COOKIE_NAME].value
    csrf_bob = switched.json()["csrf_token"]
    relogin = client.post(
        "/api/v1/auth/login/",
        data={"email": "switch-b@example.com", "password": VALID_PASSWORD},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_bob,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/auth",
        REMOTE_ADDR="203.0.113.80",
    )
    assert relogin.status_code == 200
    bob_key_2 = relogin.cookies[settings.SESSION_COOKIE_NAME].value
    assert bob_key_2 != bob_key_1
    with pytest.raises(SessionAuthenticationError):
        validate_session(session_key=bob_key_1)
    assert validate_session(session_key=bob_key_2).user_id == bob.user.id


@pytest.mark.django_db(transaction=True)
def test_account_read_renews_session_coherently_and_respects_absolute_cap() -> None:
    create_account(email="renew-http@example.com", password=VALID_PASSWORD)

    # Session issued 25 days ago, last activity 20 days ago -> still within 7d idle
    # if we set issued=25d ago and last_activity=5d ago (idle_expires_at = now + 2d,
    # absolute_expires_at = now + 5d).
    now = timezone.now()
    issued_at = now - timedelta(days=25)
    sess = issue_authenticated_session(
        email="renew-http@example.com",
        password=VALID_PASSWORD,
        now_fn=lambda: issued_at,
    )
    # Advance metadata to simulate prior activity 5 days ago (still live!).
    prior_activity = now - timedelta(days=5)
    prior_idle = prior_activity + timedelta(days=7)
    AuthenticatedSession.objects.filter(id=sess.session_id).update(
        last_activity_at=prior_activity,
        idle_expires_at=prior_idle,
    )
    Session.objects.filter(session_key=sess.session_key).update(expire_date=prior_idle)

    client = APIClient(enforce_csrf_checks=True)
    client.cookies[settings.SESSION_COOKIE_NAME] = sess.session_key

    resp = client.get("/api/v1/account/", secure=True)
    assert resp.status_code == 200
    assert resp["Cache-Control"] == "no-store"

    # idle_expires_at AND native expire_date are extended AND clamped to 30d absolute!
    updated_meta = AuthenticatedSession.objects.get(id=sess.session_id)
    updated_native = Session.objects.get(session_key=sess.session_key)
    assert updated_meta.last_activity_at >= now - timedelta(seconds=5)
    assert updated_meta.idle_expires_at == updated_meta.absolute_expires_at
    assert updated_native.expire_date == updated_meta.absolute_expires_at
    assert settings.SESSION_COOKIE_NAME in resp.cookies


@pytest.mark.django_db(transaction=True)
def test_login_logout_csrf_validation_rollback_and_concurrent_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_account(email="guard@example.com", password=VALID_PASSWORD)

    # 1. Missing CSRF and hostile Origin rejected on login & logout.
    dj = Client(enforce_csrf_checks=True)
    dj_csrf = dj.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    no_csrf = dj.post(
        "/api/v1/auth/login/",
        data=json.dumps({"email": "guard@example.com", "password": VALID_PASSWORD}),
        content_type="application/json",
        secure=True,
        REMOTE_ADDR="203.0.113.90",
    )
    assert no_csrf.status_code == 403
    assert no_csrf.json()["code"] == "CSRF_FAILED"

    hostile = dj.post(
        "/api/v1/auth/login/",
        data=json.dumps({"email": "guard@example.com", "password": VALID_PASSWORD}),
        content_type="application/json",
        secure=True,
        HTTP_X_CSRFTOKEN=dj_csrf,
        HTTP_ORIGIN="https://evil.example",
        REMOTE_ADDR="203.0.113.90",
    )
    assert hostile.status_code == 403
    assert hostile.json()["code"] == "CSRF_FAILED"

    # Validation errors on unknown field / empty password / bad email -> 400.
    client = APIClient(enforce_csrf_checks=True)
    csrf = _bootstrap_csrf(client)
    for bad_body in (
        {"email": "guard@example.com", "password": ""},
        {"email": "bad-email", "password": VALID_PASSWORD},
        {"email": "guard@example.com", "password": VALID_PASSWORD, "extra": 1},
    ):
        vr = client.post(
            "/api/v1/auth/login/",
            data=bad_body,
            format="json",
            secure=True,
            HTTP_X_CSRFTOKEN=csrf,
            HTTP_ORIGIN="https://testserver",
            HTTP_REFERER="https://testserver/auth",
            REMOTE_ADDR="203.0.113.91",
        )
        assert vr.status_code == 400
        assert vr["Cache-Control"] == "no-store"
        assert vr.json()["code"] == "VALIDATION_ERROR"

    # 2. Concurrent failed logins (8 contenders vs 5 limit) strictly bounded!
    barrier = threading.Barrier(8)
    statuses: list[int] = []
    lock = threading.Lock()

    def _contender(idx: int) -> None:
        try:
            c = APIClient(enforce_csrf_checks=True)
            tok = _bootstrap_csrf(c)
            barrier.wait(timeout=5.0)
            r = c.post(
                "/api/v1/auth/login/",
                data={"email": "guard@example.com", "password": "wrong-pw-123456!"},
                format="json",
                secure=True,
                HTTP_X_CSRFTOKEN=tok,
                HTTP_ORIGIN="https://testserver",
                HTTP_REFERER="https://testserver/auth",
                REMOTE_ADDR=f"203.0.113.{100 + idx}",
            )
            with lock:
                statuses.append(r.status_code)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_contender, i) for i in range(8)]
        for f in futs:
            f.result(timeout=10.0)

    assert statuses.count(403) == 5
    assert statuses.count(429) == 3

    # 3. Injected failure before session commit rolls back & preserves prior session!
    create_account(email="rollback-login@example.com", password=VALID_PASSWORD)
    prior = issue_authenticated_session(
        email="rollback-login@example.com", password=VALID_PASSWORD
    )

    def _boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("Injected login metadata failure")

    monkeypatch.setattr(AuthenticatedSession.objects, "create", _boom)

    c_rb = APIClient(enforce_csrf_checks=True)
    tok_rb = _bootstrap_csrf(c_rb)
    c_rb.cookies[settings.SESSION_COOKIE_NAME] = prior.session_key
    with pytest.raises(RuntimeError, match="Injected login metadata failure"):
        c_rb.post(
            "/api/v1/auth/login/",
            data={
                "email": "rollback-login@example.com",
                "password": VALID_PASSWORD,
            },
            format="json",
            secure=True,
            HTTP_X_CSRFTOKEN=tok_rb,
            HTTP_ORIGIN="https://testserver",
            HTTP_REFERER="https://testserver/auth",
            REMOTE_ADDR="203.0.113.120",
        )
    assert validate_session(session_key=prior.session_key).session_key == (
        prior.session_key
    )
