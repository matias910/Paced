"""Phase 06.2 A10 — Auth vertical-slice acceptance test (Issue #181).

Verifies all 11 auth/account operations end-to-end against real PostgreSQL 18.3,
real Django 5.2 sessions/CSRF (`APIClient(enforce_csrf_checks=True)`), real
Argon2id hashing, and real AES-256-GCM recovery outbox encryption.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.sessions.models import Session
from django.urls import get_resolver
from rest_framework.test import APIClient

from apps.accounts.models import (
    AccountSecurity,
    AuthenticatedSession,
    AuthRateBucket,
    RecoveryChallenge,
    RecoveryMailOutbox,
    ResetGrant,
    User,
)
from apps.accounts.recovery_crypto import decrypt_outbox_payload

PW_INITIAL = "a10-initial-passphrase-2026!"
PW_CHANGED = "a10-changed-passphrase-2026!"
PW_RECOVERED = "a10-recovered-passphrase-2026!"
OTHER_PW = "a10-bystander-passphrase-2026!"

EXPECTED_AUTH_ACCOUNT_PATHS = {
    "/api/v1/auth/csrf/",
    "/api/v1/auth/register/",
    "/api/v1/auth/login/",
    "/api/v1/auth/logout/",
    "/api/v1/auth/recovery/request/",
    "/api/v1/auth/recovery/verify/",
    "/api/v1/auth/recovery/reset/",
    "/api/v1/auth/recovery/cancel/",
    "/api/v1/account/",
    "/api/v1/account/change-password/",
    "/api/v1/account/delete/",
}


def _extract_six_digit_code(outbox_row: RecoveryMailOutbox) -> str:
    payload = decrypt_outbox_payload(
        challenge_id=outbox_row.challenge_id,
        expires_at=outbox_row.expires_at,
        key_id=outbox_row.key_id,
        encrypted_payload=bytes(outbox_row.encrypted_payload),
    )
    code = payload.code
    assert isinstance(code, str) and len(code) == 6 and code.isdigit()
    return code


def test_a10_all_eleven_operations_mounted_and_df01_security_baseline() -> None:
    """Reconcile all 11 auth/account routes and DF-01 security settings."""
    resolver = get_resolver()
    mounted: set[str] = set()
    for pattern in resolver.url_patterns:
        if hasattr(pattern, "url_patterns"):
            prefix = "/" + str(pattern.pattern).lstrip("/")
            for child in pattern.url_patterns:
                mounted.add(prefix + str(child.pattern).lstrip("/"))

    assert EXPECTED_AUTH_ACCOUNT_PATHS.issubset(mounted)
    assert len(EXPECTED_AUTH_ACCOUNT_PATHS) == 11

    # DF-01: Argon2id primary, host-only Secure/HttpOnly/Lax cookies, no-store.
    assert settings.PASSWORD_HASHERS == [
        "django.contrib.auth.hashers.Argon2PasswordHasher"
    ]
    assert settings.SESSION_COOKIE_NAME == "__Host-paced_session"
    assert settings.SESSION_COOKIE_SECURE is True
    assert settings.SESSION_COOKIE_HTTPONLY is True
    assert settings.SESSION_COOKIE_SAMESITE == "Lax"
    assert settings.SESSION_COOKIE_DOMAIN is None
    assert settings.CSRF_COOKIE_NAME == "__Host-paced_csrf"
    assert settings.CSRF_COOKIE_SECURE is True
    assert settings.CSRF_COOKIE_HTTPONLY is True
    assert settings.CSRF_COOKIE_SAMESITE == "Lax"
    assert settings.CSRF_COOKIE_DOMAIN is None
    assert "apps.core.common.api.middleware.ApiNoStoreMiddleware" in settings.MIDDLEWARE

    # DF-01: Production apps/ must never import verification-only crypto/fixtures.
    apps_dir = Path(settings.BASE_DIR) / "apps"
    for py_file in apps_dir.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        assert not re.search(
            r"^\s*(?:from|import)\s+verification\b", content, flags=re.MULTILINE
        ), f"Production module {py_file} must not import verification prototypes"


@pytest.mark.django_db(transaction=True)
def test_a10_complete_eleven_operation_account_lifecycle() -> None:
    """Exercise all 11 auth/account endpoints end-to-end with real CSRF & PG."""
    email = "a10-lifecycle@example.com"
    bystander_email = "a10-bystander@example.com"

    # Create an unrelated bystander account to verify strict owner isolation.
    https_headers = {
        "HTTP_ORIGIN": "https://testserver",
        "HTTP_REFERER": "https://testserver/auth",
    }
    bystander_client = APIClient(enforce_csrf_checks=True)
    b_csrf = bystander_client.get("/api/v1/auth/csrf/", secure=True).json()[
        "csrf_token"
    ]
    b_reg = bystander_client.post(
        "/api/v1/auth/register/",
        data={
            "email": bystander_email,
            "password": OTHER_PW,
            "password_confirmation": OTHER_PW,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=b_csrf,
        **https_headers,
    )
    assert b_reg.status_code == 201
    bystander_id = b_reg.json()["account"]["id"]

    # 1. GET /api/v1/auth/csrf/
    client = APIClient(enforce_csrf_checks=True)
    csrf_resp = client.get("/api/v1/auth/csrf/", secure=True)
    assert csrf_resp.status_code == 200
    assert csrf_resp["Cache-Control"] == "no-store"
    csrf_token = csrf_resp.json()["csrf_token"]

    # 2. POST /api/v1/auth/register/
    reg_resp = client.post(
        "/api/v1/auth/register/",
        data={
            "email": f"  {email.upper()}  ",
            "password": PW_INITIAL,
            "password_confirmation": PW_INITIAL,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        **https_headers,
    )
    assert reg_resp.status_code == 201
    assert reg_resp["Cache-Control"] == "no-store"
    reg_data = reg_resp.json()
    assert reg_data["account"]["email"] == email
    user_id = reg_data["account"]["id"]
    csrf_token = reg_data["csrf_token"]

    # 3. GET /api/v1/account/
    acc_resp = client.get("/api/v1/account/", secure=True)
    assert acc_resp.status_code == 200
    assert acc_resp["Cache-Control"] == "no-store"
    assert acc_resp.json() == {"id": user_id, "email": email}

    # 4. POST /api/v1/auth/logout/
    logout_resp = client.post(
        "/api/v1/auth/logout/",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        **https_headers,
    )
    assert logout_resp.status_code == 204
    assert logout_resp["Cache-Control"] == "no-store"

    post_logout_acc = client.get("/api/v1/account/", secure=True)
    assert post_logout_acc.status_code == 403
    assert post_logout_acc["Cache-Control"] == "no-store"
    assert post_logout_acc.json()["code"] == "AUTHENTICATION_REQUIRED"

    # 5. POST /api/v1/auth/login/ (on two independent devices)
    csrf_token = client.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    login_resp = client.post(
        "/api/v1/auth/login/",
        data={"email": email, "password": PW_INITIAL},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        **https_headers,
    )
    assert login_resp.status_code == 200
    assert login_resp["Cache-Control"] == "no-store"
    csrf_token = login_resp.json()["csrf_token"]

    device_b = APIClient(enforce_csrf_checks=True)
    b_csrf_token = device_b.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    login_b = device_b.post(
        "/api/v1/auth/login/",
        data={"email": email, "password": PW_INITIAL},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=b_csrf_token,
        **https_headers,
    )
    assert login_b.status_code == 200

    # 6. POST /api/v1/account/change-password/ revokes both devices
    cp_resp = client.post(
        "/api/v1/account/change-password/",
        data={
            "current_password": PW_INITIAL,
            "new_password": PW_CHANGED,
            "password_confirmation": PW_CHANGED,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        **https_headers,
    )
    assert cp_resp.status_code == 204
    assert cp_resp["Cache-Control"] == "no-store"

    assert client.get("/api/v1/account/", secure=True).status_code == 403
    assert device_b.get("/api/v1/account/", secure=True).status_code == 403

    # 7 & 8 & 10. Recovery request -> verify -> cancel invalidates grant
    csrf_token = client.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    rec_req_1 = client.post(
        "/api/v1/auth/recovery/request/",
        data={"email": email},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        **https_headers,
    )
    assert rec_req_1.status_code == 202
    assert rec_req_1["Cache-Control"] == "no-store"
    challenge_1_id = rec_req_1.json()["challenge_id"]
    outbox_1 = RecoveryMailOutbox.objects.get(challenge_id=challenge_1_id)
    code_1 = _extract_six_digit_code(outbox_1)

    rec_ver_1 = client.post(
        "/api/v1/auth/recovery/verify/",
        data={"challenge_id": challenge_1_id, "code": code_1},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        **https_headers,
    )
    assert rec_ver_1.status_code == 200
    assert rec_ver_1["Cache-Control"] == "no-store"
    grant_1 = rec_ver_1.json()["reset_grant"]

    # SA-25: Reset grant MUST NOT authenticate private endpoints.
    grant_on_account = client.get(
        "/api/v1/account/",
        secure=True,
        HTTP_X_RESET_GRANT=grant_1,
    )
    assert grant_on_account.status_code == 403
    assert grant_on_account.json()["code"] == "AUTHENTICATION_REQUIRED"

    # Cancel challenge_1 -> grant_1 becomes invalid.
    cancel_resp = client.post(
        "/api/v1/auth/recovery/cancel/",
        data={"challenge_id": challenge_1_id},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        **https_headers,
    )
    assert cancel_resp.status_code == 204
    assert cancel_resp["Cache-Control"] == "no-store"

    canceled_reset = client.post(
        "/api/v1/auth/recovery/reset/",
        data={
            "new_password": PW_RECOVERED,
            "password_confirmation": PW_RECOVERED,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        HTTP_X_RESET_GRANT=grant_1,
        **https_headers,
    )
    assert canceled_reset.status_code == 403
    assert canceled_reset.json()["code"] == "RESET_GRANT_INVALID"

    # 9. Full recovery request -> verify -> reset (bypassing 60s cooldown via DB update)
    from datetime import timedelta

    from django.utils import timezone

    now = timezone.now()
    RecoveryChallenge.objects.filter(id=challenge_1_id).update(
        issued_at=now - timedelta(seconds=70),
        resend_after=now - timedelta(seconds=5),
    )
    rec_req_2 = client.post(
        "/api/v1/auth/recovery/request/",
        data={"email": email},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        **https_headers,
    )
    assert rec_req_2.status_code == 202
    challenge_2_id = rec_req_2.json()["challenge_id"]
    outbox_2 = RecoveryMailOutbox.objects.get(challenge_id=challenge_2_id)
    code_2 = _extract_six_digit_code(outbox_2)

    rec_ver_2 = client.post(
        "/api/v1/auth/recovery/verify/",
        data={"challenge_id": challenge_2_id, "code": code_2},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        **https_headers,
    )
    assert rec_ver_2.status_code == 200
    grant_2 = rec_ver_2.json()["reset_grant"]

    reset_resp = client.post(
        "/api/v1/auth/recovery/reset/",
        data={
            "new_password": PW_RECOVERED,
            "password_confirmation": PW_RECOVERED,
        },
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        HTTP_X_RESET_GRANT=grant_2,
        **https_headers,
    )
    assert reset_resp.status_code == 204
    assert reset_resp["Cache-Control"] == "no-store"

    # Log in with recovered password.
    csrf_token = client.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    relogin = client.post(
        "/api/v1/auth/login/",
        data={"email": email, "password": PW_RECOVERED},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        **https_headers,
    )
    assert relogin.status_code == 200
    csrf_token = relogin.json()["csrf_token"]

    # 11. POST /api/v1/account/delete/
    del_resp = client.post(
        "/api/v1/account/delete/",
        data={"current_password": PW_RECOVERED, "confirm_irreversible": True},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        **https_headers,
    )
    assert del_resp.status_code == 204
    assert del_resp["Cache-Control"] == "no-store"

    # Verify complete hard deletion of owned rows and zero impact on bystander.
    assert not User.objects.filter(id=user_id).exists()
    assert not AccountSecurity.objects.filter(user_id=user_id).exists()
    assert not AuthenticatedSession.objects.filter(user_id=user_id).exists()
    assert not RecoveryChallenge.objects.filter(user_id=user_id).exists()
    assert not ResetGrant.objects.filter(user_id=user_id).exists()
    assert not RecoveryMailOutbox.objects.filter(
        challenge_id__in=[challenge_1_id, challenge_2_id]
    ).exists()
    assert not AuthRateBucket.objects.filter(user_id=user_id).exists()

    # Bystander session and account remain completely intact.
    assert User.objects.filter(id=bystander_id).exists()
    assert Session.objects.count() >= 1
    b_check = bystander_client.get("/api/v1/account/", secure=True)
    assert b_check.status_code == 200
    assert b_check.json() == {"id": bystander_id, "email": bystander_email}
