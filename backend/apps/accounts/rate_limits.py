"""Rank 0 atomic PostgreSQL authentication rate-limiting service (A03b / #166).

Key design invariants:
- Independent external HMAC-SHA256 secret (`PACED_RATE_LIMIT_KEY` >= 32 bytes,
  never reusing Django's `SECRET_KEY`), identified by `PACED_RATE_LIMIT_KEY_ID`.
- Coordinated key rotation via optional `PACED_RATE_LIMIT_PREVIOUS_KEYS`:
  writes always use the active key while evaluations sum active + previous-key
  buckets within the current fixed UTC window so rotating keys mid-window never
  resets an active rate budget. Operational requirement: key rotation requires
  a coordinated worker cutover (never mix old-only and new-active workers
  simultaneously) and previous keys must be retained until all relevant active
  windows have expired.
- Strictly domain-separated 32-byte HMAC-SHA256 digests; no raw email, raw IP,
  or credential values are persisted or logged.
- Short, independently committed Rank 0 transactions
  (`transaction.atomic(durable=True)`) that reject nesting inside an outer
  transaction so Rank 0 locks never bleed into Ranks 1-6.
- Deterministic sorted key locking
  (`(operation, scope_kind, scope_digest, window_start)`), UPSERT + `FOR UPDATE`,
  lock-wait window-expiry recomputation, all-or-nothing multi-scope evaluation,
  and bounded temporary backoff (`<= 15 minutes`, zero permanent lockouts).
- Bounded `FOR UPDATE SKIP LOCKED` expiry cleanup (`purge_expired_rate_buckets`).
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import math
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from enum import StrEnum
from uuid import UUID, uuid4

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone
from rest_framework import status

from apps.accounts.services import (
    AccountError,
    AccountValidationError,
    canonicalize_email,
)
from apps.core.common.api.errors import PacedAPIError

RATE_LIMIT_LOGGER_NAME = "paced.security.rate_limit"
_logger = logging.getLogger(RATE_LIMIT_LOGGER_NAME)

MIN_RATE_LIMIT_KEY_BYTES = 32
MAX_TEMP_BACKOFF = timedelta(minutes=15)
MAX_WINDOW_BOUNDARY_RETRIES = 3


class RateOperation(StrEnum):
    LOGIN = "login"
    REGISTRATION = "registration"
    RECOVERY_REQUEST = "recovery_request"
    RECOVERY_VERIFY = "recovery_verify"
    RECOVERY_RESET = "recovery_reset"
    CHANGE_PASSWORD = "change_password"
    DELETE_ACCOUNT = "delete_account"


class RateScopeKind(StrEnum):
    EMAIL_DIGEST = "email_digest"
    IP_DIGEST = "ip_digest"
    ACCOUNT = "account"
    GRANT = "grant"
    CHALLENGE = "challenge"


class RateLimitConfigurationError(AccountError):
    """Raised fail-closed when the external rate-limit HMAC key is invalid."""


class RateLimitNestingError(AccountError):
    """Raised when Rank 0 rate reservation is attempted inside an outer transaction."""


class RateLimitExceededError(PacedAPIError):
    """Typed 429 RATE_LIMIT_EXCEEDED error with bounded `Retry-After` header.

    Inherits from `PacedAPIError` so A03a's `paced_exception_handler` maps it
    directly to 429 `RATE_LIMIT_EXCEEDED` + `Retry-After` + `Cache-Control: no-store`
    without disclosing which scope or account triggered throttling.
    """

    def __init__(self, *, retry_after_seconds: int) -> None:
        bounded = max(
            1, min(int(MAX_TEMP_BACKOFF.total_seconds()), retry_after_seconds)
        )
        self.retry_after_seconds = bounded
        super().__init__(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code="RATE_LIMIT_EXCEEDED",
            message="Too many requests. Please try again later.",
            headers={"Retry-After": str(bounded)},
        )


@dataclass(frozen=True, slots=True)
class RateBucketPolicy:
    operation: RateOperation
    scope_kind: RateScopeKind
    limit: int
    window: timedelta
    backoff: timedelta = MAX_TEMP_BACKOFF


@dataclass(frozen=True, slots=True)
class RateBucketRequest:
    policy: RateBucketPolicy
    raw_identifier: str
    user_id: UUID | None = None


class RateReservationSettlement:
    """In-process one-use settlement handle for a single Rank 0 reservation.

    Ensures a request can refund ONLY its own reservation at most once and
    ONLY while the original bucket window is still live (`window_end > now`),
    preventing double-refunds from erasing other requests' failed attempts.
    """

    __slots__ = ("_bucket_id", "_window_end", "_settled", "_lock")

    def __init__(self, *, bucket_id: UUID, window_end: datetime) -> None:
        self._bucket_id = bucket_id
        self._window_end = window_end
        self._settled = False
        self._lock = threading.Lock()

    @property
    def is_settled(self) -> bool:
        return self._settled

    def settle(self, *, now_fn: Callable[[], datetime] = timezone.now) -> bool:
        if connection.in_atomic_block:
            raise RateLimitNestingError(
                "Rank 0 rate settlement must run outside any outer transaction."
            )

        with self._lock:
            if self._settled:
                return False
            self._settled = True

        with transaction.atomic(durable=True):
            with connection.cursor() as cur:
                cur.execute(
                    """
                    SELECT count, window_end
                    FROM auth_rate_buckets
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (self._bucket_id,),
                )
                row = cur.fetchone()
                if row is None:
                    return False
                current_count = int(row[0])
                row_window_end: datetime = row[1]
                now = _require_utc_now(now_fn)
                if current_count <= 0 or row_window_end <= now:
                    return False
                cur.execute(
                    """
                    UPDATE auth_rate_buckets
                    SET count = count - 1
                    WHERE id = %s AND count > 0
                    """,
                    (self._bucket_id,),
                )
                return cur.rowcount == 1


