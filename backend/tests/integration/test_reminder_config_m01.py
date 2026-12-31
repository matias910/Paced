"""Phase 06.5 M01 — Real PostgreSQL tests for effective reminder configuration,
inheritance, monotonic `reminder_semantic_generation`, lifecycle reconciliation,
owner isolation, and DST/UTC trigger resolution.
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from uuid import UUID, uuid4

import pytest
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.reminders.models import TIMED_REMINDER_OFFSET_MINUTES, Reminder
from apps.reminders.services import (
    ReminderConfigurationError,
    resolve_all_day_trigger_utc,
    resolve_effective_reminder_for_occurrence,
    resolve_effective_reminder_for_task,
    resolve_timed_trigger_utc,
)
from apps.tasks.models import OccurrenceState, RecurrenceSegment, RecurringSeries, Task

pytestmark = pytest.mark.django_db(transaction=True)


def _register_and_login(client: APIClient, email: str) -> tuple[str, dict]:
    csrf_resp = client.get("/api/v1/auth/csrf/")
    assert csrf_resp.status_code == 200
    csrf_token = csrf_resp.json()["csrf_token"]
    reg_resp = client.post(
        "/api/v1/auth/register/",
        data={
            "email": email,
            "password": "PacedM01StrongPassword!2026",
            "password_confirmation": "PacedM01StrongPassword!2026",
        },
        format="json",
        HTTP_X_CSRFTOKEN=csrf_token,
    )
    assert reg_resp.status_code == 201, reg_resp.content
    csrf_resp2 = client.get("/api/v1/auth/csrf/")
    return csrf_resp2.json()["csrf_token"], reg_resp.json()["account"]


def _headers(
    csrf: str,
    *,
    idem: str | None = None,
    version: str | None = None,
    occ_ref: str | None = None,
) -> dict[str, str]:
    h = {"HTTP_X_CSRFTOKEN": csrf}
    if idem is not None:
        h["HTTP_IDEMPOTENCY_KEY"] = idem
    if version is not None:
        h["HTTP_X_EXPECTED_VERSION"] = str(version)
    if occ_ref is not None:
        h["HTTP_X_OCCURRENCE_REF"] = occ_ref
    return h


# ---------------------------------------------------------------------------
# 1. Dual-XOR PostgreSQL constraints & owner isolation at DB level
# ---------------------------------------------------------------------------


def test_postgres_dual_xor_owner_timing_and_cross_owner_fk_constraints() -> None:
    u1 = User.objects.create_user(
        email="m01-xor-1@example.com", password="StrongPassword!12345"
    )
    u2 = User.objects.create_user(
        email="m01-xor-2@example.com", password="StrongPassword!12345"
    )

    t1 = Task.objects.create(
        user=u1,
        title="Timed task",
        start_at=datetime(2027, 4, 1, 14, 0, tzinfo=timezone.utc),
        due_at=datetime(2027, 4, 1, 15, 0, tzinfo=timezone.utc),
    )

    # Reject zero owners (owner XOR)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Reminder.objects.create(user=u1, offset_minutes=30)

    # Reject both offset_minutes and local_reminder_time (timing XOR)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Reminder.objects.create(
                user=u1,
                task=t1,
                offset_minutes=30,
                local_reminder_time=time(9, 0),
            )

    # Reject unsupported timed offset preset
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Reminder.objects.create(user=u1, task=t1, offset_minutes=10)

    # Reject non-zero seconds in local_reminder_time
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Reminder.objects.create(
                user=u1, task=t1, local_reminder_time=time(9, 0, 30)
            )

    # Reject cross-owner FK (u2 cannot attach Reminder to u1's task)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Reminder.objects.create(user=u2, task=t1, offset_minutes=15)

    # Valid timed reminder succeeds
    rem = Reminder.objects.create(user=u1, task=t1, offset_minutes=30)
    eff = resolve_effective_reminder_for_task(schedule_kind="timed", task_reminder=rem)
    assert eff.mode == "custom"
    assert eff.timing_kind == "timed"
    assert eff.offset_minutes == 30


# ---------------------------------------------------------------------------
# 2. Standalone task: A -> B -> A, irrelevant edits, complete/reopen/delete
# ---------------------------------------------------------------------------


def test_standalone_task_aba_irrelevant_edits_and_lifecycle_generations() -> None:
    client = APIClient()
    csrf, _ = _register_and_login(client, "m01-standalone@example.com")

    # Create category for irrelevant edit testing
    cat_resp = client.post(
        "/api/v1/categories/",
        data={"name": "Work"},
        format="json",
        **_headers(csrf, idem="m01-cat-1"),
    )
    assert cat_resp.status_code == 201
    cat_id = cat_resp.json()["id"]

    # Create timed task with 30m reminder (state A)
    create_resp = client.post(
        "/api/v1/tasks/?timezone=UTC",
        data={
            "title": "Design review",
            "schedule": {
                "kind": "timed",
                "start_at": "2027-05-10T14:00:00Z",
                "due_at": "2027-05-10T15:00:00Z",
            },
            "reminder": {
                "mode": "custom",
                "timing": {"kind": "timed", "offset_minutes": 30},
            },
        },
        format="json",
        **_headers(csrf, idem="m01-task-1"),
    )
    assert create_resp.status_code == 201, create_resp.content
    task_data = create_resp.json()
    task_id = UUID(task_data["id"])
    assert task_data["reminder"] == {
        "mode": "custom",
        "effective_timing": {"kind": "timed", "offset_minutes": 30},
    }

    task_row = Task.objects.get(id=task_id)
    assert task_row.reminder_semantic_generation == 1

    # Irrelevant edits MUST NOT bump semantic generation
    patch_irrel = client.patch(
        f"/api/v1/tasks/{task_id}/?timezone=UTC",
        data={
            "title": "Design review updated",
            "description": "Updated notes only",
            "category_id": cat_id,
            "priority": "high",
            "effort": "medium",
        },
        format="json",
        **_headers(csrf, version=task_data["version"]),
    )
    assert patch_irrel.status_code == 200, patch_irrel.content
    task_data = patch_irrel.json()
    task_row.refresh_from_db()
    assert task_row.reminder_semantic_generation == 1
    assert task_data["reminder"]["effective_timing"]["offset_minutes"] == 30

    # Category deletion keeps task Uncategorized without bumping semantic generation
    del_cat = client.delete(
        f"/api/v1/categories/{cat_id}/",
        **_headers(csrf, idem="m01-del-cat-1", version=cat_resp.json()["version"]),
    )
    assert del_cat.status_code == 204
    task_row.refresh_from_db()
    assert task_row.reminder_semantic_generation == 1

    # A -> B: change reminder offset 30 -> 15 (bumps generation 1 -> 2)
    patch_b = client.patch(
        f"/api/v1/tasks/{task_id}/?timezone=UTC",
        data={
            "reminder": {
                "mode": "custom",
                "timing": {"kind": "timed", "offset_minutes": 15},
            }
        },
        format="json",
        **_headers(csrf, version=str(task_row.version)),
    )
    assert patch_b.status_code == 200
    task_data = patch_b.json()
    task_row.refresh_from_db()
    assert task_row.reminder_semantic_generation == 2

    # B -> A: revert reminder offset 15 -> 30 (bumps generation 2 -> 3)
    patch_a = client.patch(
        f"/api/v1/tasks/{task_id}/?timezone=UTC",
        data={
            "reminder": {
                "mode": "custom",
                "timing": {"kind": "timed", "offset_minutes": 30},
            }
        },
        format="json",
        **_headers(csrf, version=task_data["version"]),
    )
    assert patch_a.status_code == 200
    task_data = patch_a.json()
    task_row.refresh_from_db()
    assert task_row.reminder_semantic_generation == 3

    # Complete task: bumps generation 3 -> 4 and preserves reminder config
    comp_resp = client.post(
        f"/api/v1/tasks/{task_id}/complete/?timezone=UTC",
        **_headers(csrf, version=task_data["version"]),
    )
    assert comp_resp.status_code == 200
    task_data = comp_resp.json()
    task_row.refresh_from_db()
    assert task_row.reminder_semantic_generation == 4
    assert task_data["reminder"]["effective_timing"]["offset_minutes"] == 30

    # Reopen task: bumps generation 4 -> 5 and preserves reminder config
    reopen_resp = client.post(
        f"/api/v1/tasks/{task_id}/reopen/?timezone=UTC",
        **_headers(csrf, version=task_data["version"]),
    )
    assert reopen_resp.status_code == 200
    task_data = reopen_resp.json()
    task_row.refresh_from_db()
    assert task_row.reminder_semantic_generation == 5
    assert task_data["reminder"]["effective_timing"]["offset_minutes"] == 30

    # Delete task: cascades Reminder row cleanly
    del_resp = client.delete(
        f"/api/v1/tasks/{task_id}/",
        **_headers(csrf, idem="m01-del-task-1", version=task_data["version"]),
    )
    assert del_resp.status_code == 204
    assert not Reminder.objects.filter(task_id=task_id).exists()


# ---------------------------------------------------------------------------
# 3. Recurrence inheritance (segment -> occurrence), explicit off, custom,
#    A -> B -> A, irrelevant edits, stop, detach, and owner isolation
# ---------------------------------------------------------------------------


def test_recurrence_inheritance_overrides_aba_stop_detach_and_owner_isolation() -> None:
    client = APIClient()
    csrf, _ = _register_and_login(client, "m01-recur-owner@example.com")

    # Create daily timed series with 30m segment default reminder
    series_resp = client.post(
        "/api/v1/series/?timezone=America/New_York",
        data={
            "title": "Daily standup",
            "pattern": {
                "kind": "timed",
                "anchor_date": "2027-06-01",
                "local_start_time": "09:30",
                "duration_minutes": 30,
                "origin_timezone": "America/New_York",
            },
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 5},
            },
            "reminder": {
                "mode": "custom",
                "timing": {"kind": "timed", "offset_minutes": 30},
            },
        },
        format="json",
        **_headers(csrf, idem="m01-series-1"),
    )
    assert series_resp.status_code == 201, series_resp.content
    occ0 = series_resp.json()
    series_id = UUID(occ0["series_id"])
    assert occ0["reminder"] == {
        "mode": "inherit",
        "effective_timing": {"kind": "timed", "offset_minutes": 30},
    }

    series_row = RecurringSeries.objects.get(id=series_id)
    assert series_row.reminder_semantic_generation == 1

    # Helper to plan + commit occurrence edit
    def commit_occ_edit(occ: dict, scope: str, changes: dict, idem: str) -> dict:
        ref = occ["occurrence_ref"]
        plan_resp = client.post(
            f"/api/v1/occurrences/{occ['id']}/plan/"
            f"?timezone=America/New_York&occurrence_ref={ref}",
            data={"operation": "edit", "scope": scope, "changes": changes},
            format="json",
            **_headers(csrf, version=occ["version"]),
        )
        assert plan_resp.status_code == 200, plan_resp.content
        plan = plan_resp.json()
        commit_resp = client.post(
            f"/api/v1/occurrences/{occ['id']}/edit/"
            f"?timezone=America/New_York&occurrence_ref={ref}",
            data={
                "confirmation_token": plan["confirmation_token"],
                "confirmed": True,
            },
            format="json",
            **_headers(
                csrf,
                idem=idem,
                version=plan["expected_version"],
            ),
        )
        assert commit_resp.status_code == 200, commit_resp.content
        return commit_resp.json()["activity"]

    # Irrelevant title edit on occurrence MUST NOT bump reminder_semantic_generation
    occ0 = commit_occ_edit(
        occ0, "this", {"title": "Daily standup (renamed)"}, "m01-occ-irrel-1"
    )
    series_row.refresh_from_db()
    assert series_row.reminder_semantic_generation == 1

    # Override occurrence reminder to custom 5m (bumps generation 1 -> 2)
    occ0 = commit_occ_edit(
        occ0,
        "this",
        {
            "reminder": {
                "mode": "custom",
                "timing": {"kind": "timed", "offset_minutes": 5},
            }
        },
        "m01-occ-custom-1",
    )
    assert occ0["reminder"] == {
        "mode": "custom",
        "effective_timing": {"kind": "timed", "offset_minutes": 5},
    }
    series_row.refresh_from_db()
    assert series_row.reminder_semantic_generation == 2

    # Turn occurrence reminder explicitly OFF (bumps generation 2 -> 3)
    occ0 = commit_occ_edit(
        occ0,
        "this",
        {"reminder": {"mode": "off"}},
        "m01-occ-off-1",
    )
    assert occ0["reminder"] == {"mode": "off", "effective_timing": None}
    series_row.refresh_from_db()
    assert series_row.reminder_semantic_generation == 3

    # Revert occurrence back to INHERIT (A -> B -> A; bumps generation 3 -> 4!)
    occ0 = commit_occ_edit(
        occ0,
        "this",
        {"reminder": {"mode": "inherit"}},
        "m01-occ-inherit-1",
    )
    assert occ0["reminder"] == {
        "mode": "inherit",
        "effective_timing": {"kind": "timed", "offset_minutes": 30},
    }
    series_row.refresh_from_db()
    assert series_row.reminder_semantic_generation == 4

    # Change series default reminder (scope=all) to 60m -> inheriting reflects 60m
    occ0 = commit_occ_edit(
        occ0,
        "all",
        {
            "reminder": {
                "mode": "custom",
                "timing": {"kind": "timed", "offset_minutes": 60},
            }
        },
        "m01-series-all-rem-60",
    )
    assert occ0["reminder"] == {
        "mode": "inherit",
        "effective_timing": {"kind": "timed", "offset_minutes": 60},
    }
    series_row.refresh_from_db()
    assert series_row.reminder_semantic_generation == 5

    # Owner isolation: another user cannot read this occurrence
    other_client = APIClient()
    _register_and_login(other_client, "m01-other-user@example.com")
    iso_resp = other_client.get(
        f"/api/v1/occurrences/{occ0['id']}/?timezone=UTC"
        f"&occurrence_ref={occ0['occurrence_ref']}",
    )
    assert iso_resp.status_code == 404

    # Detach occurrence to Inbox: clears schedule and clears reminder, bumps generation
    occ0_ref = occ0["occurrence_ref"]
    detach_plan_resp = client.post(
        f"/api/v1/occurrences/{occ0['id']}/plan/"
        f"?timezone=America/New_York&occurrence_ref={occ0_ref}",
        data={"operation": "detach"},
        format="json",
        **_headers(csrf, version=occ0["version"]),
    )
    assert detach_plan_resp.status_code == 200
    detach_plan = detach_plan_resp.json()
    assert any(
        w["code"] == "REMINDER_CLEARED_ON_DETACH" for w in detach_plan["warnings"]
    )

    detach_commit = client.post(
        f"/api/v1/occurrences/{occ0['id']}/detach/"
        f"?timezone=America/New_York&occurrence_ref={occ0_ref}",
        data={
            "confirmation_token": detach_plan["confirmation_token"],
            "confirmed": True,
        },
        format="json",
        **_headers(
            csrf,
            idem="m01-detach-1",
            version=detach_plan["expected_version"],
        ),
    )
    assert detach_commit.status_code == 200, detach_commit.content
    detached_task = detach_commit.json()["activity"]
    assert detached_task["schedule"] == {"kind": "unscheduled"}
    assert detached_task["reminder"] == {"mode": "off", "effective_timing": None}
    series_row.refresh_from_db()
    assert series_row.reminder_semantic_generation == 6

    # Stop repeating on next occurrence: bumps semantic generation
    tl_resp = client.get(
        "/api/v1/timeline/?start_date=2027-06-02&end_date=2027-06-03"
        "&timezone=America/New_York"
    )
    assert tl_resp.status_code == 200, tl_resp.content
    occ_items = [
        it for it in tl_resp.json()["results"] if it["type"] == "recurring_occurrence"
    ]
    assert len(occ_items) >= 1
    next_occ = occ_items[0]
    next_ref = next_occ["occurrence_ref"]

    stop_plan_resp = client.post(
        f"/api/v1/occurrences/{next_occ['id']}/plan/"
        f"?timezone=America/New_York&occurrence_ref={next_ref}",
        data={"operation": "stop_repeating"},
        format="json",
        **_headers(csrf, version=next_occ["version"]),
    )
    assert stop_plan_resp.status_code == 200
    stop_plan = stop_plan_resp.json()
    stop_commit = client.post(
        f"/api/v1/occurrences/{next_occ['id']}/stop-repeating/"
        f"?timezone=America/New_York&occurrence_ref={next_ref}",
        data={
            "confirmation_token": stop_plan["confirmation_token"],
            "confirmed": True,
        },
        format="json",
        **_headers(
            csrf,
            idem="m01-stop-1",
            version=stop_plan["expected_version"],
        ),
    )
    assert stop_commit.status_code == 200
    series_row.refresh_from_db()
    assert series_row.is_stopped is True
    assert series_row.reminder_semantic_generation == 7


# ---------------------------------------------------------------------------
# 4. DST and UTC offset correctness
# ---------------------------------------------------------------------------


def test_timed_and_all_day_dst_utc_trigger_resolution() -> None:
    # All 6 approved timed presets compute strictly elapsed UTC minutes before start_at
    start_utc = datetime(
        2027, 3, 14, 7, 30, tzinfo=timezone.utc
    )  # 03:30 EDT (after spring forward)
    for preset in TIMED_REMINDER_OFFSET_MINUTES:
        trig = resolve_timed_trigger_utc(start_at=start_utc, offset_minutes=preset)
        assert int((start_utc - trig).total_seconds()) == preset * 60

    with pytest.raises(ReminderConfigurationError):
        resolve_timed_trigger_utc(start_at=start_utc, offset_minutes=12)

    # All-day spring-forward gap in America/New_York: 2027-03-14 02:30 nonexistent
    # Approved DST semantics: first valid instant = 03:00 EDT = 07:00 UTC.
    gap_utc = resolve_all_day_trigger_utc(
        floating_date=date(2027, 3, 14),
        local_time=time(2, 30),
        tz_name="America/New_York",
    )
    assert gap_utc == datetime(2027, 3, 14, 7, 0, tzinfo=timezone.utc)

    # All-day fall-back fold in America/New_York: 2027-11-07 01:30 occurs twice!
    # Approved DST semantics: earlier occurrence (fold=0, EDT UTC-4) = 05:30 UTC.
    fold_utc = resolve_all_day_trigger_utc(
        floating_date=date(2027, 11, 7),
        local_time=time(1, 30),
        tz_name="America/New_York",
    )
    assert fold_utc == datetime(2027, 11, 7, 5, 30, tzinfo=timezone.utc)

    # All-day floating date across distinct zones resolves to different UTC instants
    d = date(2027, 6, 15)
    t_ny = resolve_all_day_trigger_utc(
        floating_date=d, local_time=time(9, 0), tz_name="America/New_York"
    )
    t_tokyo = resolve_all_day_trigger_utc(
        floating_date=d, local_time=time(9, 0), tz_name="Asia/Tokyo"
    )
    assert t_ny == datetime(2027, 6, 15, 13, 0, tzinfo=timezone.utc)
    assert t_tokyo == datetime(2027, 6, 15, 0, 0, tzinfo=timezone.utc)

    # Direct helper inheritance check
    u = User.objects.create_user(
        email="m01-helper@example.com", password="StrongPassword!12345"
    )
    s = RecurringSeries.objects.create(user=u)
    seg = RecurrenceSegment.objects.create(
        user=u,
        series=s,
        active_order=0,
        title="Seg",
        frequency="daily",
        interval_step=1,
        anchor_date=date(2027, 6, 1),
        first_occurrence_date=date(2027, 6, 1),
        local_start_time=time(9, 0),
        duration_minutes=30,
        origin_timezone="UTC",
    )
    seg_rem = Reminder.objects.create(user=u, segment=seg, offset_minutes=30)
    occ_state = OccurrenceState.objects.create(
        occurrence_id=uuid4(),
        user=u,
        series=s,
        origin_segment_id=seg.id,
        original_slot_date=date(2027, 6, 1),
        last_segment=seg,
        last_slot_index=0,
        disposition="active",
        status="pending",
        reminder_mode="custom",
    )
    occ_rem = Reminder.objects.create(user=u, occurrence=occ_state, offset_minutes=15)

    eff_inherit = resolve_effective_reminder_for_occurrence(
        schedule_kind="timed",
        occurrence_reminder_mode="inherit",
        segment_reminder=seg_rem,
        occurrence_reminder=None,
    )
    assert eff_inherit.offset_minutes == 30

    eff_off = resolve_effective_reminder_for_occurrence(
        schedule_kind="timed",
        occurrence_reminder_mode="off",
        segment_reminder=seg_rem,
        occurrence_reminder=None,
    )
    assert eff_off.is_enabled is False

    eff_custom = resolve_effective_reminder_for_occurrence(
        schedule_kind="timed",
        occurrence_reminder_mode="custom",
        segment_reminder=seg_rem,
        occurrence_reminder=occ_rem,
    )
    assert eff_custom.offset_minutes == 15
