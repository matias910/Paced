"""Production shared transactional idempotency service (Phase 06.3 T01).

Implements the approved Rank 1 -> Rank 2 -> Rank 3 -> Rank 4..6 protocol:
- Session & account epoch authorization (`authorized_session`) runs FIRST
  inside the same PostgreSQL transaction before any ledger lookup/replay.
- Atomic unique reservation (`INSERT ... ON CONFLICT (user_id, key_digest)
  DO NOTHING`) runs inside the SAME transaction as domain mutations:
  * Concurrent retries block cleanly on PostgreSQL's unique index tuple lock.
  * If the winner commits, waiters unblock and replay the exact committed 2xx
    response after verifying fingerprint equality and non-expiry.
  * If the winner rolls back (validation error, conflict, DB failure), waiters
    unblock and execute cleanly with zero stuck in-progress rows.
- Keyed HMAC-SHA256 key digest (domain-separated, owner-scoped) and canonical
  SHA-256 request fingerprint preserving omitted vs explicit-null distinctions
  while excluding credentials/auth headers.
- Strict allowlist on replayable headers + credential hygiene assertions.
- 24-hour default TTL with fail-closed expired key handling and batched
  `FOR UPDATE SKIP LOCKED` cleanup.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from apps.accounts.sessions import AuthorizedSession, authorized_session
from apps.core.common.api.errors import (
    IdempotencyKeyRequiredAPIError,
    IdempotencyKeyReusedAPIError,
)

DEFAULT_IDEMPOTENCY_TTL = timedelta(hours=24)
MIN_IDEMPOTENCY_KEY_LENGTH = 1
MAX_IDEMPOTENCY_KEY_LENGTH = 128

IDEMPOTENCY_KEY_HMAC_DOMAIN = b"paced:idempotency:key:v1\x00"

# Allowlisted replayable headers (strictly excludes auth/cookie/CSRF headers).
ALLOWED_REPLAY_HEADERS = frozenset({"content-type", "etag", "x-request-version"})

# Credential/secret field/header names that must never enter the ledger.
FORBIDDEN_CREDENTIAL_KEYS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "password",
        "passwd",
        "secret",
        "token",
        "access_token",
        "refresh_token",
        "session_id",
        "sessionid",
        "csrf_token",
        "x-csrftoken",
        "x-reset-grant",
        "reset_grant",
        "api_key",
        "x-api-key",
    }
)


class IdempotencyServiceError(RuntimeError):
    """Base error for shared idempotency service failures."""


class IdempotencyConfigurationError(IdempotencyServiceError):
    """Raised fail-closed when the idempotency HMAC key is missing or invalid."""


class IdempotencyKeyReusedError(IdempotencyServiceError):
    """Raised when an idempotency key is reused with a mismatched fingerprint."""


class IdempotencyKeyExpiredError(IdempotencyServiceError):
    """Raised fail-closed when an existing idempotency key has expired."""


class UnsafeReplayPayloadError(IdempotencyServiceError):
    """Raised if a mutation attempts to persist forbidden credential fields."""


@dataclass(frozen=True, slots=True)
class IdempotentMutationResult:
    """Response returned by a domain mutation callback for atomic ledger storage."""

    status_code: int
    body: dict[str, Any] | list[Any] | None = None
    headers: Mapping[str, str] | None = None


@dataclass(frozen=True, slots=True)
class IdempotentExecutionOutcome:
    """Outcome of executing or replaying an idempotent mutation."""

    replayed: bool
    status_code: int
    body: dict[str, Any] | list[Any] | None
    headers: dict[str, str]
    ledger_id: UUID


def extract_idempotency_key(request: Any) -> str:
    """Validate and extract the required `Idempotency-Key` header (1..128 chars)."""
    django_request = getattr(request, "_request", request)
    raw = django_request.META.get("HTTP_IDEMPOTENCY_KEY")
    if not isinstance(raw, str):
        raise IdempotencyKeyRequiredAPIError()
    stripped = raw.strip()
    if (
        len(stripped) < MIN_IDEMPOTENCY_KEY_LENGTH
        or len(stripped) > MAX_IDEMPOTENCY_KEY_LENGTH
    ):
        raise IdempotencyKeyRequiredAPIError()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in stripped):
        raise IdempotencyKeyRequiredAPIError()
    return stripped


def _load_idempotency_hmac_key() -> bytes:
    raw = getattr(settings, "PACED_IDEMPOTENCY_KEY", "")
    if not isinstance(raw, str) or len(raw.encode("utf-8")) < 32:
        raise IdempotencyConfigurationError(
            "PACED_IDEMPOTENCY_KEY must be configured (>= 32 bytes)."
        )
    key_bytes = raw.encode("utf-8")
    secret_key = getattr(settings, "SECRET_KEY", "")
    if (
        isinstance(secret_key, str)
        and secret_key
        and key_bytes == secret_key.encode("utf-8")
    ):
        raise IdempotencyConfigurationError(
            "PACED_IDEMPOTENCY_KEY must be independent from SECRET_KEY."
        )
    return key_bytes


def compute_key_digest(*, user_id: UUID, idempotency_key: str) -> bytes:
    """Compute keyed HMAC-SHA256 digest of `(user_id, idempotency_key)`."""
    stripped = idempotency_key.strip()
    if (
        len(stripped) < MIN_IDEMPOTENCY_KEY_LENGTH
        or len(stripped) > MAX_IDEMPOTENCY_KEY_LENGTH
    ):
        raise ValueError("Idempotency-Key must be 1..128 non-blank characters.")
    hmac_key = _load_idempotency_hmac_key()
    msg = IDEMPOTENCY_KEY_HMAC_DOMAIN + f"{user_id}:{stripped}".encode("utf-8")
    return hmac.new(hmac_key, msg, hashlib.sha256).digest()


def _canonicalize_value(value: Any) -> Any:
    """Canonicalize values preserving omitted vs explicit-null distinctions."""
    if value is None:
        return {"__type__": "null"}
    if isinstance(value, bool):
        return {"__type__": "bool", "v": value}
    if isinstance(value, int):
        return {"__type__": "int", "v": value}
    if isinstance(value, float):
        return {"__type__": "float", "v": value}
    if isinstance(value, str):
        return {"__type__": "str", "v": value}
    if isinstance(value, UUID):
        return {"__type__": "uuid", "v": str(value)}
    if isinstance(value, datetime):
        return {"__type__": "datetime", "v": value.isoformat()}
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for k in sorted(value.keys(), key=str):
            k_str = str(k)
            if k_str.lower() in FORBIDDEN_CREDENTIAL_KEYS:
                continue
            sanitized[k_str] = _canonicalize_value(value[k])
        return {"__type__": "object", "v": sanitized}
    if isinstance(value, (list, tuple)):
        return {"__type__": "list", "v": [_canonicalize_value(v) for v in value]}
    raise TypeError(f"Unsupported value type in idempotent payload: {type(value)}")


def compute_request_fingerprint(
    *,
    operation: str,
    normalized_path: str,
    payload: Mapping[str, Any] | None,
    target_id: UUID | None = None,
    expected_version: int | None = None,
    display_timezone: str | None = None,
    plan_id: str | None = None,
) -> bytes:
    """Compute canonical SHA-256 fingerprint of the logical request."""
    canonical_doc = {
        "operation": operation.strip().upper(),
        "normalized_path": normalized_path.strip(),
        "target_id": str(target_id) if target_id is not None else None,
        "expected_version": expected_version,
        "display_timezone": display_timezone,
        "plan_id": plan_id,
        "payload": _canonicalize_value(payload if payload is not None else {}),
    }
    encoded = json.dumps(
        canonical_doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    return hashlib.sha256(encoded).digest()


def _assert_no_forbidden_credentials(obj: Any) -> None:
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if str(k).lower() in FORBIDDEN_CREDENTIAL_KEYS:
                raise UnsafeReplayPayloadError(
                    f"Forbidden credential key '{k}' cannot be stored in ledger."
                )
            _assert_no_forbidden_credentials(v)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _assert_no_forbidden_credentials(item)


def sanitize_replay_headers(headers: Mapping[str, str] | None) -> dict[str, str]:
    """Filter response headers strictly to the safe replay allowlist."""
    if not headers:
        return {}
    allowed: dict[str, str] = {}
    for k, v in headers.items():
        lower = str(k).strip().lower()
        if lower in ALLOWED_REPLAY_HEADERS:
            allowed[lower] = str(v)
    return allowed


def execute_idempotent_mutation(
    *,
    session_key: str,
    idempotency_key: str,
    operation: str,
    normalized_path: str,
    payload: Mapping[str, Any] | None,
    mutate_fn: Callable[[AuthorizedSession], IdempotentMutationResult],
    target_id: UUID | None = None,
    expected_version: int | None = None,
    display_timezone: str | None = None,
    plan_id: str | None = None,
    ttl: timedelta = DEFAULT_IDEMPOTENCY_TTL,
    now_fn: Callable[[], datetime] = timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> IdempotentExecutionOutcome:
    """Execute or atomically replay an owner-scoped idempotent mutation.

    Lock order inside one PostgreSQL transaction:
      Rank 1: `account_security` (`FOR SHARE`)
      Rank 2: `django_session` + `authenticated_sessions` (`FOR SHARE`)
      Rank 3: `idempotency_ledger` (`INSERT ... ON CONFLICT DO NOTHING`)
      Rank 4..6: domain locks acquired inside `mutate_fn(auth_ctx)`
    """
    if ttl <= timedelta(0):
        raise ValueError("Idempotency TTL must be strictly positive.")

    with transaction.atomic():
        # Rank 1 + Rank 2: Authorize session BEFORE any ledger lookup/replay.
        with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
            user_id = auth_ctx.user_id
            key_digest = compute_key_digest(
                user_id=user_id, idempotency_key=idempotency_key
            )
            fingerprint = compute_request_fingerprint(
                operation=operation,
                normalized_path=normalized_path,
                payload=payload,
                target_id=target_id,
                expected_version=expected_version,
                display_timezone=display_timezone,
                plan_id=plan_id,
            )

            now = now_fn()
            expires_at = now + ttl
            new_ledger_id = uuid4()

            with connection.cursor() as cur:
                # Rank 3: Atomic reservation inside the mutation transaction.
                # Concurrent identical keys block on PostgreSQL's unique index
                # tuple lock until the winner commits or rolls back.
                cur.execute(
                    """
                    INSERT INTO idempotency_ledger (
                        id,
                        user_id,
                        key_digest,
                        request_fingerprint,
                        response_status,
                        response_body,
                        response_headers,
                        created_at,
                        expires_at
                    )
                    VALUES (%s, %s, %s, %s, 200, NULL, '{}'::jsonb, %s, %s)
                    ON CONFLICT (user_id, key_digest) DO NOTHING
                    RETURNING id
                    """,
                    (
                        new_ledger_id,
                        user_id,
                        key_digest,
                        fingerprint,
                        now,
                        expires_at,
                    ),
                )
                inserted = cur.fetchone()

                if inserted is None:
                    # Winner committed: read the committed row under FOR SHARE.
                    cur.execute(
                        """
                        SELECT
                            id,
                            request_fingerprint,
                            response_status,
                            response_body,
                            response_headers,
                            expires_at
                        FROM idempotency_ledger
                        WHERE user_id = %s AND key_digest = %s
                        FOR SHARE
                        """,
                        (user_id, key_digest),
                    )
                    existing = cur.fetchone()
                    if existing is None:
                        raise IdempotencyKeyReusedAPIError(
                            "Idempotency state changed concurrently; please retry."
                        )

                    (
                        existing_id,
                        existing_fp,
                        existing_status,
                        existing_body,
                        existing_headers,
                        existing_expires_at,
                    ) = existing

                    # Capture fresh server clock after unblocking.
                    check_now = now_fn()
                    if check_now >= existing_expires_at:
                        raise IdempotencyKeyExpiredError(
                            "Idempotency key has expired and cannot be replayed."
                        )

                    if not hmac.compare_digest(bytes(existing_fp), fingerprint):
                        raise IdempotencyKeyReusedError(
                            "Idempotency key was already used with a different request."
                        )

                    decoded_body = (
                        json.loads(existing_body)
                        if isinstance(existing_body, str)
                        else existing_body
                    )
                    decoded_headers = (
                        json.loads(existing_headers)
                        if isinstance(existing_headers, str)
                        else existing_headers
                    )

                    return IdempotentExecutionOutcome(
                        replayed=True,
                        status_code=int(existing_status),
                        body=decoded_body,
                        headers=dict(decoded_headers or {}),
                        ledger_id=existing_id,
                    )

            # We own the unique reservation inside this uncommitted transaction.
            result = mutate_fn(auth_ctx)
            if not (200 <= result.status_code <= 299):
                raise IdempotencyServiceError(
                    "Only 2xx responses may be persisted in ledger; "
                    f"got {result.status_code}."
                )

            if result.body is not None:
                _assert_no_forbidden_credentials(result.body)

            safe_headers = sanitize_replay_headers(result.headers)
            serialized_body = (
                json.dumps(result.body) if result.body is not None else None
            )
            serialized_headers = json.dumps(safe_headers)

            with connection.cursor() as cur:
                cur.execute(
                    """
                    UPDATE idempotency_ledger
                    SET response_status = %s,
                        response_body = %s::jsonb,
                        response_headers = %s::jsonb
                    WHERE id = %s
                    """,
                    (
                        result.status_code,
                        serialized_body,
                        serialized_headers,
                        new_ledger_id,
                    ),
                )

            if before_commit_hook is not None:
                before_commit_hook()

            return IdempotentExecutionOutcome(
                replayed=False,
                status_code=result.status_code,
                body=result.body,
                headers=safe_headers,
                ledger_id=new_ledger_id,
            )


def purge_expired_idempotency_records(
    *,
    batch_size: int = 500,
    now_fn: Callable[[], datetime] = timezone.now,
) -> int:
    """Safely purge expired idempotency ledger rows in batches using SKIP LOCKED."""
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1.")
    now = now_fn()
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(
                """
                WITH expired AS (
                    SELECT id
                    FROM idempotency_ledger
                    WHERE expires_at <= %s
                    ORDER BY expires_at ASC
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                )
                DELETE FROM idempotency_ledger AS ledger
                USING expired
                WHERE ledger.id = expired.id
                """,
                (now, batch_size),
            )
            return int(cur.rowcount or 0)