@dataclass(frozen=True, slots=True)
class RateReservationResult:
    counts_by_scope: dict[RateScopeKind, int]
    window_end: datetime
    settlements_by_scope: dict[RateScopeKind, RateReservationSettlement]


# Approved initial authentication rate-limit policies (security-architecture.md §6)
LOGIN_EMAIL_POLICY = RateBucketPolicy(
    operation=RateOperation.LOGIN,
    scope_kind=RateScopeKind.EMAIL_DIGEST,
    limit=5,
    window=timedelta(minutes=15),
    backoff=timedelta(minutes=15),
)
LOGIN_IP_POLICY = RateBucketPolicy(
    operation=RateOperation.LOGIN,
    scope_kind=RateScopeKind.IP_DIGEST,
    limit=30,
    window=timedelta(minutes=15),
    backoff=timedelta(minutes=15),
)
REGISTRATION_EMAIL_POLICY = RateBucketPolicy(
    operation=RateOperation.REGISTRATION,
    scope_kind=RateScopeKind.EMAIL_DIGEST,
    limit=3,
    window=timedelta(hours=1),
    backoff=timedelta(minutes=15),
)
REGISTRATION_IP_POLICY = RateBucketPolicy(
    operation=RateOperation.REGISTRATION,
    scope_kind=RateScopeKind.IP_DIGEST,
    limit=10,
    window=timedelta(hours=1),
    backoff=timedelta(minutes=15),
)
RECOVERY_EMAIL_POLICY = RateBucketPolicy(
    operation=RateOperation.RECOVERY_REQUEST,
    scope_kind=RateScopeKind.EMAIL_DIGEST,
    limit=5,
    window=timedelta(hours=1),
    backoff=timedelta(minutes=15),
)
RECOVERY_IP_POLICY = RateBucketPolicy(
    operation=RateOperation.RECOVERY_REQUEST,
    scope_kind=RateScopeKind.IP_DIGEST,
    limit=30,
    window=timedelta(hours=1),
    backoff=timedelta(minutes=15),
)
RECOVERY_VERIFY_IP_POLICY = RateBucketPolicy(
    operation=RateOperation.RECOVERY_VERIFY,
    scope_kind=RateScopeKind.IP_DIGEST,
    limit=30,
    window=timedelta(minutes=15),
    backoff=timedelta(minutes=15),
)
RECOVERY_RESET_GRANT_POLICY = RateBucketPolicy(
    operation=RateOperation.RECOVERY_RESET,
    scope_kind=RateScopeKind.GRANT,
    limit=5,
    window=timedelta(minutes=10),
    backoff=timedelta(minutes=10),
)
RECOVERY_RESET_IP_POLICY = RateBucketPolicy(
    operation=RateOperation.RECOVERY_RESET,
    scope_kind=RateScopeKind.IP_DIGEST,
    limit=30,
    window=timedelta(minutes=15),
    backoff=timedelta(minutes=15),
)
CHANGE_PASSWORD_ACCOUNT_POLICY = RateBucketPolicy(
    operation=RateOperation.CHANGE_PASSWORD,
    scope_kind=RateScopeKind.ACCOUNT,
    limit=5,
    window=timedelta(minutes=15),
    backoff=timedelta(minutes=15),
)
CHANGE_PASSWORD_IP_POLICY = RateBucketPolicy(
    operation=RateOperation.CHANGE_PASSWORD,
    scope_kind=RateScopeKind.IP_DIGEST,
    limit=30,
    window=timedelta(minutes=15),
    backoff=timedelta(minutes=15),
)
DELETE_ACCOUNT_POLICY = RateBucketPolicy(
    operation=RateOperation.DELETE_ACCOUNT,
    scope_kind=RateScopeKind.ACCOUNT,
    limit=5,
    window=timedelta(minutes=15),
    backoff=timedelta(minutes=15),
)
DELETE_ACCOUNT_IP_POLICY = RateBucketPolicy(
    operation=RateOperation.DELETE_ACCOUNT,
    scope_kind=RateScopeKind.IP_DIGEST,
    limit=30,
    window=timedelta(minutes=15),
    backoff=timedelta(minutes=15),
)


