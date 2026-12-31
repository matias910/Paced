"""R08 authoritative workspace read models, overview counters, and signed cursor.

All five workspace endpoints (`/timeline/`, `/inbox/`, `/overdue/`, `/activities/`,
`/overview/`) execute inside a coherent PostgreSQL `REPEATABLE READ` snapshot using
O(1) constant batched queries (zero N+1 queries, zero infinite occurrence
materialization).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone as dj_timezone

from apps.accounts.sessions import authorized_session
from apps.categories.models import Category
from apps.categories.services import CategoryRecord
from apps.reminders.models import Reminder
from apps.tasks.models import (
    OccurrenceState,
    RecurrenceExclusionRange,
    RecurrenceSegment,
    RecurrenceSegmentSource,
    RecurringSeries,
    Task,
)
from apps.tasks.recurrence.calendar import lower_bound, upper_bound
from apps.tasks.recurrence.resolver import ResolvedOccurrence, SeriesResolver
from apps.tasks.services import _format_utc_z, serialize_task_activity

ACTIVITIES_CURSOR_TTL = timedelta(minutes=15)
MAX_CURSOR_LENGTH = 1024
DEFAULT_ACTIVITIES_PAGE_SIZE = 50
MAX_ACTIVITIES_PAGE_SIZE = 100
MAX_OVERDUE_SCAN_PER_SEGMENT = 2048

PRIORITY_RANK = {"high": 3, "medium": 2, "low": 1, None: 0}
EFFORT_RANK = {"high": 3, "medium": 2, "low": 1, None: 0}


class WorkspaceValidationError(Exception):
    """Raised when a workspace query parameter violates the API contract."""

    def __init__(self, field: str, message: str) -> None:
        self.field = field
        self.message = message
        super().__init__(f"{field}: {message}")


class CursorStaleError(Exception):
    """Raised when an activities continuation cursor is expired, forged, or drifted."""


@contextmanager
def _repeatable_read_snapshot() -> Iterator[None]:
    """Run read queries inside a coherent PostgreSQL REPEATABLE READ transaction."""
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        yield


@dataclass(slots=True)
class WorkspaceBatch:
    """Complete O(1)-batched workspace state for one authenticated owner."""

    user_id: UUID
    categories_by_id: dict[UUID, Category]
    tasks: list[Task]
    task_reminders: dict[UUID, Reminder]
    resolvers: list[SeriesResolver]
    projection_revision: str


def _load_workspace_batch(user_id: UUID) -> WorkspaceBatch:
    """Load all owner workspace data in exactly 8 constant queries (O(1))."""
    categories = list(Category.objects.filter(user_id=user_id).order_by("id"))
    categories_by_id = {c.id: c for c in categories}

    tasks = list(Task.objects.filter(user_id=user_id).order_by("id"))

    reminders = list(Reminder.objects.filter(user_id=user_id))
    task_reminders: dict[UUID, Reminder] = {}
    segment_reminders: dict[UUID, Reminder] = {}
    occurrence_reminders: dict[UUID, Reminder] = {}
    for rem in reminders:
        if rem.task_id is not None:
            task_reminders[rem.task_id] = rem
        elif rem.segment_id is not None:
            segment_reminders[rem.segment_id] = rem
        elif rem.occurrence_id is not None:
            occurrence_reminders[rem.occurrence_id] = rem

    series_list = list(RecurringSeries.objects.filter(user_id=user_id).order_by("id"))
    segments = list(RecurrenceSegment.objects.filter(user_id=user_id))
    sources = list(RecurrenceSegmentSource.objects.filter(user_id=user_id))
    exclusions = list(RecurrenceExclusionRange.objects.filter(user_id=user_id))
    states = list(OccurrenceState.objects.filter(user_id=user_id))

    segs_by_series: dict[UUID, list[RecurrenceSegment]] = defaultdict(list)
    for seg in segments:
        segs_by_series[seg.series_id].append(seg)

    sources_by_series: dict[UUID, list[RecurrenceSegmentSource]] = defaultdict(list)
    for src in sources:
        sources_by_series[src.series_id].append(src)

    exclusions_by_series: dict[UUID, list[RecurrenceExclusionRange]] = defaultdict(list)
    for ex in exclusions:
        exclusions_by_series[ex.series_id].append(ex)

    states_by_series: dict[UUID, list[OccurrenceState]] = defaultdict(list)
    for st in states:
        states_by_series[st.series_id].append(st)

    resolvers: list[SeriesResolver] = []
    for series in series_list:
        resolvers.append(
            SeriesResolver(
                series=series,
                segments=segs_by_series.get(series.id, []),
                sources=sources_by_series.get(series.id, []),
                exclusions=exclusions_by_series.get(series.id, []),
                states=states_by_series.get(series.id, []),
                segment_reminders=segment_reminders,
                occurrence_reminders=occurrence_reminders,
                categories_by_id=categories_by_id,
            )
        )

    # Stable owner projection revision digest (changes on any task/series/category edit)
    hasher = hashlib.sha256()
    hasher.update(f"owner:{user_id}\n".encode())
    for c in categories:
        hasher.update(f"c:{c.id}:{c.version}\n".encode())
    for t in tasks:
        hasher.update(f"t:{t.id}:{t.version}\n".encode())
    for s in series_list:
        hasher.update(f"s:{s.id}:{s.version}:{int(s.is_stopped)}\n".encode())
    projection_revision = hasher.hexdigest()[:32]

    return WorkspaceBatch(
        user_id=user_id,
        categories_by_id=categories_by_id,
        tasks=tasks,
        task_reminders=task_reminders,
        resolvers=resolvers,
        projection_revision=projection_revision,
    )


def _serialize_task(
    batch: WorkspaceBatch,
    task: Task,
    *,
    now: datetime,
    display_tz: ZoneInfo,
) -> dict[str, Any]:
    cat = (
        batch.categories_by_id.get(task.category_id)
        if task.category_id is not None
        else None
    )
    cat_record = (
        CategoryRecord(id=cat.id, name=cat.name, version=cat.version)
        if cat is not None
        else None
    )
    return serialize_task_activity(
        task,
        category=cat_record,
        reminder=batch.task_reminders.get(task.id),
        now=now,
        display_tz=display_tz,
    )


def _overlaps_window(
    schedule: dict[str, Any],
    *,
    start_date: date,
    end_date: date,
    window_start: datetime,
    window_end: datetime,
) -> bool:
    kind = schedule.get("kind")
    if kind == "all_day":
        d = date.fromisoformat(schedule["date"])
        return start_date <= d < end_date
    if kind == "timed":
        s_at = datetime.fromisoformat(schedule["start_at"].replace("Z", "+00:00"))
        d_at = datetime.fromisoformat(schedule["due_at"].replace("Z", "+00:00"))
        return s_at < window_end and d_at > window_start
    return False


def _window_utc_bounds(
    start_date: date, end_date: date, display_tz: ZoneInfo
) -> tuple[datetime, datetime]:
    win_start = datetime.combine(start_date, time(0, 0), tzinfo=display_tz).astimezone(
        timezone.utc
    )
    win_end = datetime.combine(end_date, time(0, 0), tzinfo=display_tz).astimezone(
        timezone.utc
    )
    return win_start, win_end


def _collect_series_in_window(
    resolver: SeriesResolver,
    *,
    start_date: date,
    end_date: date,
    window_start: datetime,
    window_end: datetime,
    now: datetime,
    display_tz: ZoneInfo,
) -> list[ResolvedOccurrence]:
    """Bounded window resolution including moved-in overrides from retained series."""
    by_id: dict[UUID, ResolvedOccurrence] = {}

    # 1. Moved-in / overridden persisted active states
    for st in resolver.states_by_id.values():
        if st.disposition != "active":
            continue
        seg = resolver.segments_by_id.get(st.last_segment_id)
        if seg is None or seg.active_order is None:
            continue
        occ = resolver.resolve_live_slot(
            seg, st.last_slot_index, now=now, display_tz=display_tz
        )
        if occ is None:
            continue
        wire = occ.to_wire()
        if _overlaps_window(
            wire["schedule"],
            start_date=start_date,
            end_date=end_date,
            window_start=window_start,
            window_end=window_end,
        ):
            by_id[occ.occurrence_id] = occ

    # 2. Bounded nominal slot range [start_date - 2 days, end_date + 2 days]
    # (±2 days safely catches timezone offsets and up to 23h59m cross-midnight overlap)
    pad_start = max(date.min, start_date - timedelta(days=2))
    pad_end = min(date.max, end_date + timedelta(days=2))

    for seg in resolver.live_segments:
        rule = resolver.rules_by_segment[seg.id]
        lo_idx = lower_bound(rule, pad_start)
        if lo_idx is None:
            continue
        hi_excl_raw = upper_bound(rule, pad_end)
        hi_excl = rule.last_index + 1 if hi_excl_raw is None else hi_excl_raw
        seg_lo = max(seg.start_index, lo_idx)
        seg_hi_excl = (
            min(seg.end_index_exclusive, hi_excl, rule.last_index + 1)
            if seg.end_index_exclusive is not None
            else min(hi_excl, rule.last_index + 1)
        )
        for idx in range(seg_lo, seg_hi_excl):
            occ = resolver.resolve_live_slot(seg, idx, now=now, display_tz=display_tz)
            if occ is None or occ.occurrence_id in by_id:
                continue
            wire = occ.to_wire()
            if _overlaps_window(
                wire["schedule"],
                start_date=start_date,
                end_date=end_date,
                window_start=window_start,
                window_end=window_end,
            ):
                by_id[occ.occurrence_id] = occ

    return list(by_id.values())


def _collect_series_overdue(
    resolver: SeriesResolver,
    *,
    now: datetime,
    display_tz: ZoneInfo,
) -> list[ResolvedOccurrence]:
    """Collect all pending overdue occurrences for one series (bounded)."""
    by_id: dict[UUID, ResolvedOccurrence] = {}
    today_local = now.astimezone(display_tz).date()
    cutoff_date = min(date.max, today_local + timedelta(days=1))

    # 1. Active overridden states (e.g. moved earlier into overdue)
    for st in resolver.states_by_id.values():
        if st.disposition != "active" or st.status != "pending":
            continue
        seg = resolver.segments_by_id.get(st.last_segment_id)
        if seg is None or seg.active_order is None:
            continue
        occ = resolver.resolve_live_slot(
            seg, st.last_slot_index, now=now, display_tz=display_tz
        )
        if occ is not None and occ.status == "pending" and occ.is_overdue:
            by_id[occ.occurrence_id] = occ

    # 2. Nominal slots up through cutoff_date
    for seg in resolver.live_segments:
        rule = resolver.rules_by_segment[seg.id]
        hi_excl_raw = upper_bound(rule, cutoff_date)
        hi_excl = rule.last_index + 1 if hi_excl_raw is None else hi_excl_raw
        seg_hi_excl = (
            min(seg.end_index_exclusive, hi_excl, rule.last_index + 1)
            if seg.end_index_exclusive is not None
            else min(hi_excl, rule.last_index + 1)
        )
        seg_lo = seg.start_index
        if seg_hi_excl - seg_lo > MAX_OVERDUE_SCAN_PER_SEGMENT:
            seg_lo = seg_hi_excl - MAX_OVERDUE_SCAN_PER_SEGMENT
        for idx in range(seg_lo, seg_hi_excl):
            occ = resolver.resolve_live_slot(seg, idx, now=now, display_tz=display_tz)
            if occ is None or occ.occurrence_id in by_id:
                continue
            if occ.status == "pending" and occ.is_overdue:
                by_id[occ.occurrence_id] = occ

    return list(by_id.values())


def _timeline_sort_key(act: dict[str, Any]) -> tuple[Any, ...]:
    sched = act["schedule"]
    if sched["kind"] == "all_day":
        return (0, sched["date"], "", act["title"].casefold(), act["id"])
    return (
        1,
        sched.get("start_at", ""),
        sched.get("due_at", ""),
        act["title"].casefold(),
        act["id"],
    )


def _due_sort_key(act: dict[str, Any]) -> tuple[Any, ...]:
    sched = act["schedule"]
    if sched["kind"] == "timed":
        return (0, sched["due_at"], sched["start_at"], act["id"])
    if sched["kind"] == "all_day":
        return (
            0,
            f"{sched['date']}T23:59:59Z",
            f"{sched['date']}T00:00:00Z",
            act["id"],
        )
    return (1, "", "", act["id"])


def _parse_iso_date(raw: str | None, field: str, *, required: bool) -> date | None:
    if raw is None or raw == "":
        if required:
            raise WorkspaceValidationError(field, "This query parameter is required.")
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise WorkspaceValidationError(
            field, "Must be a valid ISO date (YYYY-MM-DD)."
        ) from exc


# ---------------------------------------------------------------------------
# Signed opaque cursor for GET /api/v1/activities/ (15-minute TTL)
# ---------------------------------------------------------------------------


def _get_cursor_key() -> bytes:
    raw = (
        getattr(settings, "PACED_OCCURRENCE_LOCATOR_KEY", "")
        or getattr(settings, "PACED_IDEMPOTENCY_KEY", "")
        or getattr(settings, "SECRET_KEY", "")
    )
    return f"paced-activities-cursor:{raw}".encode()


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(token: str) -> bytes:
    padding = "=" * (-len(token) % 4)
    return base64.urlsafe_b64decode(token + padding)


def mint_activities_cursor(
    *,
    user_id: UUID,
    projection_revision: str,
    normalized_query: dict[str, Any],
    as_of: str,
    offset: int,
    now: datetime,
    ttl: timedelta = ACTIVITIES_CURSOR_TTL,
) -> str:
    """Mint an HMAC-SHA256 signed opaque cursor with 15-minute expiry."""
    expires_at = now.astimezone(timezone.utc) + ttl
    payload = {
        "v": 1,
        "u": str(user_id),
        "r": projection_revision,
        "q": normalized_query,
        "a": as_of,
        "o": int(offset),
        "e": int(expires_at.timestamp()),
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    encoded = _b64u_encode(raw)
    sig = hmac.new(_get_cursor_key(), encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64u_encode(sig)}"


def verify_activities_cursor(
    *,
    cursor: str,
    user_id: UUID,
    projection_revision: str,
    normalized_query: dict[str, Any],
    now: datetime,
) -> tuple[int, str]:
    """Verify signed cursor ownership, expiry (15m), query parity, and revision.

    Returns `(offset, as_of)` or raises `CursorStaleError` (409 CURSOR_STALE).
    """
    if not cursor or len(cursor) > MAX_CURSOR_LENGTH or "." not in cursor:
        raise CursorStaleError("Malformed continuation cursor.")
    parts = cursor.split(".")
    if len(parts) != 2:
        raise CursorStaleError("Malformed continuation cursor.")
    encoded, provided_sig = parts
    expected_sig = _b64u_encode(
        hmac.new(_get_cursor_key(), encoded.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise CursorStaleError("Invalid continuation cursor signature.")
    try:
        payload = json.loads(_b64u_decode(encoded).decode("utf-8"))
    except Exception as exc:
        raise CursorStaleError("Corrupted continuation cursor.") from exc

    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise CursorStaleError("Unsupported continuation cursor version.")
    if payload.get("u") != str(user_id):
        raise CursorStaleError("Cursor does not belong to this account.")
    exp_ts = payload.get("e")
    if (
        not isinstance(exp_ts, int)
        or int(now.astimezone(timezone.utc).timestamp()) > exp_ts
    ):
        raise CursorStaleError("Continuation cursor has expired.")
    if payload.get("r") != projection_revision:
        raise CursorStaleError("Workspace projection changed; please reload.")
    if payload.get("q") != normalized_query:
        raise CursorStaleError("Query parameters do not match continuation cursor.")
    offset = payload.get("o")
    as_of = payload.get("a")
    if not isinstance(offset, int) or offset < 0 or not isinstance(as_of, str):
        raise CursorStaleError("Invalid continuation cursor offset.")
    return offset, as_of


# ---------------------------------------------------------------------------
# Public Workspace Read Services
# ---------------------------------------------------------------------------


def query_timeline(
    *,
    session_key: str,
    display_timezone: str,
    display_tz: ZoneInfo,
    raw_start_date: str | None,
    raw_end_date: str | None,
    now_fn: Callable[[], datetime] = dj_timezone.now,
) -> dict[str, Any]:
    """GET /api/v1/timeline/?timezone=&start_date=&end_date=."""
    start_d = _parse_iso_date(raw_start_date, "start_date", required=True)
    end_d = _parse_iso_date(raw_end_date, "end_date", required=True)
    assert start_d is not None and end_d is not None

    delta_days = (end_d - start_d).days
    if delta_days not in (1, 7):
        raise WorkspaceValidationError(
            "end_date",
            "Date range must span exactly 1 day (Day view) or 7 days (Week view).",
        )
    if delta_days == 7 and start_d.weekday() != 0:
        raise WorkspaceValidationError(
            "start_date",
            "Weekly timeline ranges must start on a Monday.",
        )

    with _repeatable_read_snapshot():
        with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
            now = now_fn()
            batch = _load_workspace_batch(auth_ctx.user_id)
            win_start, win_end = _window_utc_bounds(start_d, end_d, display_tz)

            by_id: dict[str, dict[str, Any]] = {}
            for task in batch.tasks:
                wire = _serialize_task(batch, task, now=now, display_tz=display_tz)
                if _overlaps_window(
                    wire["schedule"],
                    start_date=start_d,
                    end_date=end_d,
                    window_start=win_start,
                    window_end=win_end,
                ):
                    by_id[wire["id"]] = wire

            for resolver in batch.resolvers:
                for occ in _collect_series_in_window(
                    resolver,
                    start_date=start_d,
                    end_date=end_d,
                    window_start=win_start,
                    window_end=win_end,
                    now=now,
                    display_tz=display_tz,
                ):
                    wire = occ.to_wire()
                    by_id[wire["id"]] = wire

            results = sorted(by_id.values(), key=_timeline_sort_key)
            return {
                "as_of": _format_utc_z(now),
                "display_timezone": display_timezone,
                "results": results,
            }


def query_inbox(
    *,
    session_key: str,
    display_timezone: str,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = dj_timezone.now,
) -> dict[str, Any]:
    """GET /api/v1/inbox/?timezone= — Independent unscheduled pending tasks only."""
    with _repeatable_read_snapshot():
        with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
            now = now_fn()
            batch = _load_workspace_batch(auth_ctx.user_id)
            inbox_tasks = [
                t
                for t in batch.tasks
                if t.status == "pending"
                and t.start_at is None
                and t.due_at is None
                and t.all_day_date is None
            ]
            inbox_tasks.sort(key=lambda t: (-t.created_at.timestamp(), str(t.id)))
            results = [
                _serialize_task(batch, t, now=now, display_tz=display_tz)
                for t in inbox_tasks
            ]
            return {
                "as_of": _format_utc_z(now),
                "display_timezone": display_timezone,
                "results": results,
            }


def query_overdue(
    *,
    session_key: str,
    display_timezone: str,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = dj_timezone.now,
) -> dict[str, Any]:
    """GET /api/v1/overdue/?timezone= — All eligible pending overdue activities."""
    with _repeatable_read_snapshot():
        with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
            now = now_fn()
            batch = _load_workspace_batch(auth_ctx.user_id)
            by_id: dict[str, dict[str, Any]] = {}

            for task in batch.tasks:
                if task.status != "pending":
                    continue
                wire = _serialize_task(batch, task, now=now, display_tz=display_tz)
                if wire["is_overdue"]:
                    by_id[wire["id"]] = wire

            for resolver in batch.resolvers:
                for occ in _collect_series_overdue(
                    resolver, now=now, display_tz=display_tz
                ):
                    wire = occ.to_wire()
                    by_id[wire["id"]] = wire

            results = sorted(by_id.values(), key=_due_sort_key)
            return {
                "as_of": _format_utc_z(now),
                "display_timezone": display_timezone,
                "results": results,
            }


def query_overview(
    *,
    session_key: str,
    display_timezone: str,
    display_tz: ZoneInfo,
    now_fn: Callable[[], datetime] = dj_timezone.now,
) -> dict[str, Any]:
    """GET /api/v1/overview/?timezone= — Exact workspace-wide counters."""
    with _repeatable_read_snapshot():
        with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
            now = now_fn()
            batch = _load_workspace_batch(auth_ctx.user_id)

            pending_count = 0
            overdue_count = 0
            completed_count = 0

            for task in batch.tasks:
                wire = _serialize_task(batch, task, now=now, display_tz=display_tz)
                if wire["status"] == "completed":
                    completed_count += 1
                else:
                    pending_count += 1
                    if wire["is_overdue"]:
                        overdue_count += 1

            for resolver in batch.resolvers:
                reps = resolver.resolve_representatives(now=now, display_tz=display_tz)
                by_id: dict[UUID, ResolvedOccurrence] = {
                    occ.occurrence_id: occ for occ in reps
                }
                for ov in _collect_series_overdue(
                    resolver, now=now, display_tz=display_tz
                ):
                    by_id[ov.occurrence_id] = ov

                for occ in by_id.values():
                    if occ.status == "completed":
                        completed_count += 1
                    else:
                        pending_count += 1
                        if occ.is_overdue:
                            overdue_count += 1

            return {
                "as_of": _format_utc_z(now),
                "display_timezone": display_timezone,
                "pending": pending_count,
                "overdue": overdue_count,
                "completed": completed_count,
            }


def _validate_activities_params(
    *,
    search: str | None,
    category: str | None,
    priority: str | None,
    effort: str | None,
    status_filter: str | None,
    raw_start_date: str | None,
    raw_end_date: str | None,
    sort_by: str | None,
    direction: str | None,
    raw_page_size: str | None,
) -> dict[str, Any]:
    norm_search = (search or "").strip()
    if len(norm_search) > 200:
        raise WorkspaceValidationError("search", "Search query max length is 200.")

    norm_cat: str | None = None
    if category is not None and category != "":
        if category == "uncategorized":
            norm_cat = "uncategorized"
        else:
            try:
                norm_cat = str(UUID(category))
            except ValueError as exc:
                raise WorkspaceValidationError(
                    "category", "Must be a valid category UUID or 'uncategorized'."
                ) from exc

    valid_levels = {"low", "medium", "high", "none"}
    if priority is not None and priority != "" and priority not in valid_levels:
        raise WorkspaceValidationError(
            "priority", "Must be one of: low, medium, high, none."
        )
    if effort is not None and effort != "" and effort not in valid_levels:
        raise WorkspaceValidationError(
            "effort", "Must be one of: low, medium, high, none."
        )
    if (
        status_filter is not None
        and status_filter != ""
        and status_filter not in {"pending", "completed"}
    ):
        raise WorkspaceValidationError("status", "Must be 'pending' or 'completed'.")

    start_d = _parse_iso_date(raw_start_date, "start_date", required=False)
    end_d = _parse_iso_date(raw_end_date, "end_date", required=False)
    if (start_d is None) != (end_d is None):
        raise WorkspaceValidationError(
            "start_date", "start_date and end_date must be provided together."
        )
    if start_d is not None and end_d is not None and end_d <= start_d:
        raise WorkspaceValidationError(
            "end_date", "end_date must be strictly after start_date."
        )

    valid_sorts = {"title", "due_at", "priority", "effort"}
    if sort_by is not None and sort_by != "" and sort_by not in valid_sorts:
        raise WorkspaceValidationError(
            "sort", "Must be one of: title, due_at, priority, effort."
        )
    if direction is not None and direction != "" and direction not in {"asc", "desc"}:
        raise WorkspaceValidationError("direction", "Must be 'asc' or 'desc'.")

    page_size = DEFAULT_ACTIVITIES_PAGE_SIZE
    if raw_page_size is not None and raw_page_size != "":
        try:
            page_size = int(raw_page_size)
        except ValueError as exc:
            raise WorkspaceValidationError(
                "page_size", "Must be an integer between 1 and 100."
            ) from exc
        if page_size < 1 or page_size > MAX_ACTIVITIES_PAGE_SIZE:
            raise WorkspaceValidationError(
                "page_size", "Must be an integer between 1 and 100."
            )

    return {
        "search": norm_search,
        "category": norm_cat,
        "priority": priority or None,
        "effort": effort or None,
        "status": status_filter or None,
        "start_date": start_d.isoformat() if start_d else None,
        "end_date": end_d.isoformat() if end_d else None,
        "sort": sort_by or "due_at",
        "direction": direction or "asc",
        "page_size": page_size,
    }


def _matches_activities_filter(
    act: dict[str, Any],
    *,
    norm: dict[str, Any],
    win_bounds: tuple[date, date, datetime, datetime] | None,
) -> bool:
    if norm["search"]:
        needle = norm["search"].casefold()
        title = (act.get("title") or "").casefold()
        desc = (act.get("description") or "").casefold()
        if needle not in title and needle not in desc:
            return False

    cat_filter = norm["category"]
    if cat_filter == "uncategorized":
        if act.get("category") is not None:
            return False
    elif cat_filter is not None:
        if act.get("category") is None or act["category"]["id"] != cat_filter:
            return False

    prio_filter = norm["priority"]
    if prio_filter == "none":
        if act.get("priority") is not None:
            return False
    elif prio_filter is not None:
        if act.get("priority") != prio_filter:
            return False

    eff_filter = norm["effort"]
    if eff_filter == "none":
        if act.get("effort") is not None:
            return False
    elif eff_filter is not None:
        if act.get("effort") != eff_filter:
            return False

    if norm["status"] is not None and act.get("status") != norm["status"]:
        return False

    if win_bounds is not None:
        s_d, e_d, w_s, w_e = win_bounds
        if not _overlaps_window(
            act["schedule"],
            start_date=s_d,
            end_date=e_d,
            window_start=w_s,
            window_end=w_e,
        ):
            return False

    return True


def _sort_activities(
    items: list[dict[str, Any]], *, sort_by: str, direction: str
) -> list[dict[str, Any]]:
    """Sort activities with missing values ALWAYS last and stable UUID tie-break."""
    from functools import cmp_to_key

    desc = direction == "desc"

    def _cmp_values(a_val: Any, b_val: Any) -> int:
        if a_val == b_val:
            return 0
        res = -1 if a_val < b_val else 1
        return -res if desc else res

    def _extract_sort_value(act: dict[str, Any]) -> tuple[bool, Any]:
        if sort_by == "title":
            return (False, (act.get("title") or "").casefold())
        if sort_by == "priority":
            raw = act.get("priority")
            if raw is None:
                return (True, 0)
            return (False, PRIORITY_RANK.get(raw, 0))
        if sort_by == "effort":
            raw = act.get("effort")
            if raw is None:
                return (True, 0)
            return (False, EFFORT_RANK.get(raw, 0))
        # Default: due_at (unscheduled is missing -> always last!)
        sched = act.get("schedule") or {}
        kind = sched.get("kind")
        if kind == "timed":
            return (False, (sched.get("due_at", ""), sched.get("start_at", "")))
        if kind == "all_day":
            d = sched.get("date", "")
            return (False, (f"{d}T23:59:59Z", f"{d}T00:00:00Z"))
        return (True, ("", ""))

    def _cmp(a: dict[str, Any], b: dict[str, Any]) -> int:
        a_miss, a_val = _extract_sort_value(a)
        b_miss, b_val = _extract_sort_value(b)
        if a_miss != b_miss:
            return 1 if a_miss else -1  # Missing values ALWAYS last
        if not a_miss:
            v_cmp = _cmp_values(a_val, b_val)
            if v_cmp != 0:
                return v_cmp
        # Deterministic stable UUID tie-breaker (always ascending)
        return -1 if a["id"] < b["id"] else (1 if a["id"] > b["id"] else 0)

    return sorted(items, key=cmp_to_key(_cmp))


def query_activities(
    *,
    session_key: str,
    display_timezone: str,
    display_tz: ZoneInfo,
    search: str | None = None,
    category: str | None = None,
    priority: str | None = None,
    effort: str | None = None,
    status_filter: str | None = None,
    raw_start_date: str | None = None,
    raw_end_date: str | None = None,
    sort_by: str | None = None,
    direction: str | None = None,
    cursor: str | None = None,
    raw_page_size: str | None = None,
    now_fn: Callable[[], datetime] = dj_timezone.now,
) -> dict[str, Any]:
    """GET /api/v1/activities/ — Bounded representative Tasks view + signed cursor."""
    norm = _validate_activities_params(
        search=search,
        category=category,
        priority=priority,
        effort=effort,
        status_filter=status_filter,
        raw_start_date=raw_start_date,
        raw_end_date=raw_end_date,
        sort_by=sort_by,
        direction=direction,
        raw_page_size=raw_page_size,
    )
    page_size = norm["page_size"]
    cursor_query_binding = {k: v for k, v in norm.items() if k != "page_size"} | {
        "timezone": display_timezone
    }

    win_bounds: tuple[date, date, datetime, datetime] | None = None
    if norm["start_date"] and norm["end_date"]:
        s_d = date.fromisoformat(norm["start_date"])
        e_d = date.fromisoformat(norm["end_date"])
        w_s, w_e = _window_utc_bounds(s_d, e_d, display_tz)
        win_bounds = (s_d, e_d, w_s, w_e)

    with _repeatable_read_snapshot():
        with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
            now = now_fn()
            batch = _load_workspace_batch(auth_ctx.user_id)
            as_of_str = _format_utc_z(now)

            offset = 0
            is_continuation = cursor is not None and cursor != ""
            if is_continuation:
                assert cursor is not None
                offset, as_of_str = verify_activities_cursor(
                    cursor=cursor,
                    user_id=auth_ctx.user_id,
                    projection_revision=batch.projection_revision,
                    normalized_query=cursor_query_binding,
                    now=now,
                )

            # Collect all standalone tasks + representative recurring occurrences
            by_id: dict[str, dict[str, Any]] = {}
            for task in batch.tasks:
                wire = _serialize_task(batch, task, now=now, display_tz=display_tz)
                by_id[wire["id"]] = wire

            for resolver in batch.resolvers:
                reps = resolver.resolve_representatives(now=now, display_tz=display_tz)
                for occ in reps:
                    wire = occ.to_wire()
                    by_id[wire["id"]] = wire
                for ov in _collect_series_overdue(
                    resolver, now=now, display_tz=display_tz
                ):
                    wire = ov.to_wire()
                    by_id[wire["id"]] = wire

            # Filter and sort BEFORE pagination (global positions preserved!)
            filtered = [
                act
                for act in by_id.values()
                if _matches_activities_filter(act, norm=norm, win_bounds=win_bounds)
            ]
            ordered = _sort_activities(
                filtered, sort_by=norm["sort"], direction=norm["direction"]
            )

            non_paginated: list[tuple[int, dict[str, Any]]] = []
            completed_recurring: list[tuple[int, dict[str, Any]]] = []
            for global_pos, act in enumerate(ordered):
                if (
                    act.get("type") == "recurring_occurrence"
                    and act.get("status") == "completed"
                ):
                    completed_recurring.append((global_pos, act))
                else:
                    non_paginated.append((global_pos, act))

            completed_slice = completed_recurring[offset : offset + page_size]
            next_offset = offset + len(completed_slice)
            has_more = next_offset < len(completed_recurring)

            next_cursor: str | None = None
            if has_more:
                next_cursor = mint_activities_cursor(
                    user_id=auth_ctx.user_id,
                    projection_revision=batch.projection_revision,
                    normalized_query=cursor_query_binding,
                    as_of=as_of_str,
                    offset=next_offset,
                    now=now,
                )

            if is_continuation:
                page_entries = completed_slice
            else:
                page_entries = sorted(
                    non_paginated + completed_slice, key=lambda pair: pair[0]
                )

            return {
                "as_of": as_of_str,
                "display_timezone": display_timezone,
                "snapshot": batch.projection_revision,
                "results": [
                    {"position": str(pos), "activity": act} for pos, act in page_entries
                ],
                "next_cursor": next_cursor,
            }
