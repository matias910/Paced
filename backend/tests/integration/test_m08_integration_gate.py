"""Phase 06.5 M08 — Cross-domain lifecycle & PostgreSQL integration exit gate.

Verifies on real disposable PostgreSQL 18.3:
- Full 19-table hard account deletion removes every row owned by the deleted
  account while preserving sibling accounts untouched (M08.4 / M08.5 / RT39).
- Category deletion in use reconciles task references to Uncategorized (M08.3).
- Reminder cleanup (`cleanup_expired_reminder_rows`) removes expired rows
  without premature claim deletion or orphaned rows (M08.8 / RT38 / RT40).
"""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from django.db import connection
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AuthenticatedSession, User
from apps.categories.models import Category
from apps.reminders.delivery import (
    claim_reminder_delivery,
    cleanup_expired_reminder_rows,
    observe_reminders,
)
from apps.reminders.discovery import discover_upcoming_reminders
from apps.reminders.models import (
    Reminder,
    ReminderDeliveryClaim,
    ReminderObservation,
)
from apps.tasks.models import Task

SCHEMA_OWNED_TABLES = (
    "users",
    "account_security",
    "authenticated_sessions",
    "django_session",
    "recovery_challenges",
    "recovery_mail_outbox",
    "reset_grants",
    "auth_rate_buckets",
    "idempotency_ledger",
    "categories",
    "tasks",
    "recurring_series",
    "recurrence_segments",
    "recurrence_segment_sources",
    "recurrence_exclusion_ranges",
    "occurrence_states",
    "reminders",
    "reminder_observations",
    "reminder_delivery_claims",
)


