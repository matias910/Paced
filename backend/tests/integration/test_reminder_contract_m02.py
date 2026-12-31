"""Phase 06.5 M02 — OpenAPI 44-operation contract validation, opaque signed
reference security, FR04 entitlement & 60s grace constraints, 24h post-eligibility
retention, and PostgreSQL storage/index verification.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from django.contrib.sessions.models import Session
from django.db import IntegrityError, connection, transaction

from apps.accounts.models import AuthenticatedSession, User
from apps.reminders.models import ReminderDeliveryClaim, ReminderObservation
from apps.reminders.tokens import (
    REMINDER_GRACE_WINDOW,
    ReminderRefError,
    compute_all_day_eligibility_bound,
    compute_claim_retention_expiry,
    compute_context_digest,
    compute_logical_trigger_digest,
    mint_observation_ref,
    mint_trigger_ref,
    verify_observation_ref,
    verify_trigger_ref,
)

pytestmark = pytest.mark.django_db(transaction=True)

REPO_ROOT = Path(__file__).resolve().parents[3]
OPENAPI_PATH = REPO_ROOT / "docs" / "architecture" / "api" / "openapi.yaml"
FIXTURES_PATH = (
    REPO_ROOT / "docs" / "architecture" / "api" / "api-example-fixtures.json"
)
ENDPOINTS_MD_PATH = REPO_ROOT / "docs" / "architecture" / "api" / "api-endpoints.md"


# ---------------------------------------------------------------------------
# 1. OpenAPI 44-operation contract, schema examples & fixtures validation
# ---------------------------------------------------------------------------


def test_openapi_expanded_to_44_operations_and_fixtures_match() -> None:
    yaml_text = OPENAPI_PATH.read_text(encoding="utf-8")
    op_ids = re.findall(r"^\s+operationId:\s+([A-Za-z0-9_]+)\s*$", yaml_text, re.M)
    assert len(op_ids) == 44, f"Expected 44 operations, found {len(op_ids)}"
    assert len(set(op_ids)) == 44, "Duplicate operationId found in openapi.yaml"

    for required_op in (
        "listUpcomingReminders",
        "observeReminders",
        "claimReminderDelivery",
    ):
        assert required_op in op_ids

    # Verify required schemas exist and reminder history CRUD is NOT added
    for schema_name in (
        "UpcomingRemindersResponse",
        "UpcomingReminderItem",
        "ObserveRemindersRequest",
        "ObserveRemindersResponse",
        "ObservedReminderResult",
        "ClaimReminderRequest",
        "ClaimReminderGrant",
    ):
        assert f"    {schema_name}:" in yaml_text

    assert "/notifications/" not in yaml_text
    assert "NotificationHistory" not in yaml_text

    # Verify endpoint inventory doc reflects all 3 finalized routes
    endpoints_md = ENDPOINTS_MD_PATH.read_text(encoding="utf-8")
    assert "/reminder-delivery/upcoming/" in endpoints_md
    assert "/reminder-delivery/observe/" in endpoints_md
    assert "/reminder-delivery/claim/" in endpoints_md
    assert "44 total operations" in endpoints_md

    # Verify fixtures include all 3 new operations + 409 denial case
    fixtures = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))
    by_op = {f["operation_id"] for f in fixtures}
    assert "listUpcomingReminders" in by_op
    assert "observeReminders" in by_op
    assert "claimReminderDelivery" in by_op
    claim_409 = [
        f
        for f in fixtures
        if f["operation_id"] == "claimReminderDelivery" and f["status"] == 409
    ]
    assert len(claim_409) == 1
    assert claim_409[0]["response"]["code"] == "REMINDER_ALREADY_CLAIMED"


# ---------------------------------------------------------------------------
# 2. Signed opaque references: owner, session, epoch, expiry & tamper checks
# ---------------------------------------------------------------------------


def test_opaque_trigger_and_observation_ref_signing_and_tampering() -> None:
    now = datetime(2027, 5, 10, 13, 25, 0, tzinfo=timezone.utc)
    trigger_at = datetime(2027, 5, 10, 13, 30, 0, tzinfo=timezone.utc)
    owner_1 = uuid4()
    owner_2 = uuid4()
    sess_1 = uuid4()
    sess_2 = uuid4()
    obs_id = uuid4()
    observer_1 = uuid4()
    observer_2 = uuid4()
    task_id = uuid4()

    t_ref = mint_trigger_ref(
        owner_id=owner_1,
        session_id=sess_1,
        auth_epoch=1,
        activity_kind="task",
        activity_id=task_id,
        timing_kind="timed",
        trigger_at=trigger_at,
        timezone_name="America/New_York",
        now=now,
        effective_start_utc=datetime(2027, 5, 10, 14, 0, 0, tzinfo=timezone.utc),
        offset_minutes=30,
    )
    verified = verify_trigger_ref(
        t_ref, owner_id=owner_1, session_id=sess_1, auth_epoch=1, now=now
    )
    assert verified.activity_id == task_id
    assert verified.trigger_at == trigger_at

    # Tampered signature rejected
    tampered = t_ref[:-1] + ("A" if t_ref[-1] != "A" else "B")
    with pytest.raises(ReminderRefError):
        verify_trigger_ref(
            tampered, owner_id=owner_1, session_id=sess_1, auth_epoch=1, now=now
        )

    # Wrong owner, wrong session, wrong auth_epoch, or expired rejected
    with pytest.raises(ReminderRefError):
        verify_trigger_ref(
            t_ref, owner_id=owner_2, session_id=sess_1, auth_epoch=1, now=now
        )
    with pytest.raises(ReminderRefError):
        verify_trigger_ref(
            t_ref, owner_id=owner_1, session_id=sess_2, auth_epoch=1, now=now
        )
    with pytest.raises(ReminderRefError):
        verify_trigger_ref(
            t_ref, owner_id=owner_1, session_id=sess_1, auth_epoch=2, now=now
        )
    with pytest.raises(ReminderRefError):
        verify_trigger_ref(
            t_ref,
            owner_id=owner_1,
            session_id=sess_1,
            auth_epoch=1,
            now=now + timedelta(hours=1),
        )

    # Observation ref binding
    obs_exp = now + timedelta(seconds=30)
    o_ref = mint_observation_ref(
        observation_id=obs_id,
        owner_id=owner_1,
        session_id=sess_1,
        auth_epoch=1,
        observer_id=observer_1,
        expires_at=obs_exp,
    )
    v_obs = verify_observation_ref(
        o_ref,
        owner_id=owner_1,
        session_id=sess_1,
        auth_epoch=1,
        observer_id=observer_1,
        now=now,
    )
    assert v_obs.observation_id == obs_id

    # Wrong observer or expired rejected
    with pytest.raises(ReminderRefError):
        verify_observation_ref(
            o_ref,
            owner_id=owner_1,
            session_id=sess_1,
            auth_epoch=1,
            observer_id=observer_2,
            now=now,
        )
    with pytest.raises(ReminderRefError):
        verify_observation_ref(
            o_ref,
            owner_id=owner_1,
            session_id=sess_1,
            auth_epoch=1,
            observer_id=observer_1,
            now=obs_exp + timedelta(seconds=1),
        )


# ---------------------------------------------------------------------------
# 3. FR04 logical entitlement, 24h post-eligibility retention, and PG storage
# ---------------------------------------------------------------------------


def test_postgres_delivery_storage_constraints_indexes_and_retention() -> None:
    u1 = User.objects.create_user(
        email="m02-owner1@example.com", password="StrongPassword!2026"
    )
    u2 = User.objects.create_user(
        email="m02-owner2@example.com", password="StrongPassword!2026"
    )
    now = datetime(2027, 5, 10, 13, 25, 0, tzinfo=timezone.utc)
    trigger_at = datetime(2027, 5, 10, 13, 30, 0, tzinfo=timezone.utc)

    Session.objects.create(
        session_key="m02-sess-key-1",
        session_data="",
        expire_date=now + timedelta(days=30),
    )
    s1 = AuthenticatedSession.objects.create(
        user=u1,
        session_id="m02-sess-key-1",
        issued_auth_epoch=1,
        issued_at=now,
        last_activity_at=now,
        idle_expires_at=now + timedelta(days=7),
        absolute_expires_at=now + timedelta(days=30),
    )

    task_id = uuid4()
    td_all_day = compute_logical_trigger_digest(
        owner_id=u1.id,
        activity_kind="task",
        activity_id=task_id,
        timing_kind="all_day",
        all_day_date=date(2027, 5, 10),
        local_reminder_time=time(9, 0),
    )
    # Same FR04 logical digest regardless of device timezone
    ctx_ny = compute_context_digest(
        owner_id=u1.id,
        activity_kind="task",
        activity_id=task_id,
        trigger_digest=td_all_day,
        trigger_at=trigger_at,
        timezone_name="America/New_York",
        semantic_generation=1,
    )
    assert len(td_all_day) == 32
    assert len(ctx_ny) == 32

    # 1. Cross-owner session attachment MUST fail composite FK
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            ReminderObservation.objects.create(
                owner=u2,
                authenticated_session=s1,
                auth_epoch=1,
                observer_id=uuid4(),
                activity_kind="task",
                activity_id=task_id,
                trigger_digest=td_all_day,
                context_digest=ctx_ny,
                trigger_at=trigger_at,
                first_observed_at=now,
                last_observed_at=now,
                expires_at=now + timedelta(seconds=30),
            )

    # 2. first_observed_at >= trigger_at MUST fail DB constraint
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            ReminderObservation.objects.create(
                owner=u1,
                authenticated_session=s1,
                auth_epoch=1,
                observer_id=uuid4(),
                activity_kind="task",
                activity_id=task_id,
                trigger_digest=td_all_day,
                context_digest=ctx_ny,
                trigger_at=trigger_at,
                first_observed_at=trigger_at,
                last_observed_at=trigger_at,
                expires_at=trigger_at + timedelta(seconds=30),
            )

    # 3. Claim admitted outside 60s grace MUST fail DB constraint
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            ReminderDeliveryClaim.objects.create(
                owner=u1,
                activity_kind="task",
                activity_id=task_id,
                trigger_digest=td_all_day,
                trigger_at=trigger_at,
                admitted_at=trigger_at + REMINDER_GRACE_WINDOW,
                grant_expires_at=trigger_at + REMINDER_GRACE_WINDOW,
                expires_at=trigger_at + timedelta(hours=25),
            )

    # 4. Retention < 24h + 60s MUST fail DB constraint
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            ReminderDeliveryClaim.objects.create(
                owner=u1,
                activity_kind="task",
                activity_id=task_id,
                trigger_digest=td_all_day,
                trigger_at=trigger_at,
                admitted_at=trigger_at + timedelta(seconds=1),
                grant_expires_at=trigger_at + timedelta(seconds=15),
                expires_at=trigger_at + timedelta(hours=12),
            )

    # 5. Valid FR04 claim succeeds & duplicate account-wide claim is rejected
    bound = compute_all_day_eligibility_bound(date(2027, 5, 10), time(9, 0))
    assert bound.zones_evaluated > 400
    retention_exp = compute_claim_retention_expiry(
        timing_kind="all_day",
        trigger_at=trigger_at,
        all_day_date=date(2027, 5, 10),
        local_reminder_time=time(9, 0),
    )
    assert retention_exp >= bound.last_possible_eligibility_utc + timedelta(hours=24)

    ReminderDeliveryClaim.objects.create(
        owner=u1,
        activity_kind="task",
        activity_id=task_id,
        trigger_digest=td_all_day,
        trigger_at=trigger_at,
        admitted_at=trigger_at + timedelta(seconds=1),
        grant_expires_at=trigger_at + timedelta(seconds=15),
        expires_at=retention_exp,
    )
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            ReminderDeliveryClaim.objects.create(
                owner=u1,
                activity_kind="task",
                activity_id=task_id,
                trigger_digest=td_all_day,
                trigger_at=trigger_at + timedelta(hours=5),
                admitted_at=trigger_at + timedelta(hours=5, seconds=1),
                grant_expires_at=trigger_at + timedelta(hours=5, seconds=15),
                expires_at=retention_exp + timedelta(hours=5),
            )

    # 6. Verify required PostgreSQL indexes exist
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT indexname
            FROM pg_indexes
            WHERE tablename IN ('reminder_observations', 'reminder_delivery_claims')
            """
        )
        index_names = {row[0] for row in cur.fetchall()}
    for expected_idx in (
        "rem_obs_owner_sess_exp_idx",
        "rem_obs_expires_idx",
        "rem_obs_owner_trigger_idx",
        "rem_claims_expires_idx",
        "rem_claims_owner_exp_idx",
    ):
        assert expected_idx in index_names
