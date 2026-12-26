"""API security foundation tests for Phase 06.2 A03a (Issue #165).

Uses real `APIClient(enforce_csrf_checks=True)` and Django
`Client(enforce_csrf_checks=True)` with test-only probe routes (never adding
dummy production routes or relying on `force_authenticate`).
"""

from __future__ import annotations

import importlib
from datetime import timedelta
from typing import Any

import pytest
from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.test import Client, override_settings
from django.urls import include, path
from django.utils import timezone
from rest_framework import exceptions as drf_exceptions
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.test import APIClient
from rest_framework.views import APIView

from apps.accounts.services import create_account
from apps.accounts.sessions import (
    AUTH_EPOCH_SESSION_KEY,
    issue_authenticated_session,
    logout_current_session,
    revoke_all_user_sessions,
)
from apps.core.common.api.csrf import EnforcePublicCsrfMixin
from apps.core.common.api.errors import ForbiddenAPIError

VALID_PASSWORD = "correct-horse-battery-staple!"

# ---------------------------------------------------------------------------
# Test-only probe views & URLConf (never mounted in config.urls)
# ---------------------------------------------------------------------------

_PROBE_SIDE_EFFECTS: list[str] = []


class _PublicUnsafeProbeView(EnforcePublicCsrfMixin, APIView):
    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]

    def post(self, request: Any) -> Response:
        _PROBE_SIDE_EFFECTS.append("public_post")
        return Response({"accepted": True}, status=200)


class _ProtectedProbeView(APIView):
    def get(self, request: Any) -> Response:
        return Response({"user_id": str(request.user.id)}, status=200)

    def post(self, request: Any) -> Response:
        _PROBE_SIDE_EFFECTS.append("protected_post")
        return Response({"mutated": True, "user_id": str(request.user.id)}, status=200)


class _ForbiddenProbeView(APIView):
    def get(self, request: Any) -> Response:
        raise ForbiddenAPIError("Action not permitted.")


class _ValidationErrorProbeView(APIView):
    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]

    def get(self, request: Any) -> Response:
        raise drf_exceptions.ValidationError({"email": ["Enter a valid email."]})


urlpatterns = [
    path("api/v1/", include("apps.accounts.api.urls")),
    path("api/v1/_test/public-unsafe/", _PublicUnsafeProbeView.as_view()),
    path("api/v1/_test/protected/", _ProtectedProbeView.as_view()),
    path("api/v1/_test/forbidden/", _ForbiddenProbeView.as_view()),
    path("api/v1/_test/validation/", _ValidationErrorProbeView.as_view()),
]


@pytest.fixture(autouse=True)
def _reset_probe_side_effects():
    _PROBE_SIDE_EFFECTS.clear()
    yield
    _PROBE_SIDE_EFFECTS.clear()


@pytest.mark.django_db
def test_csrf_bootstrap_endpoint_cookie_flags_no_store_and_no_session() -> None:
    client = APIClient(enforce_csrf_checks=True)
    response = client.get("/api/v1/auth/csrf/", secure=True)

    assert response.status_code == 200
    assert response["Cache-Control"] == "no-store"
    payload = response.json()
    assert set(payload.keys()) == {"csrf_token"}
    assert isinstance(payload["csrf_token"], str)
    assert len(payload["csrf_token"]) >= 32

    # CSRF cookie uses approved __Host- name and security flags.
    assert settings.CSRF_COOKIE_NAME == "__Host-paced_csrf"
    assert settings.SESSION_COOKIE_NAME == "__Host-paced_session"
    csrf_cookie = response.cookies[settings.CSRF_COOKIE_NAME]
    assert csrf_cookie["secure"] is True
    assert csrf_cookie["httponly"] is True
    assert csrf_cookie["samesite"] == "Lax"
    assert csrf_cookie["path"] == "/"
    assert csrf_cookie["domain"] == ""

    # Anonymous bootstrap MUST NOT create a session or emit a session cookie.
    assert settings.SESSION_COOKIE_NAME not in response.cookies
    assert Session.objects.count() == 0


def test_development_settings_explicit_loopback_http_cookie_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PACED_SECRET_KEY", "local-dev-only-secret-key")
    monkeypatch.setenv("PACED_DB_HOST", "127.0.0.1")
    monkeypatch.setenv("PACED_DB_PORT", "55432")
    monkeypatch.setenv("PACED_DB_NAME", "paced_dev")
    monkeypatch.setenv("PACED_DB_USER", "paced_local")
    monkeypatch.setenv("PACED_DB_PASSWORD", "paced-local-only")

    monkeypatch.delenv("PACED_DEV_SECURE_COOKIES", raising=False)
    dev_mod = importlib.reload(importlib.import_module("config.settings.development"))
    assert dev_mod.SESSION_COOKIE_NAME == "paced_dev_session"
    assert dev_mod.SESSION_COOKIE_SECURE is False
    assert dev_mod.CSRF_COOKIE_NAME == "paced_dev_csrf"
    assert dev_mod.CSRF_COOKIE_SECURE is False
    assert dev_mod.SESSION_COOKIE_HTTPONLY is True
    assert dev_mod.CSRF_COOKIE_HTTPONLY is True
    assert dev_mod.SESSION_COOKIE_SAMESITE == "Lax"
    assert dev_mod.CSRF_COOKIE_SAMESITE == "Lax"

    monkeypatch.setenv("PACED_DEV_SECURE_COOKIES", "1")
    dev_secure = importlib.reload(dev_mod)
    assert dev_secure.SESSION_COOKIE_NAME == "__Host-paced_session"
    assert dev_secure.SESSION_COOKIE_SECURE is True
    assert dev_secure.CSRF_COOKIE_NAME == "__Host-paced_csrf"
    assert dev_secure.CSRF_COOKIE_SECURE is True


