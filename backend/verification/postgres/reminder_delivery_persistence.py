"""PostgreSQL reminder observation, FR04 account-wide claims & retention (PF-03/V24).

Closes PF-03 / FR04 (#152) and V24 (#157) authority correction by extending
PF-02's unified 17-table candidate schema inside the SAME isolated
`verify_<hex>` schema with the two temporary reminder technical tables
(total: 19 tables):
- `reminder_observations`
- `reminder_delivery_claims`

Authoritative guarantees verified in PostgreSQL 18.3:
- Account-wide logical entitlement uniqueness (`UNIQUE(owner_id, trigger_digest)`)
  for both timed reminders and FR04 floating all-day reminders across multiple
  eligible IANA timezones (no session/observer/device/timezone partitioning).
- Server-authoritative `reminder_semantic_generation` persisted on `tasks` and
  `recurring_series` (NEVER supplied by the caller/TriggerSpec!), derived under
  Rank 5 row locks so real committed A->B->A database mutations invalidate both
  renewal and claim of obsolete observations while unrelated edits (e.g., title)
  do not over-invalidate or re-arm consumed claims.
- Canonical bounded virtual-occurrence resolver under Rank 5 `recurring_series`
  lock using `RecurrenceRule.nominal_date_at` + `recurrence_segment_sources` +
  `derive_occurrence_identity` + `recurrence_exclusion_ranges` + effective
  `occurrence_states`/segment `reminders` — rejecting fabricated UUIDs,
  range-excluded slots, out-of-slice/stopped slots, disabled reminders, and
  stale schedule/reminder context without materializing infinite rows.
- Exact bounded finite last-possible-eligibility proof across ALL valid IANA
  timezones (`zoneinfo.available_timezones()`) including extreme offsets
  (`Pacific/Kiritimati` UTC+14 vs `Etc/GMT+12` UTC-12), DST spring-forward
  gaps, and DST fall-back folds, keeping claims for at least 24h AFTER last
  possible global eligibility.

Verification-only: deterministic injected clock for tests (production MUST
capture fresh server UTC time under root lock); no production models,
migrations, endpoints, workers, or browser notification delivery.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, available_timezones

import psycopg
from psycopg import sql

from verification.postgres.harness import (
    PostgresVerificationHarness,
    validate_isolated_schema_name,
)
from verification.postgres.integrated_persistence import (
    UNIFIED_CANDIDATE_TABLES,
    _acquire_rank1_rank2_fences,
    count_user_rows_across_schema,
    destroy_account_integrated,
    open_integrated_persistence_environment,
)
from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.rank_select_oracle import (
    index_for_exact_date,
    monthly_index_for_exact_date,
    weekly_index_for_exact_date,
    yearly_index_for_exact_date,
)
from verification.recurrence.segment_oracle import Frequency, RecurrenceRule

# Verification-only HMAC keys (NEVER used in production!)
_TEST_TRIGGER_KEY = b"pf03-verification-only-trigger-digest-key"
_TEST_CONTEXT_KEY = b"pf03-verification-only-context-digest-key"

REMINDER_GRACE_WINDOW = timedelta(seconds=60)
MAX_OBSERVATION_GAP = timedelta(seconds=30)
CLAIM_POST_ELIGIBILITY_RETENTION = timedelta(hours=24)
# Analytical global upper bound: UTC-12:00 (+12h) + 2h DST/historical safety margin
MAX_ANALYTICAL_ALL_DAY_OFFSET = timedelta(hours=14)
MAX_PROVENANCE_DEPTH = 128

REMINDER_TECHNICAL_TABLES: tuple[str, ...] = (
    "reminder_observations",
    "reminder_delivery_claims",
)
UNIFIED_19_CANDIDATE_TABLES: tuple[str, ...] = (
    *UNIFIED_CANDIDATE_TABLES,
    *REMINDER_TECHNICAL_TABLES,
)


class ReminderPersistenceError(RuntimeError):
    """Base error for PF-03/V24 reminder delivery persistence verification."""


class LateObservationError(ReminderPersistenceError):
    """Raised when first observation is attempted at or after trigger_at."""


class ObservationContinuityError(ReminderPersistenceError):
    """Raised when renewal/claim lacks unexpired matching observation context."""


class ClaimDeniedError(ReminderPersistenceError):
    """Raised when claim admission is denied (already claimed, grace, invalid)."""

    def __init__(self, *, code: str, detail: str) -> None:
        self.code = code
        super().__init__(f"[{code}] {detail}")


class InjectedReminderClaimFailureError(ReminderPersistenceError):
    """Intentional pre-commit failure proving rollback leaves zero claim."""


class InjectedTaskMutationFailureError(ReminderPersistenceError):
    """Intentional pre-commit failure proving rolled-back mutation keeps gen."""


@dataclass(frozen=True, slots=True)
class TriggerSpec:
    """Caller-supplied logical trigger request (NO semantic_generation field!).

    Authoritative `reminder_semantic_generation` is ALWAYS read from PostgreSQL
    under the Rank 5 aggregate lock, never trusted from the caller.
    """

    activity_kind: str  # "task" | "occurrence"
    activity_id: UUID
    # Timed reminder fields (present iff all_day_date is None)
    effective_start_utc: datetime | None = None
    offset_minutes: int | None = None
    # All-day FR04 fields (present iff effective_start_utc is None)
    all_day_date: date | None = None
    local_reminder_time: time | None = None

    def __post_init__(self) -> None:
        if self.activity_kind not in ("task", "occurrence"):
            raise ValueError("activity_kind must be 'task' or 'occurrence'.")
        is_timed = (
            self.effective_start_utc is not None and self.offset_minutes is not None
        )
        is_all_day = (
            self.all_day_date is not None and self.local_reminder_time is not None
        )
        if is_timed == is_all_day:
            raise ValueError("TriggerSpec must be strictly timed XOR all-day.")

    @property
    def is_all_day(self) -> bool:
        return self.all_day_date is not None


@dataclass(frozen=True, slots=True)
class ObservationRecord:
    observation_id: UUID
    owner_id: UUID
    session_id: UUID
    observer_id: UUID
    trigger_at: datetime
    first_observed_at: datetime
    last_observed_at: datetime
    expires_at: datetime
    trigger_digest: bytes
    context_digest: bytes
    authoritative_generation: int


@dataclass(frozen=True, slots=True)
class ClaimGrant:
    claim_id: UUID
    owner_id: UUID
    activity_kind: str
    activity_id: UUID
    trigger_at: datetime
    admitted_at: datetime
    grant_expires_at: datetime
    retention_expires_at: datetime


@dataclass(frozen=True, slots=True)
class AllDayEligibilityBound:
    floating_date: date
    local_time: time
    earliest_trigger_utc: datetime
    earliest_zone: str
    latest_trigger_utc: datetime
    latest_zone: str
    last_possible_eligibility_utc: datetime
    retention_expires_at: datetime
    zones_evaluated: int


@lru_cache(maxsize=1)
def _sorted_valid_iana_zones() -> tuple[str, ...]:
    """Return every valid IANA zone name available in Python's tzdata."""
    zones: list[str] = []
    for name in sorted(available_timezones()):
        try:
            ZoneInfo(name)
        except Exception:
            continue
        zones.append(name)
    assert len(zones) > 400, f"Unexpectedly few IANA zones: {len(zones)}"
    return tuple(zones)


