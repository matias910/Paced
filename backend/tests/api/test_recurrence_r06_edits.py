"""R06 real PostgreSQL tests for scoped recurrence edits & transitions."""

from __future__ import annotations

from datetime import timezone
from uuid import UUID, uuid4

import pytest
from django.test import Client

from apps.accounts.services import create_account
from apps.tasks.models import (
    OccurrenceState,
    RecurrenceSegment,
    RecurrenceSegmentSource,
    RecurringSeries,
    Task,
)
from apps.tasks.recurrence.edits import commit_occurrence_edit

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


def _plan_and_commit_edit(
    client: Client,
    csrf: str,
    occ: dict,
    *,
    scope: str,
    changes: dict,
    version: str,
    idem_key: str | None = None,
):
    plan = client.post(
        f"/api/v1/occurrences/{occ['id']}/plan/?timezone=UTC"
        f"&occurrence_ref={occ['occurrence_ref']}",
        data={"operation": "edit", "scope": scope, "changes": changes},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION=version,
        secure=True,
        **HTTPS_HEADERS,
    )
    assert plan.status_code == 200, plan.json()
    token = plan.json()["confirmation_token"]
    commit = client.post(
        f"/api/v1/occurrences/{occ['id']}/edit/?timezone=UTC"
        f"&occurrence_ref={occ['occurrence_ref']}",
        data={"confirmation_token": token, "confirmed": True},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION=version,
        HTTP_IDEMPOTENCY_KEY=idem_key or f"r06-edit-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    )
    return plan.json(), commit


def test_edit_this_scope_and_idempotent_replay() -> None:
    client, csrf = _login_client(f"r06-this-{uuid4().hex[:8]}@example.com")
    created = client.post(
        "/api/v1/series/?timezone=UTC",
        data={
            "title": "Daily standup",
            "pattern": {"kind": "all_day", "anchor_date": "2027-07-01"},
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 4},
            },
            "reminder": {"mode": "off"},
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=f"r06-c-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    ).json()

    idem_key = f"r06-replay-{uuid4().hex}"
    plan, commit = _plan_and_commit_edit(
        client,
        csrf,
        created,
        scope="this",
        changes={
            "title": "Special standup",
            "schedule": {"kind": "all_day", "date": "2027-07-10"},
        },
        version="1",
        idem_key=idem_key,
    )
    assert commit.status_code == 200
    body = commit.json()
    assert body["version"] == "2"
    assert body["refresh_required"] is True
    assert body["activity"]["id"] == created["id"]
    assert body["activity"]["title"] == "Special standup"
    assert body["activity"]["schedule"] == {"kind": "all_day", "date": "2027-07-10"}

    # Segment default remains untouched
    seg = RecurrenceSegment.objects.get(series_id=created["series_id"], active_order=0)
    assert seg.title == "Daily standup"
    # Semantic generation bumped because schedule changed
    series = RecurringSeries.objects.get(id=created["series_id"])
    assert series.reminder_semantic_generation == 2

    # Idempotent replay returns identical result without bumping version
    replay = client.post(
        f"/api/v1/occurrences/{created['id']}/edit/?timezone=UTC"
        f"&occurrence_ref={created['occurrence_ref']}",
        data={"confirmation_token": plan["confirmation_token"], "confirmed": True},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION="1",
        HTTP_IDEMPOTENCY_KEY=idem_key,
        secure=True,
        **HTTPS_HEADERS,
    )
    assert replay.status_code == 200
    assert replay.json()["version"] == "2"
    assert RecurringSeries.objects.get(id=created["series_id"]).version == 2


def test_edit_following_split_preserves_identity_and_earlier_defaults() -> None:
    client, csrf = _login_client(f"r06-split-{uuid4().hex[:8]}@example.com")
    created = client.post(
        "/api/v1/series/?timezone=UTC",
        data={
            "title": "Phase 1 title",
            "pattern": {"kind": "all_day", "anchor_date": "2027-08-01"},
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 5},
            },
            "reminder": {"mode": "off"},
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=f"r06-sp-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    ).json()

    # Complete slot 0 (Aug 1) so slot 1 (Aug 2) surfaces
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
    slot1 = next(a for a in acts if a["schedule"]["date"] == "2027-08-02")
    slot1_id_before = slot1["id"]

    # Edit slot 1 with scope="following" -> splits segment into [0,1) and [1,None)
    _, commit = _plan_and_commit_edit(
        client,
        csrf,
        slot1,
        scope="following",
        changes={"title": "Phase 2 title"},
        version="2",
    )
    assert commit.status_code == 200
    body = commit.json()
    # Canonical UUIDv5 identity of slot 1 preserved across the split via copy edge!
    assert body["activity"]["id"] == slot1_id_before
    assert body["activity"]["title"] == "Phase 2 title"

    live_segs = list(
        RecurrenceSegment.objects.filter(
            series_id=created["series_id"], active_order__isnull=False
        ).order_by("active_order")
    )
    assert len(live_segs) == 2
    assert live_segs[0].title == "Phase 1 title"
    assert live_segs[1].title == "Phase 2 title"
    assert (
        RecurrenceSegmentSource.objects.filter(
            series_id=created["series_id"], match_mode="copy"
        ).count()
        == 2
    )


def test_edit_all_structural_detaches_completed_and_preserves_survivor_identity() -> (
    None
):
    client, csrf = _login_client(f"r06-struct-{uuid4().hex[:8]}@example.com")
    created = client.post(
        "/api/v1/series/?timezone=UTC",
        data={
            "title": "Workout",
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
        HTTP_IDEMPOTENCY_KEY=f"r06-st-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    ).json()

    # Complete slot 0 (Sep 1) AND slot 1 (Sep 2)
    c0 = client.post(
        f"/api/v1/occurrences/{created['id']}/complete/?timezone=UTC"
        f"&occurrence_ref={created['occurrence_ref']}",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION="1",
        secure=True,
        **HTTPS_HEADERS,
    ).json()
    acts1 = [
        e["activity"]
        for e in client.get("/api/v1/activities/?timezone=UTC", secure=True).json()[
            "results"
        ]
    ]
    slot1 = next(a for a in acts1 if a["schedule"]["date"] == "2027-09-02")
    c1 = client.post(
        f"/api/v1/occurrences/{slot1['id']}/complete/?timezone=UTC"
        f"&occurrence_ref={slot1['occurrence_ref']}",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_X_EXPECTED_VERSION="2",
        secure=True,
        **HTTPS_HEADERS,
    ).json()

    # Structural edit: interval 1 -> 2 (Sep 1 & Sep 3 survive; completed Sep 2 removed!)
    plan, commit = _plan_and_commit_edit(
        client,
        csrf,
        c0,
        scope="all",
        changes={"rule_patch": {"interval": 2}},
        version="3",
    )
    assert plan["detached_protected_count"] == 1
    assert commit.status_code == 200
    body = commit.json()
    # Surviving Sep 1 retains exact original UUIDv5 identity & completed status!
    assert body["activity"]["id"] == created["id"]
    assert body["activity"]["status"] == "completed"

    # Removed completed Sep 2 was preserved as an independent completed standalone Task!
    detached = Task.objects.get(detached_from_occurrence_id=c1["id"])
    assert detached.status == "completed"
    assert detached.title == "Workout"
    assert OccurrenceState.objects.get(occurrence_id=c1["id"]).disposition == "detached"


def test_edit_commit_rollback_leaves_zero_partial_mutations() -> None:
    email = f"r06-rb-{uuid4().hex[:8]}@example.com"
    client, csrf = _login_client(email)
    session_key = client.cookies["__Host-paced_session"].value

    created = client.post(
        "/api/v1/series/?timezone=UTC",
        data={
            "title": "Rollback series",
            "pattern": {"kind": "all_day", "anchor_date": "2027-10-01"},
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 3},
            },
            "reminder": {"mode": "off"},
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=f"r06-rbc-{uuid4().hex}",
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

    def _boom() -> None:
        raise RuntimeError("Simulated commit failure")

    with pytest.raises(RuntimeError, match="Simulated commit failure"):
        commit_occurrence_edit(
            session_key=session_key,
            occurrence_id=UUID(created["id"]),
            occurrence_ref=created["occurrence_ref"],
            expected_version=1,
            idempotency_key=f"r06-rb-idem-{uuid4().hex}",
            confirmation_token=plan["confirmation_token"],
            display_timezone="UTC",
            display_tz=timezone.utc,  # type: ignore[arg-type]
            before_commit_hook=_boom,
        )

    assert RecurringSeries.objects.get(id=created["series_id"]).version == 1
    assert RecurrenceSegment.objects.filter(series_id=created["series_id"]).count() == 1
