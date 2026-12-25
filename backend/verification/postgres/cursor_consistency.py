"""PostgreSQL coherent reads and opaque cursor invalidation (V17).

Verification-only module using disposable isolated schemas via
`PostgresVerificationHarness`. Implements the candidate coherent read and
signed opaque cursor protocol from
`docs/architecture/backend/backend-transaction-strategy.md` (Section 5):
- Short `REPEATABLE READ READ ONLY` PostgreSQL transactions started before
  the first data query so items, workspace counters, and result revision share
  one coherent database snapshot (zero torn reads under concurrent mutations).
- Deterministic ordering with UUID ascending tie-breaks and cursor-anchored
  continuation strictly for the completed recurring slice.
- HMAC-signed opaque cursor tokens binding owner, normalized query parameters
  (filters, sort, timezone, as_of, page_size), full projection result revision,
  last completed anchor UUID/position, and bounded expiry TTL.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from psycopg import pq, sql

from verification.postgres.workspace_queries import (
    _LEVEL_RANK,
    ActivityType,
    EffectiveActivity,
    WorkspaceCounters,
    WorkspaceSortField,
    _schedule_overlaps_window,
    _schedule_sort_instant,
    collect_tasks_representative_collection,
)

DEFAULT_CURSOR_TTL = timedelta(minutes=15)
_TEST_CURSOR_HMAC_SECRET = b"paced-v17-verification-cursor-signing-key"


class CursorError(ValueError):
    """Base error for V17 cursor validation and read consistency."""


class InvalidCursorError(CursorError):
    """Raised when a cursor token is malformed or fails HMAC verification."""


class CursorOwnerMismatchError(CursorError):
    """Raised when a cursor minted for another user is presented."""


class CursorExpiredError(CursorError):
    """Raised when a cursor's bounded lifetime has elapsed."""


class CursorQueryMismatchError(CursorError):
    """Raised when filters, sorting, timezone, as_of, or page_size changed."""


class CursorStaleError(CursorError):
    """Raised when underlying data/versions changed since the cursor was issued."""


@dataclass(frozen=True, slots=True)
class TasksCursorQuery:
    """Normalized query inputs bound into every signed pagination cursor."""

    user_id: UUID
    as_of: datetime
    display_timezone: str
    search: str | None = None
    category_id: UUID | None = None
    uncategorized_only: bool = False
    status: str | None = None
    priority: str | None = None
    effort: str | None = None
    date_range: tuple[date, date] | None = None
    sort_by: WorkspaceSortField = WorkspaceSortField.NAME
    descending: bool = False
    page_size: int = 50


@dataclass(frozen=True, slots=True)
class DecodedCursor:
    owner_id: UUID
    query_fingerprint: str
    result_revision: str
    last_completed_index: int
    last_completed_id: UUID
    issued_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class CoherentTasksPageResult:
    """Coherent snapshot page combining items, counters, revision, and cursor."""

    items: tuple[EffectiveActivity, ...]
    counters: WorkspaceCounters
    result_revision: str
    total_completed_recurring: int
    next_cursor: str | None
    has_next_page: bool
    transaction_isolation: str
    transaction_read_only: bool


def compute_query_fingerprint(query: TasksCursorQuery) -> str:
    """Canonical SHA-256 fingerprint of all query filter/sort/context inputs."""
    doc = {
        "search": query.search.strip().lower() if query.search else None,
        "category_id": str(query.category_id) if query.category_id else None,
        "uncategorized_only": query.uncategorized_only,
        "status": query.status,
        "priority": query.priority,
        "effort": query.effort,
        "date_range": (
            [query.date_range[0].isoformat(), query.date_range[1].isoformat()]
            if query.date_range is not None
            else None
        ),
        "sort_by": query.sort_by.value,
        "descending": query.descending,
        "display_timezone": query.display_timezone,
        "as_of": query.as_of.astimezone(timezone.utc).isoformat(),
        "page_size": query.page_size,
    }
    raw = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _sign_cursor_payload(
    payload_bytes: bytes, *, signing_secret: bytes = _TEST_CURSOR_HMAC_SECRET
) -> bytes:
    return hmac.new(signing_secret, payload_bytes, hashlib.sha256).digest()