def resolve_all_day_trigger_utc(
    floating_date: date,
    local_reminder_time: time,
    iana_timezone: str,
) -> datetime:
    """Resolve floating `(date, local_time)` in `iana_timezone` to UTC.

    DST handling:
    - Fall-back fold (ambiguous wall time): deterministically chooses `fold=0`
      (first occurrence).
    - Spring-forward gap (non-existent wall time): detects roundtrip mismatch
      and deterministically advances to the exact post-transition instant.
    """
    tz = ZoneInfo(iana_timezone)
    naive = datetime.combine(floating_date, local_reminder_time)
    candidate = naive.replace(tzinfo=tz, fold=0)
    utc_dt = candidate.astimezone(timezone.utc)
    roundtrip = utc_dt.astimezone(tz)
    if roundtrip.date() == floating_date and roundtrip.time() == local_reminder_time:
        return utc_dt

    # Non-existent local wall time (spring-forward DST gap):
    # Binary-search whole UTC seconds for the exact post-transition instant
    # where local wall time >= naive (0 microseconds).
    low_s = int((utc_dt - timedelta(hours=3)).timestamp())
    high_s = int((utc_dt + timedelta(hours=3)).timestamp())
    while low_s < high_s:
        mid_s = (low_s + high_s) // 2
        mid_dt = datetime.fromtimestamp(mid_s, tz=timezone.utc)
        if mid_dt.astimezone(tz).replace(tzinfo=None) >= naive:
            high_s = mid_s
        else:
            low_s = mid_s + 1
    return datetime.fromtimestamp(high_s, tz=timezone.utc)


def compute_all_day_eligibility_bound(
    floating_date: date,
    local_reminder_time: time,
) -> AllDayEligibilityBound:
    """Prove finite last-possible-eligibility bound across ALL IANA zones."""
    zones = _sorted_valid_iana_zones()
    earliest_dt: datetime | None = None
    earliest_z = ""
    latest_dt: datetime | None = None
    latest_z = ""

    for z in zones:
        resolved = resolve_all_day_trigger_utc(floating_date, local_reminder_time, z)
        if earliest_dt is None or resolved < earliest_dt:
            earliest_dt = resolved
            earliest_z = z
        if latest_dt is None or resolved > latest_dt:
            latest_dt = resolved
            latest_z = z

    assert earliest_dt is not None and latest_dt is not None
    naive_utc = datetime.combine(
        floating_date, local_reminder_time, tzinfo=timezone.utc
    )
    assert latest_dt <= naive_utc + MAX_ANALYTICAL_ALL_DAY_OFFSET, (
        f"Latest trigger {latest_dt} ({latest_z}) exceeded analytical bound!"
    )

    last_elig = latest_dt + REMINDER_GRACE_WINDOW
    retention_exp = last_elig + CLAIM_POST_ELIGIBILITY_RETENTION
    return AllDayEligibilityBound(
        floating_date=floating_date,
        local_time=local_reminder_time,
        earliest_trigger_utc=earliest_dt,
        earliest_zone=earliest_z,
        latest_trigger_utc=latest_dt,
        latest_zone=latest_z,
        last_possible_eligibility_utc=last_elig,
        retention_expires_at=retention_exp,
        zones_evaluated=len(zones),
    )


def resolve_trigger_instant_utc(spec: TriggerSpec, device_timezone: str) -> datetime:
    """Compute server-resolved UTC trigger instant for timed or all-day spec."""
    if spec.is_all_day:
        assert spec.all_day_date is not None and spec.local_reminder_time is not None
        return resolve_all_day_trigger_utc(
            spec.all_day_date, spec.local_reminder_time, device_timezone
        )
    assert spec.effective_start_utc is not None and spec.offset_minutes is not None
    return spec.effective_start_utc.astimezone(timezone.utc) - timedelta(
        minutes=spec.offset_minutes
    )


def compute_logical_trigger_digest(owner_id: UUID, spec: TriggerSpec) -> bytes:
    """Compute account-wide logical entitlement digest (NO zone/session/title!).

    For FR04 all-day reminders, two devices in completely different timezones
    produce the EXACT same `trigger_digest`.
    """
    if spec.is_all_day:
        assert spec.all_day_date is not None and spec.local_reminder_time is not None
        payload = {
            "v": 1,
            "owner": str(owner_id),
            "kind": spec.activity_kind,
            "id": str(spec.activity_id),
            "mode": "all_day",
            "date": spec.all_day_date.isoformat(),
            "local_time": spec.local_reminder_time.isoformat(),
        }
    else:
        assert spec.effective_start_utc is not None and spec.offset_minutes is not None
        payload = {
            "v": 1,
            "owner": str(owner_id),
            "kind": spec.activity_kind,
            "id": str(spec.activity_id),
            "mode": "timed",
            "start_utc": spec.effective_start_utc.astimezone(timezone.utc).isoformat(),
            "offset_min": spec.offset_minutes,
        }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(_TEST_TRIGGER_KEY, encoded, hashlib.sha256).digest()


