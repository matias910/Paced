"""R05 real PostgreSQL API & lock-time parity tests for edit-options & plans."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from django.db import transaction
from django.test import Client

from apps.accounts.services import create_account
from apps.tasks.models import (
    OccurrenceState,
    RecurrenceSegment,
    RecurringSeries,
)
from apps.tasks.recurrence.plans import (
    PlanStaleError,
    verify_plan_parity_under_lock,
    verify_plan_token,
)
from apps.tasks.recurrence.resolver import OccurrenceNotFoundError

pytestmark = pytest.mark.django_db(transaction=True)

HTTPS_HEADERS = {
    "HTTP_ORIGIN": "https://testserver",
    "HTTP_REFERER": "https://testserver/tasks",
}


def _login_client(email: str) -> tuple[Client, str]:
    password = "StrongPassword!12345"
    create_account(email=email, password=password)
    client = Client(enforce_csrf_checks=True)
    csrf = client.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    resp = client.post(
        "/api/v1/auth/login/",
        data={"email": email, "password": password},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        secure=True,
        **HTTPS_HEADERS,
    )
    assert resp.status_code == 200
    csrf2 = client.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    return client, csrf2


def test_edit_options_scope_intersection_and_zero_writes() -> None:
    client, csrf = _login_client(f"r05-opt-{uuid4().hex[:8]}@example.com")

    created = client.post(
        "/api/v1/series/?timezone=UTC",
        data={
            "title": "Standup",
            "pattern": {"kind": "all_day", "anchor_date": "2027-07-01"},
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 5},
            },
            "reminder": {"mode": "off"},
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=f"r05-s-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    ).json()

    # Complete slot 0 so slot 1 (non-first original slot!) surfaces in /activities/
    client.post(
        f"/api/v1/occurrences/{created['id']}/complete/?timezone=UTC"
        f"&occurrence_ref={created['occurrence_ref']}",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION="1",
        secure=True,
        **HTTPS_HEADERS,
    )
    acts = [
        e["activity"]
        for e in client.get("/api/v1/activities/?timezone=UTC", secure=True).json()[
            "results"
        ]
    ]
    slot1 = next(a for a in acts if a["schedule"]["date"] == "2027-07-02")
    assert slot1["recurrence"]["is_first_original_slot"] is False

    # 1. Title-only edit -> all 3 scopes allowed
    opt1 = client.post(
        f"/api/v1/occurrences/{slot1['id']}/edit-options/?timezone=UTC"
        f"&occurrence_ref={slot1['occurrence_ref']}",
        data={"changes": {"title": "Renamed standup"}},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION="2",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert opt1.status_code == 200
    assert opt1.json()["allowed_scopes"] == ["this", "following", "all"]
    assert opt1.json()["disabled_reasons"] == {}

    # 2. Rule + date change on non-first slot -> ONLY 'following' allowed
    opt2 = client.post(
        f"/api/v1/occurrences/{slot1['id']}/edit-options/?timezone=UTC"
        f"&occurrence_ref={slot1['occurrence_ref']}",
        data={
            "changes": {
                "rule_patch": {"frequency": "weekly", "weekdays": [5]},
                "pattern_patch": {"anchor_date": "2027-07-05"},
            }
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION="2",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert opt2.status_code == 200
    assert opt2.json()["allowed_scopes"] == ["following"]
    assert "this" in opt2.json()["disabled_reasons"]
    assert "all" in opt2.json()["disabled_reasons"]

    # Zero writes from edit-options
    assert RecurringSeries.objects.get(id=created["series_id"]).version == 2
    assert OccurrenceState.objects.count() == 1


def test_plan_warnings_ambiguity_stopped_guard_and_token_security() -> None:
    email_a = f"r05-plan-a-{uuid4().hex[:8]}@example.com"
    email_b = f"r05-plan-b-{uuid4().hex[:8]}@example.com"
    client_a, csrf_a = _login_client(email_a)
    client_b, _ = _login_client(email_b)

    created = client_a.post(
        "/api/v1/series/?timezone=UTC",
        data={
            "title": "Daily sync",
            "pattern": {"kind": "all_day", "anchor_date": "2027-08-01"},
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 5},
            },
            "reminder": {"mode": "off"},
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=f"r05-p-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    ).json()

    # 1. Valid structural plan returns signed confirmation_token & warnings, zero writes
    plan_resp = client_a.post(
        f"/api/v1/occurrences/{created['id']}/plan/?timezone=UTC"
        f"&occurrence_ref={created['occurrence_ref']}",
        data={
            "operation": "edit",
            "scope": "all",
            "changes": {"rule_patch": {"interval": 2}},
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="1",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert plan_resp.status_code == 200
    plan = plan_resp.json()
    assert plan["requires_explicit_confirmation"] is True
    assert any(w["code"] == "STRUCTURAL_REPLACEMENT" for w in plan["warnings"])
    assert plan["confirmation_token"]
    assert RecurringSeries.objects.get(id=created["series_id"]).version == 1
    assert OccurrenceState.objects.count() == 0

    # 2. Ambiguous structural edit (shifting anchor onto another surviving slot's date)
    amb_resp = client_a.post(
        f"/api/v1/occurrences/{created['id']}/plan/?timezone=UTC"
        f"&occurrence_ref={created['occurrence_ref']}",
        data={
            "operation": "edit",
            "scope": "all",
            "changes": {"pattern_patch": {"anchor_date": "2027-08-02"}},
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="1",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert amb_resp.status_code == 409
    assert amb_resp.json()["code"] == "RECURRENCE_MAPPING_AMBIGUOUS"

    # 3. Signed token verification: tampered, expired, wrong-owner, wrong-operation
    seg = RecurrenceSegment.objects.get(series_id=created["series_id"], active_order=0)
    owner_id = seg.user_id
    other_id = (
        RecurringSeries._meta.get_field("user")
        .related_model.objects.get(email=email_b)
        .id
    )
    now = datetime.now(timezone.utc)
    token = plan["confirmation_token"]

    # Tampered token rejected
    with pytest.raises(PlanStaleError):
        verify_plan_token(
            token[:-4] + "AAAA",
            expected_user_id=owner_id,
            expected_occurrence_id=UUID(created["id"]),
            expected_operation="edit",
            now=now,
        )

    # Expired token rejected
    with pytest.raises(PlanStaleError):
        verify_plan_token(
            token,
            expected_user_id=owner_id,
            expected_occurrence_id=UUID(created["id"]),
            expected_operation="edit",
            now=now + timedelta(minutes=10),
        )

    # Wrong owner rejected as not-found (no cross-owner leak)
    with pytest.raises(OccurrenceNotFoundError):
        verify_plan_token(
            token,
            expected_user_id=other_id,
            expected_occurrence_id=UUID(created["id"]),
            expected_operation="edit",
            now=now,
        )

    # Wrong operation rejected
    with pytest.raises(PlanStaleError):
        verify_plan_token(
            token,
            expected_user_id=owner_id,
            expected_occurrence_id=UUID(created["id"]),
            expected_operation="delete",
            now=now,
        )

    # 4. PD-01 stopped series rejects structural edit plan with 409 SERIES_STOPPED
    series = RecurringSeries.objects.get(id=created["series_id"])
    series.is_stopped = True
    series.stopped_at = now
    series.save(update_fields=["is_stopped", "stopped_at"])
    stopped_resp = client_a.post(
        f"/api/v1/occurrences/{created['id']}/plan/?timezone=UTC"
        f"&occurrence_ref={created['occurrence_ref']}",
        data={
            "operation": "edit",
            "scope": "all",
            "changes": {"rule_patch": {"interval": 2}},
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="1",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert stopped_resp.status_code == 409
    assert stopped_resp.json()["code"] == "SERIES_STOPPED"


def test_lock_time_parity_detects_utc_boundary_drift() -> None:
    email = f"r05-drift-{uuid4().hex[:8]}@example.com"
    client, csrf = _login_client(email)

    # Previewed BEFORE 2027-09-02 is overdue, committed AFTER 2027-09-03 -> drift!
    created = client.post(
        "/api/v1/series/?timezone=UTC",
        data={
            "title": "Boundary drift",
            "pattern": {"kind": "all_day", "anchor_date": "2027-09-01"},
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 4},
            },
            "reminder": {"mode": "off"},
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=f"r05-d-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    ).json()

    plan = client.post(
        f"/api/v1/occurrences/{created['id']}/plan/?timezone=UTC"
        f"&occurrence_ref={created['occurrence_ref']}",
        data={
            "operation": "edit",
            "scope": "all",
            "changes": {"rule_patch": {"interval": 2}},
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION="1",
        secure=True,
        **HTTPS_HEADERS,
    ).json()
    assert plan["detached_protected_count"] == 0

    seg = RecurrenceSegment.objects.get(series_id=created["series_id"], active_order=0)
    # 1. Under lock at current time -> parity succeeds
    with transaction.atomic():
        _, _, _, _, recomputed = verify_plan_parity_under_lock(
            user_id=seg.user_id,
            occurrence_id=UUID(created["id"]),
            occurrence_ref=created["occurrence_ref"],
            expected_version=1,
            operation="edit",
            confirmation_token=plan["confirmation_token"],
            display_timezone="UTC",
            display_tz=timezone.utc,  # type: ignore[arg-type]
            now=datetime.now(timezone.utc),
        )
        assert recomputed.detached_protected_count == 0

    # 2. If UTC crosses 2027-09-03 while token is still valid, 2027-09-02 is now
    #    overdue -> detached_protected_count drifts from 0 to 1 -> PlanStaleError!
    from apps.tasks.recurrence.plans import ImpactSummary, mint_plan_token

    token_before_boundary = mint_plan_token(
        user_id=seg.user_id,
        series_id=seg.series_id,
        occurrence_id=UUID(created["id"]),
        segment_id=seg.id,
        slot_index=0,
        operation="edit",
        scope="all",
        expected_version=1,
        display_timezone="UTC",
        normalized_request={
            "operation": "edit",
            "scope": "all",
            "changes": {"rule_patch": {"interval": 2}},
        },
        impact=ImpactSummary(
            affected_slots={"kind": "finite", "count": 4},
            detached_protected_count=0,
            removed_overdue_count=0,
            invalidated_future_pending={"kind": "finite", "count": 2},
            requires_explicit_confirmation=True,
            warnings=(),
        ),
        now=datetime(2027, 9, 1, 12, 0, tzinfo=timezone.utc),
        ttl=timedelta(days=5),
    )
    from apps.tasks.recurrence.locators import mint_occurrence_ref

    ref_valid = mint_occurrence_ref(
        user_id=seg.user_id,
        series_id=seg.series_id,
        occurrence_id=UUID(created["id"]),
        segment_id=seg.id,
        slot_index=0,
        original_slot_date=seg.first_occurrence_date,
        now=datetime(2027, 9, 1, 12, 0, tzinfo=timezone.utc),
        ttl=timedelta(days=5),
    )
    with pytest.raises(PlanStaleError, match="Previewed impact changed"):
        with transaction.atomic():
            verify_plan_parity_under_lock(
                user_id=seg.user_id,
                occurrence_id=UUID(created["id"]),
                occurrence_ref=ref_valid,
                expected_version=1,
                operation="edit",
                confirmation_token=token_before_boundary,
                display_timezone="UTC",
                display_tz=timezone.utc,  # type: ignore[arg-type]
                now=datetime(2027, 9, 3, 12, 0, tzinfo=timezone.utc),
            )
