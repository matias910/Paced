"""R07 real PostgreSQL tests for scoped deletion, stop repeating (PD-01), and detach."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.categories.models import Category
from apps.reminders.models import Reminder
from apps.tasks.models import (
    OccurrenceState,
    RecurrenceExclusionRange,
    RecurrenceSegment,
    RecurringSeries,
    Task,
)
from apps.tasks.recurrence.calendar import derive_occurrence_id
from apps.tasks.recurrence.deletions import commit_occurrence_detach
from apps.tasks.recurrence.locators import mint_occurrence_ref
from apps.tasks.recurrence.resolver import load_series_resolver

pytestmark = pytest.mark.django_db(transaction=True)

HTTPS_HEADERS = {
    "HTTP_ORIGIN": "https://testserver",
    "HTTP_REFERER": "https://testserver/tasks",
}


def _register_and_login(email: str, password: str = "Str0ngPass!2026") -> APIClient:
    client = APIClient(enforce_csrf_checks=True)
    csrf_resp = client.get("/api/v1/auth/csrf/", secure=True)
    assert csrf_resp.status_code == 200
    csrf = csrf_resp.json()["csrf_token"]
    resp = client.post(
        "/api/v1/auth/register/",
        {"email": email, "password": password, "password_confirmation": password},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        **HTTPS_HEADERS,
    )
    assert resp.status_code == 201, resp.content
    csrf2 = client.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    client._r07_csrf = csrf2
    return client


def _csrf_headers(client: APIClient, *, version: str | None = None, idem: bool = False):
    headers = {
        **HTTPS_HEADERS,
        "HTTP_X_CSRFTOKEN": client._r07_csrf,
    }
    if version is not None:
        headers["HTTP_X_EXPECTED_VERSION"] = str(version)
    if idem:
        headers["HTTP_IDEMPOTENCY_KEY"] = str(uuid.uuid4())
    return headers


def _create_daily_series(
    client: APIClient,
    *,
    title: str = "Daily Standup",
    anchor_date: str = "2026-06-01",
    end: dict | None = None,
    reminder: dict | None = None,
) -> dict:
    body = {
        "title": title,
        "pattern": {
            "kind": "timed",
            "anchor_date": anchor_date,
            "local_start_time": "09:00",
            "duration_minutes": 30,
            "origin_timezone": "UTC",
        },
        "rule": {
            "frequency": "daily",
            "interval": 1,
            "end": end or {"kind": "count", "count": 5},
        },
        "reminder": reminder or {"mode": "off"},
    }
    resp = client.post(
        "/api/v1/series/?timezone=UTC",
        body,
        format="json",
        secure=True,
        **_csrf_headers(client, idem=True),
    )
    assert resp.status_code == 201, resp.content
    return resp.json()


def _resolve_slot(user_id: uuid.UUID, series_id: str, slot_date: date):
    series = RecurringSeries.objects.get(pk=series_id)
    resolver = load_series_resolver(user_id=user_id, series_id=series.id)
    now = datetime.now(timezone.utc)
    for seg in resolver.live_segments:
        slot_index = (slot_date - seg.anchor_date).days
        if slot_index >= seg.start_index and (
            seg.end_index_exclusive is None or slot_index < seg.end_index_exclusive
        ):
            resolved = resolver.resolve_live_slot(
                seg, slot_index, now=now, display_tz=ZoneInfo("UTC")
            )
            if resolved is not None:
                return (
                    str(resolved.occurrence_id),
                    resolved.occurrence_ref,
                    str(series.version),
                )
    seg = resolver.live_segments[0]
    slot_index = (slot_date - seg.anchor_date).days
    occ_id = derive_occurrence_id(
        origin_segment_id=seg.id, original_slot_date=slot_date
    )
    ref = mint_occurrence_ref(
        user_id=user_id,
        series_id=series.id,
        occurrence_id=occ_id,
        segment_id=seg.id,
        slot_index=slot_index,
        original_slot_date=slot_date,
        now=now,
    )
    return str(occ_id), ref, str(series.version)


def _plan_and_commit(
    client: APIClient,
    *,
    occ_id: str,
    occ_ref: str,
    version: str,
    plan_body: dict,
    commit_path: str,
    idem_key: str | None = None,
):
    plan_resp = client.post(
        f"/api/v1/occurrences/{occ_id}/plan/?timezone=UTC&occurrence_ref={occ_ref}",
        plan_body,
        format="json",
        secure=True,
        **_csrf_headers(client, version=version),
    )
    assert plan_resp.status_code == 200, plan_resp.content
    plan = plan_resp.json()

    headers = _csrf_headers(client, version=plan["expected_version"], idem=True)
    if idem_key is not None:
        headers["HTTP_IDEMPOTENCY_KEY"] = idem_key
    commit_resp = client.post(
        f"/api/v1/occurrences/{occ_id}/{commit_path}/?timezone=UTC&occurrence_ref={occ_ref}",
        {"confirmation_token": plan["confirmation_token"], "confirmed": True},
        format="json",
        secure=True,
        **headers,
    )
    return plan, commit_resp


def test_delete_this_excludes_only_selected_occurrence():
    client = _register_and_login("r07-del-this@example.com")
    user = User.objects.get(email="r07-del-this@example.com")
    created = _create_daily_series(client)
    series_id = created["series_id"]

    occ2_id, occ2_ref, ver = _resolve_slot(user.id, series_id, date(2026, 6, 2))
    _, resp = _plan_and_commit(
        client,
        occ_id=occ2_id,
        occ_ref=occ2_ref,
        version=ver,
        plan_body={"operation": "delete", "scope": "this"},
        commit_path="delete",
    )
    assert resp.status_code == 200, resp.content
    data = resp.json()
    assert data["activity"] is None
    assert data["version"] is not None

    # Excluded slot is now stale (409); adjacent slots remain intact.
    get_deleted = client.get(
        f"/api/v1/occurrences/{occ2_id}/?timezone=UTC&occurrence_ref={occ2_ref}",
        secure=True,
    )
    assert get_deleted.status_code == 409
    assert get_deleted.json()["code"] == "OCCURRENCE_REF_STALE"

    occ3_id, occ3_ref, _ = _resolve_slot(user.id, series_id, date(2026, 6, 3))
    get_next = client.get(
        f"/api/v1/occurrences/{occ3_id}/?timezone=UTC&occurrence_ref={occ3_ref}",
        secure=True,
    )
    assert get_next.status_code == 200

    state = OccurrenceState.objects.get(
        series_id=series_id, original_slot_date=date(2026, 6, 2)
    )
    assert state.disposition == "excluded"


def test_delete_following_uses_open_ended_exclusion_and_survives_extension():
    """Deleting following writes an open-ended exclusion range (no infinite tombstones).
    Extending the series later MUST NOT resurrect deleted occurrences."""
    client = _register_and_login("r07-del-following@example.com")
    user = User.objects.get(email="r07-del-following@example.com")
    created = _create_daily_series(
        client,
        end={"kind": "never"},
    )
    series_id = created["series_id"]

    # Complete occurrence on June 4 first — it must be preserved as a standalone Task.
    occ4_id, occ4_ref, ver = _resolve_slot(user.id, series_id, date(2026, 6, 4))
    comp_resp = client.post(
        f"/api/v1/occurrences/{occ4_id}/complete/?timezone=UTC&occurrence_ref={occ4_ref}",
        {},
        format="json",
        secure=True,
        **_csrf_headers(client, version=ver),
    )
    assert comp_resp.status_code == 200

    # Delete "following" starting at June 3.
    occ3_id, occ3_ref, ver = _resolve_slot(user.id, series_id, date(2026, 6, 3))
    plan, resp = _plan_and_commit(
        client,
        occ_id=occ3_id,
        occ_ref=occ3_ref,
        version=ver,
        plan_body={"operation": "delete", "scope": "following"},
        commit_path="delete",
    )
    assert resp.status_code == 200, resp.content
    assert plan["detached_protected_count"] == 1

    # Verify open-ended exclusion range exists with zero infinite tombstones.
    ranges = list(RecurrenceExclusionRange.objects.filter(series_id=series_id))
    assert len(ranges) >= 1
    assert any(r.end_index_exclusive is None for r in ranges)
    assert (
        OccurrenceState.objects.filter(
            series_id=series_id, disposition="excluded"
        ).count()
        == 0
    )

    # Completed June 4 occurrence was detached into a completed standalone Task.
    detached = Task.objects.get(user=user)
    assert detached.status == "completed"
    assert detached.title == "Daily Standup"

    # Now extend the series via an "all" rule edit (end: never -> after_count 10).
    # Deleted dates (>= 2026-06-03) MUST NOT resurrect!
    occ1_id, occ1_ref, ver = _resolve_slot(user.id, series_id, date(2026, 6, 1))
    _, edit_resp = _plan_and_commit(
        client,
        occ_id=occ1_id,
        occ_ref=occ1_ref,
        version=ver,
        plan_body={
            "operation": "edit",
            "scope": "all",
            "changes": {
                "rule_patch": {"end": {"kind": "count", "count": 10}},
            },
        },
        commit_path="edit",
    )
    assert edit_resp.status_code == 200, edit_resp.content

    # June 1 & June 2 still exist, but June 3, June 4 & June 5 remain excluded (404)!
    for alive_date in (date(2026, 6, 1), date(2026, 6, 2)):
        oid, oref, _ = _resolve_slot(user.id, series_id, alive_date)
        r = client.get(
            f"/api/v1/occurrences/{oid}/?timezone=UTC&occurrence_ref={oref}",
            secure=True,
        )
        assert r.status_code == 200

    for dead_date in (date(2026, 6, 3), date(2026, 6, 4), date(2026, 6, 5)):
        oid, oref, _ = _resolve_slot(user.id, series_id, dead_date)
        r = client.get(
            f"/api/v1/occurrences/{oid}/?timezone=UTC&occurrence_ref={oref}",
            secure=True,
        )
        assert r.status_code == 409
        assert r.json()["code"] == "OCCURRENCE_REF_STALE"


def test_delete_all_hard_deletes_series_and_preserves_detached_tasks():
    client = _register_and_login("r07-del-all@example.com")
    user = User.objects.get(email="r07-del-all@example.com")
    created = _create_daily_series(client)
    series_id = created["series_id"]

    # Complete June 2, then delete all -> June 2 is preserved, series removed.
    occ2_id, occ2_ref, ver = _resolve_slot(user.id, series_id, date(2026, 6, 2))
    assert (
        client.post(
            f"/api/v1/occurrences/{occ2_id}/complete/?timezone=UTC&occurrence_ref={occ2_ref}",
            {},
            format="json",
            secure=True,
            **_csrf_headers(client, version=ver),
        ).status_code
        == 200
    )

    occ1_id, occ1_ref, ver = _resolve_slot(user.id, series_id, date(2026, 6, 1))
    _, resp = _plan_and_commit(
        client,
        occ_id=occ1_id,
        occ_ref=occ1_ref,
        version=ver,
        plan_body={"operation": "delete", "scope": "all"},
        commit_path="delete",
    )
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["version"] is None
    assert not RecurringSeries.objects.filter(pk=series_id).exists()
    assert not RecurrenceSegment.objects.filter(series_id=series_id).exists()

    # Completed task survived as standalone.
    assert Task.objects.filter(user=user, status="completed").count() == 1


def test_stop_repeating_pd01_is_distinct_from_delete_and_cannot_resume():
    client = _register_and_login("r07-stop@example.com")
    user = User.objects.get(email="r07-stop@example.com")
    created = _create_daily_series(client, end={"kind": "never"})
    series_id = created["series_id"]

    # Complete June 4, then stop repeating on June 2 (with a title co-edit).
    occ4_id, occ4_ref, ver = _resolve_slot(user.id, series_id, date(2026, 6, 4))
    assert (
        client.post(
            f"/api/v1/occurrences/{occ4_id}/complete/?timezone=UTC&occurrence_ref={occ4_ref}",
            {},
            format="json",
            secure=True,
            **_csrf_headers(client, version=ver),
        ).status_code
        == 200
    )

    occ2_id, occ2_ref, ver = _resolve_slot(user.id, series_id, date(2026, 6, 2))
    _, resp = _plan_and_commit(
        client,
        occ_id=occ2_id,
        occ_ref=occ2_ref,
        version=ver,
        plan_body={
            "operation": "stop_repeating",
            "changes": {"title": "Final Standup"},
        },
        commit_path="stop-repeating",
    )
    assert resp.status_code == 200, resp.content
    data = resp.json()
    assert data["activity"]["title"] == "Final Standup"
    assert Task.objects.filter(user=user, status="completed").count() == 1

    # Distinct from delete: is_stopped=True, NO exclusion range created.
    series = RecurringSeries.objects.get(pk=series_id)
    assert series.is_stopped is True
    assert RecurrenceExclusionRange.objects.filter(series_id=series_id).count() == 0

    # June 1 & June 2 exist; June 3 is gone.
    occ1_id, occ1_ref, _ = _resolve_slot(user.id, series_id, date(2026, 6, 1))
    assert (
        client.get(
            f"/api/v1/occurrences/{occ1_id}/?timezone=UTC&occurrence_ref={occ1_ref}",
            secure=True,
        ).status_code
        == 200
    )
    occ3_id, occ3_ref, _ = _resolve_slot(user.id, series_id, date(2026, 6, 3))
    assert (
        client.get(
            f"/api/v1/occurrences/{occ3_id}/?timezone=UTC&occurrence_ref={occ3_ref}",
            secure=True,
        ).status_code
        == 409
    )

    # PD-01: Trying to resume a stopped series -> 409 SERIES_STOPPED.
    fresh_occ2_ref = data["activity"]["occurrence_ref"]
    resume_plan = client.post(
        f"/api/v1/occurrences/{occ2_id}/plan/?timezone=UTC&occurrence_ref={fresh_occ2_ref}",
        {
            "operation": "edit",
            "scope": "all",
            "changes": {"rule_patch": {"end": {"kind": "never"}}},
        },
        format="json",
        secure=True,
        **_csrf_headers(client, version=str(series.version)),
    )
    assert resume_plan.status_code == 409
    assert resume_plan.json()["code"] == "SERIES_STOPPED"


def test_detach_to_inbox_preserves_coedits_status_and_suppresses_slot():
    client = _register_and_login("r07-detach@example.com")
    user = User.objects.get(email="r07-detach@example.com")
    cat = Category.objects.create(user=user, name="Work")
    created = _create_daily_series(
        client,
        reminder={"mode": "custom", "timing": {"kind": "timed", "offset_minutes": 15}},
    )
    series_id = created["series_id"]

    # Detach June 2 with co-edits (title, category, priority).
    occ2_id, occ2_ref, ver = _resolve_slot(user.id, series_id, date(2026, 6, 2))
    idem_key = str(uuid.uuid4())
    _, resp = _plan_and_commit(
        client,
        occ_id=occ2_id,
        occ_ref=occ2_ref,
        version=ver,
        plan_body={
            "operation": "detach",
            "changes": {
                "title": "Detached Standup",
                "category_id": str(cat.id),
                "priority": "high",
            },
        },
        commit_path="detach",
        idem_key=idem_key,
    )
    assert resp.status_code == 200, resp.content
    body = resp.json()
    task_data = body["activity"]
    assert task_data["type"] == "task"
    assert task_data["title"] == "Detached Standup"
    assert task_data["schedule"] == {"kind": "unscheduled"}
    assert task_data["reminder"] == {"mode": "off", "effective_timing": None}
    assert task_data["priority"] == "high"
    assert task_data["category"]["id"] == str(cat.id)
    assert Reminder.objects.filter(task_id=task_data["id"]).count() == 0

    assert Task.objects.filter(user=user).count() == 1

    # Original slot stays suppressed (409) even if standalone task is deleted.
    Task.objects.filter(pk=task_data["id"]).delete()
    get_slot = client.get(
        f"/api/v1/occurrences/{occ2_id}/?timezone=UTC&occurrence_ref={occ2_ref}",
        secure=True,
    )
    assert get_slot.status_code == 409
    assert get_slot.json()["code"] == "OCCURRENCE_REF_STALE"
    state = OccurrenceState.objects.get(
        series_id=series_id, original_slot_date=date(2026, 6, 2)
    )
    assert state.disposition == "detached"


def test_r07_ownership_isolation_idempotent_replay_and_rollback():
    owner_client = _register_and_login("r07-owner@example.com")
    other_client = _register_and_login("r07-other@example.com")
    owner = User.objects.get(email="r07-owner@example.com")

    created = _create_daily_series(owner_client)
    series_id = created["series_id"]
    occ1_id, occ1_ref, ver = _resolve_slot(owner.id, series_id, date(2026, 6, 1))

    # Other user cannot plan or delete owner's occurrence.
    plan_other = other_client.post(
        f"/api/v1/occurrences/{occ1_id}/plan/?timezone=UTC&occurrence_ref={occ1_ref}",
        {"operation": "delete", "scope": "this"},
        format="json",
        secure=True,
        **_csrf_headers(other_client, version=ver),
    )
    assert plan_other.status_code in (404, 409)

    # Idempotent replay on delete `this`.
    plan_resp = owner_client.post(
        f"/api/v1/occurrences/{occ1_id}/plan/?timezone=UTC&occurrence_ref={occ1_ref}",
        {"operation": "delete", "scope": "this"},
        format="json",
        secure=True,
        **_csrf_headers(owner_client, version=ver),
    )
    assert plan_resp.status_code == 200
    plan = plan_resp.json()
    idem_key = str(uuid.uuid4())
    headers = _csrf_headers(owner_client, version=plan["expected_version"])
    headers["HTTP_IDEMPOTENCY_KEY"] = idem_key
    r1 = owner_client.post(
        f"/api/v1/occurrences/{occ1_id}/delete/?timezone=UTC&occurrence_ref={occ1_ref}",
        {"confirmation_token": plan["confirmation_token"], "confirmed": True},
        format="json",
        secure=True,
        **headers,
    )
    r2 = owner_client.post(
        f"/api/v1/occurrences/{occ1_id}/delete/?timezone=UTC&occurrence_ref={occ1_ref}",
        {"confirmation_token": plan["confirmation_token"], "confirmed": True},
        format="json",
        secure=True,
        **headers,
    )
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json() == r2.json()

    # Rollback test: failure inside before_commit_hook leaves zero partial mutations.
    occ2_id, occ2_ref, ver2 = _resolve_slot(owner.id, series_id, date(2026, 6, 2))
    plan_resp2 = owner_client.post(
        f"/api/v1/occurrences/{occ2_id}/plan/?timezone=UTC&occurrence_ref={occ2_ref}",
        {"operation": "detach", "changes": {"title": "Should Rollback"}},
        format="json",
        secure=True,
        **_csrf_headers(owner_client, version=ver2),
    )
    assert plan_resp2.status_code == 200
    plan2 = plan_resp2.json()
    session_key = next(
        m.value for name, m in owner_client.cookies.items() if "session" in name
    )

    def _boom():
        raise RuntimeError("Simulated failure before commit")

    with pytest.raises(RuntimeError, match="Simulated failure"):
        commit_occurrence_detach(
            session_key=session_key,
            occurrence_id=uuid.UUID(occ2_id),
            occurrence_ref=occ2_ref,
            expected_version=int(plan2["expected_version"]),
            idempotency_key=str(uuid.uuid4()),
            confirmation_token=plan2["confirmation_token"],
            display_timezone="UTC",
            display_tz=ZoneInfo("UTC"),
            before_commit_hook=_boom,
        )

    assert Task.objects.filter(user=owner).count() == 0
    assert not OccurrenceState.objects.filter(
        series_id=series_id, original_slot_date=date(2026, 6, 2)
    ).exists()