def compute_context_digest(
    owner_id: UUID,
    spec: TriggerSpec,
    *,
    device_timezone: str,
    trigger_at_utc: datetime,
    authoritative_generation: int,
) -> bytes:
    """Compute observation context digest binding zone, instant & DB generation."""
    payload = {
        "v": 1,
        "owner": str(owner_id),
        "kind": spec.activity_kind,
        "id": str(spec.activity_id),
        "tz": device_timezone,
        "trigger_utc": trigger_at_utc.astimezone(timezone.utc).isoformat(),
        "gen": authoritative_generation,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(_TEST_CONTEXT_KEY, encoded, hashlib.sha256).digest()


def create_reminder_technical_tables(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> None:
    """Extend PF-02 unified schema with `reminder_observations` & `claims`."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                -- 18. reminder_observations (Temporary technical table 1/2)
                CREATE TABLE {s}.reminder_observations (
                    id UUID PRIMARY KEY,
                    owner_id UUID NOT NULL
                        REFERENCES {s}.users(id) ON DELETE RESTRICT,
                    authenticated_session_id UUID NOT NULL,
                    auth_epoch BIGINT NOT NULL CHECK (auth_epoch >= 1),
                    observer_id UUID NOT NULL,
                    activity_kind VARCHAR(16) NOT NULL CHECK (
                        activity_kind IN ('task', 'occurrence')
                    ),
                    activity_id UUID NOT NULL,
                    trigger_digest BYTEA NOT NULL
                        CHECK (octet_length(trigger_digest) = 32),
                    context_digest BYTEA NOT NULL
                        CHECK (octet_length(context_digest) = 32),
                    trigger_at TIMESTAMPTZ NOT NULL,
                    first_observed_at TIMESTAMPTZ NOT NULL,
                    last_observed_at TIMESTAMPTZ NOT NULL,
                    expires_at TIMESTAMPTZ NOT NULL,
                    UNIQUE (
                        owner_id,
                        authenticated_session_id,
                        observer_id,
                        trigger_digest
                    ),
                    FOREIGN KEY (owner_id, authenticated_session_id)
                        REFERENCES {s}.authenticated_sessions (user_id, id)
                        ON DELETE CASCADE,
                    CHECK (first_observed_at < trigger_at),
                    CHECK (
                        last_observed_at >= first_observed_at
                        AND last_observed_at < expires_at
                    ),
                    CHECK (expires_at <= trigger_at + INTERVAL '60 seconds')
                );
                CREATE INDEX rem_obs_expires_idx
                    ON {s}.reminder_observations (expires_at, id);
                CREATE INDEX rem_obs_owner_session_idx
                    ON {s}.reminder_observations (owner_id, authenticated_session_id);
                CREATE INDEX rem_obs_owner_activity_idx
                    ON {s}.reminder_observations (owner_id, activity_kind, activity_id);

                -- 19. reminder_delivery_claims (Temporary technical table 2/2)
                -- NO FK to tasks or occurrence_states so consumed claims survive
                -- task deletion, completion, config edits, logout, and obs cleanup!
                CREATE TABLE {s}.reminder_delivery_claims (
                    id UUID PRIMARY KEY,
                    owner_id UUID NOT NULL
                        REFERENCES {s}.users(id) ON DELETE RESTRICT,
                    activity_kind VARCHAR(16) NOT NULL CHECK (
                        activity_kind IN ('task', 'occurrence')
                    ),
                    activity_id UUID NOT NULL,
                    trigger_digest BYTEA NOT NULL
                        CHECK (octet_length(trigger_digest) = 32),
                    trigger_at TIMESTAMPTZ NOT NULL,
                    admitted_at TIMESTAMPTZ NOT NULL,
                    grant_expires_at TIMESTAMPTZ NOT NULL,
                    expires_at TIMESTAMPTZ NOT NULL,
                    UNIQUE (owner_id, trigger_digest),
                    CHECK (
                        admitted_at >= trigger_at
                        AND admitted_at < trigger_at + INTERVAL '60 seconds'
                    ),
                    CHECK (
                        grant_expires_at > admitted_at
                        AND grant_expires_at <= trigger_at + INTERVAL '60 seconds'
                    ),
                    CHECK (expires_at >= trigger_at + INTERVAL '24 hours 60 seconds')
                );
                CREATE INDEX rem_claims_expires_idx
                    ON {s}.reminder_delivery_claims (expires_at, id);
                """
            ).format(s=s)
        )
    conn.commit()


@contextmanager
def open_reminder_delivery_environment(
    harness: PostgresVerificationHarness,
) -> Iterator[str]:
    """Open the unified 19-table schema (PF-02 17 tables + PF-03 2 tables)."""
    with open_integrated_persistence_environment(harness) as schema_name:
        create_reminder_technical_tables(harness.conn_a, schema_name)
        yield schema_name


def _rule_from_segment_row(row: tuple[Any, ...]) -> RecurrenceRule:
    (
        _seg_id,
        freq,
        step,
        anchor_d,
        wd_iso,
        end_type,
        end_d,
        end_count,
        _s_idx,
        _e_idx,
        _l_time,
        _dur_min,
        _o_tz,
    ) = row
    py_weekdays = tuple(int(d) - 1 for d in wd_iso) if wd_iso is not None else None
    return RecurrenceRule(
        frequency=Frequency(str(freq)),
        start_date=anchor_d,
        interval=int(step),
        weekdays=py_weekdays,
        end_date=end_d if end_type == "date" else None,
        max_occurrences=int(end_count) if end_type == "count" else None,
    )


