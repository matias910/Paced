"""PostgreSQL atomic authentication rate limiting and boundary checks (V22).

Verification-only module using isolated ephemeral schemas via
`PostgresVerificationHarness`. Implements and verifies Paced's candidate Rank 0
transactional rate-limit buckets (`docs/architecture/security/
security-architecture.md` §6, `security-data-model.md`, and
`backend-transaction-strategy.md` §2):
- Short committed Rank 0 transactions (never held into Ranks 1-6).
- Sorted multi-bucket key locking (`(operation, scope_kind, scope_digest,
  window_start)`) preventing deadlocks under concurrent multi-scope checks.
- Domain-separated keyed HMAC-SHA256 `scope_digest` values (no raw emails or
  raw IP addresses stored in `auth_rate_buckets` or written to logs).
- Bounded temporary throttling (`blocked_until <= window_end`, max 15 minutes)
  with automatic fixed-window recovery and zero permanent account lockouts.
- Real Django `CsrfViewMiddleware` + structured 403 (`CSRF_FAILED`,
  `AUTHENTICATION_REQUIRED`) boundary verification.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

import psycopg
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.middleware.csrf import CsrfViewMiddleware
from psycopg import sql

SECURITY_LOGGER_NAME = "paced.security.verification"
_security_logger = logging.getLogger(SECURITY_LOGGER_NAME)

_RATE_HMAC_KEY = b"paced-v22-auth-rate-bucket-external-key"
MAX_TEMP_BACKOFF = timedelta(minutes=15)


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


class RateLimitExceededError(RuntimeError):
    """Raised when an atomic rate bucket ceiling or temporary backoff is active."""

    def __init__(
        self,
        *,
        code: str = "RATE_LIMITED",
        retry_after_seconds: int,
        operation: str,
        scope_kind: str,
    ) -> None:
        self.code = code
        self.retry_after_seconds = retry_after_seconds
        self.operation = operation
        self.scope_kind = scope_kind
        super().__init__(
            f"{code}: operation={operation} scope={scope_kind} "
            f"retry_after={retry_after_seconds}s"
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


@dataclass(frozen=True, slots=True)
class RateReservationResult:
    counts_by_scope: dict[RateScopeKind, int]
    window_end: datetime


# Candidate V1 auth policies from security-architecture.md §6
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
CHANGE_PASSWORD_ACCOUNT_POLICY = RateBucketPolicy(
    operation=RateOperation.CHANGE_PASSWORD,
    scope_kind=RateScopeKind.ACCOUNT,
    limit=5,
    window=timedelta(minutes=15),
    backoff=timedelta(minutes=15),
)
RECOVERY_EMAIL_POLICY = RateBucketPolicy(
    operation=RateOperation.RECOVERY_REQUEST,
    scope_kind=RateScopeKind.EMAIL_DIGEST,
    limit=5,
    window=timedelta(hours=1),
    backoff=timedelta(minutes=15),
)


def compute_scope_digest(
    operation: RateOperation,
    scope_kind: RateScopeKind,
    raw_identifier: str,
) -> bytes:
    """Compute domain-separated 32-byte keyed HMAC-SHA256 digest."""
    normalized = raw_identifier.strip().lower()
    msg = f"{operation.value}|{scope_kind.value}|{normalized}".encode("utf-8")
    return hmac.new(_RATE_HMAC_KEY, msg, hashlib.sha256).digest()


def align_fixed_window(now: datetime, window: timedelta) -> tuple[datetime, datetime]:
    """Compute deterministic UTC fixed-window [window_start, window_end)."""
    now_utc = now.astimezone(timezone.utc)
    win_secs = int(window.total_seconds())
    if win_secs <= 0:
        raise ValueError("Window duration must be positive.")
    epoch_secs = int(now_utc.timestamp())
    start_secs = (epoch_secs // win_secs) * win_secs
    w_start = datetime.fromtimestamp(start_secs, tz=timezone.utc)
    return w_start, w_start + window


def create_rate_bucket_schema_objects(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> None:
    """Create disposable V22 `auth_rate_buckets` table and expiry index."""
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE {s}.auth_rate_buckets (
                    id UUID PRIMARY KEY,
                    user_id UUID NULL,
                    operation VARCHAR(40) NOT NULL CHECK (
                        operation IN (
                            'login', 'registration', 'recovery_request',
                            'recovery_verify', 'recovery_reset',
                            'change_password', 'delete_account'
                        )
                    ),
                    scope_kind VARCHAR(16) NOT NULL CHECK (
                        scope_kind IN (
                            'email_digest', 'ip_digest', 'account',
                            'grant', 'challenge'
                        )
                    ),
                    scope_digest BYTEA NOT NULL CHECK (
                        octet_length(scope_digest) = 32
                    ),
                    window_start TIMESTAMPTZ NOT NULL,
                    window_end TIMESTAMPTZ NOT NULL CHECK (
                        window_end > window_start
                    ),
                    count INTEGER NOT NULL CHECK (count >= 0),
                    blocked_until TIMESTAMPTZ NULL,
                    UNIQUE (operation, scope_kind, scope_digest, window_start)
                );

                CREATE INDEX auth_rate_buckets_expiry_idx
                    ON {s}.auth_rate_buckets (window_end, blocked_until);
                """
            ).format(s=s)
        )
    conn.commit()


