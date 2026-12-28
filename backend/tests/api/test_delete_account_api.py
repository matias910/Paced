"""PostgreSQL API, rollback, isolation, and concurrency tests for A09 deletion."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import close_old_connections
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
from apps.accounts.recovery import (
    claim_pending_outbox_item,
    request_recovery_challenge,
    verify_recovery_challenge,
)
from apps.accounts.sessions import (
    SessionAuthenticationError,
    change_account_password,
    delete_account_permanently,
    issue_authenticated_session,
)


def _csrf_headers(client: APIClient) -> dict[str, str]:
    resp = client.get("/api/v1/auth/csrf/")
    assert resp.status_code == 200
    return {"HTTP_X_CSRFTOKEN": resp.json()["csrf_token"]}


def _register_client(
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
    return (
        client,
        {"HTTP_X_CSRFTOKEN": resp.json()["csrf_token"]},
        resp.json()["account"]["id"],
    )


@pytest.mark.django_db(transaction=True)
def test_delete_account_requires_auth_csrf_confirm_and_rate_limits_wrong_password() -> (
    None
):
    anon = APIClient(enforce_csrf_checks=True)
    ah = _csrf_headers(anon)
    assert (
        anon.post(
            "/api/v1/account/delete/",
            data={
                "current_password": "some-password-123!",
                "confirm_irreversible": True,
            },
            format="json",
            **ah,
        ).status_code
        == 403
    )

    pw = "delete-auth-pass-123!"
    client, headers, user_id = _register_client("del-auth@example.com", pw)

    # Missing CSRF -> 403 CSRF_FAILED
    no_csrf = client.post(
        "/api/v1/account/delete/",
        data={"current_password": pw, "confirm_irreversible": True},
        format="json",
    )
    assert no_csrf.status_code == 403
    assert no_csrf.json()["code"] == "CSRF_FAILED"

    # confirm_irreversible must be strictly True
    for bad_confirm in (False, "true", 1, None):
        bad = client.post(
            "/api/v1/account/delete/",
            data={"current_password": pw, "confirm_irreversible": bad_confirm},
            format="json",
            **headers,
        )
        assert bad.status_code == 400
        assert "confirm_irreversible" in bad.json()["details"]

    # 5 wrong passwords -> 400, 6th -> 429 RATE_LIMIT_EXCEEDED
    for _ in range(5):
        wrong = client.post(
            "/api/v1/account/delete/",
            data={
                "current_password": "wrong-delete-pass-999!",
                "confirm_irreversible": True,
            },
            format="json",
            **headers,
        )
        assert wrong.status_code == 400
        assert "current_password" in wrong.json()["details"]

    throttled = client.post(
        "/api/v1/account/delete/",
        data={"current_password": pw, "confirm_irreversible": True},
        format="json",
        **headers,
    )
    assert throttled.status_code == 429
    assert throttled.json()["code"] == "RATE_LIMIT_EXCEEDED"
    assert int(throttled["Retry-After"]) > 0
    assert User.objects.filter(id=user_id).exists()


@pytest.mark.django_db(transaction=True)
def test_delete_account_removes_all_owned_rows_and_preserves_other_owners() -> None:
    email_a = "owner-a-del@example.com"
    pw_a = "  Owner-A-Delete!@#123  "
    email_b = "owner-b-keep@example.com"
    pw_b = "  Owner-B-Keep$%^456  "

    device_a1, headers_a1, user_a_id = _register_client(email_a, pw_a)
    device_a2 = APIClient(enforce_csrf_checks=True)
    ha2 = _csrf_headers(device_a2)
    assert (
        device_a2.post(
            "/api/v1/auth/login/",
            data={"email": email_a, "password": pw_a},
            format="json",
            **ha2,
        ).status_code
        == 200
    )

    device_b, _, user_b_id = _register_client(email_b, pw_b)

    # Populate recovery challenge, outbox, and reset grant for User A + challenge for B
    rec_a = request_recovery_challenge(email=email_a)
    claimed_a = claim_pending_outbox_item()
    assert claimed_a is not None
    verify_recovery_challenge(
        challenge_id=rec_a.challenge_id, code=claimed_a.payload.code
    )
    request_recovery_challenge(email=email_b)

    # Delete User A
    del_resp = device_a1.post(
        "/api/v1/account/delete/",
        data={"current_password": pw_a, "confirm_irreversible": True},
        format="json",
        **headers_a1,
    )
    assert del_resp.status_code == 204
    assert del_resp["Cache-Control"] == "no-store"
    assert del_resp.cookies[settings.SESSION_COOKIE_NAME].value == ""

    # ALL owned rows for User A are completely gone
    assert not User.objects.filter(id=user_a_id).exists()
    assert not AccountSecurity.objects.filter(user_id=user_a_id).exists()
    assert not AuthenticatedSession.objects.filter(user_id=user_a_id).exists()
    assert not RecoveryChallenge.objects.filter(user_id=user_a_id).exists()
    assert not ResetGrant.objects.filter(user_id=user_a_id).exists()
    assert not RecoveryMailOutbox.objects.filter(challenge__user_id=user_a_id).exists()
    assert not AuthRateBucket.objects.filter(user_id=user_a_id).exists()

    # Old cookies on BOTH User A devices rejected
    assert device_a1.get("/api/v1/account/").status_code == 403
    assert device_a2.get("/api/v1/account/").status_code == 403

    # Login with deleted email fails neutrally
    fresh = APIClient(enforce_csrf_checks=True)
    fh = _csrf_headers(fresh)
    login_deleted = fresh.post(
        "/api/v1/auth/login/",
        data={"email": email_a, "password": pw_a},
        format="json",
        **fh,
    )
    assert login_deleted.status_code == 403
    assert login_deleted.json()["code"] == "INVALID_CREDENTIALS"

    # Cross-owner isolation: User B's account, session, and recovery are untouched!
    assert User.objects.filter(id=user_b_id).exists()
    assert AccountSecurity.objects.filter(user_id=user_b_id).exists()
    assert AuthenticatedSession.objects.filter(user_id=user_b_id).count() == 1
    assert RecoveryChallenge.objects.filter(user_id=user_b_id).count() == 1
    assert device_b.get("/api/v1/account/").status_code == 200


@pytest.mark.django_db(transaction=True)
def test_delete_account_rollback_preserves_all_owned_data() -> None:
    email = "rollback-del@example.com"
    pw = "rollback-del-pass-123!"
    client, _, user_id = _register_client(email, pw)
    skey = client.cookies[settings.SESSION_COOKIE_NAME].value
    request_recovery_challenge(email=email)

    def _boom() -> None:
        raise RuntimeError("Simulated delete failure")

    with pytest.raises(RuntimeError, match="Simulated delete failure"):
        delete_account_permanently(
            session_key=skey,
            current_password=pw,
            before_commit_hook=_boom,
        )

    assert User.objects.filter(id=user_id).exists()
    assert AccountSecurity.objects.filter(user_id=user_id).exists()
    assert AuthenticatedSession.objects.filter(user_id=user_id).count() == 1
    assert Session.objects.filter(session_key=skey).exists()
    assert RecoveryChallenge.objects.filter(user_id=user_id).count() == 1
    assert RecoveryMailOutbox.objects.filter(challenge__user_id=user_id).count() == 1
    assert client.get("/api/v1/account/").status_code == 200


@pytest.mark.django_db(transaction=True)
def test_concurrent_delete_vs_authorized_mutation_and_outbox_claim() -> None:
    email = "race-del@example.com"
    pw = "race-delete-pass-123!"
    client, _, user_id = _register_client(email, pw)
    skey1 = client.cookies[settings.SESSION_COOKIE_NAME].value
    skey2 = issue_authenticated_session(email=email, password=pw).session_key
    request_recovery_challenge(email=email)

    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, str]] = []
    lock = threading.Lock()

    def _do_delete() -> None:
        close_old_connections()
        try:
            barrier.wait(timeout=5)
            delete_account_permanently(session_key=skey1, current_password=pw)
            with lock:
                outcomes.append(("delete", "ok"))
        except SessionAuthenticationError:
            with lock:
                outcomes.append(("delete", "rejected"))
        finally:
            close_old_connections()

    def _do_change_password() -> None:
        close_old_connections()
        try:
            barrier.wait(timeout=5)
            change_account_password(
                session_key=skey2,
                current_password=pw,
                new_password="race-replacement-pass-456!",
            )
            with lock:
                outcomes.append(("change_pw", "ok"))
        except SessionAuthenticationError:
            with lock:
                outcomes.append(("change_pw", "rejected"))
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_do_delete)
        f2 = pool.submit(_do_change_password)
        f1.result()
        f2.result()

    # Exactly one of delete or change_password wins; never both!
    assert sorted(status for _, status in outcomes) == ["ok", "rejected"]
    if ("delete", "ok") in outcomes:
        assert not User.objects.filter(id=user_id).exists()
        # Outbox cannot be claimed for deleted account
        assert claim_pending_outbox_item() is None