def _exact_index_for_date(rule: RecurrenceRule, target_date: date) -> int | None:
    """Delegate O(1) exact date -> index lookup to verified V01 rank/select oracle."""
    if rule.frequency == Frequency.DAILY:
        return index_for_exact_date(
            rule.start_date,
            rule.interval,
            target_date,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    if rule.frequency == Frequency.WEEKLY:
        return weekly_index_for_exact_date(
            rule.start_date,
            rule.interval,
            target_date,
            weekdays=rule.weekdays,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    if rule.frequency == Frequency.MONTHLY:
        return monthly_index_for_exact_date(
            rule.start_date,
            rule.interval,
            target_date,
            end_date=rule.end_date,
            max_occurrences=rule.max_occurrences,
        )
    return yearly_index_for_exact_date(
        rule.start_date,
        rule.interval,
        target_date,
        end_date=rule.end_date,
        max_occurrences=rule.max_occurrences,
    )


def _resolve_canonical_provenance(
    *,
    live_seg_id: UUID,
    slot_index: int,
    nominal_date: date,
    segs_by_id: dict[UUID, tuple[Any, ...]],
    edges_by_target: dict[UUID, list[tuple[Any, ...]]],
    max_depth: int = MAX_PROVENANCE_DEPTH,
) -> tuple[UUID, set[tuple[UUID, int]]]:
    """Resolve canonical UUIDv5 & all visited ancestor coordinates fail-closed.

    - Supports `copy`, `date`, and `explicit_anchor` provenance modes; fails
      closed on any unsupported mode.
    - Explores ALL matching parent edges (never stops at first match):
      convergent paths to the same canonical birth origin deduplicate cleanly,
      while distinct origins fail closed with `AMBIGUOUS_PROVENANCE`.
    - Explicitly fails closed with `PROVENANCE_DEPTH_EXCEEDED` if a matching
      parent exists beyond `max_depth` (never truncates silently).
    """
    terminal_origins: set[tuple[UUID, UUID, date]] = set()
    visited_coords: set[tuple[UUID, int]] = set()
    rules_cache: dict[UUID, RecurrenceRule] = {}

    def _get_rule(seg_id: UUID) -> RecurrenceRule:
        rule = rules_cache.get(seg_id)
        if rule is None:
            rule = _rule_from_segment_row(segs_by_id[seg_id][:13])
            rules_cache[seg_id] = rule
        return rule

    stack: list[tuple[UUID, int, date, int, tuple[tuple[UUID, int], ...]]] = [
        (live_seg_id, slot_index, nominal_date, 0, ((live_seg_id, slot_index),))
    ]
    while stack:
        cur_seg, cur_idx, cur_date, depth, path = stack.pop()
        visited_coords.add((cur_seg, cur_idx))

        parents: list[tuple[UUID, int, date]] = []
        for edge in edges_by_target.get(cur_seg, ()):
            _t_seg, src_seg, src_s, src_e, tgt_s, tgt_e, mode = edge
            if cur_idx < int(tgt_s) or (tgt_e is not None and cur_idx >= int(tgt_e)):
                continue
            if src_seg not in segs_by_id:
                raise ClaimDeniedError(
                    code="AMBIGUOUS_PROVENANCE",
                    detail="Provenance edge references missing source segment.",
                )
            src_rule = _get_rule(src_seg)
            if mode == "copy":
                cand_idx = int(src_s) + (cur_idx - int(tgt_s))
                if cand_idx < int(src_s) or (
                    src_e is not None and cand_idx >= int(src_e)
                ):
                    continue
                cand_d = src_rule.nominal_date_at(cand_idx)
                if cand_d is not None:
                    parents.append((src_seg, cand_idx, cand_d))
            elif mode == "explicit_anchor":
                if cur_idx != int(tgt_s):
                    continue
                cand_idx = int(src_s)
                if src_e is not None and cand_idx >= int(src_e):
                    continue
                cand_d = src_rule.nominal_date_at(cand_idx)
                if cand_d is not None:
                    parents.append((src_seg, cand_idx, cand_d))
            elif mode == "date":
                cand_idx = _exact_index_for_date(src_rule, cur_date)
                if cand_idx is None:
                    continue
                if cand_idx < int(src_s) or (
                    src_e is not None and cand_idx >= int(src_e)
                ):
                    continue
                cand_d = src_rule.nominal_date_at(cand_idx)
                if cand_d == cur_date:
                    parents.append((src_seg, cand_idx, cand_d))
            else:
                raise ClaimDeniedError(
                    code="UNSUPPORTED_PROVENANCE",
                    detail=f"Unsupported provenance match_mode: {mode!r}.",
                )

        if not parents:
            occ_id = derive_occurrence_identity(cur_seg, cur_date)
            terminal_origins.add((occ_id, cur_seg, cur_date))
            continue

        if depth >= max_depth:
            raise ClaimDeniedError(
                code="PROVENANCE_DEPTH_EXCEEDED",
                detail=f"Provenance chain exceeded max_depth={max_depth}.",
            )

        for p_seg, p_idx, p_date in parents:
            if (p_seg, p_idx) in path:
                raise ClaimDeniedError(
                    code="AMBIGUOUS_PROVENANCE",
                    detail="Cycle detected in provenance graph.",
                )
            stack.append((p_seg, p_idx, p_date, depth + 1, (*path, (p_seg, p_idx))))

    if not terminal_origins:
        raise ClaimDeniedError(
            code="ACTIVITY_NOT_ELIGIBLE",
            detail="Could not resolve canonical birth origin.",
        )
    if len(terminal_origins) > 1:
        raise ClaimDeniedError(
            code="AMBIGUOUS_PROVENANCE",
            detail=(
                f"Ambiguous provenance: {len(terminal_origins)} distinct "
                "canonical origins matched live slot."
            ),
        )
    canonical_occ_id, _origin_seg, _origin_date = next(iter(terminal_origins))
    return canonical_occ_id, visited_coords


def _resolve_virtual_occurrence_under_root_lock(
    cur: psycopg.Cursor[Any],
    schema_name: str,
    *,
    owner_id: UUID,
    series_id: UUID,
    slot_index: int,
    spec: TriggerSpec,
    max_provenance_depth: int = MAX_PROVENANCE_DEPTH,
) -> int:
    """Authoritatively resolve a live occurrence under Rank 5 root lock.

    Verifies without infinite materialization:
    1. Owning `recurring_series` exists and locks it `FOR SHARE`.
    2. `slot_index` lies inside a live `recurrence_segments` slice and yields
       an actual nominal date via O(1) `RecurrenceRule.nominal_date_at`.
    3. Canonical provenance graph (`copy`, `date`, `explicit_anchor`) resolves
       unambiguously within `max_provenance_depth` to ONE canonical UUIDv5
       matching `spec.activity_id` (rejecting fabricated, ambiguous, or
       over-deep provenance fail-closed).
    4. No coordinate across any resolved ancestry path is excluded by
       `recurrence_exclusion_ranges`.
    5. Optional `occurrence_states` row is not suppressed/completed/reminder-off.
    6. Effective schedule and effective reminder (occurrence custom or live
       segment default) match `spec`.
    Returns persisted `recurring_series.reminder_semantic_generation`.
    """
    if slot_index < 0:
        raise ClaimDeniedError(
            code="ACTIVITY_NOT_ELIGIBLE",
            detail="slot_index must be non-negative.",
        )
    s = sql.Identifier(validate_isolated_schema_name(schema_name))

    cur.execute(
        sql.SQL(
            "SELECT reminder_semantic_generation FROM {s}.recurring_series "
            "WHERE user_id = %s AND id = %s FOR SHARE"
        ).format(s=s),
        (owner_id, series_id),
    )
    root_row = cur.fetchone()
    if root_row is None:
        raise ClaimDeniedError(
            code="ACTIVITY_NOT_ELIGIBLE",
            detail="Owning recurring series not found.",
        )
    series_gen = int(root_row[0])

    # Load all segments of this series (live + retired for provenance walking)
    cur.execute(
        sql.SQL(
            """
            SELECT id, frequency, interval_step, anchor_date, weekdays,
                   end_type, end_date, end_count, start_index,
                   end_index_exclusive, local_start_time, duration_minutes,
                   origin_timezone, active_order
            FROM {s}.recurrence_segments
            WHERE user_id = %s AND series_id = %s
            ORDER BY active_order NULLS LAST, id ASC
            """
        ).format(s=s),
        (owner_id, series_id),
    )
    all_seg_rows = cur.fetchall()
    segs_by_id: dict[UUID, tuple[Any, ...]] = {r[0]: r for r in all_seg_rows}

    live_seg_row: tuple[Any, ...] | None = None
    for r in all_seg_rows:
        active_order = r[13]
        if active_order is None:
            continue
        s_idx, e_idx = int(r[8]), r[9]
        if slot_index >= s_idx and (e_idx is None or slot_index < int(e_idx)):
            live_seg_row = r
            break

    if live_seg_row is None:
        raise ClaimDeniedError(
            code="ACTIVITY_NOT_ELIGIBLE",
            detail=f"slot_index={slot_index} is outside any live segment slice.",
        )

    live_seg_id: UUID = live_seg_row[0]
    live_rule = _rule_from_segment_row(live_seg_row[:13])
    nominal_d = live_rule.nominal_date_at(slot_index)
    if nominal_d is None:
        raise ClaimDeniedError(
            code="ACTIVITY_NOT_ELIGIBLE",
            detail=f"slot_index={slot_index} exceeds rule termination bounds.",
        )

    # Walk canonical provenance graph via recurrence_segment_sources
    cur.execute(
        sql.SQL(
            """
            SELECT target_segment_id, source_segment_id, source_start_index,
                   source_end_index_exclusive, target_start_index,
                   target_end_index_exclusive, match_mode
            FROM {s}.recurrence_segment_sources
            WHERE user_id = %s AND series_id = %s
            ORDER BY target_segment_id ASC, source_order ASC
            """
        ).format(s=s),
        (owner_id, series_id),
    )
    edges_by_target: dict[UUID, list[tuple[Any, ...]]] = {}
    for edge in cur.fetchall():
        edges_by_target.setdefault(edge[0], []).append(edge)

    canonical_occ_id, visited_coords = _resolve_canonical_provenance(
        live_seg_id=live_seg_id,
        slot_index=slot_index,
        nominal_date=nominal_d,
        segs_by_id=segs_by_id,
        edges_by_target=edges_by_target,
        max_depth=max_provenance_depth,
    )
    if canonical_occ_id != spec.activity_id:
        raise ClaimDeniedError(
            code="ACTIVITY_NOT_ELIGIBLE",
            detail="Fabricated or mismatched occurrence UUID for live slot.",
        )

    # Check recurrence_exclusion_ranges across EVERY resolved ancestry coordinate
    cur.execute(
        sql.SQL(
            """
            SELECT source_segment_id, start_index, end_index_exclusive
            FROM {s}.recurrence_exclusion_ranges
            WHERE user_id = %s AND series_id = %s
            """
        ).format(s=s),
        (owner_id, series_id),
    )
    exclusions = cur.fetchall()
    for seg_id, idx in visited_coords:
        for ex_seg, ex_s, ex_e in exclusions:
            if ex_seg == seg_id and idx >= int(ex_s):
                if ex_e is None or idx < int(ex_e):
                    raise ClaimDeniedError(
                        code="ACTIVITY_NOT_ELIGIBLE",
                        detail="Occurrence excluded by recurrence exclusion range.",
                    )

    # Check optional persisted occurrence_states row
    cur.execute(
        sql.SQL(
            """
            SELECT disposition, status, reminder_mode, override_mask,
                   override_start_at, override_all_day_date
            FROM {s}.occurrence_states
            WHERE user_id = %s AND series_id = %s AND occurrence_id = %s
            """
        ).format(s=s),
        (owner_id, series_id, canonical_occ_id),
    )
    st_row = cur.fetchone()
    reminder_mode = "inherit"
    eff_start_utc: datetime | None = None
    eff_all_day: date | None = None

    if st_row is not None:
        disp, st, r_mode, o_mask, o_start, o_ad = st_row
        if disp != "active" or st != "pending" or r_mode == "off":
            raise ClaimDeniedError(
                code="ACTIVITY_NOT_ELIGIBLE",
                detail="Occurrence is suppressed, completed, or reminder off.",
            )
        reminder_mode = str(r_mode)
        if "schedule" in (o_mask or ()):
            eff_start_utc = o_start
            eff_all_day = o_ad

    if eff_start_utc is None and eff_all_day is None:
        l_time, _dur_min, o_tz = live_seg_row[10], live_seg_row[11], live_seg_row[12]
        if l_time is not None and o_tz is not None:
            eff_start_utc = resolve_all_day_trigger_utc(nominal_d, l_time, str(o_tz))
        else:
            eff_all_day = nominal_d

    # Resolve authoritative effective reminder row (custom or inherited segment)
    if reminder_mode == "custom":
        cur.execute(
            sql.SQL(
                "SELECT offset_minutes, local_reminder_time FROM {s}.reminders "
                "WHERE user_id = %s AND occurrence_id = %s"
            ).format(s=s),
            (owner_id, canonical_occ_id),
        )
    else:
        cur.execute(
            sql.SQL(
                "SELECT offset_minutes, local_reminder_time FROM {s}.reminders "
                "WHERE user_id = %s AND segment_id = %s"
            ).format(s=s),
            (owner_id, live_seg_id),
        )
    rem_row = cur.fetchone()
    if rem_row is None:
        raise ClaimDeniedError(
            code="ACTIVITY_NOT_ELIGIBLE",
            detail="Occurrence has no active reminder configured.",
        )
    r_off, r_ltime = rem_row

    if spec.is_all_day:
        if eff_all_day != spec.all_day_date or r_ltime != spec.local_reminder_time:
            raise ClaimDeniedError(
                code="TRIGGER_CONTEXT_STALE",
                detail="Occurrence all-day schedule/reminder mismatches live state.",
            )
    else:
        if eff_start_utc != spec.effective_start_utc or r_off != spec.offset_minutes:
            raise ClaimDeniedError(
                code="TRIGGER_CONTEXT_STALE",
                detail="Occurrence timed schedule/reminder does not match live state.",
            )

    return series_gen


def _lock_and_verify_live_activity_rank5(
    cur: psycopg.Cursor[Any],
    schema_name: str,
    *,
    owner_id: UUID,
    spec: TriggerSpec,
    series_id: UUID | None,
    slot_index: int | None,
    max_provenance_depth: int = MAX_PROVENANCE_DEPTH,
) -> int:
    """Rank 5: Lock owning task or series `FOR SHARE` & return DB generation."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    if spec.activity_kind == "task":
        cur.execute(
            sql.SQL(
                """
                SELECT t.status, t.start_at, t.all_day_date,
                       t.reminder_semantic_generation,
                       r.offset_minutes, r.local_reminder_time
                FROM {s}.tasks t
                JOIN {s}.reminders r
                  ON r.user_id = t.user_id AND r.task_id = t.id
                WHERE t.user_id = %s AND t.id = %s
                FOR SHARE OF t
                """
            ).format(s=s),
            (owner_id, spec.activity_id),
        )
        row = cur.fetchone()
        if row is None:
            raise ClaimDeniedError(
                code="ACTIVITY_NOT_ELIGIBLE",
                detail="Task missing or reminder disabled.",
            )
        t_status, t_start, t_ad, t_gen, r_off, r_ltime = row
        if t_status != "pending":
            raise ClaimDeniedError(
                code="ACTIVITY_COMPLETED",
                detail="Completed task cannot emit reminder.",
            )
        if spec.is_all_day:
            if t_ad != spec.all_day_date or r_ltime != spec.local_reminder_time:
                raise ClaimDeniedError(
                    code="TRIGGER_CONTEXT_STALE",
                    detail="Task all-day schedule/reminder changed.",
                )
        else:
            if t_start != spec.effective_start_utc or r_off != spec.offset_minutes:
                raise ClaimDeniedError(
                    code="TRIGGER_CONTEXT_STALE",
                    detail="Task timed schedule/reminder changed.",
                )
        return int(t_gen)

    if series_id is None or slot_index is None:
        raise ClaimDeniedError(
            code="ACTIVITY_NOT_ELIGIBLE",
            detail="Occurrence resolution requires series_id and slot_index locator.",
        )
    return _resolve_virtual_occurrence_under_root_lock(
        cur,
        schema_name,
        owner_id=owner_id,
        series_id=series_id,
        slot_index=slot_index,
        spec=spec,
        max_provenance_depth=max_provenance_depth,
    )


def mutate_task_schedule_pg(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    session_key: str,
    task_id: UUID,
    new_start_at: datetime,
    new_due_at: datetime,
    now: datetime,
    fail_before_commit: bool = False,
) -> tuple[int, int]:
    """Real PostgreSQL schedule mutation bumping version & reminder_semantic_generation.

    Returns `(new_version, new_semantic_generation)`.
    """
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    try:
        with conn.cursor() as cur:
            owner_id, _, _ = _acquire_rank1_rank2_fences(
                cur, schema_name, session_key=session_key, now=now
            )
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.tasks
                    SET start_at = %s,
                        due_at = %s,
                        version = version + 1,
                        reminder_semantic_generation =
                            reminder_semantic_generation + 1
                    WHERE user_id = %s AND id = %s
                    RETURNING version, reminder_semantic_generation
                    """
                ).format(s=s),
                (new_start_at, new_due_at, owner_id, task_id),
            )
            row = cur.fetchone()
            assert row is not None
            new_ver, new_gen = int(row[0]), int(row[1])
            if fail_before_commit:
                raise InjectedTaskMutationFailureError(
                    "Injected pre-commit failure during task schedule mutation."
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return new_ver, new_gen


def mutate_task_title_unrelated_pg(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    session_key: str,
    task_id: UUID,
    new_title: str,
    now: datetime,
) -> tuple[int, int]:
    """Unrelated edit (title): bumps `version` ONLY, NOT semantic generation."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    try:
        with conn.cursor() as cur:
            owner_id, _, _ = _acquire_rank1_rank2_fences(
                cur, schema_name, session_key=session_key, now=now
            )
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.tasks
                    SET title = %s, version = version + 1
                    WHERE user_id = %s AND id = %s
                    RETURNING version, reminder_semantic_generation
                    """
                ).format(s=s),
                (new_title, owner_id, task_id),
            )
            row = cur.fetchone()
            assert row is not None
            new_ver, gen = int(row[0]), int(row[1])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return new_ver, gen


