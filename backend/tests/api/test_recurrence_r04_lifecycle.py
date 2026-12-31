"""R04 real PostgreSQL API tests for individual occurrence complete/reopen."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from django.test import Client

from apps.accounts.services import create_account
from apps.tasks.models import OccurrenceState, RecurrenceSegment, RecurringSeries
from apps.tasks.recurrence.lifecycle import complete_occurrence, reopen_occurrence
from apps.tasks.recurrence.locators import mint_occurrence_ref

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


def test_complete_and_reopen_selected_occurrence_sparse_state_and_snapshot() -> None:
    email_a = f"r04-a-{uuid4().hex[:8]}@example.com"
    email_b = f"r04-b-{uuid4().hex[:8]}@example.com"
    client_a, csrf_a = _login_client(email_a)
    client_b, csrf_b = _login_client(email_b)

    create_resp = client_a.post(
        "/api/v1/series/?timezone=UTC",
        data={
            "title": "Water plants",
            "pattern": {"kind": "all_day", "anchor_date": "2027-03-01"},
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 5},
            },
            "reminder": {"mode": "off"},
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=f"r04-create-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert create_resp.status_code == 201
    occ = create_resp.json()
    occ_id = occ["id"]
    occ_ref = occ["occurrence_ref"]
    series_id = occ["series_id"]

    # Zero occurrence rows before completion
    assert OccurrenceState.objects.count() == 0

    # Cross-owner complete rejected with 404
    cross_resp = client_b.post(
        f"/api/v1/occurrences/{occ_id}/complete/?timezone=UTC&occurrence_ref={occ_ref}",
        HTTP_X_CSRFTOKEN=csrf_b,
        HTTP_X_EXPECTED_VERSION="1",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert cross_resp.status_code == 404
    assert OccurrenceState.objects.count() == 0

    # Stale version rejected with 409 VERSION_CONFLICT
    stale_ver = client_a.post(
        f"/api/v1/occurrences/{occ_id}/complete/?timezone=UTC&occurrence_ref={occ_ref}",
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="99",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert stale_ver.status_code == 409
    assert stale_ver.json()["code"] == "VERSION_CONFLICT"

    # Complete selected occurrence only
    comp_resp = client_a.post(
        f"/api/v1/occurrences/{occ_id}/complete/?timezone=UTC&occurrence_ref={occ_ref}",
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="1",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert comp_resp.status_code == 200
    completed = comp_resp.json()
    assert completed["status"] == "completed"
    assert completed["completed_at"] is not None
    assert completed["is_overdue"] is False
    assert completed["version"] == "2"
    assert completed["schedule"] == {"kind": "all_day", "date": "2027-03-01"}

    # Sparse: ONLY 1 OccurrenceState row exists (zero future rows!)
    assert OccurrenceState.objects.count() == 1
    state = OccurrenceState.objects.get(occurrence_id=occ_id)
    assert state.status == "completed"
    assert state.snapshot_all_day_date == date(2027, 3, 1)

    # Activities now returns BOTH completed slot 0 (Mar 1) and next slot 1 (Mar 2)!
    act_resp = client_a.get("/api/v1/activities/?timezone=UTC", secure=True)
    assert act_resp.status_code == 200
    acts = [e["activity"] for e in act_resp.json()["results"]]
    assert len(acts) == 2
    by_date = {a["schedule"]["date"]: a for a in acts}
    assert by_date["2027-03-01"]["status"] == "completed"
    assert by_date["2027-03-02"]["status"] == "pending"

    # Reopen selected occurrence -> snapshot cleared, redundant sparse row removed!
    reopen_resp = client_a.post(
        f"/api/v1/occurrences/{occ_id}/reopen/?timezone=UTC"
        f"&occurrence_ref={completed['occurrence_ref']}",
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_X_EXPECTED_VERSION="2",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert reopen_resp.status_code == 200
    reopened = reopen_resp.json()
    assert reopened["status"] == "pending"
    assert reopened["completed_at"] is None
    assert reopened["version"] == "3"
    assert reopened["schedule"] == {"kind": "all_day", "date": "2027-03-01"}
    assert OccurrenceState.objects.count() == 0
    assert RecurringSeries.objects.get(id=series_id).version == 3


def test_reopen_preserves_diverged_completed_snapshot_as_schedule_override() -> None:
    email = f"r04-snap-{uuid4().hex[:8]}@example.com"
    client, csrf = _login_client(email)

    create_resp = client.post(
        "/api/v1/series/?timezone=UTC",
        data={
            "title": "Gym session",
            "pattern": {
                "kind": "timed",
                "anchor_date": "2027-04-01",
                "local_start_time": "08:00",
                "duration_minutes": 60,
                "origin_timezone": "UTC",
            },
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 5},
            },
            "reminder": {"mode": "off"},
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=f"r04-timed-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert create_resp.status_code == 201
    occ = create_resp.json()

    # Complete slot 0 (captures timed snapshot 08:00-09:00 UTC)
    comp = client.post(
        f"/api/v1/occurrences/{occ['id']}/complete/?timezone=UTC"
        f"&occurrence_ref={occ['occurrence_ref']}",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION="1",
        secure=True,
        **HTTPS_HEADERS,
    ).json()
    assert comp["schedule"]["start_at"] == "2027-04-01T08:00:00.000Z"

    # Simulate a series default schedule change (segment switched to all-day)
    # while slot 0 remains completed with its protected timed snapshot!
    seg = RecurrenceSegment.objects.get(series_id=occ["series_id"], active_order=0)
    seg.local_start_time = None
    seg.duration_minutes = None
    seg.origin_timezone = None
    seg.save(update_fields=["local_start_time", "duration_minutes", "origin_timezone"])

    # Reopening must preserve the historical timed schedule via explicit override!
    reopen_resp = client.post(
        f"/api/v1/occurrences/{occ['id']}/reopen/?timezone=UTC"
        f"&occurrence_ref={comp['occurrence_ref']}",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION="2",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert reopen_resp.status_code == 200
    reopened = reopen_resp.json()
    assert reopened["status"] == "pending"
    assert reopened["schedule"] == {
        "kind": "timed",
        "start_at": "2027-04-01T08:00:00.000Z",
        "due_at": "2027-04-01T09:00:00.000Z",
    }
    state = OccurrenceState.objects.get(occurrence_id=occ["id"])
    assert "schedule" in state.override_mask
    assert state.snapshot_start_at is None
    assert state.override_start_at == datetime(2027, 4, 1, 8, 0, tzinfo=timezone.utc)


def test_complete_reopen_expired_locator_and_rollback() -> None:
    email = f"r04-rb-{uuid4().hex[:8]}@example.com"
    client, csrf = _login_client(email)
    session_key = client.cookies["__Host-paced_session"].value

    create_resp = client.post(
        "/api/v1/series/?timezone=UTC",
        data={
            "title": "Rollback check",
            "pattern": {"kind": "all_day", "anchor_date": "2027-05-01"},
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "never"},
            },
            "reminder": {"mode": "off"},
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=f"r04-rb-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    )
    occ = create_resp.json()
    seg = RecurrenceSegment.objects.get(series_id=occ["series_id"], active_order=0)

    # Expired locator rejected with 409 OCCURRENCE_REF_STALE
    expired_ref = mint_occurrence_ref(
        user_id=seg.user_id,
        series_id=seg.series_id,
        occurrence_id=UUID(occ["id"]),
        segment_id=seg.id,
        slot_index=0,
        original_slot_date=date(2027, 5, 1),
        now=datetime.now(timezone.utc) - timedelta(hours=48),
        ttl=timedelta(hours=1),
    )
    exp_resp = client.post(
        f"/api/v1/occurrences/{occ['id']}/complete/?timezone=UTC"
        f"&occurrence_ref={expired_ref}",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION="1",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert exp_resp.status_code == 409
    assert exp_resp.json()["code"] == "OCCURRENCE_REF_STALE"

    # Rollback on complete_occurrence leaves 0 states and version == 1
    def _boom() -> None:
        raise RuntimeError("Injected rollback")

    with pytest.raises(RuntimeError, match="Injected rollback"):
        complete_occurrence(
            session_key=session_key,
            occurrence_id=UUID(occ["id"]),
            occurrence_ref=occ["occurrence_ref"],
            expected_version=1,
            display_tz=timezone.utc,  # type: ignore[arg-type]
            before_commit_hook=_boom,
        )

    assert OccurrenceState.objects.count() == 0
    assert RecurringSeries.objects.get(id=occ["series_id"]).version == 1

    # Complete normally, then rollback reopen -> stays completed at version 2
    comp = complete_occurrence(
        session_key=session_key,
        occurrence_id=UUID(occ["id"]),
        occurrence_ref=occ["occurrence_ref"],
        expected_version=1,
        display_tz=timezone.utc,  # type: ignore[arg-type]
    )
    with pytest.raises(RuntimeError, match="Injected rollback"):
        reopen_occurrence(
            session_key=session_key,
            occurrence_id=UUID(occ["id"]),
            occurrence_ref=comp["occurrence_ref"],
            expected_version=2,
            display_tz=timezone.utc,  # type: ignore[arg-type]
            before_commit_hook=_boom,
        )

    assert OccurrenceState.objects.get(occurrence_id=occ["id"]).status == "completed"
    assert RecurringSeries.objects.get(id=occ["series_id"]).version == 2
