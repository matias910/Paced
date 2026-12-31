"""R10 real PostgreSQL tests for Tasks search, filters, sorting, and pagination."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.categories.models import Category
from apps.tasks.models import RecurringSeries
from apps.tasks.recurrence.resolver import load_series_resolver

pytestmark = pytest.mark.django_db(transaction=True)

HTTPS_HEADERS = {
    "HTTP_ORIGIN": "https://testserver",
    "HTTP_REFERER": "https://testserver/tasks",
}


def _register_client(email: str, password: str = "Str0ngPass!2026") -> APIClient:
    client = APIClient(enforce_csrf_checks=True)
    csrf = client.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    resp = client.post(
        "/api/v1/auth/register/",
        {"email": email, "password": password, "password_confirmation": password},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf,
        **HTTPS_HEADERS,
    )
    assert resp.status_code == 201, resp.content
    client._csrf = client.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    return client


def _headers(client: APIClient, *, version: str | None = None, idem: bool = False):
    h = {**HTTPS_HEADERS, "HTTP_X_CSRFTOKEN": client._csrf}
    if version is not None:
        h["HTTP_X_EXPECTED_VERSION"] = str(version)
    if idem:
        h["HTTP_IDEMPOTENCY_KEY"] = str(uuid.uuid4())
    return h


def _create_task(client: APIClient, **kwargs) -> dict:
    body = {
        "title": kwargs["title"],
        "schedule": kwargs.get("schedule", {"kind": "unscheduled"}),
        "reminder": {"mode": "off"},
    }
    for key in ("description", "category_id", "priority", "effort"):
        if key in kwargs and kwargs[key] is not None:
            body[key] = kwargs[key]
    resp = client.post(
        "/api/v1/tasks/?timezone=UTC",
        body,
        format="json",
        secure=True,
        **_headers(client, idem=True),
    )
    assert resp.status_code == 201, resp.content
    return resp.json()


def test_r10_missing_values_always_last_and_stable_uuid_tie_break():
    client = _register_client("r10-sort@example.com")

    # Priority: high, low, missing (None)
    t_high = _create_task(client, title="P-High", priority="high", effort="low")
    t_low = _create_task(client, title="P-Low", priority="low", effort="high")
    t_none = _create_task(
        client, title="P-None"
    )  # priority=None, effort=None, unscheduled

    # Priority ASC: low -> high -> None (missing LAST!)
    asc = client.get(
        "/api/v1/activities/?timezone=UTC&sort=priority&direction=asc", secure=True
    ).json()["results"]
    assert [e["activity"]["id"] for e in asc] == [
        t_low["id"],
        t_high["id"],
        t_none["id"],
    ]

    # Priority DESC: high -> low -> None (missing STILL LAST!)
    desc = client.get(
        "/api/v1/activities/?timezone=UTC&sort=priority&direction=desc", secure=True
    ).json()["results"]
    assert [e["activity"]["id"] for e in desc] == [
        t_high["id"],
        t_low["id"],
        t_none["id"],
    ]

    # Effort DESC: high (t_low) -> low (t_high) -> None (t_none STILL LAST!)
    eff_desc = client.get(
        "/api/v1/activities/?timezone=UTC&sort=effort&direction=desc", secure=True
    ).json()["results"]
    assert [e["activity"]["id"] for e in eff_desc] == [
        t_low["id"],
        t_high["id"],
        t_none["id"],
    ]

    # Due date DESC: scheduled first (latest -> earliest), unscheduled LAST!
    t_early = _create_task(
        client, title="Early", schedule={"kind": "all_day", "date": "2027-06-01"}
    )
    t_late = _create_task(
        client, title="Late", schedule={"kind": "all_day", "date": "2027-06-10"}
    )
    due_desc = client.get(
        "/api/v1/activities/?timezone=UTC&sort=due_at&direction=desc", secure=True
    ).json()["results"]
    ids_due = [e["activity"]["id"] for e in due_desc]
    assert ids_due[:2] == [t_late["id"], t_early["id"]]
    # All 3 unscheduled tasks are strictly after scheduled tasks, ordered by UUID asc!
    assert ids_due[2:] == sorted([t_high["id"], t_low["id"], t_none["id"]])


def test_r10_and_combined_search_filters_date_overlap_and_exact_counters():
    client = _register_client("r10-filters@example.com")
    user = User.objects.get(email="r10-filters@example.com")
    work = Category.objects.create(user=user, name="Work")
    home = Category.objects.create(user=user, name="Home")

    # 1. Matches search + work + high + date overlap (cross-midnight touching June 5)
    t_match = _create_task(
        client,
        title="Quarterly budget review",
        description="Prepare Q3 slides",
        category_id=str(work.id),
        priority="high",
        effort="medium",
        schedule={
            "kind": "timed",
            "start_at": "2027-06-04T23:00:00Z",
            "due_at": "2027-06-05T01:00:00Z",
        },
    )
    # 2. Wrong category
    _create_task(
        client,
        title="Budget groceries",
        category_id=str(home.id),
        priority="high",
        effort="medium",
        schedule={"kind": "all_day", "date": "2027-06-05"},
    )
    # 3. Unscheduled task (excluded by date filter, included in exact overview!)
    _create_task(client, title="Unscheduled budget note", category_id=str(work.id))

    # AND-combined filter: search + category + priority + effort + date overlap
    filtered = client.get(
        f"/api/v1/activities/?timezone=UTC&search=BUDGET&category={work.id}"
        "&priority=high&effort=medium&start_date=2027-06-05&end_date=2027-06-06",
        secure=True,
    )
    assert filtered.status_code == 200
    assert [e["activity"]["id"] for e in filtered.json()["results"]] == [t_match["id"]]

    # Exact workspace counters from /overview/ are independent of active filters!
    ov = client.get("/api/v1/overview/?timezone=UTC", secure=True).json()
    assert ov["pending"] == 3
    assert ov["completed"] == 0


def test_r10_moved_recurring_occurrence_matches_date_filter_and_pagination():
    client = _register_client("r10-moved@example.com")
    user = User.objects.get(email="r10-moved@example.com")

    created = client.post(
        "/api/v1/series/?timezone=UTC",
        {
            "title": "Weekly retro",
            "pattern": {"kind": "all_day", "anchor_date": "2027-05-01"},
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 4},
            },
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        **_headers(client, idem=True),
    ).json()

    # Move slot 0 (May 1) to June 15 -> must match date filter [June 15, June 16)
    series = RecurringSeries.objects.get(pk=created["series_id"])
    resolver = load_series_resolver(user_id=user.id, series_id=series.id)
    occ0 = resolver.resolve_live_slot(
        resolver.live_segments[0],
        0,
        now=datetime.now(timezone.utc),
        display_tz=ZoneInfo("UTC"),
    )
    assert occ0 is not None
    plan = client.post(
        f"/api/v1/occurrences/{occ0.occurrence_id}/plan/?timezone=UTC"
        f"&occurrence_ref={occ0.occurrence_ref}",
        {
            "operation": "edit",
            "scope": "this",
            "changes": {"schedule": {"kind": "all_day", "date": "2027-06-15"}},
        },
        format="json",
        secure=True,
        **_headers(client, version=str(series.version)),
    ).json()
    assert (
        client.post(
            f"/api/v1/occurrences/{occ0.occurrence_id}/edit/?timezone=UTC"
            f"&occurrence_ref={occ0.occurrence_ref}",
            {"confirmation_token": plan["confirmation_token"], "confirmed": True},
            format="json",
            secure=True,
            **_headers(client, version=plan["expected_version"], idem=True),
        ).status_code
        == 200
    )

    june = client.get(
        "/api/v1/activities/?timezone=UTC&start_date=2027-06-15&end_date=2027-06-16",
        secure=True,
    ).json()["results"]
    assert [e["activity"]["id"] for e in june] == [str(occ0.occurrence_id)]
    assert june[0]["activity"]["schedule"] == {"kind": "all_day", "date": "2027-06-15"}