def observe_reminder_trigger_pg(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    session_key: str,
    observer_id: UUID,
    spec: TriggerSpec,
    device_timezone: str,
    now: datetime,
    is_renewal: bool = False,
    series_id: UUID | None = None,
    slot_index: int | None = None,
    max_provenance_depth: int = MAX_PROVENANCE_DEPTH,
    after_rank6_lock_hook: Callable[[UUID], None] | None = None,
) -> ObservationRecord:
    """Rank 1 -> 2 -> 5 -> 6 pre-trigger observation or contiguous renewal."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    trigger_at = resolve_trigger_instant_utc(spec, device_timezone)
    grace_end = trigger_at + REMINDER_GRACE_WINDOW
    new_expires_at = min(now + MAX_OBSERVATION_GAP, grace_end)

    try:
        with conn.cursor() as cur:
            owner_id, session_id, live_epoch = _acquire_rank1_rank2_fences(
                cur, schema_name, session_key=session_key, now=now
            )
            live_gen = _lock_and_verify_live_activity_rank5(
                cur,
                schema_name,
                owner_id=owner_id,
                spec=spec,
                series_id=series_id,
                slot_index=slot_index,
                max_provenance_depth=max_provenance_depth,
            )
            trig_digest = compute_logical_trigger_digest(owner_id, spec)
            ctx_digest = compute_context_digest(
                owner_id,
                spec,
                device_timezone=device_timezone,
                trigger_at_utc=trigger_at,
                authoritative_generation=live_gen,
            )

            if not is_renewal:
                if now >= trigger_at:
                    raise LateObservationError(
                        "First observation MUST be strictly before trigger_at."
                    )
                # Fresh pre-trigger observation replaces any obsolete observation
                # for the same (owner, session, observer, trigger_digest) strictly
                # BEFORE trigger_at with brand-new first_observed_at = now.
                cur.execute(
                    sql.SQL(
                        """
                        DELETE FROM {s}.reminder_observations
                        WHERE owner_id = %s
                          AND authenticated_session_id = %s
                          AND observer_id = %s
                          AND trigger_digest = %s
                        """
                    ).format(s=s),
                    (owner_id, session_id, observer_id, trig_digest),
                )
                obs_id = uuid4()
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {s}.reminder_observations (
                            id, owner_id, authenticated_session_id, auth_epoch,
                            observer_id, activity_kind, activity_id,
                            trigger_digest, context_digest, trigger_at,
                            first_observed_at, last_observed_at, expires_at
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        """
                    ).format(s=s),
                    (
                        obs_id,
                        owner_id,
                        session_id,
                        live_epoch,
                        observer_id,
                        spec.activity_kind,
                        spec.activity_id,
                        trig_digest,
                        ctx_digest,
                        trigger_at,
                        now,
                        now,
                        new_expires_at,
                    ),
                )
                first_obs = now
            else:
                cur.execute(
                    sql.SQL(
                        """
                        SELECT id, auth_epoch, context_digest,
                               first_observed_at, expires_at
                        FROM {s}.reminder_observations
                        WHERE owner_id = %s
                          AND authenticated_session_id = %s
                          AND observer_id = %s
                          AND trigger_digest = %s
                        FOR UPDATE
                        """
                    ).format(s=s),
                    (owner_id, session_id, observer_id, trig_digest),
                )
                row = cur.fetchone()
                if row is None:
                    raise ObservationContinuityError("No prior observation to renew.")
                obs_id, obs_epoch, stored_ctx, first_obs, old_exp = row
                if after_rank6_lock_hook is not None:
                    after_rank6_lock_hook(obs_id)
                if int(obs_epoch) != live_epoch:
                    raise ObservationContinuityError("Observation auth epoch stale.")
                if bytes(stored_ctx) != ctx_digest:
                    raise ObservationContinuityError(
                        "Persisted semantic generation/context changed; invalid."
                    )
                if now >= old_exp:
                    raise ObservationContinuityError(
                        "Observation expired (>30s gap); cannot revive."
                    )
                if now >= grace_end or new_expires_at <= now:
                    raise ObservationContinuityError("Past trigger grace window.")

                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.reminder_observations
                        SET last_observed_at = %s, expires_at = %s
                        WHERE id = %s
                        """
                    ).format(s=s),
                    (now, new_expires_at, obs_id),
                )

        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return ObservationRecord(
        observation_id=obs_id,
        owner_id=owner_id,
        session_id=session_id,
        observer_id=observer_id,
        trigger_at=trigger_at,
        first_observed_at=first_obs,
        last_observed_at=now,
        expires_at=new_expires_at,
        trigger_digest=trig_digest,
        context_digest=ctx_digest,
        authoritative_generation=live_gen,
    )


def claim_reminder_delivery_pg(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    session_key: str,
    observer_id: UUID,
    spec: TriggerSpec,
    device_timezone: str,
    channel: str,
    now: datetime,
    series_id: UUID | None = None,
    slot_index: int | None = None,
    max_provenance_depth: int = MAX_PROVENANCE_DEPTH,
    after_rank1_hook: Callable[[UUID, int], None] | None = None,
    after_claim_insert_hook: Callable[[UUID], None] | None = None,
    fail_before_commit: bool = False,
) -> ClaimGrant:
    """Rank 1 -> 2 -> 5 -> 6 atomic single-use account-wide claim admission."""
    if channel not in ("in_app", "desktop"):
        raise ClaimDeniedError(code="INVALID_CHANNEL", detail=f"Bad channel {channel}")

    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    trigger_at = resolve_trigger_instant_utc(spec, device_timezone)
    grace_end = trigger_at + REMINDER_GRACE_WINDOW

    if spec.is_all_day:
        assert spec.all_day_date is not None and spec.local_reminder_time is not None
        bound = compute_all_day_eligibility_bound(
            spec.all_day_date, spec.local_reminder_time
        )
        retention_exp = bound.retention_expires_at
    else:
        retention_exp = grace_end + CLAIM_POST_ELIGIBILITY_RETENTION

    try:
        with conn.cursor() as cur:
            # Ranks 1 -> 2: Account & native Django session fences
            owner_id, session_id, live_epoch = _acquire_rank1_rank2_fences(
                cur,
                schema_name,
                session_key=session_key,
                now=now,
                after_rank1_hook=after_rank1_hook,
            )

            # Rank 5: Re-resolve live activity schedule/status/reminder/gen under lock
            live_gen = _lock_and_verify_live_activity_rank5(
                cur,
                schema_name,
                owner_id=owner_id,
                spec=spec,
                series_id=series_id,
                slot_index=slot_index,
                max_provenance_depth=max_provenance_depth,
            )

            # Validate strict grace window [trigger_at, trigger_at + 60s)
            if now < trigger_at or now >= grace_end:
                raise ClaimDeniedError(
                    code="OUTSIDE_GRACE_WINDOW",
                    detail="Server time outside [trigger_at, trigger_at + 60s).",
                )

            trig_digest = compute_logical_trigger_digest(owner_id, spec)
            ctx_digest = compute_context_digest(
                owner_id,
                spec,
                device_timezone=device_timezone,
                trigger_at_utc=trigger_at,
                authoritative_generation=live_gen,
            )

            # Rank 6a: Lock & verify contiguous observation continuity against DB gen
            cur.execute(
                sql.SQL(
                    """
                    SELECT id, auth_epoch, context_digest,
                           first_observed_at, expires_at
                    FROM {s}.reminder_observations
                    WHERE owner_id = %s
                      AND authenticated_session_id = %s
                      AND observer_id = %s
                      AND trigger_digest = %s
                    FOR UPDATE
                    """
                ).format(s=s),
                (owner_id, session_id, observer_id, trig_digest),
            )
            obs_row = cur.fetchone()
            if obs_row is None:
                raise ObservationContinuityError("Missing observation evidence.")
            _oid, obs_epoch, stored_ctx, first_obs, obs_exp = obs_row
            if int(obs_epoch) != live_epoch:
                raise ObservationContinuityError("Observation auth epoch revoked.")
            if bytes(stored_ctx) != ctx_digest:
                raise ObservationContinuityError(
                    "Persisted semantic generation/context changed; claim rejected."
                )
            if first_obs >= trigger_at or now >= obs_exp:
                raise ObservationContinuityError("Observation invalid or expired.")

            # Rank 6b: Atomic unique account-wide reservation (NO check-then-insert!)
            claim_id = uuid4()
            grant_exp = min(now + timedelta(seconds=15), grace_end)
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.reminder_delivery_claims (
                        id, owner_id, activity_kind, activity_id,
                        trigger_digest, trigger_at, admitted_at,
                        grant_expires_at, expires_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (owner_id, trigger_digest) DO NOTHING
                    RETURNING id
                    """
                ).format(s=s),
                (
                    claim_id,
                    owner_id,
                    spec.activity_kind,
                    spec.activity_id,
                    trig_digest,
                    trigger_at,
                    now,
                    grant_exp,
                    retention_exp,
                ),
            )
            inserted = cur.fetchone()
            if inserted is None:
                raise ClaimDeniedError(
                    code="REMINDER_ALREADY_CLAIMED",
                    detail="Account-wide reminder entitlement already consumed.",
                )

            if after_claim_insert_hook is not None:
                after_claim_insert_hook(claim_id)

            if fail_before_commit:
                raise InjectedReminderClaimFailureError(
                    "Injected pre-commit failure after claim reservation."
                )

        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return ClaimGrant(
        claim_id=claim_id,
        owner_id=owner_id,
        activity_kind=spec.activity_kind,
        activity_id=spec.activity_id,
        trigger_at=trigger_at,
        admitted_at=now,
        grant_expires_at=grant_exp,
        retention_expires_at=retention_exp,
    )


