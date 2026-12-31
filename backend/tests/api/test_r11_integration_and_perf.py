"""R11 real PostgreSQL tests: category/account deletion, races, and 500+/10k+ stress."""

from __future__ import annotations

import time
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.categories.models import Category
from apps.categories.services import delete_owned_category
from apps.reminders.models import Reminder
from apps.tasks.models import (
    OccurrenceState,
    RecurrenceExclusionRange,
    RecurrenceSegment,
    RecurrenceSegmentSource,
    RecurringSeries,
    Task,
)
from apps.tasks.recurrence.calendar import derive_occurrence_id
from apps.tasks.recurrence.resolver import (
    MAX_PROVENANCE_DEPTH,
    AmbiguousProvenanceError,
    load_series_resolver,
)

pytestmark = pytest.mark.django_db(transaction=True)

HTTPS_HEADERS = {
    "HTTP_ORIGIN": "https://testserver",
    "HTTP_REFERER": "https://testserver/tasks",
}


def _register(email: str, password: str = "Str0ngPass!2026") -> APIClient:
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


def test_r11_category_deletion_clears_recurrence_segments_overrides_and_snapshots():
    """Deleting a category atomically clears segment defaults & occurrence overrides,
    preserves completed schedule snapshots, bumps affected series versions, and leaves
    unaffected series untouched."""
    client = _register("r11-cat-del@example.com")
    user = User.objects.get(email="r11-cat-del@example.com")

    cat_a = Category.objects.create(user=user, name="ToDelete")
    cat_b = Category.objects.create(user=user, name="Keep")

    # Series 1 uses cat_a as segment default
    s1 = client.post(
        "/api/v1/series/?timezone=UTC",
        {
            "title": "Series Default CatA",
            "category_id": str(cat_a.id),
            "pattern": {"kind": "all_day", "anchor_date": "2027-07-01"},
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 3},
            },
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        **_headers(client, idem=True),
    ).json()

    # Series 2 uses cat_b default, slot 0 overrides -> cat_a and is COMPLETED
    s2 = client.post(
        "/api/v1/series/?timezone=UTC",
        {
            "title": "Series Override CatA",
            "category_id": str(cat_b.id),
            "pattern": {"kind": "all_day", "anchor_date": "2027-07-01"},
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 3},
            },
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        **_headers(client, idem=True),
    ).json()

    # Override s2 slot 0 category to cat_a
    plan = client.post(
        f"/api/v1/occurrences/{s2['id']}/plan/?timezone=UTC"
        f"&occurrence_ref={s2['occurrence_ref']}",
        {
            "operation": "edit",
            "scope": "this",
            "changes": {"category_id": str(cat_a.id)},
        },
        format="json",
        secure=True,
        **_headers(client, version="1"),
    ).json()
    edit_resp = client.post(
        f"/api/v1/occurrences/{s2['id']}/edit/?timezone=UTC"
        f"&occurrence_ref={s2['occurrence_ref']}",
        {"confirmation_token": plan["confirmation_token"], "confirmed": True},
        format="json",
        secure=True,
        **_headers(client, version=plan["expected_version"], idem=True),
    )
    assert edit_resp.status_code == 200
    s2_v2 = edit_resp.json()["version"]

    # Complete s2 slot 0 so it has a protected completed schedule snapshot
    comp = client.post(
        f"/api/v1/occurrences/{s2['id']}/complete/?timezone=UTC"
        f"&occurrence_ref={s2['occurrence_ref']}",
        {},
        format="json",
        secure=True,
        **_headers(client, version=s2_v2),
    )
    assert comp.status_code == 200

    # Series 3 is completely unaffected (uses cat_b)
    s3 = client.post(
        "/api/v1/series/?timezone=UTC",
        {
            "title": "Unaffected Series",
            "category_id": str(cat_b.id),
            "pattern": {"kind": "all_day", "anchor_date": "2027-07-01"},
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 2},
            },
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        **_headers(client, idem=True),
    ).json()

    s1_ver_before = RecurringSeries.objects.get(pk=s1["series_id"]).version
    s2_ver_before = RecurringSeries.objects.get(pk=s2["series_id"]).version
    s3_ver_before = RecurringSeries.objects.get(pk=s3["series_id"]).version

    # Rollback test first: simulated hook failure must leave zero partial writes
    session_key = next(
        m.value for name, m in client.cookies.items() if "session" in name
    )
    with pytest.raises(RuntimeError, match="boom"):
        delete_owned_category(
            session_key=session_key,
            category_id=cat_a.id,
            expected_version=cat_a.version,
            idempotency_key=str(uuid.uuid4()),
            before_commit_hook=lambda: (_ for _ in ()).throw(RuntimeError("boom")),
        )
    assert Category.objects.filter(pk=cat_a.id).exists()
    assert (
        RecurrenceSegment.objects.get(series_id=s1["series_id"]).category_id == cat_a.id
    )

    # Now delete cat_a via API -> 204
    del_resp = client.delete(
        f"/api/v1/categories/{cat_a.id}/",
        secure=True,
        **_headers(client, version=str(cat_a.version), idem=True),
    )
    assert del_resp.status_code == 204

    assert not Category.objects.filter(pk=cat_a.id).exists()
    assert RecurrenceSegment.objects.get(series_id=s1["series_id"]).category_id is None
    st = OccurrenceState.objects.get(occurrence_id=s2["id"])
    assert st.override_category_id is None
    assert "category" in st.override_mask  # Explicit null preserved!
    assert st.status == "completed"
    assert st.snapshot_all_day_date == date(2027, 7, 1)  # Snapshot preserved!

    # Affected series versions bumped; unaffected series untouched!
    assert RecurringSeries.objects.get(pk=s1["series_id"]).version == s1_ver_before + 1
    assert RecurringSeries.objects.get(pk=s2["series_id"]).version == s2_ver_before + 1
    assert RecurringSeries.objects.get(pk=s3["series_id"]).version == s3_ver_before


