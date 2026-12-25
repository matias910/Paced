"""PostgreSQL idempotency reservation, fingerprinting, and replay (V16).

Verification-only module using isolated ephemeral schemas via
`PostgresVerificationHarness`. Implements the candidate transactional
idempotency protocol from `docs/architecture/backend/backend-transaction-strategy.md`
(Section 4):
- Authorization & account epoch fence checked BEFORE ledger lookup/replay.
- Atomic unique reservation (`INSERT ... ON CONFLICT (user_id, key_digest) DO NOTHING`)
  inside the SAME PostgreSQL transaction as business mutations (zero separately
  committed in-progress rows; rollback cleanly releases the key for safe retry).
- Keyed HMAC-SHA256 key digest and canonical JSON request fingerprint preserving
  omitted vs explicit-null distinctions while stripping credentials.
- Strict allowlist on persisted response headers and explicit credential hygiene
  guards so secrets/tokens/cookies never enter the replay ledger.
- Explicit documented expiry policy (24h default TTL; expired unpurged keys fail
  closed with `IdempotencyKeyExpiredError` rather than silently duplicating
  mutations, and expired rows are purged safely in batches via `SKIP LOCKED`).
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

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

DEFAULT_IDEMPOTENCY_TTL = timedelta(hours=24)

# Allowlisted replayable headers (strictly excludes auth/cookie/CSRF headers).
ALLOWED_REPLAY_HEADERS = frozenset({"content-type", "etag", "x-request-version"})

# Credential/secret field/header names that must never be stored in the ledger.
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
        "api_key",
        "x-api-key",
    }
)

_TEST_KEY_HMAC_SECRET = b"paced-v16-verification-idempotency-hmac-key"


class IdempotencyError(RuntimeError):
    """Base error for V16 PostgreSQL idempotency verification."""


class UnauthorizedActorError(IdempotencyError):
    """Raised when the actor fails authentication/epoch/owner authorization."""


class IdempotencyKeyReusedError(IdempotencyError):
    """Raised when the same key is reused with a different request fingerprint."""


class IdempotencyKeyExpiredError(IdempotencyError):
    """Raised when an existing idempotency key has passed its retention TTL."""


class UnsafeReplayPayloadError(IdempotencyError):
    """Raised if a response attempts to persist forbidden credential fields."""


class InjectedIdempotentMutationError(IdempotencyError):
    """Raised intentionally mid-transaction to verify rollback & safe retry."""


@dataclass(frozen=True, slots=True)
class IdempotentRequestContext:
    """Normalized request inputs bound into the idempotency fingerprint."""

    user_id: UUID
    auth_epoch: int
    idempotency_key: str
    operation: str
    normalized_path: str
    payload: Mapping[str, Any]
    target_id: UUID | None = None
    expected_version: int | None = None
    display_timezone: str | None = None
    plan_id: str | None = None
    # Optional caller headers (e.g. Authorization/Cookie) — verified to be
    # excluded from both the fingerprint and persisted ledger rows.
    raw_headers: Mapping[str, str] | None = None


@dataclass(frozen=True, slots=True)
class IdempotentExecutionOutcome:
    """Result of executing or replaying an idempotent mutation."""

    replayed: bool
    response_status: int
    response_body: dict[str, Any]
    response_headers: dict[str, str]
    ledger_id: UUID


def create_idempotency_schema_objects(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> None:
    """Create disposable V16 tables (accounts, tasks, series, ledger)."""
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE {s}.accounts (
                    user_id UUID PRIMARY KEY,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    auth_epoch BIGINT NOT NULL CHECK (auth_epoch >= 1)
                );

                CREATE TABLE {s}.recurring_series (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.accounts (user_id)
                        ON DELETE CASCADE,
                    version BIGINT NOT NULL CHECK (version >= 1),
                    UNIQUE (user_id, id)
                );

                CREATE TABLE {s}.tasks (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.accounts (user_id)
                        ON DELETE CASCADE,
                    title TEXT NOT NULL CHECK (
                        char_length(btrim(title)) BETWEEN 1 AND 200
                    ),
                    source_occurrence_id UUID NULL,
                    version BIGINT NOT NULL CHECK (version >= 1),
                    UNIQUE (user_id, id)
                );

                CREATE TABLE {s}.idempotency_ledger (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.accounts (user_id)
                        ON DELETE CASCADE,
                    key_digest BYTEA NOT NULL,
                    request_fingerprint BYTEA NOT NULL,
                    response_status INT NOT NULL CHECK (
                        response_status BETWEEN 200 AND 299
                    ),
                    response_body JSONB NOT NULL,
                    response_headers JSONB NOT NULL DEFAULT '{{}}'::JSONB,
                    created_at TIMESTAMPTZ NOT NULL,
                    expires_at TIMESTAMPTZ NOT NULL CHECK (expires_at > created_at),
                    UNIQUE (user_id, key_digest)
                );

                CREATE INDEX idempotency_ledger_expires_idx
                    ON {s}.idempotency_ledger (expires_at);
                """
            ).format(s=s)
        )
    conn.commit()