def cleanup_expired_reminder_rows_pg(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    now: datetime,
    batch_size: int = 100,
) -> tuple[int, int]:
    """Bounded `FOR UPDATE SKIP LOCKED` purge of expired observations & claims."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                WITH doomed AS (
                    SELECT id FROM {s}.reminder_observations
                    WHERE expires_at <= %s
                    ORDER BY expires_at ASC, id ASC
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                )
                DELETE FROM {s}.reminder_observations o
                USING doomed d
                WHERE o.id = d.id
                """
            ).format(s=s),
            (now, batch_size),
        )
        del_obs = int(cur.rowcount)

        cur.execute(
            sql.SQL(
                """
                WITH doomed AS (
                    SELECT id FROM {s}.reminder_delivery_claims
                    WHERE expires_at <= %s
                    ORDER BY expires_at ASC, id ASC
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                )
                DELETE FROM {s}.reminder_delivery_claims c
                USING doomed d
                WHERE c.id = d.id
                """
            ).format(s=s),
            (now, batch_size),
        )
        del_claims = int(cur.rowcount)
    conn.commit()
    return del_obs, del_claims


def destroy_account_with_reminders_pg(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    user_email: str,
    fail_before_commit: bool = False,
) -> None:
    """Atomic 19-table account destruction extending PF-02's exclusive fence."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))

    def _delete_reminder_technical(cur: psycopg.Cursor[Any], uid: UUID) -> None:
        cur.execute(
            sql.SQL("DELETE FROM {s}.reminder_observations WHERE owner_id = %s").format(
                s=s
            ),
            (uid,),
        )
        cur.execute(
            sql.SQL(
                "DELETE FROM {s}.reminder_delivery_claims WHERE owner_id = %s"
            ).format(s=s),
            (uid,),
        )

    destroy_account_integrated(
        conn,
        schema_name,
        user_id=user_id,
        user_email=user_email,
        fail_before_commit=fail_before_commit,
        before_user_delete_hook=_delete_reminder_technical,
    )


def count_user_rows_19_tables(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
) -> dict[str, int]:
    return count_user_rows_across_schema(
        conn,
        schema_name,
        user_id=user_id,
        extra_user_tables=(
            ("reminder_observations", "owner_id"),
            ("reminder_delivery_claims", "owner_id"),
        ),
    )