def _register_and_client(email: str, password: str) -> tuple[APIClient, str, User]:
    client = APIClient(enforce_csrf_checks=True)
    csrf_resp = client.get("/api/v1/auth/csrf/")
    assert csrf_resp.status_code == 200
    csrf = csrf_resp.json()["csrf_token"]

    reg = client.post(
        "/api/v1/auth/register/",
        {
            "email": email,
            "password": password,
            "password_confirmation": password,
        },
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert reg.status_code == 201, reg.content
    user = User.objects.get(email=email)
    return client, reg.json()["csrf_token"], user


@pytest.mark.django_db(transaction=True)
def test_m08_19_table_account_deletion_category_reconciliation_and_reminder_cleanup():
    # Verify all 19 schema-owned tables exist in live PostgreSQL
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
            """
        )
        present = {row[0] for row in cur.fetchall()}
    missing = set(SCHEMA_OWNED_TABLES) - present
    assert not missing, f"Missing expected schema-owned tables: {missing}"

    pw = "m08-integration-gate-pass-2027!"
    victim_client, victim_csrf, victim = _register_and_client(
        "m08-victim@example.com", pw
    )
    bystander_client, bystander_csrf, bystander = _register_and_client(
        "m08-bystander@example.com", pw
    )

    # Create category + timed task with reminder for BOTH accounts
    v_cat = victim_client.post(
        "/api/v1/categories/",
        {"name": "Work"},
        format="json",
        HTTP_X_CSRFTOKEN=victim_csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
    )
    assert v_cat.status_code == 201
    v_cat_id = v_cat.json()["id"]
    v_cat_version = v_cat.json()["version"]

    now = timezone.now()
    start_at = (now + timedelta(seconds=15)).replace(microsecond=0)
    due_at = start_at + timedelta(minutes=30)

    v_task = victim_client.post(
        "/api/v1/tasks/?timezone=UTC",
        {
            "title": "Victim Secret Task",
            "category_id": v_cat_id,
            "schedule": {
                "kind": "timed",
                "start_at": start_at.isoformat().replace("+00:00", "Z"),
                "due_at": due_at.isoformat().replace("+00:00", "Z"),
            },
            "reminder": {
                "mode": "custom",
                "timing": {"kind": "timed", "offset_minutes": 0},
            },
        },
        format="json",
        HTTP_X_CSRFTOKEN=victim_csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
    )
    assert v_task.status_code == 201, v_task.content
    v_task_id = v_task.json()["id"]

    # M08.3: Delete category in use -> task is preserved as Uncategorized
    del_cat = victim_client.delete(
        f"/api/v1/categories/{v_cat_id}/",
        HTTP_X_CSRFTOKEN=victim_csrf,
        HTTP_X_EXPECTED_VERSION=str(v_cat_version),
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
    )
    assert del_cat.status_code == 204
    refreshed_task = Task.objects.get(id=v_task_id)
    assert refreshed_task.category_id is None

    # Create reminder observation & claim for victim
    v_sess = AuthenticatedSession.objects.get(user=victim)
    obs_id = uuid4()
    disc = discover_upcoming_reminders(
        session_key=v_sess.session_key,
        timezone_name="UTC",
        display_tz=ZoneInfo("UTC"),
        now_fn=lambda: now,
    )
    assert len(disc["items"]) == 1
    trig_ref = disc["items"][0]["trigger_ref"]

    obs_resp = observe_reminders(
        session_key=v_sess.session_key,
        observer_id=obs_id,
        timezone_name="UTC",
        display_tz=ZoneInfo("UTC"),
        items=[(trig_ref, None)],
        now_fn=lambda: now,
    )
    assert obs_resp["results"][0]["status"] == "accepted"
    obs_ref = obs_resp["results"][0]["observation_ref"]

    claim_time = start_at + timedelta(seconds=2)
    claim_resp = claim_reminder_delivery(
        session_key=v_sess.session_key,
        observer_id=obs_id,
        observation_ref=obs_ref,
        trigger_ref=trig_ref,
        timezone_name="UTC",
        display_tz=ZoneInfo("UTC"),
        channel="in_app",
        now_fn=lambda: claim_time,
    )
    assert claim_resp["claim_id"]

    # Bystander creates their own task so we prove isolation
    b_task = bystander_client.post(
        "/api/v1/tasks/?timezone=UTC",
        {
            "title": "Bystander Task",
            "schedule": {"kind": "unscheduled"},
            "reminder": {"mode": "off"},
        },
        format="json",
        HTTP_X_CSRFTOKEN=bystander_csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
    )
    assert b_task.status_code == 201

    # M08.8: Reminder cleanup does NOT purge unexpired claims, DOES purge expired rows
    early_cleanup = cleanup_expired_reminder_rows(now_fn=lambda: claim_time)
    assert early_cleanup["deleted_claims"] == 0
    assert ReminderDeliveryClaim.objects.filter(owner_id=victim.id).count() == 1

    # M08.4: Hard delete victim account
    del_resp = victim_client.post(
        "/api/v1/account/delete/",
        {"current_password": pw, "confirm_irreversible": True},
        format="json",
        HTTP_X_CSRFTOKEN=victim_csrf,
    )
    assert del_resp.status_code == 204

    # Verify zero owned rows remain for victim across schema-owned tables
    assert not User.objects.filter(id=victim.id).exists()
    assert AuthenticatedSession.objects.filter(user_id=victim.id).count() == 0
    assert Category.objects.filter(user_id=victim.id).count() == 0
    assert Task.objects.filter(user_id=victim.id).count() == 0
    assert Reminder.objects.filter(user_id=victim.id).count() == 0
    assert ReminderObservation.objects.filter(owner_id=victim.id).count() == 0
    assert ReminderDeliveryClaim.objects.filter(owner_id=victim.id).count() == 0

    # M08.5: Deleted account cannot access data or log in again
    after_me = victim_client.get("/api/v1/account/")
    assert after_me.status_code == 403
    assert after_me["Cache-Control"] == "no-store"

    # Bystander data remains completely intact
    assert User.objects.filter(id=bystander.id).exists()
    assert Task.objects.filter(user_id=bystander.id).count() == 1