def _load_validated_hmac_keys() -> tuple[bytes, str, tuple[bytes, ...]]:
    """Load and validate independent external HMAC key + optional rotation keys."""
    active_key_raw = getattr(settings, "PACED_RATE_LIMIT_KEY", "")
    active_key_id = getattr(settings, "PACED_RATE_LIMIT_KEY_ID", "")
    django_secret = getattr(settings, "SECRET_KEY", "")

    if not isinstance(active_key_raw, str) or not active_key_raw.strip():
        raise RateLimitConfigurationError(
            "PACED_RATE_LIMIT_KEY must be configured externally."
        )
    if not isinstance(active_key_id, str) or not active_key_id.strip():
        raise RateLimitConfigurationError("PACED_RATE_LIMIT_KEY_ID must be configured.")

    active_bytes = active_key_raw.encode("utf-8")
    if len(active_bytes) < MIN_RATE_LIMIT_KEY_BYTES:
        raise RateLimitConfigurationError(
            f"PACED_RATE_LIMIT_KEY must be at least {MIN_RATE_LIMIT_KEY_BYTES} bytes."
        )
    if django_secret and hmac.compare_digest(active_key_raw, django_secret):
        raise RateLimitConfigurationError(
            "PACED_RATE_LIMIT_KEY must be independent from Django SECRET_KEY."
        )

    raw_prev = getattr(settings, "PACED_RATE_LIMIT_PREVIOUS_KEYS", {}) or {}
    if not isinstance(raw_prev, dict):
        raise RateLimitConfigurationError(
            "PACED_RATE_LIMIT_PREVIOUS_KEYS must be a mapping of key_id -> secret."
        )

    prev_keys: list[bytes] = []
    for prev_id, prev_secret in sorted(raw_prev.items()):
        if not isinstance(prev_id, str) or not prev_id.strip():
            raise RateLimitConfigurationError("Previous rate-limit key_id is invalid.")
        if not isinstance(prev_secret, str) or not prev_secret.strip():
            raise RateLimitConfigurationError("Previous rate-limit key is empty.")
        prev_bytes = prev_secret.encode("utf-8")
        if len(prev_bytes) < MIN_RATE_LIMIT_KEY_BYTES:
            raise RateLimitConfigurationError(
                "Previous rate-limit key is shorter than minimum entropy length."
            )
        if django_secret and hmac.compare_digest(prev_secret, django_secret):
            raise RateLimitConfigurationError(
                "Previous rate-limit key must not reuse Django SECRET_KEY."
            )
        if not hmac.compare_digest(prev_bytes, active_bytes):
            prev_keys.append(prev_bytes)

    return active_bytes, active_key_id.strip(), tuple(prev_keys)


