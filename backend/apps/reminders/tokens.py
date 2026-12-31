"""Cryptographic digests, opaque signed references, and retention bounds for
Paced reminder delivery (Phase 06.5 M02–M04).

Security & domain invariants:
- `trigger_digest` (32 bytes): FR04 account-wide logical entitlement digest.
  NEVER partitioned by session, observer, device, or display timezone.
- `context_digest` (32 bytes): binds resolved UTC trigger instant, eligible
  IANA timezone, and server-persisted `reminder_semantic_generation` so A->B->A
  mutations invalidate obsolete observations.
- Opaque `trigger_ref` and `observation_ref`: versioned (`v1.<payload>.<sig>`),
  HMAC-SHA256 authenticated with domain-separated keys derived from Django's
  `SECRET_KEY`, bound to `owner_id`, `session_id`, `auth_epoch`, and finite
  expiry. Never act as bearer credentials; never log raw refs.
- Retention: claims are retained for at least 24 hours AFTER the last possible
  eligibility expiry (timed: `trigger_at + 60s + 24h`; all-day FR04: max over
  all valid IANA zones + `60s + 24h`).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from functools import lru_cache
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, available_timezones

from django.conf import settings

from apps.reminders.services import resolve_all_day_trigger_utc

# Finalized Phase 06.5 M02 wire & protocol bounds
REMINDER_GRACE_WINDOW = timedelta(seconds=60)
MAX_OBSERVATION_GAP = timedelta(seconds=30)
CLAIM_POST_ELIGIBILITY_RETENTION = timedelta(hours=24)
UPCOMING_HORIZON_SECONDS = 300  # 5 minutes
UPCOMING_MAX_BATCH = 100
OBSERVE_MAX_BATCH = 50
TRIGGER_REF_TTL = timedelta(minutes=15)
ACTIVE_KEY_VERSION = "v1"

REMINDER_CHANNEL_VALUES = ("in_app", "desktop")
REMINDER_DENIAL_SUBCODES = (
    "REMINDER_ALREADY_CLAIMED",
    "OBSERVATION_CONTINUITY_BROKEN",
    "OUTSIDE_GRACE_WINDOW",
    "ACTIVITY_NOT_ELIGIBLE",
)


class ReminderRefError(Exception):
    """Raised when an opaque trigger_ref or observation_ref is invalid, forged,
    expired, or bound to a different owner/session/epoch."""


@dataclass(frozen=True, slots=True)
class VerifiedTriggerRef:
    owner_id: UUID
    session_id: UUID
    auth_epoch: int
    activity_kind: str  # "task" | "occurrence"
    activity_id: UUID
    series_id: UUID | None
    segment_id: UUID | None
    slot_index: int | None
    timing_kind: str  # "timed" | "all_day"
    effective_start_utc: datetime | None
    offset_minutes: int | None
    all_day_date: date | None
    local_reminder_time: time | None
    trigger_at: datetime
    timezone_name: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class VerifiedObservationRef:
    observation_id: UUID
    owner_id: UUID
    session_id: UUID
    auth_epoch: int
    observer_id: UUID
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class AllDayEligibilityBound:
    floating_date: date
    local_time: time
    earliest_trigger_utc: datetime
    latest_trigger_utc: datetime
    last_possible_eligibility_utc: datetime
    retention_expires_at: datetime
    zones_evaluated: int


def _derive_key(purpose: str, *, key_version: str = ACTIVE_KEY_VERSION) -> bytes:
    secret = str(settings.SECRET_KEY).encode("utf-8")
    return hmac.new(
        secret,
        f"paced-reminder-{key_version}:{purpose}".encode("utf-8"),
        hashlib.sha256,
    ).digest()


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(token: str) -> bytes:
    pad = "=" * ((4 - len(token) % 4) % 4)
    return base64.urlsafe_b64decode(token + pad)


def _sign_token(payload: dict[str, Any], *, purpose: str) -> str:
    raw = json.dumps(
        payload, separators=(",", ":"), sort_keys=True, ensure_ascii=True
    ).encode("utf-8")
    b64_payload = _b64u_encode(raw)
    sig = hmac.new(
        _derive_key(purpose, key_version=ACTIVE_KEY_VERSION),
        f"{ACTIVE_KEY_VERSION}.{b64_payload}".encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{ACTIVE_KEY_VERSION}.{b64_payload}.{_b64u_encode(sig)}"


def _verify_token(token: str, *, purpose: str) -> dict[str, Any]:
    if not isinstance(token, str) or not token or len(token) > 2048:
        raise ReminderRefError("Malformed reminder reference.")
    parts = token.split(".")
    if len(parts) != 3:
        raise ReminderRefError("Malformed reminder reference.")
    ver, b64_payload, b64_sig = parts
    if ver != ACTIVE_KEY_VERSION:
        raise ReminderRefError("Unsupported reminder reference key version.")
    expected_sig = hmac.new(
        _derive_key(purpose, key_version=ver),
        f"{ver}.{b64_payload}".encode("ascii"),
        hashlib.sha256,
    ).digest()
    try:
        supplied_sig = _b64u_decode(b64_sig)
    except Exception as exc:
        raise ReminderRefError(
            "Invalid reminder reference signature encoding."
        ) from exc
    if not hmac.compare_digest(expected_sig, supplied_sig):
        raise ReminderRefError("Reminder reference signature verification failed.")
    try:
        payload = json.loads(_b64u_decode(b64_payload).decode("utf-8"))
    except Exception as exc:
        raise ReminderRefError("Invalid reminder reference payload.") from exc
    if not isinstance(payload, dict):
        raise ReminderRefError("Invalid reminder reference payload type.")
    return payload


def compute_logical_trigger_digest(
    *,
    owner_id: UUID,
    activity_kind: str,
    activity_id: UUID,
    timing_kind: str,
    effective_start_utc: datetime | None = None,
    offset_minutes: int | None = None,
    all_day_date: date | None = None,
    local_reminder_time: time | None = None,
) -> bytes:
    """Compute 32-byte FR04 account-wide logical entitlement digest.

    Intentionally excludes session_id, observer_id, timezone, title, category,
    priority, aggregate version, and segment_id.
    """
    if timing_kind == "timed":
        if effective_start_utc is None or offset_minutes is None:
            raise ValueError("Timed trigger digest requires start_utc and offset.")
        canonical = {
            "v": 1,
            "o": str(owner_id),
            "k": activity_kind,
            "a": str(activity_id),
            "t": "timed",
            "s": effective_start_utc.astimezone(dt_timezone.utc).isoformat(
                timespec="seconds"
            ),
            "m": int(offset_minutes),
        }
    elif timing_kind == "all_day":
        if all_day_date is None or local_reminder_time is None:
            raise ValueError("All-day trigger digest requires date and local_time.")
        canonical = {
            "v": 1,
            "o": str(owner_id),
            "k": activity_kind,
            "a": str(activity_id),
            "t": "all_day",
            "d": all_day_date.isoformat(),
            "l": local_reminder_time.strftime("%H:%M"),
        }
    else:
        raise ValueError(f"Unsupported timing_kind: {timing_kind!r}")

    encoded = json.dumps(canonical, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )
    return hmac.new(
        _derive_key("trigger_digest"),
        encoded,
        hashlib.sha256,
    ).digest()


def compute_context_digest(
    *,
    owner_id: UUID,
    activity_kind: str,
    activity_id: UUID,
    trigger_digest: bytes,
    trigger_at: datetime,
    timezone_name: str,
    semantic_generation: int,
) -> bytes:
    """Compute 32-byte observation context digest bound to persisted
    `reminder_semantic_generation`, resolved UTC trigger instant, and zone."""
    canonical = {
        "v": 1,
        "o": str(owner_id),
        "k": activity_kind,
        "a": str(activity_id),
        "td": trigger_digest.hex(),
        "ta": trigger_at.astimezone(dt_timezone.utc).isoformat(timespec="seconds"),
        "tz": timezone_name,
        "sg": int(semantic_generation),
    }
    encoded = json.dumps(canonical, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )
    return hmac.new(
        _derive_key("context_digest"),
        encoded,
        hashlib.sha256,
    ).digest()


@lru_cache(maxsize=1)
def _sorted_valid_iana_zones() -> tuple[str, ...]:
    zones: list[str] = []
    for name in sorted(available_timezones()):
        try:
            ZoneInfo(name)
        except Exception:
            continue
        zones.append(name)
    return tuple(zones)


@lru_cache(maxsize=512)
def compute_all_day_eligibility_bound(
    floating_date: date,
    local_time: time,
) -> AllDayEligibilityBound:
    """Compute exact finite last-possible-eligibility bound across ALL valid
    IANA zones for FR04 account-wide all-day claim retention."""
    zones = _sorted_valid_iana_zones()
    earliest_dt: datetime | None = None
    latest_dt: datetime | None = None

    for z in zones:
        resolved = resolve_all_day_trigger_utc(
            floating_date=floating_date,
            local_time=local_time,
            tz_name=z,
        )
        if earliest_dt is None or resolved < earliest_dt:
            earliest_dt = resolved
        if latest_dt is None or resolved > latest_dt:
            latest_dt = resolved

    assert earliest_dt is not None and latest_dt is not None
    last_elig = latest_dt + REMINDER_GRACE_WINDOW
    retention_exp = last_elig + CLAIM_POST_ELIGIBILITY_RETENTION
    return AllDayEligibilityBound(
        floating_date=floating_date,
        local_time=local_time,
        earliest_trigger_utc=earliest_dt,
        latest_trigger_utc=latest_dt,
        last_possible_eligibility_utc=last_elig,
        retention_expires_at=retention_exp,
        zones_evaluated=len(zones),
    )


def compute_claim_retention_expiry(
    *,
    timing_kind: str,
    trigger_at: datetime,
    all_day_date: date | None = None,
    local_reminder_time: time | None = None,
) -> datetime:
    """Compute authoritative `expires_at` (>= 24h after last possible eligibility)."""
    if timing_kind == "timed":
        return (
            trigger_at.astimezone(dt_timezone.utc)
            + REMINDER_GRACE_WINDOW
            + CLAIM_POST_ELIGIBILITY_RETENTION
        )
    if timing_kind == "all_day":
        if all_day_date is None or local_reminder_time is None:
            raise ValueError("All-day retention requires floating date and local_time.")
        bound = compute_all_day_eligibility_bound(all_day_date, local_reminder_time)
        min_for_trigger = (
            trigger_at.astimezone(dt_timezone.utc)
            + REMINDER_GRACE_WINDOW
            + CLAIM_POST_ELIGIBILITY_RETENTION
        )
        return max(bound.retention_expires_at, min_for_trigger)
    raise ValueError(f"Unsupported timing_kind: {timing_kind!r}")


def mint_trigger_ref(
    *,
    owner_id: UUID,
    session_id: UUID,
    auth_epoch: int,
    activity_kind: str,
    activity_id: UUID,
    timing_kind: str,
    trigger_at: datetime,
    timezone_name: str,
    now: datetime,
    series_id: UUID | None = None,
    segment_id: UUID | None = None,
    slot_index: int | None = None,
    effective_start_utc: datetime | None = None,
    offset_minutes: int | None = None,
    all_day_date: date | None = None,
    local_reminder_time: time | None = None,
) -> str:
    """Mint a signed opaque `trigger_ref` bound to owner, session, epoch, and TTL."""
    exp = max(
        now.astimezone(dt_timezone.utc) + TRIGGER_REF_TTL,
        trigger_at.astimezone(dt_timezone.utc) + REMINDER_GRACE_WINDOW,
    )
    payload: dict[str, Any] = {
        "o": str(owner_id),
        "s": str(session_id),
        "e": int(auth_epoch),
        "k": activity_kind,
        "a": str(activity_id),
        "t": timing_kind,
        "ta": trigger_at.astimezone(dt_timezone.utc).isoformat(timespec="seconds"),
        "tz": timezone_name,
        "exp": int(exp.timestamp()),
    }
    if series_id is not None:
        payload["sr"] = str(series_id)
    if segment_id is not None:
        payload["sg"] = str(segment_id)
    if slot_index is not None:
        payload["si"] = int(slot_index)
    if effective_start_utc is not None:
        payload["st"] = effective_start_utc.astimezone(dt_timezone.utc).isoformat(
            timespec="seconds"
        )
    if offset_minutes is not None:
        payload["om"] = int(offset_minutes)
    if all_day_date is not None:
        payload["ad"] = all_day_date.isoformat()
    if local_reminder_time is not None:
        payload["lt"] = local_reminder_time.strftime("%H:%M")
    return _sign_token(payload, purpose="trigger_ref")


def verify_trigger_ref(
    token: str,
    *,
    owner_id: UUID,
    session_id: UUID,
    auth_epoch: int,
    now: datetime,
) -> VerifiedTriggerRef:
    """Verify signature, owner/session/epoch binding, and expiry of `trigger_ref`."""
    payload = _verify_token(token, purpose="trigger_ref")
    try:
        tok_owner = UUID(payload["o"])
        tok_session = UUID(payload["s"])
        tok_epoch = int(payload["e"])
        exp_ts = int(payload["exp"])
    except Exception as exc:
        raise ReminderRefError("Incomplete trigger reference payload.") from exc

    if tok_owner != owner_id or tok_session != session_id or tok_epoch != auth_epoch:
        raise ReminderRefError("Trigger reference ownership or session mismatch.")

    exp_dt = datetime.fromtimestamp(exp_ts, tz=dt_timezone.utc)
    if now.astimezone(dt_timezone.utc) > exp_dt:
        raise ReminderRefError("Trigger reference has expired.")

    try:
        kind = str(payload["k"])
        if kind not in ("task", "occurrence"):
            raise ValueError("invalid kind")
        timing_kind = str(payload["t"])
        if timing_kind not in ("timed", "all_day"):
            raise ValueError("invalid timing_kind")
        act_id = UUID(payload["a"])
        trigger_at = datetime.fromisoformat(payload["ta"]).astimezone(dt_timezone.utc)
        tz_name = str(payload["tz"])
        series_id = UUID(payload["sr"]) if "sr" in payload else None
        segment_id = UUID(payload["sg"]) if "sg" in payload else None
        slot_index = int(payload["si"]) if "si" in payload else None
        eff_start = (
            datetime.fromisoformat(payload["st"]).astimezone(dt_timezone.utc)
            if "st" in payload
            else None
        )
        offset_min = int(payload["om"]) if "om" in payload else None
        ad_date = date.fromisoformat(payload["ad"]) if "ad" in payload else None
        lt = (
            time(int(payload["lt"].split(":")[0]), int(payload["lt"].split(":")[1]))
            if "lt" in payload
            else None
        )
    except Exception as exc:
        raise ReminderRefError("Corrupt trigger reference fields.") from exc

    return VerifiedTriggerRef(
        owner_id=tok_owner,
        session_id=tok_session,
        auth_epoch=tok_epoch,
        activity_kind=kind,
        activity_id=act_id,
        series_id=series_id,
        segment_id=segment_id,
        slot_index=slot_index,
        timing_kind=timing_kind,
        effective_start_utc=eff_start,
        offset_minutes=offset_min,
        all_day_date=ad_date,
        local_reminder_time=lt,
        trigger_at=trigger_at,
        timezone_name=tz_name,
        expires_at=exp_dt,
    )


def mint_observation_ref(
    *,
    observation_id: UUID,
    owner_id: UUID,
    session_id: UUID,
    auth_epoch: int,
    observer_id: UUID,
    expires_at: datetime,
) -> str:
    """Mint a signed opaque `observation_ref` bound to owner, session, observer,
    auth_epoch, and expiry."""
    payload = {
        "i": str(observation_id),
        "o": str(owner_id),
        "s": str(session_id),
        "e": int(auth_epoch),
        "ob": str(observer_id),
        "exp": int(expires_at.astimezone(dt_timezone.utc).timestamp()),
    }
    return _sign_token(payload, purpose="observation_ref")


def verify_observation_ref(
    token: str,
    *,
    owner_id: UUID,
    session_id: UUID,
    auth_epoch: int,
    observer_id: UUID,
    now: datetime,
) -> VerifiedObservationRef:
    """Verify signature, owner/session/observer/epoch binding, and expiry."""
    payload = _verify_token(token, purpose="observation_ref")
    try:
        obs_id = UUID(payload["i"])
        tok_owner = UUID(payload["o"])
        tok_session = UUID(payload["s"])
        tok_epoch = int(payload["e"])
        tok_observer = UUID(payload["ob"])
        exp_dt = datetime.fromtimestamp(int(payload["exp"]), tz=dt_timezone.utc)
    except Exception as exc:
        raise ReminderRefError("Corrupt observation reference payload.") from exc

    if (
        tok_owner != owner_id
        or tok_session != session_id
        or tok_epoch != auth_epoch
        or tok_observer != observer_id
    ):
        raise ReminderRefError(
            "Observation reference ownership, session, or observer mismatch."
        )

    if now.astimezone(dt_timezone.utc) > exp_dt:
        raise ReminderRefError("Observation reference has expired.")

    return VerifiedObservationRef(
        observation_id=obs_id,
        owner_id=tok_owner,
        session_id=tok_session,
        auth_epoch=tok_epoch,
        observer_id=tok_observer,
        expires_at=exp_dt,
    )
