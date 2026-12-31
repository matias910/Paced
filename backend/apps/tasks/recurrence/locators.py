"""Signed, opaque, owner-bound occurrence locator tokens (`occurrence_ref`).

Binds an occurrence reference to:
- authenticated `user_id`
- `series_id`
- canonical `occurrence_id` (UUIDv5)
- `segment_id` + `slot_index` + `original_slot_date`
- expiry timestamp (`exp`)

Fails closed on any tampering, expiry, wrong owner, or mismatched occurrence_id.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from django.conf import settings

DEFAULT_LOCATOR_TTL = timedelta(hours=24)
MAX_LOCATOR_LENGTH = 512


class OccurrenceLocatorError(Exception):
    """Raised when an opaque occurrence_ref is invalid, forged, or expired."""


class OccurrenceLocatorExpiredError(OccurrenceLocatorError):
    """Raised when an opaque occurrence_ref has passed its expiry timestamp."""


@dataclass(frozen=True, slots=True)
class OccurrenceLocator:
    """Verified coordinates extracted from a signed `occurrence_ref`."""

    user_id: UUID
    series_id: UUID
    occurrence_id: UUID
    segment_id: UUID
    slot_index: int
    original_slot_date: date
    expires_at: datetime


def _get_locator_key() -> bytes:
    raw = getattr(settings, "PACED_OCCURRENCE_LOCATOR_KEY", "") or ""
    if not raw or len(raw.encode("utf-8")) < 32:
        # Fallback to idempotency key only if not explicitly configured in tests.
        fallback = getattr(settings, "PACED_IDEMPOTENCY_KEY", "") or ""
        if not fallback or len(fallback.encode("utf-8")) < 32:
            raise OccurrenceLocatorError("Occurrence locator key is not configured.")
        raw = f"occ-locator:{fallback}"
    return raw.encode("utf-8")


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(token: str) -> bytes:
    padding = "=" * (-len(token) % 4)
    return base64.urlsafe_b64decode(token + padding)


def mint_occurrence_ref(
    *,
    user_id: UUID,
    series_id: UUID,
    occurrence_id: UUID,
    segment_id: UUID,
    slot_index: int,
    original_slot_date: date,
    now: datetime,
    ttl: timedelta = DEFAULT_LOCATOR_TTL,
) -> str:
    """Mint an HMAC-SHA256 signed opaque owner-bound `occurrence_ref`."""
    expires_at = now.astimezone(timezone.utc) + ttl
    payload = {
        "v": 1,
        "u": str(user_id),
        "s": str(series_id),
        "o": str(occurrence_id),
        "g": str(segment_id),
        "i": int(slot_index),
        "d": original_slot_date.isoformat(),
        "e": int(expires_at.timestamp()),
    }
    raw_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )
    encoded = _b64u_encode(raw_bytes)
    sig = hmac.new(_get_locator_key(), encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64u_encode(sig)}"


def verify_occurrence_ref(
    token: str,
    *,
    expected_user_id: UUID,
    expected_occurrence_id: UUID | None = None,
    now: datetime,
) -> OccurrenceLocator:
    """Verify signature, owner binding, occurrence binding, and expiry.

    Fails closed for any invalid, forged, cross-owner, or expired locator.
    """
    if (
        not isinstance(token, str)
        or not token
        or len(token) > MAX_LOCATOR_LENGTH
        or "." not in token
    ):
        raise OccurrenceLocatorError("Invalid occurrence reference.")

    parts = token.split(".")
    if len(parts) != 2:
        raise OccurrenceLocatorError("Invalid occurrence reference.")
    encoded_payload, encoded_sig = parts

    try:
        provided_sig = _b64u_decode(encoded_sig)
    except Exception as exc:
        raise OccurrenceLocatorError("Invalid occurrence reference.") from exc

    expected_sig = hmac.new(
        _get_locator_key(), encoded_payload.encode("ascii"), hashlib.sha256
    ).digest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise OccurrenceLocatorError("Invalid occurrence reference.")

    try:
        raw_payload = json.loads(_b64u_decode(encoded_payload).decode("utf-8"))
        if not isinstance(raw_payload, dict) or raw_payload.get("v") != 1:
            raise OccurrenceLocatorError("Unsupported occurrence reference version.")
        user_id = UUID(raw_payload["u"])
        series_id = UUID(raw_payload["s"])
        occurrence_id = UUID(raw_payload["o"])
        segment_id = UUID(raw_payload["g"])
        slot_index = int(raw_payload["i"])
        if slot_index < 0:
            raise OccurrenceLocatorError("Invalid slot index in occurrence reference.")
        original_slot_date = date.fromisoformat(raw_payload["d"])
        exp_ts = int(raw_payload["e"])
        expires_at = datetime.fromtimestamp(exp_ts, tz=timezone.utc)
    except OccurrenceLocatorError:
        raise
    except Exception as exc:
        raise OccurrenceLocatorError("Malformed occurrence reference.") from exc

    if user_id != expected_user_id:
        raise OccurrenceLocatorError("Occurrence reference owner mismatch.")
    if expected_occurrence_id is not None and occurrence_id != expected_occurrence_id:
        raise OccurrenceLocatorError("Occurrence reference identity mismatch.")
    if now.astimezone(timezone.utc) > expires_at:
        raise OccurrenceLocatorExpiredError("Occurrence reference has expired.")

    return OccurrenceLocator(
        user_id=user_id,
        series_id=series_id,
        occurrence_id=occurrence_id,
        segment_id=segment_id,
        slot_index=slot_index,
        original_slot_date=original_slot_date,
        expires_at=expires_at,
    )