def encode_cursor(
    cursor: DecodedCursor,
    *,
    signing_secret: bytes = _TEST_CURSOR_HMAC_SECRET,
) -> str:
    payload = {
        "v": 1,
        "owner": str(cursor.owner_id),
        "qf": cursor.query_fingerprint,
        "rev": cursor.result_revision,
        "idx": cursor.last_completed_index,
        "last_id": str(cursor.last_completed_id),
        "iat": cursor.issued_at.astimezone(timezone.utc).isoformat(),
        "exp": cursor.expires_at.astimezone(timezone.utc).isoformat(),
    }
    payload_bytes = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    sig = _sign_cursor_payload(payload_bytes, signing_secret=signing_secret)
    b64_payload = base64.urlsafe_b64encode(payload_bytes).decode("ascii")
    b64_sig = base64.urlsafe_b64encode(sig).decode("ascii")
    return f"{b64_payload}.{b64_sig}"


def decode_and_verify_cursor(
    token: str,
    *,
    signing_secret: bytes = _TEST_CURSOR_HMAC_SECRET,
) -> DecodedCursor:
    if not isinstance(token, str) or "." not in token:
        raise InvalidCursorError("Malformed cursor token.")
    parts = token.split(".")
    if len(parts) != 2:
        raise InvalidCursorError("Malformed cursor token segments.")
    b64_payload, b64_sig = parts
    try:
        payload_bytes = base64.urlsafe_b64decode(b64_payload.encode("ascii"))
        provided_sig = base64.urlsafe_b64decode(b64_sig.encode("ascii"))
    except Exception as exc:
        raise InvalidCursorError("Cursor token is not valid base64url.") from exc

    expected_sig = _sign_cursor_payload(payload_bytes, signing_secret=signing_secret)
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise InvalidCursorError("Cursor signature verification failed.")

    try:
        doc = json.loads(payload_bytes.decode("utf-8"))
        if doc.get("v") != 1:
            raise InvalidCursorError("Unsupported cursor version.")
        idx = int(doc["idx"])
        if idx < 0:
            raise InvalidCursorError("Cursor position must be non-negative.")
        return DecodedCursor(
            owner_id=UUID(doc["owner"]),
            query_fingerprint=str(doc["qf"]),
            result_revision=str(doc["rev"]),
            last_completed_index=idx,
            last_completed_id=UUID(doc["last_id"]),
            issued_at=datetime.fromisoformat(doc["iat"]),
            expires_at=datetime.fromisoformat(doc["exp"]),
        )
    except InvalidCursorError:
        raise
    except Exception as exc:
        raise InvalidCursorError("Cursor payload fields are invalid.") from exc


def _compute_snapshot_result_revision(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    ordered_filtered: list[EffectiveActivity],
    counters: WorkspaceCounters,
) -> str:
    """Compute a projection-complete result revision inside the active
    REPEATABLE READ snapshot covering:
    - All recurring_series aggregate versions for the owner
    - All categories (id + name)
    - All standalone tasks (id, title, status, schedule, category, priority, effort)
    - All occurrence_states (disposition, status, overrides, snapshots)
    - Exact ordered filtered activity IDs and workspace counters
    """
    s = sql.Identifier(schema_name)
    hasher = hashlib.sha256()

    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT id, version FROM {s}.recurring_series "
                "WHERE user_id = %s ORDER BY id ASC"
            ).format(s=s),
            (user_id,),
        )
        for row in cur.fetchall():
            hasher.update(f"series:{row[0]}:{row[1]}|".encode("utf-8"))

        cur.execute(
            sql.SQL(
                "SELECT id, name FROM {s}.categories WHERE user_id = %s ORDER BY id ASC"
            ).format(s=s),
            (user_id,),
        )
        for row in cur.fetchall():
            hasher.update(f"cat:{row[0]}:{row[1]}|".encode("utf-8"))

        cur.execute(
            sql.SQL(
                """
                SELECT id, category_id, title, status, completed_at,
                       start_at, due_at, all_day_date, priority, effort
                FROM {s}.tasks
                WHERE user_id = %s
                ORDER BY id ASC
                """
            ).format(s=s),
            (user_id,),
        )
        for row in cur.fetchall():
            hasher.update(f"task:{row!r}|".encode("utf-8"))

        cur.execute(
            sql.SQL(
                """
                SELECT occurrence_id, disposition, status, completed_at,
                       snapshot_start_at, snapshot_due_at, snapshot_all_day_date,
                       override_mask, override_title, override_category_id,
                       override_start_at, override_due_at, override_all_day_date
                FROM {s}.occurrence_states
                WHERE user_id = %s
                ORDER BY occurrence_id ASC
                """
            ).format(s=s),
            (user_id,),
        )
        for row in cur.fetchall():
            hasher.update(f"state:{row!r}|".encode("utf-8"))

    hasher.update(
        (
            f"counters:{counters.overdue}:"
            f"{counters.pending_not_overdue}:{counters.completed}|"
        ).encode("utf-8")
    )
    for act in ordered_filtered:
        hasher.update(
            f"ord:{act.activity_id}:{act.status}:{act.title}|".encode("utf-8")
        )
    return hasher.hexdigest()