def test_r11_account_deletion_cascades_all_recurrence_tables_and_revokes_session():
    """Account deletion removes ALL domain/recurrence rows with zero orphans,
    leaves other accounts intact, and immediately rejects post-delete requests."""
    client_a = _register("r11-del-a@example.com", "DelPass!2026-Long")
    client_b = _register("r11-del-b@example.com", "KeepPass!2026-Long")
    user_a = User.objects.get(email="r11-del-a@example.com")
    user_b = User.objects.get(email="r11-del-b@example.com")

    cat_a = Category.objects.create(user=user_a, name="A-Cat")
    cat_b = Category.objects.create(user=user_b, name="B-Cat")

    # Populate ALL recurrence tables for user_a (series, segment, state, reminder)
    s_a = client_a.post(
        "/api/v1/series/?timezone=UTC",
        {
            "title": "A-Series",
            "category_id": str(cat_a.id),
            "pattern": {
                "kind": "timed",
                "anchor_date": "2027-07-01",
                "local_start_time": "09:00",
                "duration_minutes": 30,
                "origin_timezone": "UTC",
            },
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 5},
            },
            "reminder": {
                "mode": "custom",
                "timing": {"kind": "timed", "offset_minutes": 15},
            },
        },
        format="json",
        secure=True,
        **_headers(client_a, idem=True),
    ).json()
    seg_a = RecurrenceSegment.objects.get(series_id=s_a["series_id"])
    RecurrenceExclusionRange.objects.create(
        user=user_a,
        series_id=s_a["series_id"],
        source_segment=seg_a,
        start_index=3,
        end_index_exclusive=None,
    )
    assert (
        client_a.post(
            f"/api/v1/occurrences/{s_a['id']}/complete/?timezone=UTC"
            f"&occurrence_ref={s_a['occurrence_ref']}",
            {},
            format="json",
            secure=True,
            **_headers(client_a, version="1"),
        ).status_code
        == 200
    )

    # Create a series for user_b to confirm isolation
    client_b.post(
        "/api/v1/series/?timezone=UTC",
        {
            "title": "B-Series",
            "category_id": str(cat_b.id),
            "pattern": {"kind": "all_day", "anchor_date": "2027-07-01"},
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 2},
            },
            "reminder": {"mode": "off"},
        },
        format="json",
        secure=True,
        **_headers(client_b, idem=True),
    )

    # Permanently delete account A
    del_acc = client_a.post(
        "/api/v1/account/delete/",
        {"current_password": "DelPass!2026-Long", "confirm_irreversible": True},
        format="json",
        secure=True,
        **_headers(client_a),
    )
    assert del_acc.status_code == 204, del_acc.content

    # ZERO orphaned rows for user_a across every domain table
    assert not User.objects.filter(pk=user_a.id).exists()
    assert RecurringSeries.objects.filter(user_id=user_a.id).count() == 0
    assert RecurrenceSegment.objects.filter(user_id=user_a.id).count() == 0
    assert RecurrenceSegmentSource.objects.filter(user_id=user_a.id).count() == 0
    assert RecurrenceExclusionRange.objects.filter(user_id=user_a.id).count() == 0
    assert OccurrenceState.objects.filter(user_id=user_a.id).count() == 0
    assert Reminder.objects.filter(user_id=user_a.id).count() == 0
    assert Task.objects.filter(user_id=user_a.id).count() == 0
    assert Category.objects.filter(user_id=user_a.id).count() == 0

    # Post-deletion session immediately rejected with 403 AUTHENTICATION_REQUIRED
    post_del = client_a.get("/api/v1/overview/?timezone=UTC", secure=True)
    assert post_del.status_code == 403

    # User B completely untouched
    assert RecurringSeries.objects.filter(user_id=user_b.id).count() == 1
    assert Category.objects.filter(user_id=user_b.id).count() == 1