def canonicalize_scope_identifier(
    scope_kind: RateScopeKind,
    raw_identifier: str,
) -> str:
    """Canonicalize identifier according to scope_kind before HMAC hashing."""
    if not isinstance(raw_identifier, str) or "\x00" in raw_identifier:
        raise AccountValidationError("identifier", "Rate-limit identifier is invalid.")

    if scope_kind == RateScopeKind.EMAIL_DIGEST:
        canonical = canonicalize_email(raw_identifier)
        if not canonical:
            raise AccountValidationError("email", "Email identifier is required.")
        return canonical

    if scope_kind == RateScopeKind.IP_DIGEST:
        trimmed = raw_identifier.strip()
        try:
            return ipaddress.ip_address(trimmed).compressed
        except ValueError as exc:
            raise AccountValidationError("ip", "IP address is invalid.") from exc

    trimmed = raw_identifier.strip()
    if not trimmed:
        raise AccountValidationError("identifier", "Scope identifier is required.")
    return trimmed


def _hmac_scope_digest(
    *,
    key: bytes,
    operation: RateOperation,
    scope_kind: RateScopeKind,
    canonical_identifier: str,
) -> bytes:
    message = (
        f"paced:rate_limit:v1|{operation.value}|{scope_kind.value}|"
        f"{canonical_identifier}"
    ).encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).digest()


def compute_scope_digest(
    operation: RateOperation,
    scope_kind: RateScopeKind,
    raw_identifier: str,
) -> bytes:
    """Compute domain-separated 32-byte HMAC-SHA256 digest using the active key."""
    active_key, _, _ = _load_validated_hmac_keys()
    canonical = canonicalize_scope_identifier(scope_kind, raw_identifier)
    return _hmac_scope_digest(
        key=active_key,
        operation=operation,
        scope_kind=scope_kind,
        canonical_identifier=canonical,
    )