def _filter_and_sort_activities(
    rep: tuple[EffectiveActivity, ...],
    query: TasksCursorQuery,
) -> list[EffectiveActivity]:
    tz = ZoneInfo(query.display_timezone)
    needle = query.search.strip().lower() if query.search else None
    win_bounds: tuple[datetime, datetime, date, date] | None = None
    if query.date_range is not None:
        d_start, d_end_inc = query.date_range
        d_end_exc = d_end_inc + timedelta(days=1)
        win_bounds = (
            datetime.combine(d_start, time(0, 0), tzinfo=tz).astimezone(timezone.utc),
            datetime.combine(d_end_exc, time(0, 0), tzinfo=tz).astimezone(timezone.utc),
            d_start,
            d_end_exc,
        )

    filtered: list[EffectiveActivity] = []
    for act in rep:
        if needle is not None:
            if (
                needle not in act.title.lower()
                and needle not in (act.description or "").lower()
            ):
                continue
        if query.uncategorized_only and act.category_id is not None:
            continue
        if query.category_id is not None and act.category_id != query.category_id:
            continue
        if query.status is not None and act.status != query.status:
            continue
        if query.priority is not None and act.priority != query.priority:
            continue
        if query.effort is not None and act.effort != query.effort:
            continue
        if win_bounds is not None and not _schedule_overlaps_window(
            act.schedule,
            window_start_utc=win_bounds[0],
            window_end_utc=win_bounds[1],
            local_start_date=win_bounds[2],
            local_end_date_exclusive=win_bounds[3],
        ):
            continue
        filtered.append(act)

    def _category_group_key(act: EffectiveActivity) -> tuple[int, str]:
        if act.category_name is None:
            return (1, "")
        return (0, act.category_name.lower())

    def _item_sort_key(act: EffectiveActivity) -> tuple[Any, ...]:
        cat_key = _category_group_key(act)
        uid_key = str(act.activity_id)
        if query.sort_by == WorkspaceSortField.NAME:
            name_val = act.title.lower()
            if query.descending:
                return (
                    cat_key,
                    tuple(-ord(ch) for ch in name_val),
                    0,
                    uid_key,
                )
            return (cat_key, name_val, uid_key)
        if query.sort_by == WorkspaceSortField.DUE_DATE:
            if act.schedule is None:
                return (cat_key, 1, 0.0, uid_key)
            ts = _schedule_sort_instant(act.schedule, tz).timestamp()
            return (cat_key, 0, -ts if query.descending else ts, uid_key)
        if query.sort_by == WorkspaceSortField.PRIORITY:
            if act.priority is None:
                return (cat_key, 1, 0, uid_key)
            rank = _LEVEL_RANK[act.priority]
            return (cat_key, 0, -rank if query.descending else rank, uid_key)
        if act.effort is None:
            return (cat_key, 1, 0, uid_key)
        rank = _LEVEL_RANK[act.effort]
        return (cat_key, 0, -rank if query.descending else rank, uid_key)

    return sorted(filtered, key=_item_sort_key)