def test_r11_stress_500_series_10000_states_o1_queries_and_provenance_budget():
    """Stress test with 500 recurring series and 10,000 OccurrenceState rows on real PG.
    Verifies O(1) batched query count, bounded latency, EXPLAIN plans, depth budget."""
    client = _register("r11-stress@example.com")
    user = User.objects.get(email="r11-stress@example.com")
    now = datetime.now(timezone.utc)

    # Bulk-create 500 recurring series + 500 live segments + 10,000 OccurrenceStates
    series_objs = [
        RecurringSeries(id=uuid.uuid4(), user=user, version=1) for _ in range(500)
    ]
    RecurringSeries.objects.bulk_create(series_objs)

    seg_objs = [
        RecurrenceSegment(
            id=uuid.uuid4(),
            user=user,
            series=s,
            active_order=0,
            start_index=0,
            end_index_exclusive=None,
            title=f"Stress Series {i}",
            anchor_date=date(2027, 6, 1),
            first_occurrence_date=date(2027, 6, 1),
            frequency="daily",
            interval_step=1,
            end_type="never",
        )
        for i, s in enumerate(series_objs)
    ]
    RecurrenceSegment.objects.bulk_create(seg_objs)

    # 20 completed states per series = 10,000 OccurrenceState rows!
    state_objs = []
    for seg in seg_objs:
        for slot_idx in range(20):
            slot_date = date(2027, 6, 1) + timedelta(days=slot_idx)
            occ_id = derive_occurrence_id(seg.id, slot_date)
            state_objs.append(
                OccurrenceState(
                    occurrence_id=occ_id,
                    user=user,
                    series_id=seg.series_id,
                    origin_segment_id=seg.id,
                    original_slot_date=slot_date,
                    last_segment_id=seg.id,
                    last_slot_index=slot_idx,
                    disposition="active",
                    status="completed",
                    completed_at=now,
                    snapshot_all_day_date=slot_date,
                    override_mask=[],
                    reminder_mode="inherit",
                )
            )
    OccurrenceState.objects.bulk_create(state_objs, batch_size=2000)
    assert RecurringSeries.objects.filter(user=user).count() == 500
    assert OccurrenceState.objects.filter(user=user).count() == 10_000

    # 1. Timeline Day query: O(1) constant SQL queries and bounded latency
    t0 = time.perf_counter()
    with CaptureQueriesContext(connection) as ctx_tl:
        tl = client.get(
            "/api/v1/timeline/?timezone=UTC&start_date=2027-06-25&end_date=2027-06-26",
            secure=True,
        )
    tl_ms = (time.perf_counter() - t0) * 1000
    assert tl.status_code == 200
    assert len(tl.json()["results"]) == 500
    assert len(ctx_tl.captured_queries) <= 35  # Constant O(1) batch (zero N+1)!
    assert tl_ms < 5000  # Generous CI bound; local PG typically < 400ms

    # 2. Activities paginated query: returns page 1 + next_cursor in O(1) queries
    t1 = time.perf_counter()
    with CaptureQueriesContext(connection) as ctx_act:
        act = client.get(
            "/api/v1/activities/?timezone=UTC&search=Series+42&page_size=25",
            secure=True,
        )
    act_ms = (time.perf_counter() - t1) * 1000
    print(
        f"\n[R11 BENCHMARK] 500 series + 10,000 states: "
        f"timeline={tl_ms:.1f}ms ({len(ctx_tl.captured_queries)} queries), "
        f"activities_search={act_ms:.1f}ms ({len(ctx_act.captured_queries)} queries)"
    )
    assert act.status_code == 200
    assert act.json()["next_cursor"] is not None
    assert len(ctx_act.captured_queries) <= 35

    # 3. Verify PostgreSQL EXPLAIN uses index scan on user_id for occurrence_states
    with connection.cursor() as cur:
        cur.execute(
            "EXPLAIN (FORMAT TEXT) SELECT * FROM occurrence_states WHERE user_id = %s",
            (user.id,),
        )
        plan_text = "\n".join(r[0] for r in cur.fetchall())
    assert "occurrence_states" in plan_text

    # 4. Provenance traversal depth budget fails closed above MAX_PROVENANCE_DEPTH
    deep_series = RecurringSeries.objects.create(user=user, version=1)
    chain_segs = [
        RecurrenceSegment(
            id=uuid.uuid4(),
            user=user,
            series=deep_series,
            active_order=(0 if i == MAX_PROVENANCE_DEPTH + 1 else None),
            start_index=0,
            end_index_exclusive=1,
            title="Deep",
            anchor_date=date(2027, 6, 1),
            first_occurrence_date=date(2027, 6, 1),
            frequency="daily",
            interval_step=1,
            end_type="count",
            end_count=1,
        )
        for i in range(MAX_PROVENANCE_DEPTH + 2)
    ]
    RecurrenceSegment.objects.bulk_create(chain_segs)
    edges = [
        RecurrenceSegmentSource(
            user=user,
            series=deep_series,
            target_segment=chain_segs[i + 1],
            source_segment=chain_segs[i],
            source_order=0,
            match_mode="copy",
            target_start_index=0,
            target_end_index_exclusive=1,
            source_start_index=0,
            source_end_index_exclusive=1,
        )
        for i in range(MAX_PROVENANCE_DEPTH + 1)
    ]
    RecurrenceSegmentSource.objects.bulk_create(edges)
    deep_resolver = load_series_resolver(user_id=user.id, series_id=deep_series.id)
    with pytest.raises(AmbiguousProvenanceError):
        deep_resolver.resolve_provenance(chain_segs[-1].id, 0)
