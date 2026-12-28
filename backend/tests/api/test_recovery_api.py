"""PostgreSQL DRF API tests for A08b recovery request, verify, reset, and cancel."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
from django.contrib.sessions.models import Session
from django.db import close_old_connections
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import (
    AccountSecurity,
    AuthenticatedSession,
    RecoveryChallenge,
    RecoveryMailOutbox,
    User,
)
from apps.accounts.recovery import (
    cancel_recovery_challenge,
    verify_recovery_challenge,
)
from apps.accounts.recovery_delivery import (
    DeliveredRecoveryMessage,
    RecoveryDeliveryConfigurationError,
    deliver_pending_recovery_outbox,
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
def test_all_four_recovery_endpoints_enforce_csrf() -> None:
    anon = APIClient(enforce_csrf_checks=True)
    for path, payload in [
        ("/api/v1/auth/recovery/request/", {"email": "csrf@example.com"}),
        (
            "/api/v1/auth/recovery/verify/",
            {"challenge_id": str(uuid4()), "code": "123456"},
        ),
        (
            "/api/v1/auth/recovery/reset/",
            {
                "new_password": "new-strong-password-123!",
                "password_confirmation": "new-strong-password-123!",
            },
        ),
        ("/api/v1/auth/recovery/cancel/", {"challenge_id": str(uuid4())}),
    ]:
        resp = anon.post(path, data=payload, format="json")
        assert resp.status_code == 403
        assert resp.json()["code"] == "CSRF_FAILED"
        assert resp["Cache-Control"] == "no-store"


@pytest.mark.django_db(transaction=True)
def test_full_recovery_lifecycle_revokes_all_sessions_and_blocks_url_grants() -> None:
    email = "full-flow-rec@example.com"
    old_pw = "  Initial-Rec-Pass!@#123  "
    new_pw = "  Reset-Rec-Pass$%^789  "

    device1, _, user_id = _register_client(email, old_pw)
    device2 = APIClient(enforce_csrf_checks=True)
    h2 = _csrf_headers(device2)
    assert (
        device2.post(
            "/api/v1/auth/login/",
            data={"email": email, "password": old_pw},
            format="json",
            **h2,
        ).status_code
        == 200
    )
    assert AuthenticatedSession.objects.filter(user_id=user_id).count() == 2

    # 1. Request recovery (public client)
    pub = APIClient(enforce_csrf_checks=True)
    pub_headers = _csrf_headers(pub)
    req_resp = pub.post(
        "/api/v1/auth/recovery/request/",
        data={"email": email},
        format="json",
        **pub_headers,
    )
    assert req_resp.status_code == 202
    assert req_resp["Cache-Control"] == "no-store"
    req_body = req_resp.json()
    assert req_body["expires_in_seconds"] == 600
    assert req_body["resend_after_seconds"] == 60
    challenge_id = req_body["challenge_id"]

    # 2. Local fake/test delivery drains encrypted outbox and scrubs ciphertext
    inbox: list[DeliveredRecoveryMessage] = []
    delivered = deliver_pending_recovery_outbox(sink=inbox.append)
    assert len(delivered) == 1
    assert inbox[0].recipient_email == email
    code = inbox[0].code
    outbox_row = RecoveryMailOutbox.objects.get(challenge_id=challenge_id)
    assert outbox_row.state == "sent"
    assert outbox_row.encrypted_payload is None

    # 3. Verify code -> 200 with reset_grant
    verify_resp = pub.post(
        "/api/v1/auth/recovery/verify/",
        data={"challenge_id": challenge_id, "code": code},
        format="json",
        **pub_headers,
    )
    assert verify_resp.status_code == 200
    assert verify_resp["Cache-Control"] == "no-store"
    grant = verify_resp.json()["reset_grant"]
    assert verify_resp.json()["expires_in_seconds"] == 600

    # Reset grant is NOT domain session auth!
    acct_with_grant = pub.get("/api/v1/account/", HTTP_X_RESET_GRANT=grant)
    assert acct_with_grant.status_code == 403
    assert acct_with_grant.json()["code"] == "AUTHENTICATION_REQUIRED"

    # Reset grant in URL query string is rejected!
    url_grant_resp = pub.post(
        f"/api/v1/auth/recovery/reset/?reset_grant={grant}",
        data={"new_password": new_pw, "password_confirmation": new_pw},
        format="json",
        **pub_headers,
    )
    assert url_grant_resp.status_code == 400
    assert url_grant_resp.json()["code"] == "VALIDATION_ERROR"

    # Missing X-Reset-Grant header -> 403 RESET_GRANT_INVALID
    missing_grant_resp = pub.post(
        "/api/v1/auth/recovery/reset/",
        data={"new_password": new_pw, "password_confirmation": new_pw},
        format="json",
        **pub_headers,
    )
    assert missing_grant_resp.status_code == 403
    assert missing_grant_resp.json()["code"] == "RESET_GRANT_INVALID"

    # 4. Reset password via X-Reset-Grant header -> 204, revokes all devices
    reset_resp = pub.post(
        "/api/v1/auth/recovery/reset/",
        data={"new_password": new_pw, "password_confirmation": new_pw},
        format="json",
        HTTP_X_RESET_GRANT=grant,
        **pub_headers,
    )
    assert reset_resp.status_code == 204
    assert reset_resp["Cache-Control"] == "no-store"
    assert reset_resp.content == b""

    assert AccountSecurity.objects.get(user_id=user_id).auth_epoch == 2
    assert AuthenticatedSession.objects.filter(user_id=user_id).count() == 0
    assert Session.objects.count() == 0
    assert device1.get("/api/v1/account/").status_code == 403
    assert device2.get("/api/v1/account/").status_code == 403

    # Replay of consumed grant is rejected
    pub_headers_after = _csrf_headers(pub)
    replay = pub.post(
        "/api/v1/auth/recovery/reset/",
        data={
            "new_password": "another-new-password-123!",
            "password_confirmation": "another-new-password-123!",
        },
        format="json",
        HTTP_X_RESET_GRANT=grant,
        **pub_headers_after,
    )
    assert replay.status_code == 403
    assert replay.json()["code"] == "RESET_GRANT_INVALID"

    # Old password fails login, new password succeeds
    login_client = APIClient(enforce_csrf_checks=True)
    lh = _csrf_headers(login_client)
    assert (
        login_client.post(
            "/api/v1/auth/login/",
            data={"email": email, "password": old_pw},
            format="json",
            **lh,
        ).status_code
        == 403
    )
    ok_login = login_client.post(
        "/api/v1/auth/login/",
        data={"email": email, "password": new_pw},
        format="json",
        **lh,
    )
    assert ok_login.status_code == 200
    assert ok_login.json()["account"]["email"] == email


@pytest.mark.django_db(transaction=True)
def test_decoy_cooldown_five_attempts_and_expired_challenge() -> None:
    email = "limits-rec@example.com"
    _register_client(email, "limits-initial-pass-123!")

    pub = APIClient(enforce_csrf_checks=True)
    headers = _csrf_headers(pub)

    # Decoy returns identical 202 shape and produces ZERO outbox messages.
    decoy_resp = pub.post(
        "/api/v1/auth/recovery/request/",
        data={"email": "nobody-here@example.com"},
        format="json",
        **headers,
    )
    assert decoy_resp.status_code == 202
    assert decoy_resp.json()["expires_in_seconds"] == 600
    assert decoy_resp.json()["resend_after_seconds"] == 60
    inbox: list[DeliveredRecoveryMessage] = []
    assert deliver_pending_recovery_outbox(sink=inbox.append) == []

    decoy_verify = pub.post(
        "/api/v1/auth/recovery/verify/",
        data={"challenge_id": decoy_resp.json()["challenge_id"], "code": "123456"},
        format="json",
        **headers,
    )
    assert decoy_verify.status_code == 403
    assert decoy_verify.json()["code"] == "RECOVERY_INVALID"

    # Real request followed immediately by resend hits 429 cooldown with Retry-After.
    real_resp = pub.post(
        "/api/v1/auth/recovery/request/",
        data={"email": email},
        format="json",
        **headers,
    )
    assert real_resp.status_code == 202
    challenge_id = real_resp.json()["challenge_id"]

    cooldown_resp = pub.post(
        "/api/v1/auth/recovery/request/",
        data={"email": email},
        format="json",
        **headers,
    )
    assert cooldown_resp.status_code == 429
    assert cooldown_resp.json()["code"] == "RATE_LIMIT_EXCEEDED"
    assert int(cooldown_resp["Retry-After"]) > 0

    deliver_pending_recovery_outbox(sink=inbox.append)
    assert len(inbox) == 1
    real_code = inbox[0].code
    wrong_code = "000000" if real_code != "000000" else "999999"

    # 5 wrong attempts invalidate the challenge; 6th with real code still fails.
    for _ in range(5):
        bad = pub.post(
            "/api/v1/auth/recovery/verify/",
            data={"challenge_id": challenge_id, "code": wrong_code},
            format="json",
            **headers,
        )
        assert bad.status_code == 403
        assert bad.json()["code"] == "RECOVERY_INVALID"

    after_exhaust = pub.post(
        "/api/v1/auth/recovery/verify/",
        data={"challenge_id": challenge_id, "code": real_code},
        format="json",
        **headers,
    )
    assert after_exhaust.status_code == 403
    assert after_exhaust.json()["code"] == "RECOVERY_INVALID"

    # Expired challenge rejected even with valid code.
    exp_resp = pub.post(
        "/api/v1/auth/recovery/request/",
        data={"email": email},
        format="json",
        **headers,
    )
    assert exp_resp.status_code == 202
    exp_cid = exp_resp.json()["challenge_id"]
    inbox.clear()
    deliver_pending_recovery_outbox(sink=inbox.append)
    past_issued = timezone.now() - timedelta(minutes=11)
    RecoveryChallenge.objects.filter(id=exp_cid).update(
        issued_at=past_issued,
        resend_after=past_issued + timedelta(seconds=60),
        expires_at=past_issued + timedelta(minutes=10),
    )
    expired_verify = pub.post(
        "/api/v1/auth/recovery/verify/",
        data={"challenge_id": exp_cid, "code": inbox[0].code},
        format="json",
        **headers,
    )
    assert expired_verify.status_code == 403
    assert expired_verify.json()["code"] == "RECOVERY_INVALID"


@pytest.mark.django_db(transaction=True)
def test_cancel_unrelated_browser_session_and_deactivated_user() -> None:
    # Neutral cancel for absent UUID -> 204
    pub = APIClient(enforce_csrf_checks=True)
    pub_headers = _csrf_headers(pub)
    absent_cancel = pub.post(
        "/api/v1/auth/recovery/cancel/",
        data={"challenge_id": str(uuid4())},
        format="json",
        **pub_headers,
    )
    assert absent_cancel.status_code == 204
    assert absent_cancel["Cache-Control"] == "no-store"

    # User A requests recovery; User B is logged in on two devices (deviceB1).
    email_a = "user-a-rec@example.com"
    email_b = "user-b-rec@example.com"
    _register_client(email_a, "user-a-initial-pass-123!")
    device_b1, headers_b1, _ = _register_client(email_b, "user-b-initial-pass-123!")
    device_b2 = APIClient(enforce_csrf_checks=True)
    hb2 = _csrf_headers(device_b2)
    assert (
        device_b2.post(
            "/api/v1/auth/login/",
            data={"email": email_b, "password": "user-b-initial-pass-123!"},
            format="json",
            **hb2,
        ).status_code
        == 200
    )

    req_a = device_b1.post(
        "/api/v1/auth/recovery/request/",
        data={"email": email_a},
        format="json",
        **headers_b1,
    )
    assert req_a.status_code == 202
    cid_a = req_a.json()["challenge_id"]
    inbox: list[DeliveredRecoveryMessage] = []
    deliver_pending_recovery_outbox(sink=inbox.append)

    ver_a = device_b1.post(
        "/api/v1/auth/recovery/verify/",
        data={"challenge_id": cid_a, "code": inbox[0].code},
        format="json",
        **headers_b1,
    )
    assert ver_a.status_code == 200
    grant_a = ver_a.json()["reset_grant"]

    # Resetting User A from device_b1 clears ONLY device_b1, leaving device_b2!
    reset_a = device_b1.post(
        "/api/v1/auth/recovery/reset/",
        data={
            "new_password": "user-a-updated-pass-456!",
            "password_confirmation": "user-a-updated-pass-456!",
        },
        format="json",
        HTTP_X_RESET_GRANT=grant_a,
        **headers_b1,
    )
    assert reset_a.status_code == 204
    assert device_b1.get("/api/v1/account/").status_code == 403
    assert device_b2.get("/api/v1/account/").status_code == 200

    # Deactivating user invalidates grant consumption
    req_a2 = pub.post(
        "/api/v1/auth/recovery/request/",
        data={"email": email_a},
        format="json",
        **pub_headers,
    )
    assert req_a2.status_code == 202
    inbox.clear()
    deliver_pending_recovery_outbox(sink=inbox.append)
    ver_a2 = pub.post(
        "/api/v1/auth/recovery/verify/",
        data={"challenge_id": req_a2.json()["challenge_id"], "code": inbox[0].code},
        format="json",
        **pub_headers,
    )
    assert ver_a2.status_code == 200
    grant_a2 = ver_a2.json()["reset_grant"]

    User.objects.filter(email=email_a).update(is_active=False)
    deactivated_reset = pub.post(
        "/api/v1/auth/recovery/reset/",
        data={
            "new_password": "deactivated-attempt-789!",
            "password_confirmation": "deactivated-attempt-789!",
        },
        format="json",
        HTTP_X_RESET_GRANT=grant_a2,
        **pub_headers,
    )
    assert deactivated_reset.status_code == 403
    assert deactivated_reset.json()["code"] == "RESET_GRANT_INVALID"


@pytest.mark.django_db(transaction=True)
def test_concurrent_cancel_vs_verify_and_console_delivery_debug_guard() -> None:
    email = "cancel-verify-race@example.com"
    _register_client(email, "race-initial-pass-123!")

    pub = APIClient(enforce_csrf_checks=True)
    headers = _csrf_headers(pub)
    req = pub.post(
        "/api/v1/auth/recovery/request/",
        data={"email": email},
        format="json",
        **headers,
    )
    assert req.status_code == 202
    cid = req.json()["challenge_id"]
    inbox: list[DeliveredRecoveryMessage] = []
    deliver_pending_recovery_outbox(sink=inbox.append)
    code = inbox[0].code

    barrier = threading.Barrier(2)
    verify_outcome: list[str] = []

    def _do_verify() -> None:
        close_old_connections()
        try:
            barrier.wait(timeout=5)
            verify_recovery_challenge(challenge_id=inbox[0].challenge_id, code=code)
            verify_outcome.append("verified")
        except Exception:
            verify_outcome.append("rejected")
        finally:
            close_old_connections()

    def _do_cancel() -> None:
        close_old_connections()
        try:
            barrier.wait(timeout=5)
            cancel_recovery_challenge(challenge_id=inbox[0].challenge_id)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_do_verify)
        f2 = pool.submit(_do_cancel)
        f1.result()
        f2.result()

    # Regardless of race order, challenge ends canceled and no live grant remains.
    ch = RecoveryChallenge.objects.get(id=cid)
    assert ch.state == "canceled"

    # Local console delivery refuses fail-closed when DEBUG=False (never logs in prod).
    with override_settings(DEBUG=False):
        with pytest.raises(RecoveryDeliveryConfigurationError):
            deliver_pending_recovery_outbox()
