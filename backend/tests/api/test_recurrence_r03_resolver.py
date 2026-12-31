"""R03 real PostgreSQL & differential tests for canonical occurrence resolver."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from apps.accounts.services import create_account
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
from apps.tasks.recurrence.locators import mint_occurrence_ref
from apps.tasks.recurrence.resolver import (
    AmbiguousProvenanceError,
    list_resolved_series_activities,
    load_series_resolver,
)
from verification.recurrence.identity_oracle import derive_occurrence_identity

pytestmark = pytest.mark.django_db(transaction=True)

HTTPS_HEADERS = {
    "HTTP_ORIGIN": "https://testserver",
    "HTTP_REFERER": "https://testserver/tasks",
}


def _login_client(email: str) -> tuple[Client, str]:
    password = "StrongPassword!12345"
    create_account(email=email, password=password)
    client = Client(enforce_csrf_checks=True)
    csrf_resp = client.get("/api/v1/auth/csrf/", secure=True)
    csrf_token = csrf_resp.json()["csrf_token"]
    login_resp = client.post(
        "/api/v1/auth/login/",
        data={"email": email, "password": password},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf_token,
        secure=True,
        **HTTPS_HEADERS,
    )
    assert login_resp.status_code == 200
    csrf2 = client.get("/api/v1/auth/csrf/", secure=True).json()["csrf_token"]
    return client, csrf2


def test_resolver_does_not_import_verification() -> None:
    resolver_path = (
        Path(__file__).resolve().parents[2]
        / "apps"
        / "tasks"
        / "recurrence"
        / "resolver.py"
    )
    src = resolver_path.read_text(encoding="utf-8")
    assert "from verification" not in src
    assert "import verification" not in src


def test_provenance_copy_date_explicit_anchor_dormant_and_exclusions() -> None:
    user = create_account(
        email=f"r03-prov-{uuid4().hex[:8]}@example.com",
        password="StrongPassword!12345",
    ).user
    series = RecurringSeries.objects.create(user=user, version=3)

    # Seg0 (retired): daily starting 2026-01-01
    seg0 = RecurrenceSegment.objects.create(
        user=user,
        series=series,
        active_order=None,
        title="Original",
        frequency="daily",
        interval_step=1,
        anchor_date=date(2026, 1, 1),
        first_occurrence_date=date(2026, 1, 1),
        end_type="never",
        start_index=0,
    )

    # Seg1 (retired intermediate): every 2 days from 2026-01-01 (skips Jan 2, Jan 4)
    seg1 = RecurrenceSegment.objects.create(
        user=user,
        series=series,
        active_order=None,
        title="Every 2 days",
        frequency="daily",
        interval_step=2,
        anchor_date=date(2026, 1, 1),
        first_occurrence_date=date(2026, 1, 1),
        end_type="never",
        start_index=0,
    )
    RecurrenceSegmentSource.objects.create(
        user=user,
        series=series,
        target_segment=seg1,
        source_segment=seg0,
        source_order=0,
        source_start_index=0,
        source_end_index_exclusive=None,
        target_start_index=0,
        target_end_index_exclusive=None,
        match_mode="date",
    )

    # Seg2 (live): back to daily from 2026-01-01, with:
    # - explicit_anchor mapping slot 0 (Jan 1) -> seg0 slot 2 (Jan 3)
    # - date edge from seg1 for all slots
    seg2 = RecurrenceSegment.objects.create(
        user=user,
        series=series,
        active_order=0,
        title="Restored daily",
        frequency="daily",
        interval_step=1,
        anchor_date=date(2026, 1, 1),
        first_occurrence_date=date(2026, 1, 1),
        end_type="count",
        end_count=10,
        start_index=0,
    )
    RecurrenceSegmentSource.objects.create(
        user=user,
        series=series,
        target_segment=seg2,
        source_segment=seg0,
        source_order=0,
        source_start_index=2,
        source_end_index_exclusive=3,
        target_start_index=0,
        target_end_index_exclusive=1,
        match_mode="explicit_anchor",
    )
    RecurrenceSegmentSource.objects.create(
        user=user,
        series=series,
        target_segment=seg2,
        source_segment=seg1,
        source_order=1,
        source_start_index=0,
        source_end_index_exclusive=None,
        target_start_index=0,
        target_end_index_exclusive=None,
        match_mode="date",
    )

    # Durable exclusion range on seg0 index 4 (Jan 5)
    RecurrenceExclusionRange.objects.create(
        user=user,
        series=series,
        source_segment=seg0,
        start_index=4,
        end_index_exclusive=5,
    )

    resolver = load_series_resolver(user_id=user.id, series_id=series.id)

    # Slot 0 on seg2 uses explicit_anchor -> seg0 index 2 (2026-01-03)
    t0 = resolver.resolve_provenance(seg2.id, 0)
    assert t0.origin_segment_id == seg0.id
    assert t0.original_slot_date == date(2026, 1, 3)
    assert t0.occurrence_id == derive_occurrence_identity(seg0.id, date(2026, 1, 3))

    # Slot 1 on seg2 (2026-01-02) was skipped by seg1, but dormant ancestry
    # traces through seg1 -> seg0 index 1 (2026-01-02)!
    t1 = resolver.resolve_provenance(seg2.id, 1)
    assert t1.origin_segment_id == seg0.id
    assert t1.original_slot_date == date(2026, 1, 2)
    assert t1.occurrence_id == derive_occurrence_identity(seg0.id, date(2026, 1, 2))

    # Slot 2 on seg2 (2026-01-03) CANNOT reuse seg0's 2026-01-03 because slot 0
    # reserved it via explicit_anchor! So slot 2 gets a fresh birth in seg2!
    t2 = resolver.resolve_provenance(seg2.id, 2)
    assert t2.origin_segment_id == seg2.id
    assert t2.original_slot_date == date(2026, 1, 3)
    assert t2.occurrence_id != t0.occurrence_id

    # Slot 4 on seg2 (2026-01-05) traces to seg0 index 4 which is range-excluded!
    t4 = resolver.resolve_provenance(seg2.id, 4)
    assert t4.is_range_excluded is True
    assert (
        resolver.resolve_live_slot(
            seg2,
            4,
            now=datetime(2026, 1, 1, tzinfo=timezone.utc),
            display_tz=timezone.utc,  # type: ignore[arg-type]
        )
        is None
    )


def test_collision_fails_closed() -> None:
    user = create_account(
        email=f"r03-col-{uuid4().hex[:8]}@example.com",
        password="StrongPassword!12345",
    ).user
    series = RecurringSeries.objects.create(user=user)
    seg_a = RecurrenceSegment.objects.create(
        user=user,
        series=series,
        active_order=None,
        title="Source A",
        frequency="daily",
        interval_step=1,
        anchor_date=date(2026, 1, 1),
        first_occurrence_date=date(2026, 1, 1),
        end_type="never",
        start_index=0,
    )
    seg_b = RecurrenceSegment.objects.create(
        user=user,
        series=series,
        active_order=None,
        title="Source B",
        frequency="daily",
        interval_step=1,
        anchor_date=date(2026, 1, 1),
        first_occurrence_date=date(2026, 1, 1),
        end_type="never",
        start_index=0,
    )
    seg_target = RecurrenceSegment.objects.create(
        user=user,
        series=series,
        active_order=0,
        title="Target",
        frequency="daily",
        interval_step=1,
        anchor_date=date(2026, 1, 1),
        first_occurrence_date=date(2026, 1, 1),
        end_type="never",
        start_index=0,
    )
    # Two distinct source segments both matching date 2026-01-01 -> collision!
    RecurrenceSegmentSource.objects.create(
        user=user,
        series=series,
        target_segment=seg_target,
        source_segment=seg_a,
        source_order=0,
        source_start_index=0,
        target_start_index=0,
        match_mode="date",
    )
    RecurrenceSegmentSource.objects.create(
        user=user,
        series=series,
        target_segment=seg_target,
        source_segment=seg_b,
        source_order=1,
        source_start_index=0,
        target_start_index=0,
        match_mode="date",
    )

    resolver = load_series_resolver(user_id=user.id, series_id=series.id)
    with pytest.raises(AmbiguousProvenanceError):
        resolver.resolve_provenance(seg_target.id, 0)


def test_get_occurrence_moved_override_duplicate_draft_and_forged_refs() -> None:
    email_a = f"r03-api-a-{uuid4().hex[:8]}@example.com"
    email_b = f"r03-api-b-{uuid4().hex[:8]}@example.com"
    client_a, csrf_a = _login_client(email_a)
    client_b, _ = _login_client(email_b)

    create_resp = client_a.post(
        "/api/v1/series/?timezone=UTC",
        data={
            "title": "Standup",
            "description": "Original desc",
            "priority": "medium",
            "pattern": {"kind": "all_day", "anchor_date": "2026-05-01"},
            "rule": {
                "frequency": "daily",
                "interval": 1,
                "end": {"kind": "count", "count": 5},
            },
            "reminder": {
                "mode": "custom",
                "timing": {"kind": "all_day", "local_time": "09:00"},
            },
        },
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf_a,
        HTTP_IDEMPOTENCY_KEY=f"r03-s-{uuid4().hex}",
        secure=True,
        **HTTPS_HEADERS,
    )
    assert create_resp.status_code == 201
    occ = create_resp.json()
    occ_id = occ["id"]
    occ_ref = occ["occurrence_ref"]
    series_id = occ["series_id"]

    # Add moved-in schedule + title override on slot 0 (2026-05-01 -> 2026-05-10)
    seg = RecurrenceSegment.objects.get(series_id=series_id, active_order=0)
    state = OccurrenceState.objects.create(
        occurrence_id=derive_occurrence_id(seg.id, date(2026, 5, 1)),
        user_id=seg.user_id,
        series_id=seg.series_id,
        origin_segment=seg,
        original_slot_date=date(2026, 5, 1),
        last_segment=seg,
        last_slot_index=0,
        disposition="active",
        status="pending",
        override_mask=["title", "schedule"],
        override_title="Moved Standup",
        override_all_day_date=date(2026, 5, 10),
        reminder_mode="custom",
    )
    Reminder.objects.create(
        user_id=seg.user_id,
        occurrence=state,
        local_reminder_time=time(11, 30),
    )

    # 1. GET /occurrences/{id}/ returns effective moved schedule & override title
    get_resp = client_a.get(
        f"/api/v1/occurrences/{occ_id}/?timezone=UTC&occurrence_ref={occ_ref}",
        secure=True,
    )
    assert get_resp.status_code == 200
    resolved = get_resp.json()
    assert resolved["title"] == "Moved Standup"
    assert resolved["schedule"] == {"kind": "all_day", "date": "2026-05-10"}
    assert resolved["reminder"] == {
        "mode": "custom",
        "effective_timing": {"kind": "all_day", "local_time": "11:30"},
    }

    # 2. Missing occurrence_ref -> 400 OCCURRENCE_REF_REQUIRED
    missing_resp = client_a.get(
        f"/api/v1/occurrences/{occ_id}/?timezone=UTC", secure=True
    )
    assert missing_resp.status_code == 400
    assert missing_resp.json()["code"] == "OCCURRENCE_REF_REQUIRED"

    # 3. Forged occurrence_ref -> 404
    forged_resp = client_a.get(
        f"/api/v1/occurrences/{occ_id}/?timezone=UTC&occurrence_ref=forged.token",
        secure=True,
    )
    assert forged_resp.status_code == 404

    # 4. Cross-owner occurrence_ref -> 404
    cross_resp = client_b.get(
        f"/api/v1/occurrences/{occ_id}/?timezone=UTC&occurrence_ref={occ_ref}",
        secure=True,
    )
    assert cross_resp.status_code == 404

    # 5. Expired occurrence_ref -> 409 OCCURRENCE_REF_STALE
    expired_ref = mint_occurrence_ref(
        user_id=seg.user_id,
        series_id=seg.series_id,
        occurrence_id=state.occurrence_id,
        segment_id=seg.id,
        slot_index=0,
        original_slot_date=date(2026, 5, 1),
        now=datetime.now(timezone.utc) - timedelta(hours=48),
        ttl=timedelta(hours=1),
    )
    exp_resp = client_a.get(
        f"/api/v1/occurrences/{occ_id}/?timezone=UTC&occurrence_ref={expired_ref}",
        secure=True,
    )
    assert exp_resp.status_code == 409
    assert exp_resp.json()["code"] == "OCCURRENCE_REF_STALE"

    # 6. GET /occurrences/{id}/duplicate-draft/ performs ZERO writes
    task_count_before = Task.objects.count()
    state_count_before = OccurrenceState.objects.count()
    dup_resp = client_a.get(
        f"/api/v1/occurrences/{occ_id}/duplicate-draft/?timezone=UTC&occurrence_ref={occ_ref}",
        secure=True,
    )
    assert dup_resp.status_code == 200
    draft = dup_resp.json()["task"]
    assert draft["title"] == "Moved Standup"
    assert draft["schedule"] == {"kind": "all_day", "date": "2026-05-10"}
    assert draft["reminder"] == {
        "mode": "custom",
        "timing": {"kind": "all_day", "local_time": "11:30"},
    }
    assert Task.objects.count() == task_count_before
    assert OccurrenceState.objects.count() == state_count_before


def test_batched_resolution_has_constant_query_count_no_n_plus_one() -> None:
    user = create_account(
        email=f"r03-n1-{uuid4().hex[:8]}@example.com",
        password="StrongPassword!12345",
    ).user
    for i in range(10):
        series = RecurringSeries.objects.create(user=user)
        RecurrenceSegment.objects.create(
            user=user,
            series=series,
            active_order=0,
            title=f"Series {i}",
            frequency="daily",
            interval_step=1,
            anchor_date=date(2026, 6, 1),
            first_occurrence_date=date(2026, 6, 1),
            end_type="never",
            start_index=0,
        )

    with CaptureQueriesContext(connection) as ctx:
        items, _ = list_resolved_series_activities(
            user_id=user.id,
            now=datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc),
            display_tz=timezone.utc,  # type: ignore[arg-type]
        )

    assert len(items) == 10
    # Batched across all 10 series in <= 8 constant queries (zero N+1!)
    assert len(ctx) <= 8