@pytest.mark.django_db
@override_settings(ROOT_URLCONF=__name__)
def test_anonymous_unsafe_csrf_enforcement_and_hostile_origin_referer() -> None:
    client = APIClient(enforce_csrf_checks=True)
    bootstrap = client.get("/api/v1/auth/csrf/", secure=True)
    assert bootstrap.status_code == 200
    assert bootstrap.json()["csrf_token"]

    # 1. Missing CSRF token rejected with 403 CSRF_FAILED + no-store + no side effects.
    missing = client.post(
        "/api/v1/_test/public-unsafe/",
        data={},
        format="json",
        secure=True,
    )
    assert missing.status_code == 403
    assert missing["Cache-Control"] == "no-store"
    assert missing.json()["code"] == "CSRF_FAILED"
    assert _PROBE_SIDE_EFFECTS == []

    # 2. Wrong CSRF token rejected.
    wrong = client.post(
        "/api/v1/_test/public-unsafe/",
        data={},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN="invalid-csrf-token-value",
    )
    assert wrong.status_code == 403
    assert wrong["Cache-Control"] == "no-store"
    assert wrong.json()["code"] == "CSRF_FAILED"
    assert "invalid-csrf-token-value" not in wrong.content.decode()
    assert _PROBE_SIDE_EFFECTS == []

    # 3. Hostile Origin rejected even with valid CSRF token (Django Client full stack).
    django_client = Client(enforce_csrf_checks=True)
    dj_boot = django_client.get("/api/v1/auth/csrf/", secure=True)
    dj_token = dj_boot.json()["csrf_token"]

    hostile_origin = django_client.post(
        "/api/v1/_test/public-unsafe/",
        data="{}",
        content_type="application/json",
        secure=True,
        HTTP_X_CSRFTOKEN=dj_token,
        HTTP_ORIGIN="https://evil.example",
    )
    assert hostile_origin.status_code == 403
    assert hostile_origin["Cache-Control"] == "no-store"
    assert hostile_origin.json()["code"] == "CSRF_FAILED"
    assert _PROBE_SIDE_EFFECTS == []

    # 4. Hostile HTTPS Referer rejected even with valid CSRF token.
    hostile_referer = django_client.post(
        "/api/v1/_test/public-unsafe/",
        data="{}",
        content_type="application/json",
        secure=True,
        HTTP_X_CSRFTOKEN=dj_token,
        HTTP_REFERER="https://evil.example/attack",
    )
    assert hostile_referer.status_code == 403
    assert hostile_referer["Cache-Control"] == "no-store"
    assert hostile_referer.json()["code"] == "CSRF_FAILED"
    assert _PROBE_SIDE_EFFECTS == []

    # 5. Valid same-origin HTTPS request with masked token accepted!
    accepted = django_client.post(
        "/api/v1/_test/public-unsafe/",
        data="{}",
        content_type="application/json",
        secure=True,
        HTTP_X_CSRFTOKEN=dj_token,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/auth",
    )
    assert accepted.status_code == 200
    assert accepted["Cache-Control"] == "no-store"
    assert accepted.json() == {"accepted": True}
    assert _PROBE_SIDE_EFFECTS == ["public_post"]