def query_coherent_tasks_page(
    conn: psycopg.Connection[Any],
    schema_name: str,
    query: TasksCursorQuery,
    *,
    now: datetime,
    cursor_token: str | None = None,
    cursor_ttl: timedelta = DEFAULT_CURSOR_TTL,
    between_queries_hook: Callable[[], None] | None = None,
) -> CoherentTasksPageResult:
    """Execute a coherent REPEATABLE READ READ ONLY Tasks page + counter read.

    Validates cursor signature, ownership, expiry, query fingerprint, and
    snapshot result revision strictly inside the coherent PostgreSQL snapshot.
    """
    if not (1 <= query.page_size <= 100):
        raise ValueError("page_size must be between 1 and 100.")
    if cursor_ttl <= timedelta(0):
        raise ValueError("cursor_ttl must be positive.")

    query_fp = compute_query_fingerprint(query)
    decoded_cursor: DecodedCursor | None = None
    if cursor_token is not None:
        decoded_cursor = decode_and_verify_cursor(cursor_token)
        if decoded_cursor.owner_id != query.user_id:
            raise CursorOwnerMismatchError(
                "Cursor does not belong to the authenticated user."
            )
        if now >= decoded_cursor.expires_at:
            raise CursorExpiredError("Pagination cursor has expired.")
        if decoded_cursor.query_fingerprint != query_fp:
            raise CursorQueryMismatchError(
                "Pagination cursor does not match current filters or sorting."
            )

    if conn.info.transaction_status != pq.TransactionStatus.IDLE:
        conn.rollback()

    try:
        # Set REPEATABLE READ READ ONLY strictly BEFORE the first data query!
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cur.execute("SHOW transaction_isolation")
            iso_row = cur.fetchone()
            assert iso_row is not None
            tx_isolation = str(iso_row[0])

            cur.execute("SHOW transaction_read_only")
            ro_row = cur.fetchone()
            assert ro_row is not None
            tx_read_only = str(ro_row[0]).lower() == "on"

        # Query 1..N: representative collection (takes REPEATABLE READ snapshot)
        rep = collect_tasks_representative_collection(
            conn,
            schema_name,
            user_id=query.user_id,
            as_of=query.as_of,
            display_timezone=query.display_timezone,
        )

        # Optional test hook to fire concurrent writes on a peer connection
        # right in the middle of our multi-query read transaction!
        if between_queries_hook is not None:
            between_queries_hook()

        # Counters computed strictly from the same snapshot (independent of
        # active filters and pagination cursor!)
        counters = WorkspaceCounters(
            overdue=sum(1 for a in rep if a.status == "pending" and a.is_overdue),
            pending_not_overdue=sum(
                1 for a in rep if a.status == "pending" and not a.is_overdue
            ),
            completed=sum(1 for a in rep if a.status == "completed"),
        )

        ordered = _filter_and_sort_activities(rep, query)
        revision = _compute_snapshot_result_revision(
            conn,
            schema_name,
            user_id=query.user_id,
            ordered_filtered=ordered,
            counters=counters,
        )

        completed_recurring_entries = [
            (pos, act)
            for pos, act in enumerate(ordered)
            if act.activity_type == ActivityType.RECURRING_OCCURRENCE
            and act.status == "completed"
        ]
        total_comp_rec = len(completed_recurring_entries)

        if decoded_cursor is not None:
            if decoded_cursor.result_revision != revision:
                raise CursorStaleError(
                    "Workspace state or aggregate versions changed since "
                    "cursor was issued."
                )
            anchor_idx = decoded_cursor.last_completed_index
            if (
                anchor_idx >= total_comp_rec
                or completed_recurring_entries[anchor_idx][1].activity_id
                != decoded_cursor.last_completed_id
            ):
                raise CursorStaleError(
                    "Cursor anchor occurrence no longer matches snapshot order."
                )
            start_comp_idx = anchor_idx + 1
            include_non_comp_rec = False
        else:
            start_comp_idx = 0
            include_non_comp_rec = True

        end_comp_idx = min(start_comp_idx + query.page_size, total_comp_rec)
        selected_comp_entries = completed_recurring_entries[start_comp_idx:end_comp_idx]
        allowed_positions = {pos for pos, _ in selected_comp_entries}

        page_items: list[EffectiveActivity] = []
        for pos, act in enumerate(ordered):
            is_comp_rec = (
                act.activity_type == ActivityType.RECURRING_OCCURRENCE
                and act.status == "completed"
            )
            if is_comp_rec:
                if pos in allowed_positions:
                    page_items.append(act)
            elif include_non_comp_rec:
                page_items.append(act)

        has_next = end_comp_idx < total_comp_rec
        next_cursor: str | None = None
        if has_next and selected_comp_entries:
            last_slice_idx = end_comp_idx - 1
            last_act = selected_comp_entries[-1][1]
            next_cursor = encode_cursor(
                DecodedCursor(
                    owner_id=query.user_id,
                    query_fingerprint=query_fp,
                    result_revision=revision,
                    last_completed_index=last_slice_idx,
                    last_completed_id=last_act.activity_id,
                    issued_at=now,
                    expires_at=now + cursor_ttl,
                )
            )

        conn.commit()
        return CoherentTasksPageResult(
            items=tuple(page_items),
            counters=counters,
            result_revision=revision,
            total_completed_recurring=total_comp_rec,
            next_cursor=next_cursor,
            has_next_page=has_next,
            transaction_isolation=tx_isolation,
            transaction_read_only=tx_read_only,
        )
    except Exception:
        conn.rollback()
        raise
