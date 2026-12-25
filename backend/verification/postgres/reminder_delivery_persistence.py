"""PostgreSQL reminder observation, FR04 account-wide claims & retention (PF-03).

Closes PF-03 / FR04 (#152) by extending PF-02's unified 17-table candidate
schema inside the SAME isolated `verify_<hex>` schema with the two temporary
reminder technical tables (total: 19 tables):
- `reminder_observations`
- `reminder_delivery_claims`

Proves:
- Account-wide logical entitlement uniqueness (`UNIQUE(owner_id, trigger_digest)`)
  for both timed reminders and FR04 floating all-day reminders across multiple
  eligible IANA timezones (no session/observer/device/timezone partitioning).
- Virtual occurrence support without nonexistent FKs.
- Pre-trigger first observation (`first_observed_at < trigger_at`), contiguous
  renewal (`<= 30s` evidence gap), semantic generation invalidation (blocking
  A->B->A obsolete continuity), and strict `[trigger_at, trigger_at + 60s)`
  grace admission.
- Exact bounded finite last-possible-eligibility proof across ALL valid IANA
  timezones (`zoneinfo.available_timezones()`) including extreme offsets
  (`Pacific/Kiritimati` UTC+14 vs `Etc/GMT+12` UTC-12), DST spring-forward
  gaps, and DST fall-back folds, keeping claims for at least 24h AFTER last
  possible global eligibility (never 24h after first admission).
- Real multi-connection races: simultaneous claims, `SKIP LOCKED` cleanup vs
  renewal, claim vs domain mutation, claim vs revocation/account destruction
  across all 19 tables, and rollback leaving zero consumed claims.

Verification-only: no production models, migrations, endpoints, workers, or
browser notification delivery.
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

# Verification-only HMAC keys (NEVER used in production!)
_TEST_TRIGGER_KEY = b"pf03-verification-only-trigger-digest-key"
_TEST_CONTEXT_KEY = b"pf03-verification-only-context-digest-key"

REMINDER_GRACE_WINDOW = timedelta(seconds=60)
MAX_OBSERVATION_GAP = timedelta(seconds=30)
CLAIM_POST_ELIGIBILITY_RETENTION = timedelta(hours=24)
# Analytical global upper bound: UTC-12:00 (+12h) + 2h DST/historical safety margin
MAX_ANALYTICAL_ALL_DAY_OFFSET = timedelta(hours=14)

REMINDER_TECHNICAL_TABLES: tuple[str, ...] = (
    "reminder_observations",
    "reminder_delivery_claims",
)
UNIFIED_19_CANDIDATE_TABLES: tuple[str, ...] = (
    *UNIFIED_CANDIDATE_TABLES,
    *REMINDER_TECHNICAL_TABLES,
)


class ReminderPersistenceError(RuntimeError):
    """Base error for PF-03 reminder delivery persistence verification."""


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


@dataclass(frozen=True, slots=True)
class TriggerSpec:
    """Canonical logical trigger descriptor (no title/body/credentials)."""

    activity_kind: str  # "task" | "occurrence"
    activity_id: UUID
    # Timed reminder fields (present iff all_day_date is None)
    effective_start_utc: datetime | None = None
    offset_minutes: int | None = None
    # All-day FR04 fields (present iff effective_start_utc is None)
    all_day_date: date | None = None
    local_reminder_time: time | None = None
    # Monotonic semantic generation to prevent A->B->A stale continuity
    semantic_generation: int = 1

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
        if self.semantic_generation < 1:
            raise ValueError("semantic_generation must be positive.")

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
) -> bytes:
    """Compute observation context digest binding zone, instant & semantic gen."""
    payload = {
        "v": 1,
        "owner": str(owner_id),
        "kind": spec.activity_kind,
        "id": str(spec.activity_id),
        "tz": device_timezone,
        "trigger_utc": trigger_at_utc.astimezone(timezone.utc).isoformat(),
        "gen": spec.semantic_generation,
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


def _lock_and_verify_live_activity_rank5(
    cur: psycopg.Cursor[Any],
    schema_name: str,
    *,
    owner_id: UUID,
    spec: TriggerSpec,
    series_id: UUID | None,
) -> None:
    """Rank 5: Lock owning task or recurring_series `FOR SHARE` & verify eligibility."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    if spec.activity_kind == "task":
        cur.execute(
            sql.SQL(
                """
                SELECT t.status, t.start_at, t.all_day_date,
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
        t_status, t_start, t_ad, r_off, r_ltime = row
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
    else:
        assert series_id is not None, "Virtual occurrence requires owning series_id."
        cur.execute(
            sql.SQL(
                "SELECT id FROM {s}.recurring_series "
                "WHERE user_id = %s AND id = %s FOR SHARE"
            ).format(s=s),
            (owner_id, series_id),
        )
        if cur.fetchone() is None:
            raise ClaimDeniedError(
                code="ACTIVITY_NOT_ELIGIBLE",
                detail="Owning recurring series not found.",
            )
        # Check optional occurrence_states row (virtual occurrence may have NO row!)
        cur.execute(
            sql.SQL(
                "SELECT disposition, status, reminder_mode "
                "FROM {s}.occurrence_states "
                "WHERE user_id = %s AND series_id = %s AND occurrence_id = %s"
            ).format(s=s),
            (owner_id, series_id, spec.activity_id),
        )
        st_row = cur.fetchone()
        if st_row is not None:
            disp, st, r_mode = st_row
            if disp != "active" or st != "pending" or r_mode == "off":
                raise ClaimDeniedError(
                    code="ACTIVITY_NOT_ELIGIBLE",
                    detail="Occurrence is suppressed, completed, or reminder off.",
                )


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
            _lock_and_verify_live_activity_rank5(
                cur, schema_name, owner_id=owner_id, spec=spec, series_id=series_id
            )
            trig_digest = compute_logical_trigger_digest(owner_id, spec)
            ctx_digest = compute_context_digest(
                owner_id,
                spec,
                device_timezone=device_timezone,
                trigger_at_utc=trigger_at,
            )

            if not is_renewal:
                if now >= trigger_at:
                    raise LateObservationError(
                        "First observation MUST be strictly before trigger_at."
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
                        "Semantic context/generation changed; continuity broken."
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

            # Rank 5: Re-resolve live activity schedule/status/reminder under lock
            _lock_and_verify_live_activity_rank5(
                cur, schema_name, owner_id=owner_id, spec=spec, series_id=series_id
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
            )

            # Rank 6a: Lock & verify contiguous observation continuity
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
                    "Observation context/generation stale."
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
    """Bounded `FOR UPDATE SKIP LOCKED` purge of expired observations & claims.

    NEVER acquires earlier-rank locks while holding dependent locks.
    Returns `(deleted_observations, deleted_claims)`.
    """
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