def reserve_rate_budget_atomically(
    conn: psycopg.Connection[Any],
    schema_name: str,
    requests: Sequence[RateBucketRequest],
    *,
    now: datetime,
) -> RateReservationResult:
    """Atomically check and increment one or more rate buckets in a short
    committed Rank 0 PostgreSQL transaction using sorted bucket key locking.

    Guarantees:
    - Concurrent requests serialize strictly on bucket rows (`FOR UPDATE`) and
      cannot exceed configured limits.
    - Sorted key acquisition prevents deadlocks across multi-bucket checks
      (e.g. email_digest + ip_digest).
    - Bounded temporary throttling (`blocked_until <= window_end`, max 15m)
      with automatic reset in the next window (no permanent account lockout).
    - Emits structured security logs containing zero raw emails/IPs/credentials.
    """
    if not requests:
        raise ValueError("requests must not be empty.")

    prepared: list[
        tuple[
            str,
            str,
            bytes,
            datetime,
            datetime,
            RateBucketPolicy,
            UUID | None,
        ]
    ] = []
    for req in requests:
        digest = compute_scope_digest(
            req.policy.operation, req.policy.scope_kind, req.raw_identifier
        )
        w_start, w_end = align_fixed_window(now, req.policy.window)
        prepared.append(
            (
                req.policy.operation.value,
                req.policy.scope_kind.value,
                digest,
                w_start,
                w_end,
                req.policy,
                req.user_id,
            )
        )

    # Canonical sort prevents lock-order inversion across concurrent multi-scope calls.
    prepared.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    s = sql.Identifier(schema_name)

    try:
        with conn.cursor() as cur:
            locked_rows: list[
                tuple[
                    UUID,
                    int,
                    datetime,
                    datetime | None,
                    RateBucketPolicy,
                ]
            ] = []

            for op_val, sk_val, digest, w_start, w_end, policy, uid in prepared:
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {s}.auth_rate_buckets (
                            id, user_id, operation, scope_kind, scope_digest,
                            window_start, window_end, count, blocked_until
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, 0, NULL)
                        ON CONFLICT (operation, scope_kind, scope_digest, window_start)
                        DO NOTHING
                        """
                    ).format(s=s),
                    (uuid4(), uid, op_val, sk_val, digest, w_start, w_end),
                )
                cur.execute(
                    sql.SQL(
                        """
                        SELECT id, count, window_end, blocked_until
                        FROM {s}.auth_rate_buckets
                        WHERE operation = %s
                          AND scope_kind = %s
                          AND scope_digest = %s
                          AND window_start = %s
                        FOR UPDATE
                        """
                    ).format(s=s),
                    (op_val, sk_val, digest, w_start),
                )
                row = cur.fetchone()
                assert row is not None
                locked_rows.append((row[0], int(row[1]), row[2], row[3], policy))

            # Evaluate all locked buckets BEFORE mutating counts.
            for bid, cur_count, w_end, blocked_until, policy in locked_rows:
                if blocked_until is not None and now < blocked_until:
                    retry_after = max(
                        1, math.ceil((blocked_until - now).total_seconds())
                    )
                    conn.commit()
                    _security_logger.warning(
                        "auth_rate_limited event=throttled operation=%s "
                        "scope=%s retry_after=%s",
                        policy.operation.value,
                        policy.scope_kind.value,
                        retry_after,
                    )
                    raise RateLimitExceededError(
                        retry_after_seconds=retry_after,
                        operation=policy.operation.value,
                        scope_kind=policy.scope_kind.value,
                    )

                if cur_count >= policy.limit:
                    bounded_backoff = min(policy.backoff, MAX_TEMP_BACKOFF)
                    new_blocked_until = min(now + bounded_backoff, w_end)
                    cur.execute(
                        sql.SQL(
                            "UPDATE {s}.auth_rate_buckets "
                            "SET blocked_until = %s WHERE id = %s"
                        ).format(s=s),
                        (new_blocked_until, bid),
                    )
                    retry_after = max(
                        1, math.ceil((new_blocked_until - now).total_seconds())
                    )
                    conn.commit()
                    _security_logger.warning(
                        "auth_rate_limited event=ceiling_reached operation=%s "
                        "scope=%s retry_after=%s",
                        policy.operation.value,
                        policy.scope_kind.value,
                        retry_after,
                    )
                    raise RateLimitExceededError(
                        retry_after_seconds=retry_after,
                        operation=policy.operation.value,
                        scope_kind=policy.scope_kind.value,
                    )

            # All buckets have available capacity -> increment atomically!
            counts: dict[RateScopeKind, int] = {}
            max_window_end = locked_rows[0][2]
            for bid, cur_count, w_end, _blocked, policy in locked_rows:
                new_count = cur_count + 1
                cur.execute(
                    sql.SQL(
                        "UPDATE {s}.auth_rate_buckets SET count = %s WHERE id = %s"
                    ).format(s=s),
                    (new_count, bid),
                )
                counts[policy.scope_kind] = new_count
                if w_end > max_window_end:
                    max_window_end = w_end

        conn.commit()
        return RateReservationResult(counts_by_scope=counts, window_end=max_window_end)
    except RateLimitExceededError:
        raise
    except Exception:
        conn.rollback()
        raise


def purge_expired_rate_buckets(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    now: datetime,
    batch_size: int = 100,
) -> int:
    """Clean expired rate buckets in bounded batches via `SKIP LOCKED`."""
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                WITH doomed AS (
                    SELECT id
                    FROM {s}.auth_rate_buckets
                    WHERE window_end <= %s
                      AND (blocked_until IS NULL OR blocked_until <= %s)
                    ORDER BY window_end ASC
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                )
                DELETE FROM {s}.auth_rate_buckets tgt
                USING doomed
                WHERE tgt.id = doomed.id
                """
            ).format(s=s),
            (now, now, batch_size),
        )
        deleted = cur.rowcount
    conn.commit()
    return int(deleted)


