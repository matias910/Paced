"""R08 real PostgreSQL tests for workspace collections, overview, and cursor."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.categories.models import Category
from apps.tasks.models import RecurringSeries
from apps.tasks.recurrence.calendar import derive_occurrence_id
from apps.tasks.recurrence.locators import mint_occurrence_ref
from apps.tasks.recurrence.resolver import load_series_resolver
from apps.tasks.workspace import CursorStaleError, query_activities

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
        "title": kwargs.get("title", "Standalone task"),
        "schedule": kwargs.get("schedule", {"kind": "unscheduled"}),
        "reminder": {"mode": "off"},
    }
    for key in ("description", "category_id", "priority", "effort"):
        if key in kwargs:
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


def _create_series(
    client: APIClient,
    *,
    title: str,
    pattern: dict,
    rule: dict,
    priority: str | None = None,
    category_id: str | None = None,
) -> dict:
    body: dict = {
        "title": title,
        "pattern": pattern,
        "rule": rule,
        "reminder": {"mode": "off"},
    }
    if priority:
        body["priority"] = priority
    if category_id:
        body["category_id"] = category_id
    resp = client.post(
        "/api/v1/series/?timezone=UTC",
        body,
        format="json",
        secure=True,
        **_headers(client, idem=True),
    )
    assert resp.status_code == 201, resp.content
    return resp.json()


def _slot_coords(user_id: uuid.UUID, series_id: str, slot_date: date):
    series = RecurringSeries.objects.get(pk=series_id)
    resolver = load_series_resolver(user_id=user_id, series_id=series.id)
    now = datetime.now(timezone.utc)
    seg = resolver.live_segments[0]
    idx = (slot_date - seg.anchor_date).days
    occ = resolver.resolve_live_slot(seg, idx, now=now, display_tz=ZoneInfo("UTC"))
    if occ is not None:
        return str(occ.occurrence_id), occ.occurrence_ref, str(series.version)
    occ_id = derive_occurrence_id(seg.id, slot_date)
    ref = mint_occurrence_ref(
        user_id=user_id,
        series_id=series.id,
        occurrence_id=occ_id,
        segment_id=seg.id,
        slot_index=idx,
        original_slot_date=slot_date,
        now=now,
    )
    return str(occ_id), ref, str(series.version)


def test_timeline_range_validation_overlap_boundaries_and_moved_in_overrides():
    client = _register_client("r08-timeline@example.com")
    user = User.objects.get(email="r08-timeline@example.com")

    # Validation: 3-day range rejected, non-Monday 7-day range rejected
    assert (
        client.get(
            "/api/v1/timeline/?timezone=UTC&start_date=2027-06-07&end_date=2027-06-10",
            secure=True,
        ).status_code
        == 400
    )
    # 2027-06-08 is Tuesday -> weekly range must start Monday
    assert (
        client.get(
            "/api/v1/timeline/?timezone=UTC&start_date=2027-06-08&end_date=2027-06-15",
            secure=True,
        ).status_code
        == 400
    )

    # Cross-midnight task: June 6 23:00Z -> June 7 01:00Z (overlaps June 7)
    cross = _create_task(
        client,
        title="Cross midnight",
        schedule={
            "kind": "timed",
            "start_at": "2027-06-06T23:00:00Z",
            "due_at": "2027-06-07T01:00:00Z",
        },
    )
    # Boundary task ending EXACTLY at June 7 00:00Z -> excluded (half-open!)
    _create_task(
        client,
        title="Ends at midnight",
        schedule={
            "kind": "timed",
            "start_at": "2027-06-06T22:00:00Z",
            "due_at": "2027-06-07T00:00:00Z",
        },
    )
    # Boundary task starting EXACTLY at June 8 00:00Z -> excluded from June 7 day view!
    _create_task(
        client,
        title="Starts next midnight",
        schedule={
            "kind": "timed",
            "start_at": "2027-06-08T00:00:00Z",
            "due_at": "2027-06-08T01:00:00Z",
        },
    )

    # Infinite daily series starting June 1 -> week view [June 7, June 14) has 7 slots!
    _create_series(
        client,
        title="Infinite daily",
        pattern={"kind": "all_day", "anchor_date": "2027-06-01"},
        rule={"frequency": "daily", "interval": 1, "end": {"kind": "never"}},
    )

    # Second series ended May 20, with one occurrence moved INTO June 7!
    ended = _create_series(
        client,
        title="Moved-in series",
        pattern={"kind": "all_day", "anchor_date": "2027-05-18"},
        rule={
            "frequency": "daily",
            "interval": 1,
            "end": {"kind": "count", "count": 3},
        },
    )
    occ_id, occ_ref, ver = _slot_coords(user.id, ended["series_id"], date(2027, 5, 19))
    plan = client.post(
        f"/api/v1/occurrences/{occ_id}/plan/?timezone=UTC&occurrence_ref={occ_ref}",
        {
            "operation": "edit",
            "scope": "this",
            "changes": {"schedule": {"kind": "all_day", "date": "2027-06-07"}},
        },
        format="json",
        secure=True,
        **_headers(client, version=ver),
    ).json()
    commit = client.post(
        f"/api/v1/occurrences/{occ_id}/edit/?timezone=UTC&occurrence_ref={occ_ref}",
        {"confirmation_token": plan["confirmation_token"], "confirmed": True},
        format="json",
        secure=True,
        **_headers(client, version=plan["expected_version"], idem=True),
    )
    assert commit.status_code == 200

    # Day view: 2027-06-07 -> 2027-06-08
    day_resp = client.get(
        "/api/v1/timeline/?timezone=UTC&start_date=2027-06-07&end_date=2027-06-08",
        secure=True,
    )
    assert day_resp.status_code == 200
    assert day_resp["Cache-Control"] == "no-store"
    day_body = day_resp.json()
    assert day_body["display_timezone"] == "UTC"
    titles = [item["title"] for item in day_body["results"]]
    ids = [item["id"] for item in day_body["results"]]
    assert len(ids) == len(set(ids))  # Zero duplicates
    assert cross["id"] in ids
    assert "Ends at midnight" not in titles
    assert "Starts next midnight" not in titles
    assert "Infinite daily" in titles
    assert "Moved-in series" in titles

    # Week view: Monday 2027-06-07 -> Monday 2027-06-14
    week_resp = client.get(
        "/api/v1/timeline/?timezone=UTC&start_date=2027-06-07&end_date=2027-06-14",
        secure=True,
    )
    assert week_resp.status_code == 200
    week_items = week_resp.json()["results"]
    inf_items = [i for i in week_items if i["title"] == "Infinite daily"]
    assert len(inf_items) == 7


def test_inbox_overdue_and_overview_exact_counters():
    client = _register_client("r08-overview@example.com")
    user = User.objects.get(email="r08-overview@example.com")

    # 1. Pending unscheduled (Inbox) + completed unscheduled (NOT in Inbox)
    inbox_task = _create_task(client, title="Inbox item")
    comp_inbox = _create_task(client, title="Completed inbox item")
    assert (
        client.post(
            f"/api/v1/tasks/{comp_inbox['id']}/complete/?timezone=UTC",
            {},
            format="json",
            secure=True,
            **_headers(client, version=comp_inbox["version"]),
        ).status_code
        == 200
    )

    # 2. Overdue standalone task (in the past)
    overdue_standalone = _create_task(
        client,
        title="Past standalone",
        schedule={"kind": "all_day", "date": "2020-01-10"},
    )

    # 3. Past daily series with 3 occurrences (complete 1 -> 2 remain overdue)
    past_series = _create_series(
        client,
        title="Past series",
        pattern={"kind": "all_day", "anchor_date": "2020-01-01"},
        rule={
            "frequency": "daily",
            "interval": 1,
            "end": {"kind": "count", "count": 3},
        },
    )
    occ1_id, occ1_ref, ver = _slot_coords(
        user.id, past_series["series_id"], date(2020, 1, 1)
    )
    assert (
        client.post(
            f"/api/v1/occurrences/{occ1_id}/complete/?timezone=UTC&occurrence_ref={occ1_ref}",
            {},
            format="json",
            secure=True,
            **_headers(client, version=ver),
        ).status_code
        == 200
    )

    # 4. Future infinite series -> 1 pending representative (no infinite count!)
    _create_series(
        client,
        title="Future infinite",
        pattern={"kind": "all_day", "anchor_date": "2028-01-01"},
        rule={"frequency": "daily", "interval": 1, "end": {"kind": "never"}},
    )

    # Check /inbox/
    inbox_resp = client.get("/api/v1/inbox/?timezone=UTC", secure=True)
    assert inbox_resp.status_code == 200
    inbox_ids = [i["id"] for i in inbox_resp.json()["results"]]
    assert inbox_ids == [inbox_task["id"]]

    # Check /overdue/ -> 1 standalone + 2 recurring = 3 overdue
    overdue_resp = client.get("/api/v1/overdue/?timezone=UTC", secure=True)
    assert overdue_resp.status_code == 200
    overdue_items = overdue_resp.json()["results"]
    assert len(overdue_items) == 3
    assert overdue_standalone["id"] in {i["id"] for i in overdue_items}

    # Check /overview/ exact counters:
    # completed = 1 standalone + 1 recurring = 2
    # overdue = 1 standalone + 2 recurring = 3
    # pending = 1 inbox + 1 overdue standalone + 2 overdue recurring + 1 future rep = 5
    ov_resp = client.get("/api/v1/overview/?timezone=UTC", secure=True)
    assert ov_resp.status_code == 200
    assert ov_resp["Cache-Control"] == "no-store"
    ov = ov_resp.json()
    assert ov["display_timezone"] == "UTC"
    assert ov["completed"] == 2
    assert ov["overdue"] == 3
    assert ov["pending"] == 5


def test_activities_pagination_filters_and_cursor_stale_rejections():
    owner_client = _register_client("r08-cursor-owner@example.com")
    other_client = _register_client("r08-cursor-other@example.com")
    owner = User.objects.get(email="r08-cursor-owner@example.com")
    cat = Category.objects.create(user=owner, name="Health")

    # Standalone task + series with 4 completed occurrences + 1 pending upcoming
    _create_task(owner_client, title="Alpha standalone", priority="high")
    series = _create_series(
        owner_client,
        title="Beta workout",
        pattern={"kind": "all_day", "anchor_date": "2027-07-01"},
        rule={
            "frequency": "daily",
            "interval": 1,
            "end": {"kind": "count", "count": 5},
        },
        category_id=str(cat.id),
        priority="medium",
    )
    for day in (1, 2, 3, 4):
        oid, oref, ver = _slot_coords(owner.id, series["series_id"], date(2027, 7, day))
        r = owner_client.post(
            f"/api/v1/occurrences/{oid}/complete/?timezone=UTC&occurrence_ref={oref}",
            {},
            format="json",
            secure=True,
            **_headers(owner_client, version=ver),
        )
        assert r.status_code == 200

    # Page 1 (page_size=2): all non-paginated + first 2 completed recurring!
    # PLUS first 2 completed recurring occurrences!
    p1_resp = owner_client.get(
        "/api/v1/activities/?timezone=UTC&sort=due_at&direction=asc&page_size=2",
        secure=True,
    )
    assert p1_resp.status_code == 200
    p1 = p1_resp.json()
    assert p1["snapshot"]
    assert p1["next_cursor"] is not None
    assert len(p1["results"]) == 4  # 2 non-paginated + 2 completed recurring

    # Page 2 continuation -> ONLY the remaining 2 completed recurring items!
    cursor1 = p1["next_cursor"]
    p2_resp = owner_client.get(
        f"/api/v1/activities/?timezone=UTC&sort=due_at&direction=asc&page_size=2&cursor={cursor1}",
        secure=True,
    )
    assert p2_resp.status_code == 200
    p2 = p2_resp.json()
    assert p2["next_cursor"] is None
    assert len(p2["results"]) == 2
    assert all(
        e["activity"]["type"] == "recurring_occurrence"
        and e["activity"]["status"] == "completed"
        for e in p2["results"]
    )

    # Combined across pages: exact global positions 0..5, zero duplicates/missing!
    all_entries = p1["results"] + p2["results"]
    positions = sorted(int(e["position"]) for e in all_entries)
    assert positions == [0, 1, 2, 3, 4, 5]
    all_ids = [e["activity"]["id"] for e in all_entries]
    assert len(all_ids) == len(set(all_ids)) == 6

    # Filter test: category=uncategorized returns only Alpha standalone
    uncat = owner_client.get(
        "/api/v1/activities/?timezone=UTC&category=uncategorized",
        secure=True,
    ).json()
    assert [e["activity"]["title"] for e in uncat["results"]] == ["Alpha standalone"]

    # Cursor rejection 1: tampered cursor -> 409 CURSOR_STALE
    tampered = owner_client.get(
        f"/api/v1/activities/?timezone=UTC&sort=due_at&direction=asc&cursor={cursor1}x",
        secure=True,
    )
    assert tampered.status_code == 409
    assert tampered.json()["code"] == "CURSOR_STALE"

    # Cursor rejection 2: mismatched query filter/sort -> 409 CURSOR_STALE
    mismatch = owner_client.get(
        f"/api/v1/activities/?timezone=UTC&sort=title&direction=asc&cursor={cursor1}",
        secure=True,
    )
    assert mismatch.status_code == 409
    assert mismatch.json()["code"] == "CURSOR_STALE"

    # Cursor rejection 3: wrong owner -> 409 CURSOR_STALE
    wrong_owner = other_client.get(
        f"/api/v1/activities/?timezone=UTC&sort=due_at&direction=asc&cursor={cursor1}",
        secure=True,
    )
    assert wrong_owner.status_code == 409
    assert wrong_owner.json()["code"] == "CURSOR_STALE"

    # Cursor rejection 4: 15-minute TTL expiry -> CursorStaleError
    session_key = next(
        m.value for name, m in owner_client.cookies.items() if "session" in name
    )
    future_16m = datetime.now(timezone.utc) + timedelta(minutes=16)
    with pytest.raises(CursorStaleError):
        query_activities(
            session_key=session_key,
            display_timezone="UTC",
            display_tz=ZoneInfo("UTC"),
            sort_by="due_at",
            direction="asc",
            cursor=cursor1,
            now_fn=lambda: future_16m,
        )

    # Cursor rejection 5: projection drift after mutation -> 409 CURSOR_STALE
    _create_task(owner_client, title="Drift trigger")
    drifted = owner_client.get(
        f"/api/v1/activities/?timezone=UTC&sort=due_at&direction=asc&cursor={cursor1}",
        secure=True,
    )
    assert drifted.status_code == 409
    assert drifted.json()["code"] == "CURSOR_STALE"


def test_workspace_queries_are_constant_o1_batches():
    """Verify O(1) constant SQL query count regardless of number of series/tasks."""
    client = _register_client("r08-o1-batch@example.com")

    def _measure_queries() -> dict[str, int]:
        counts = {}
        for name, url in (
            (
                "timeline",
                "/api/v1/timeline/?timezone=UTC&start_date=2027-08-02&end_date=2027-08-09",
            ),
            ("overdue", "/api/v1/overdue/?timezone=UTC"),
            ("activities", "/api/v1/activities/?timezone=UTC"),
            ("overview", "/api/v1/overview/?timezone=UTC"),
        ):
            with CaptureQueriesContext(connection) as ctx:
                resp = client.get(url, secure=True)
                assert resp.status_code == 200
            counts[name] = len(ctx.captured_queries)
        return counts

    # Create 1 series + 1 task
    _create_task(
        client, title="Task 0", schedule={"kind": "all_day", "date": "2027-08-03"}
    )
    _create_series(
        client,
        title="Series 0",
        pattern={"kind": "all_day", "anchor_date": "2027-08-01"},
        rule={"frequency": "daily", "interval": 1, "end": {"kind": "never"}},
    )
    small_counts = _measure_queries()

    # Add 9 more series + 9 more tasks (10x scale)
    for i in range(1, 10):
        _create_task(
            client,
            title=f"Task {i}",
            schedule={"kind": "all_day", "date": "2027-08-03"},
        )
        _create_series(
            client,
            title=f"Series {i}",
            pattern={"kind": "all_day", "anchor_date": "2027-08-01"},
            rule={"frequency": "daily", "interval": 1, "end": {"kind": "never"}},
        )
    large_counts = _measure_queries()

    # Strictly constant O(1) SQL queries — zero N+1!
    assert large_counts == small_counts