def align_fixed_window(now: datetime, window: timedelta) -> tuple[datetime, datetime]:
    """Compute deterministic UTC fixed-window `[window_start, window_end)`."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Server clock must return timezone-aware UTC time.")
    now_utc = now.astimezone(dt_timezone.utc)
    win_secs = int(window.total_seconds())
    if win_secs <= 0:
        raise ValueError("Window duration must be positive.")
    epoch_secs = int(now_utc.timestamp())
    start_secs = (epoch_secs // win_secs) * win_secs
    window_start = datetime.fromtimestamp(start_secs, tz=dt_timezone.utc)
    return window_start, window_start + window


def _require_utc_now(now_fn: Callable[[], datetime]) -> datetime:
    now = now_fn()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Server clock must return timezone-aware UTC time.")
    return now.astimezone(dt_timezone.utc)


def reserve_rate_budget(
    requests: Sequence[RateBucketRequest],
    *,
    now_fn: Callable[[], datetime] = timezone.now,
) -> RateReservationResult:
    """Atomically reserve one or more Rank 0 rate budgets in a short,
    independently committed PostgreSQL transaction.

    Must NOT be called inside an existing `transaction.atomic()` block (Rank 0
    locks must commit and release before Ranks 1-6 begin).
    """
    if not requests:
        raise ValueError("requests must not be empty.")
    if connection.in_atomic_block:
        raise RateLimitNestingError(
            "Rank 0 rate reservation must run outside any outer transaction."
        )

    active_key, key_id, prev_keys = _load_validated_hmac_keys()

    # Pre-canonicalize identifiers & compute digests before opening DB transaction.
    normalized_reqs: list[tuple[RateBucketRequest, bytes, tuple[bytes, ...]]] = []
    for req in requests:
        canonical = canonicalize_scope_identifier(
            req.policy.scope_kind, req.raw_identifier
        )
        active_digest = _hmac_scope_digest(
            key=active_key,
            operation=req.policy.operation,
            scope_kind=req.policy.scope_kind,
            canonical_identifier=canonical,
        )
        prev_digests = tuple(
            _hmac_scope_digest(
                key=pk,
                operation=req.policy.operation,
                scope_kind=req.policy.scope_kind,
                canonical_identifier=canonical,
            )
            for pk in prev_keys
        )
        normalized_reqs.append((req, active_digest, prev_digests))

    for _attempt in range(MAX_WINDOW_BOUNDARY_RETRIES):
        now = _require_utc_now(now_fn)

        # Deduplicate identical active bucket keys and sort deterministically.
        deduped: dict[
            tuple[str, str, bytes, datetime],
            tuple[datetime, RateBucketPolicy, UUID | None, tuple[bytes, ...]],
        ] = {}
        for req, active_digest, prev_digests in normalized_reqs:
            w_start, w_end = align_fixed_window(now, req.policy.window)
            key = (
                req.policy.operation.value,
                req.policy.scope_kind.value,
                active_digest,
                w_start,
            )
            if key not in deduped:
                deduped[key] = (w_end, req.policy, req.user_id, prev_digests)

        sorted_items = sorted(deduped.items(), key=lambda item: item[0])

        exceeded_retry_after: int | None = None
        window_expired_while_waiting = False
        counts_by_scope: dict[RateScopeKind, int] = {}
        settlements_by_scope: dict[RateScopeKind, RateReservationSettlement] = {}
        earliest_window_end: datetime | None = None

        with transaction.atomic(durable=True):
            with connection.cursor() as cur:
                locked_rows: list[
                    tuple[
                        UUID,
                        int,
                        datetime | None,
                        datetime,
                        RateBucketPolicy,
                    ]
                ] = []

                for (op_val, sk_val, digest, w_start), (
                    w_end,
                    policy,
                    uid,
                    prev_digests,
                ) in sorted_items:
                    cur.execute(
                        """
                        INSERT INTO auth_rate_buckets (
                            id, user_id, operation, scope_kind, scope_digest,
                            window_start, window_end, count, blocked_until
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, 0, NULL)
                        ON CONFLICT (operation, scope_kind, scope_digest, window_start)
                        DO NOTHING
                        """,
                        (
                            uuid4(),
                            uid,
                            op_val,
                            sk_val,
                            digest,
                            w_start,
                            w_end,
                        ),
                    )
                    cur.execute(
                        """
                        SELECT id, count, blocked_until, window_end
                        FROM auth_rate_buckets
                        WHERE operation = %s
                          AND scope_kind = %s
                          AND scope_digest = %s
                          AND window_start = %s
                        FOR UPDATE
                        """,
                        (op_val, sk_val, digest, w_start),
                    )
                    row = cur.fetchone()
                    assert row is not None
                    row_id: UUID = row[0]
                    effective_count = int(row[1])
                    effective_blocked: datetime | None = row[2]
                    row_window_end: datetime = row[3]

                    # Coordinated key rotation: include any active-window counts
                    # recorded under previous keys so rotation never resets budgets.
                    for prev_digest in sorted(prev_digests):
                        cur.execute(
                            """
                            SELECT count, blocked_until
                            FROM auth_rate_buckets
                            WHERE operation = %s
                              AND scope_kind = %s
                              AND scope_digest = %s
                              AND window_start = %s
                            FOR UPDATE
                            """,
                            (op_val, sk_val, prev_digest, w_start),
                        )
                        prev_row = cur.fetchone()
                        if prev_row is not None:
                            effective_count += int(prev_row[0])
                            prev_blocked: datetime | None = prev_row[1]
                            if prev_blocked is not None and (
                                effective_blocked is None
                                or prev_blocked > effective_blocked
                            ):
                                effective_blocked = prev_blocked

                    locked_rows.append(
                        (
                            row_id,
                            effective_count,
                            effective_blocked,
                            row_window_end,
                            policy,
                        )
                    )

                # Re-check server clock strictly AFTER acquiring all row locks.
                locked_now = _require_utc_now(now_fn)
                if any(
                    row_window_end <= locked_now
                    for _, _, _, row_window_end, _ in locked_rows
                ):
                    window_expired_while_waiting = True
                else:
                    # All-or-nothing evaluation across ALL scopes BEFORE incrementing.
                    max_retry_secs = 0
                    for (
                        row_id,
                        effective_count,
                        effective_blocked,
                        row_window_end,
                        policy,
                    ) in locked_rows:
                        if (
                            effective_blocked is not None
                            and locked_now < effective_blocked
                        ):
                            retry_secs = max(
                                1,
                                math.ceil(
                                    (effective_blocked - locked_now).total_seconds()
                                ),
                            )
                            max_retry_secs = max(max_retry_secs, retry_secs)
                            _logger.warning(
                                "auth_rate_limited event=backoff_active "
                                "key_id=%s operation=%s scope=%s retry_after=%s",
                                key_id,
                                policy.operation.value,
                                policy.scope_kind.value,
                                retry_secs,
                            )
                        elif effective_count >= policy.limit:
                            capped_backoff = min(policy.backoff, MAX_TEMP_BACKOFF)
                            new_blocked = min(
                                locked_now + capped_backoff,
                                row_window_end,
                            )
                            cur.execute(
                                """
                                UPDATE auth_rate_buckets
                                SET blocked_until = %s
                                WHERE id = %s
                                """,
                                (new_blocked, row_id),
                            )
                            retry_secs = max(
                                1,
                                math.ceil((new_blocked - locked_now).total_seconds()),
                            )
                            max_retry_secs = max(max_retry_secs, retry_secs)
                            _logger.warning(
                                "auth_rate_limited event=ceiling_reached "
                                "key_id=%s operation=%s scope=%s retry_after=%s",
                                key_id,
                                policy.operation.value,
                                policy.scope_kind.value,
                                retry_secs,
                            )

                    if max_retry_secs > 0:
                        exceeded_retry_after = max_retry_secs
                    else:
                        for (
                            row_id,
                            effective_count,
                            _blocked,
                            row_window_end,
                            policy,
                        ) in locked_rows:
                            cur.execute(
                                """
                                UPDATE auth_rate_buckets
                                SET count = count + 1
                                WHERE id = %s
                                """,
                                (row_id,),
                            )
                            counts_by_scope[policy.scope_kind] = effective_count + 1
                            settlements_by_scope[policy.scope_kind] = (
                                RateReservationSettlement(
                                    bucket_id=row_id,
                                    window_end=row_window_end,
                                )
                            )
                            if (
                                earliest_window_end is None
                                or row_window_end < earliest_window_end
                            ):
                                earliest_window_end = row_window_end

        if window_expired_while_waiting:
            continue
        if exceeded_retry_after is not None:
            raise RateLimitExceededError(retry_after_seconds=exceeded_retry_after)

        assert earliest_window_end is not None
        return RateReservationResult(
            counts_by_scope=counts_by_scope,
            window_end=earliest_window_end,
            settlements_by_scope=settlements_by_scope,
        )

    raise RateLimitExceededError(retry_after_seconds=1)


def settle_rate_bucket_reservation(
    settlement: RateReservationSettlement,
    *,
    now_fn: Callable[[], datetime] = timezone.now,
) -> bool:
    """Refund a single request's own one-use Rank 0 reservation once."""
    return settlement.settle(now_fn=now_fn)


def purge_expired_rate_buckets(
    *,
    batch_size: int = 500,
    now_fn: Callable[[], datetime] = timezone.now,
) -> int:
    """Bounded `FOR UPDATE SKIP LOCKED` cleanup of expired rate-limit buckets.

    Cleanup is an operational hygiene primitive; rate-limit correctness never
    depends on cleanup having run.
    """
    if batch_size <= 0:
        raise ValueError("batch_size must be positive.")

    now = _require_utc_now(now_fn)
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(
                """
                WITH expired AS (
                    SELECT id
                    FROM auth_rate_buckets
                    WHERE window_end <= %s
                      AND (blocked_until IS NULL OR blocked_until <= %s)
                    ORDER BY window_end ASC
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                )
                DELETE FROM auth_rate_buckets
                WHERE id IN (SELECT id FROM expired)
                """,
                (now, now, batch_size),
            )
            return max(0, int(cur.rowcount))
