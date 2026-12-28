"""PostgreSQL API, rollback, rate-limit, and concurrency tests for A07."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import close_old_connections
from rest_framework.test import APIClient

from apps.accounts.models import AccountSecurity, AuthenticatedSession, User
from apps.accounts.sessions import (
    SessionAuthenticationError,
    change_account_password,
    issue_authenticated_session,
)


def _csrf_headers(client: APIClient) -> dict[str, str]:
    resp = client.get("/api/v1/auth/csrf/")
    assert resp.status_code == 200
    return {"HTTP_X_CSRFTOKEN": resp.json()["csrf_token"]}


def _register_and_client(
    email: str, password: str
) -> tuple[APIClient, dict[str, str], str]:
    client = APIClient(enforce_csrf_checks=True)
    headers = _csrf_headers(client)
    resp = client.post(
        "/api/v1/auth/register/",
        data={
            "email": email,
            "password": password,
            "password_confirmation": password,
        },
        format="json",
        **headers,
    )
    assert resp.status_code == 201
    rotated_headers = {"HTTP_X_CSRFTOKEN": resp.json()["csrf_token"]}
    return client, rotated_headers, resp.json()["account"]["id"]


@pytest.mark.django_db(transaction=True)
def test_change_password_requires_auth_and_csrf() -> None:
    anon = APIClient(enforce_csrf_checks=True)
    headers = _csrf_headers(anon)
    resp = anon.post(
        "/api/v1/account/change-password/",
        data={
            "current_password": "old-password-12345!",
            "new_password": "new-password-67890!",
            "password_confirmation": "new-password-67890!",
        },
        format="json",
        **headers,
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == "AUTHENTICATION_REQUIRED"

    client, _, _ = _register_and_client("csrf-cp@example.com", "old-password-12345!")
    no_csrf = client.post(
        "/api/v1/account/change-password/",
        data={
            "current_password": "old-password-12345!",
            "new_password": "new-password-67890!",
            "password_confirmation": "new-password-67890!",
        },
        format="json",
    )
    assert no_csrf.status_code == 403
    assert no_csrf.json()["code"] == "CSRF_FAILED"


@pytest.mark.django_db(transaction=True)
def test_change_password_rejects_policy_same_password_mismatch_and_unknown_fields() -> (
    None
):
    old_pw = "initial-strong-pass-123!"
    client, headers, _ = _register_and_client("policy-cp@example.com", old_pw)

    # Same password rejected
    same = client.post(
        "/api/v1/account/change-password/",
        data={
            "current_password": old_pw,
            "new_password": old_pw,
            "password_confirmation": old_pw,
        },
        format="json",
        **headers,
    )
    assert same.status_code == 400
    assert same.json()["code"] == "VALIDATION_ERROR"
    assert "new_password" in same.json()["details"]

    # Too short (<15) rejected
    short = client.post(
        "/api/v1/account/change-password/",
        data={
            "current_password": old_pw,
            "new_password": "short-pass",
            "password_confirmation": "short-pass",
        },
        format="json",
        **headers,
    )
    assert short.status_code == 400
    assert "new_password" in short.json()["details"]

    # Mismatched confirmation rejected
    mismatch = client.post(
        "/api/v1/account/change-password/",
        data={
            "current_password": old_pw,
            "new_password": "brand-new-strong-pass-1!",
            "password_confirmation": "different-strong-pass-2!",
        },
        format="json",
        **headers,
    )
    assert mismatch.status_code == 400
    assert "password_confirmation" in mismatch.json()["details"]

    # Unknown field rejected
    extra = client.post(
        "/api/v1/account/change-password/",
        data={
            "current_password": old_pw,
            "new_password": "brand-new-strong-pass-1!",
            "password_confirmation": "brand-new-strong-pass-1!",
            "is_superuser": True,
        },
        format="json",
        **headers,
    )
    assert extra.status_code == 400
    assert "is_superuser" in extra.json()["details"]


@pytest.mark.django_db(transaction=True)
def test_change_password_wrong_current_password_and_rate_limit() -> None:
    old_pw = "valid-current-pass-123!"
    client, headers, user_id = _register_and_client("rate-cp@example.com", old_pw)

    # 5 failed current-password attempts -> 400 VALIDATION_ERROR
    for _ in range(5):
        resp = client.post(
            "/api/v1/account/change-password/",
            data={
                "current_password": "wrong-current-pass-999!",
                "new_password": "valid-replacement-pass-1!",
                "password_confirmation": "valid-replacement-pass-1!",
            },
            format="json",
            **headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "VALIDATION_ERROR"
        assert "current_password" in resp.json()["details"]

    # 6th attempt hits 429 RATE_LIMIT_EXCEEDED with Retry-After
    throttled = client.post(
        "/api/v1/account/change-password/",
        data={
            "current_password": old_pw,
            "new_password": "valid-replacement-pass-1!",
            "password_confirmation": "valid-replacement-pass-1!",
        },
        format="json",
        **headers,
    )
    assert throttled.status_code == 429
    assert throttled.json()["code"] == "RATE_LIMIT_EXCEEDED"
    assert int(throttled["Retry-After"]) > 0

    # Account epoch and session remain untouched after failed attempts
    sec = AccountSecurity.objects.get(user_id=user_id)
    assert sec.auth_epoch == 1
    assert client.get("/api/v1/account/").status_code == 200


@pytest.mark.django_db(transaction=True)
def test_change_password_revokes_all_devices_and_allows_new_login(
    caplog: pytest.LogCaptureFixture,
) -> None:
    email = "two-devices-cp@example.com"
    old_pw = "  Old-Device-Pass!@#123  "
    new_pw = "  New-Device-Pass$%^456  "

    device1, headers1, user_id = _register_and_client(email, old_pw)

    # Second device logs into the same account
    device2 = APIClient(enforce_csrf_checks=True)
    headers2 = _csrf_headers(device2)
    login2 = device2.post(
        "/api/v1/auth/login/",
        data={"email": email, "password": old_pw},
        format="json",
        **headers2,
    )
    assert login2.status_code == 200
    assert AuthenticatedSession.objects.filter(user_id=user_id).count() == 2

    with caplog.at_level(logging.DEBUG):
        change_resp = device1.post(
            "/api/v1/account/change-password/",
            data={
                "current_password": old_pw,
                "new_password": new_pw,
                "password_confirmation": new_pw,
            },
            format="json",
            **headers1,
        )

    assert change_resp.status_code == 204
    assert change_resp["Cache-Control"] == "no-store"
    assert change_resp.content == b""
    assert change_resp.cookies[settings.SESSION_COOKIE_NAME].value == ""

    # Epoch incremented and ALL sessions deleted across both tables
    sec = AccountSecurity.objects.get(user_id=user_id)
    assert sec.auth_epoch == 2
    assert AuthenticatedSession.objects.filter(user_id=user_id).count() == 0
    assert Session.objects.count() == 0

    # Both devices immediately rejected
    assert device1.get("/api/v1/account/").status_code == 403
    assert device2.get("/api/v1/account/").status_code == 403

    # Old password rejected on login, new password succeeds
    fresh = APIClient(enforce_csrf_checks=True)
    fresh_headers = _csrf_headers(fresh)
    old_login = fresh.post(
        "/api/v1/auth/login/",
        data={"email": email, "password": old_pw},
        format="json",
        **fresh_headers,
    )
    assert old_login.status_code == 403
    assert old_login.json()["code"] == "INVALID_CREDENTIALS"

    new_login = fresh.post(
        "/api/v1/auth/login/",
        data={"email": email, "password": new_pw},
        format="json",
        **fresh_headers,
    )
    assert new_login.status_code == 200
    assert new_login.json()["account"]["email"] == email

    # Raw passwords never appear in logs
    log_text = caplog.text
    assert old_pw not in log_text
    assert new_pw not in log_text


@pytest.mark.django_db(transaction=True)
def test_change_password_rollback_preserves_password_epoch_and_sessions() -> None:
    email = "rollback-cp@example.com"
    old_pw = "rollback-original-pass-1!"
    new_pw = "rollback-attempted-pass-2!"

    device1, _, user_id = _register_and_client(email, old_pw)
    session_key_1 = device1.cookies[settings.SESSION_COOKIE_NAME].value
    issued_2 = issue_authenticated_session(email=email, password=old_pw)

    user_before = User.objects.get(id=user_id)
    hash_before = user_before.password

    def _boom() -> None:
        raise RuntimeError("Simulated commit failure")

    with pytest.raises(RuntimeError, match="Simulated commit failure"):
        change_account_password(
            session_key=session_key_1,
            current_password=old_pw,
            new_password=new_pw,
            before_commit_hook=_boom,
        )

    user_after = User.objects.get(id=user_id)
    sec_after = AccountSecurity.objects.get(user_id=user_id)
    assert user_after.password == hash_before
    assert sec_after.auth_epoch == 1
    assert AuthenticatedSession.objects.filter(user_id=user_id).count() == 2
    assert (
        Session.objects.filter(
            session_key__in=[session_key_1, issued_2.session_key]
        ).count()
        == 2
    )
    assert device1.get("/api/v1/account/").status_code == 200


@pytest.mark.django_db(transaction=True)
def test_concurrent_password_changes_allow_exactly_one_winner() -> None:
    email = "race-cp@example.com"
    old_pw = "concurrent-initial-pass-1!"
    pw_a = "concurrent-winner-pass-AAA!"
    pw_b = "concurrent-winner-pass-BBB!"

    device1, _, user_id = _register_and_client(email, old_pw)
    session_key_1 = device1.cookies[settings.SESSION_COOKIE_NAME].value
    issued_2 = issue_authenticated_session(email=email, password=old_pw)
    session_key_2 = issued_2.session_key

    barrier = threading.Barrier(2)
    results: list[tuple[str, str]] = []
    lock = threading.Lock()

    def _worker(tag: str, skey: str, target_pw: str) -> None:
        close_old_connections()
        try:
            barrier.wait(timeout=5)
            change_account_password(
                session_key=skey,
                current_password=old_pw,
                new_password=target_pw,
            )
            with lock:
                results.append((tag, "ok"))
        except SessionAuthenticationError:
            with lock:
                results.append((tag, "revoked"))
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_worker, "A", session_key_1, pw_a)
        f2 = pool.submit(_worker, "B", session_key_2, pw_b)
        f1.result()
        f2.result()

    outcomes = [status for _, status in results]
    assert sorted(outcomes) == ["ok", "revoked"]

    sec = AccountSecurity.objects.get(user_id=user_id)
    assert sec.auth_epoch == 2
    assert AuthenticatedSession.objects.filter(user_id=user_id).count() == 0

    winner_tag = next(tag for tag, status in results if status == "ok")
    winning_pw = pw_a if winner_tag == "A" else pw_b
    losing_pw = pw_b if winner_tag == "A" else pw_a

    # Only the winning password authenticates
    winner_session = issue_authenticated_session(email=email, password=winning_pw)
    assert str(winner_session.user_id) == user_id
    with pytest.raises(SessionAuthenticationError):
        issue_authenticated_session(email=email, password=losing_pw)