@pytest.mark.django_db
@override_settings(ROOT_URLCONF=__name__)
def test_protected_routes_enforce_a02_session_authority_csrf_and_error_codes() -> None:
    created = create_account(email="api-auth@example.com", password=VALID_PASSWORD)

    # 1. Missing session cookie -> 403 AUTHENTICATION_REQUIRED (never 401!).
    anon_client = APIClient(enforce_csrf_checks=True)
    no_auth = anon_client.get("/api/v1/_test/protected/", secure=True)
    assert no_auth.status_code == 403
    assert no_auth["Cache-Control"] == "no-store"
    assert no_auth.json()["code"] == "AUTHENTICATION_REQUIRED"

    # 2. Framework-only orphan django_session (no authenticated_sessions mapping)
    #    MUST be rejected with 403 AUTHENTICATION_REQUIRED.
    orphan = SessionStore()
    orphan[SESSION_KEY] = str(created.user.id)
    orphan[BACKEND_SESSION_KEY] = "django.contrib.auth.backends.ModelBackend"
    orphan[HASH_SESSION_KEY] = created.user.get_session_auth_hash()
    orphan[AUTH_EPOCH_SESSION_KEY] = 1
    orphan.set_expiry(timezone.now() + timedelta(days=7))
    orphan.create()
    assert orphan.session_key is not None

    orphan_client = APIClient(enforce_csrf_checks=True)
    orphan_client.cookies[settings.SESSION_COOKIE_NAME] = orphan.session_key
    orphan_resp = orphan_client.get("/api/v1/_test/protected/", secure=True)
    assert orphan_resp.status_code == 403
    assert orphan_resp["Cache-Control"] == "no-store"
    assert orphan_resp.json()["code"] == "AUTHENTICATION_REQUIRED"
    assert orphan.session_key not in orphan_resp.content.decode()

    # 3. Expired session rejected with 403 AUTHENTICATION_REQUIRED.
    expired = issue_authenticated_session(
        email="api-auth@example.com",
        password=VALID_PASSWORD,
        now_fn=lambda: timezone.now() - timedelta(days=8),
    )
    exp_client = APIClient(enforce_csrf_checks=True)
    exp_client.cookies[settings.SESSION_COOKIE_NAME] = expired.session_key
    exp_resp = exp_client.get("/api/v1/_test/protected/", secure=True)
    assert exp_resp.status_code == 403
    assert exp_resp["Cache-Control"] == "no-store"
    assert exp_resp.json()["code"] == "AUTHENTICATION_REQUIRED"

    # 4. Valid A02 session accepted on GET, requires CSRF on POST, distinguishes
    #    403 FORBIDDEN from 403 AUTHENTICATION_REQUIRED and 403 CSRF_FAILED.
    live = issue_authenticated_session(
        email="api-auth@example.com",
        password=VALID_PASSWORD,
    )
    auth_client = APIClient(enforce_csrf_checks=True)
    boot = auth_client.get("/api/v1/auth/csrf/", secure=True)
    csrf_token = boot.json()["csrf_token"]
    auth_client.cookies[settings.SESSION_COOKIE_NAME] = live.session_key

    ok_get = auth_client.get("/api/v1/_test/protected/", secure=True)
    assert ok_get.status_code == 200
    assert ok_get["Cache-Control"] == "no-store"
    assert ok_get.json() == {"user_id": str(created.user.id)}

    # Authenticated unsafe POST without CSRF -> 403 CSRF_FAILED, no side effects.
    bad_post = auth_client.post(
        "/api/v1/_test/protected/",
        data={},
        format="json",
        secure=True,
    )
    assert bad_post.status_code == 403
    assert bad_post["Cache-Control"] == "no-store"
    assert bad_post.json()["code"] == "CSRF_FAILED"
    assert _PROBE_SIDE_EFFECTS == []

    # Authenticated unsafe POST with valid CSRF + same-origin HTTPS Referer -> 200 OK.
    ok_post = auth_client.post(
        "/api/v1/_test/protected/",
        data={},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/",
    )
    assert ok_post.status_code == 200
    assert ok_post["Cache-Control"] == "no-store"
    assert ok_post.json() == {"mutated": True, "user_id": str(created.user.id)}
    assert _PROBE_SIDE_EFFECTS == ["protected_post"]

    # Ordinary forbidden -> 403 FORBIDDEN (distinct code).
    forb = auth_client.get("/api/v1/_test/forbidden/", secure=True)
    assert forb.status_code == 403
    assert forb["Cache-Control"] == "no-store"
    assert forb.json()["code"] == "FORBIDDEN"

    # Validation error -> 400 VALIDATION_ERROR + structured details + no-store.
    val_err = auth_client.get("/api/v1/_test/validation/", secure=True)
    assert val_err.status_code == 400
    assert val_err["Cache-Control"] == "no-store"
    assert val_err.json() == {
        "code": "VALIDATION_ERROR",
        "message": "The request contains invalid input.",
        "details": {"email": ["Enter a valid email."]},
    }

    # 5. Logged-out and account-wide revoked sessions immediately rejected.
    logout_current_session(session_key=live.session_key)
    after_logout = auth_client.get("/api/v1/_test/protected/", secure=True)
    assert after_logout.status_code == 403
    assert after_logout["Cache-Control"] == "no-store"
    assert after_logout.json()["code"] == "AUTHENTICATION_REQUIRED"

    live_2 = issue_authenticated_session(
        email="api-auth@example.com",
        password=VALID_PASSWORD,
    )
    auth_client.cookies[settings.SESSION_COOKIE_NAME] = live_2.session_key
    revoke_all_user_sessions(user_id=created.user.id)
    after_revoke = auth_client.get("/api/v1/_test/protected/", secure=True)
    assert after_revoke.status_code == 403
    assert after_revoke["Cache-Control"] == "no-store"
    assert after_revoke.json()["code"] == "AUTHENTICATION_REQUIRED"