def evaluate_csrf_and_auth_boundary(
    request: HttpRequest,
    *,
    require_authenticated: bool,
    is_authenticated: bool,
) -> HttpResponse:
    """Verify real Django `CsrfViewMiddleware` + structured 403 auth boundary
    (`CSRF_FAILED` / `AUTHENTICATION_REQUIRED`, never 401 fake challenge).
    """

    def _protected_view(_req: HttpRequest) -> HttpResponse:
        if require_authenticated and not is_authenticated:
            _security_logger.info(
                "auth_boundary event=unauthenticated_rejected code=%s",
                "AUTHENTICATION_REQUIRED",
            )
            return JsonResponse(
                {"code": "AUTHENTICATION_REQUIRED"},
                status=403,
            )
        return JsonResponse({"status": "ok"}, status=200)

    def _csrf_failure(_req: HttpRequest, reason: str = "") -> HttpResponse:
        _security_logger.warning(
            "auth_boundary event=csrf_failed code=%s",
            "CSRF_FAILED",
        )
        return JsonResponse({"code": "CSRF_FAILED"}, status=403)

    mw = CsrfViewMiddleware(_protected_view)
    # Run real Django CsrfViewMiddleware.process_view()
    mw.process_request(request)
    rejection = mw.process_view(request, _protected_view, (), {})
    if rejection is not None:
        return _csrf_failure(request)
    return _protected_view(request)