def compute_key_digest(
    user_id: UUID,
    idempotency_key: str,
    *,
    hmac_secret: bytes = _TEST_KEY_HMAC_SECRET,
) -> bytes:
    """Compute keyed HMAC-SHA256 digest of the caller's Idempotency-Key."""
    stripped = idempotency_key.strip()
    if not stripped or len(stripped) > 255:
        raise ValueError("Idempotency-Key must be 1..255 non-blank characters.")
    msg = f"{user_id}:{stripped}".encode("utf-8")
    return hmac.new(hmac_secret, msg, hashlib.sha256).digest()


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
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for k in sorted(value.keys()):
            k_str = str(k)
            if k_str.lower() in FORBIDDEN_CREDENTIAL_KEYS:
                continue
            sanitized[k_str] = _canonicalize_value(value[k])
        return {"__type__": "object", "v": sanitized}
    if isinstance(value, (list, tuple)):
        return {"__type__": "list", "v": [_canonicalize_value(v) for v in value]}
    raise TypeError(f"Unsupported value type in idempotent payload: {type(value)}")


def compute_request_fingerprint(ctx: IdempotentRequestContext) -> bytes:
    """Compute canonical SHA-256 fingerprint of the logical request.

    Covers operation, normalized path, target_id, canonical payload (preserving
    omitted vs null distinctions and ignoring key ordering/credentials),
    expected_version, display_timezone, and plan_id. Excludes raw auth headers.
    """
    canonical_doc = {
        "operation": ctx.operation.strip().upper(),
        "normalized_path": ctx.normalized_path.strip(),
        "target_id": str(ctx.target_id) if ctx.target_id is not None else None,
        "expected_version": ctx.expected_version,
        "display_timezone": ctx.display_timezone,
        "plan_id": ctx.plan_id,
        "payload": _canonicalize_value(ctx.payload),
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
        lower = k.lower()
        if lower in FORBIDDEN_CREDENTIAL_KEYS:
            continue
        if lower in ALLOWED_REPLAY_HEADERS:
            allowed[lower] = str(v)
    return allowed


def execute_idempotent_mutation(
    conn: psycopg.Connection[Any],
    schema_name: str,
    ctx: IdempotentRequestContext,
    *,
    now: datetime,
    ttl: timedelta = DEFAULT_IDEMPOTENCY_TTL,
    mutation_fn: Callable[
        [psycopg.Cursor[Any]], tuple[int, dict[str, Any], dict[str, str]]
    ],
    after_reservation_hook: Callable[[UUID], None] | None = None,
    fail_after_mutation: bool = False,
) -> IdempotentExecutionOutcome:
    """Execute or replay a mutation atomically inside one PostgreSQL transaction.

    Protocol order:
      1. Account auth & epoch fence (`SELECT ... FROM accounts FOR SHARE`).
         Fails closed BEFORE touching `idempotency_ledger`.
      2. Compute keyed key digest & canonical request fingerprint.
      3. Atomic reservation:
         `INSERT INTO idempotency_ledger (...) ON CONFLICT (user_id, key_digest)
          DO NOTHING RETURNING id`
         - If inserted: run `mutation_fn`, sanitize & persist replay response,
           commit atomically. Rollback removes both domain writes & reservation.
         - If conflicted (after waiting on any in-flight writer): read committed
           row, enforce expiry policy (`now >= expires_at`), compare fingerprint
           (`IDEMPOTENCY_KEY_REUSED`), and replay original response without
           re-executing `mutation_fn`.
    """
    if ttl <= timedelta(0):
        raise ValueError("Idempotency TTL must be positive.")

    s = sql.Identifier(schema_name)
    key_digest = compute_key_digest(ctx.user_id, ctx.idempotency_key)
    fingerprint = compute_request_fingerprint(ctx)
    expires_at = now + ttl

    try:
        with conn.cursor() as cur:
            # 1. Authorization & account-epoch fence BEFORE ledger lookup/replay!
            cur.execute(
                sql.SQL(
                    "SELECT is_active, auth_epoch FROM {s}.accounts "
                    "WHERE user_id = %s FOR SHARE"
                ).format(s=s),
                (ctx.user_id,),
            )
            acc_row = cur.fetchone()
            if acc_row is None:
                raise UnauthorizedActorError("Unknown account.")
            is_active, current_epoch = bool(acc_row[0]), int(acc_row[1])
            if not is_active or current_epoch != ctx.auth_epoch:
                raise UnauthorizedActorError(
                    "Account is inactive or session auth epoch is revoked."
                )

            # 2. Atomic unique reservation inside the mutation transaction.
            candidate_ledger_id = uuid4()
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.idempotency_ledger (
                        id, user_id, key_digest, request_fingerprint,
                        response_status, response_body, response_headers,
                        created_at, expires_at
                    ) VALUES (%s, %s, %s, %s, 200, '{{}}'::JSONB, '{{}}'::JSONB, %s, %s)
                    ON CONFLICT (user_id, key_digest) DO NOTHING
                    RETURNING id
                    """
                ).format(s=s),
                (
                    candidate_ledger_id,
                    ctx.user_id,
                    key_digest,
                    fingerprint,
                    now,
                    expires_at,
                ),
            )
            reserved_row = cur.fetchone()

            if reserved_row is not None:
                ledger_id = reserved_row[0]
                if after_reservation_hook is not None:
                    after_reservation_hook(ledger_id)

                # 3a. Execute business mutation inside the SAME transaction!
                status_code, raw_body, raw_headers = mutation_fn(cur)
                if not (200 <= status_code <= 299):
                    raise ValueError(
                        "Only 2xx successful outcomes may be persisted for replay."
                    )
                _assert_no_forbidden_credentials(raw_body)
                safe_headers = sanitize_replay_headers(raw_headers)

                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.idempotency_ledger
                        SET response_status = %s,
                            response_body = %s,
                            response_headers = %s
                        WHERE id = %s AND user_id = %s
                        """
                    ).format(s=s),
                    (
                        status_code,
                        Jsonb(raw_body),
                        Jsonb(safe_headers),
                        ledger_id,
                        ctx.user_id,
                    ),
                )

                if fail_after_mutation:
                    raise InjectedIdempotentMutationError(
                        "Injected pre-commit failure after domain + ledger write."
                    )

                conn.commit()
                return IdempotentExecutionOutcome(
                    replayed=False,
                    response_status=status_code,
                    response_body=dict(raw_body),
                    response_headers=safe_headers,
                    ledger_id=ledger_id,
                )

            # 3b. Conflict observed -> read committed ledger entry and validate
            #     expiry policy and request fingerprint.
            cur.execute(
                sql.SQL(
                    """
                    SELECT id, request_fingerprint, response_status,
                           response_body, response_headers, expires_at
                    FROM {s}.idempotency_ledger
                    WHERE user_id = %s AND key_digest = %s
                    FOR SHARE
                    """
                ).format(s=s),
                (ctx.user_id, key_digest),
            )
            existing = cur.fetchone()
            if existing is None:
                # Edge case: expired key was purged concurrently right between
                # ON CONFLICT and SELECT -> fail closed so caller retries cleanly.
                raise IdempotencyKeyExpiredError(
                    "Idempotency key expired and was purged concurrently."
                )

            (
                existing_id,
                stored_fp,
                stored_status,
                stored_body,
                stored_headers,
                stored_expires_at,
            ) = existing

            if now >= stored_expires_at:
                raise IdempotencyKeyExpiredError(
                    "Idempotency key has expired; verify authoritative state "
                    "before issuing a new key."
                )

            if not hmac.compare_digest(bytes(stored_fp), fingerprint):
                raise IdempotencyKeyReusedError(
                    "IDEMPOTENCY_KEY_REUSED: request fingerprint differs from "
                    "the original request bound to this key."
                )

        conn.commit()
        return IdempotentExecutionOutcome(
            replayed=True,
            response_status=int(stored_status),
            response_body=dict(stored_body),
            response_headers=dict(stored_headers),
            ledger_id=existing_id,
        )
    except Exception:
        conn.rollback()
        raise


def purge_expired_idempotency_keys(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    now: datetime,
    batch_size: int = 100,
) -> int:
    """Purge expired ledger rows in bounded batches using SKIP LOCKED so live
    in-flight reservations or concurrent readers are never blocked.
    """
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1.")
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                WITH doomed AS (
                    SELECT id
                    FROM {s}.idempotency_ledger
                    WHERE expires_at <= %s
                    ORDER BY expires_at ASC
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                )
                DELETE FROM {s}.idempotency_ledger tgt
                USING doomed
                WHERE tgt.id = doomed.id
                """
            ).format(s=s),
            (now, batch_size),
        )
        deleted = cur.rowcount
    conn.commit()
    return int(deleted)
