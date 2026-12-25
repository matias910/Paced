"""Integrated PostgreSQL candidate persistence & lock-order verification (PF-02).

Closes PF-02 (#151) from V23 (#147) by unifying all 17 approved candidate
relations into ONE disposable isolated `verify_<hex>` schema:
- 9 domain tables: users, categories, tasks, recurring_series,
  recurrence_segments, recurrence_segment_sources, recurrence_exclusion_ranges,
  occurrence_states, reminders
- 6 security tables: account_security, authenticated_sessions,
  recovery_challenges, reset_grants, recovery_mail_outbox, auth_rate_buckets
- Native Django session table: django_session (created via Django SchemaEditor)
- Idempotency technical ledger: idempotency_ledger

Explicitly recorded Product-Owner Decisions (approved 2026-12-25):
- PD-01 (Option A): Stopped recurring series cannot resume or extend past their
  stop boundary; users must create a new series instead.
- PD-02 (Option A): Hard-deleting a category clears category references on
  tasks, segments, and occurrence_states (including completed occurrences) to
  NULL (Uncategorized), preserving explicit `'category'` flags in override_mask
  with zero dangling FKs and no separate historical category text snapshot.

Proposed canonical explicit-anchor representation (#129 evidence):
- Uses `recurrence_segment_sources` with `match_mode IN ('copy', 'date',
  'explicit_anchor')` plus `target_start_index` / `target_end_index_exclusive`
  as the single canonical lineage provenance table (reconciled formally in
  PF-04 / V24; does not silently mutate approved docs without review).

PF-03 (#152) extends this exact unified schema with `reminder_observations` and
`reminder_delivery_claims` rather than creating a second independent schema.

Verification-only: never imported by production Django apps; leaves
`apps.get_models() == []` and `public` schema at 0 tables.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

import psycopg
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import connection, transaction
from django.test import override_settings
from psycopg import sql

from verification.postgres.harness import (
    PostgresVerificationHarness,
    validate_isolated_schema_name,
)

# Verification-only test HMAC secrets (NEVER used in production!)
_TEST_IDEMPOTENCY_SECRET = b"pf02-verification-only-idempotency-key-secret"
_TEST_RATE_SECRET = b"pf02-verification-only-rate-bucket-secret"
_TEST_TARGET_SECRET = b"pf02-verification-only-target-digest-secret"

IDEMPOTENCY_KEY_MAX_LEN = 128
DEFAULT_IDEMPOTENCY_TTL = timedelta(hours=24)
IDLE_SESSION_TTL = timedelta(days=7)
ABSOLUTE_SESSION_TTL = timedelta(days=30)
SESSION_COOKIE_NAME = "__Host-paced_session"

APPROVED_PRODUCT_DECISIONS: dict[str, str] = {
    "PD-01": (
        "Option A (Approved 2026-12-25): Stopped recurring series cannot "
        "resume or extend; create a new series instead."
    ),
    "PD-02": (
        "Option A (Approved 2026-12-25): Deleting a category clears "
        "category_id / override_category_id on tasks, segments, and "
        "occurrence_states (including completed tasks/occurrences) to NULL "
        "(Uncategorized) while preserving explicit override_mask flags."
    ),
}

UNIFIED_CANDIDATE_TABLES: tuple[str, ...] = (
    # 9 domain tables
    "users",
    "categories",
    "tasks",
    "recurring_series",
    "recurrence_segments",
    "recurrence_segment_sources",
    "recurrence_exclusion_ranges",
    "occurrence_states",
    "reminders",
    # 6 security tables
    "account_security",
    "authenticated_sessions",
    "recovery_challenges",
    "reset_grants",
    "recovery_mail_outbox",
    "auth_rate_buckets",
    # Native Django session table + Idempotency ledger
    "django_session",
    "idempotency_ledger",
)

PROPOSED_SCHEMA_RECONCILIATIONS: dict[str, str] = {
    "explicit_anchor_representation": (
        "Unified recurrence_segment_sources with match_mode IN ('copy', 'date', "
        "'explicit_anchor') and target_start_index/target_end_index_exclusive "
        "replacing nullable anchor columns on recurrence_segments (proven in #129)."
    ),
    "iso_weekdays": (
        "recurrence_segments.weekdays strictly ISO 1..7 (1=Mon..7=Sun), "
        "1-dimensional, distinct, ascending via immutable SQL check helper."
    ),
    "segment_termination": (
        "recurrence_segments uses 3-way end_type ('never','date','count') + "
        "first_occurrence_date + end_date >= first_occurrence_date + "
        "end_count BETWEEN 1 AND 999."
    ),
    "pd01_stopped_series": (
        "recurring_series carries is_stopped BOOLEAN + stopped_at TIMESTAMPTZ "
        "guard enforcing PD-01 Option A (stopped series cannot extend/resume)."
    ),
    "pd02_completed_category_clear": (
        "occurrence_states stores schedule snapshots only (no snapshot_category_id); "
        "category deletion clears category_id/override_category_id to NULL "
        "including completed tasks/occurrences while keeping override_mask."
    ),
    "reminders_dual_xor": (
        "reminders enforces num_nonnulls(task_id, segment_id, occurrence_id)=1, "
        "timing XOR (offset_minutes IN (0,5,15,30,60,1440) XOR local_reminder_time), "
        "and same-owner composite FKs to all three targets."
    ),
    "idempotency_key_len": (
        "Idempotency-Key strictly validated to 1..128 characters matching OpenAPI."
    ),
    "rate_limit_error_code": (
        "Rank 0 auth rate limit returns RATE_LIMIT_EXCEEDED matching error catalog."
    ),
    "pf03_extension_dependency": (
        "PF-03 (#152) extends this exact unified schema with "
        "reminder_observations and reminder_delivery_claims."
    ),
    "reminder_semantic_generation": (
        "tasks and recurring_series carry server-authoritative "
        "reminder_semantic_generation BIGINT NOT NULL DEFAULT 1 (>=1), "
        "bumped ONLY by schedule/reminder/status/structural mutations (never "
        "by unrelated title/category/priority edits) to invalidate obsolete "
        "observations across A->B->A cycles without trusting caller input. "
        "Series-level granularity is conservatively fail-closed (schedule edit "
        "on a series requires fresh pre-trigger re-observation)."
    ),
}


class IntegratedPersistenceError(RuntimeError):
    """Base error for PF-02 unified persistence & lock-order verification."""


class RateLimitExceededError(IntegratedPersistenceError):
    """Raised when Rank 0 auth rate reservation exceeds configured budget."""

    def __init__(self, *, operation: str, blocked_until: datetime) -> None:
        self.code = "RATE_LIMIT_EXCEEDED"
        self.operation = operation
        self.blocked_until = blocked_until
        super().__init__(f"[{self.code}] operation={operation}")


class SessionAuthorizationError(IntegratedPersistenceError):
    """Raised when Rank 1/2 account epoch or native Django session check fails."""

    def __init__(self, detail: str, *, code: str = "AUTHENTICATION_REQUIRED") -> None:
        self.code = code
        super().__init__(f"[{code}] {detail}")


class IdempotencyValidationError(IntegratedPersistenceError):
    """Raised when Idempotency-Key fails syntax validation (e.g., >128 chars)."""


class IdempotencyKeyReusedError(IntegratedPersistenceError):
    """Raised when Idempotency-Key is reused with a different request payload."""

    def __init__(self, detail: str) -> None:
        self.code = "IDEMPOTENCY_KEY_REUSED"
        super().__init__(f"[{self.code}] {detail}")


class IdempotencyKeyExpiredError(IntegratedPersistenceError):
    """Raised when an existing Idempotency-Key has passed its 24h TTL."""


class CategoryNotFoundError(IntegratedPersistenceError):
    """Raised when target category does not exist or was deleted by a race."""


class SeriesStoppedError(IntegratedPersistenceError):
    """Raised under PD-01 Option A when attempting to extend a stopped series."""

    def __init__(self, series_id: UUID) -> None:
        self.code = "SERIES_STOPPED"
        self.series_id = series_id
        super().__init__(
            f"[{self.code}] Series {series_id} is stopped; create a new series."
        )


class VersionConflictError(IntegratedPersistenceError):
    """Raised when expected optimistic version does not match locked root."""

    def __init__(self, *, expected: int, actual: int) -> None:
        self.code = "VERSION_CONFLICT"
        self.expected = expected
        self.actual = actual
        super().__init__(f"[{self.code}] expected={expected}, actual={actual}")


class InjectedIntegratedFailureError(IntegratedPersistenceError):
    """Intentional pre-commit failure to prove full multi-table rollback."""


@dataclass(frozen=True, slots=True)
class IntegratedSession:
    mapping_id: UUID
    user_id: UUID
    session_key: str
    issued_auth_epoch: int
    issued_at: datetime
    idle_expires_at: datetime
    absolute_expires_at: datetime


@dataclass(frozen=True, slots=True)
class IdempotentTaskResult:
    task_id: UUID
    reminder_id: UUID | None
    replayed: bool
    status_code: int
    body: dict[str, Any]


@dataclass(frozen=True, slots=True)
class CategoryDeletionOutcome:
    category_id: UUID
    cleared_task_ids: tuple[UUID, ...]
    cleared_segment_ids: tuple[UUID, ...]
    cleared_occurrence_ids: tuple[UUID, ...]


def _hmac_digest(secret: bytes, payload: str) -> bytes:
    return hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).digest()


def _validate_idempotency_key(raw_key: str) -> bytes:
    if not isinstance(raw_key, str) or not (
        1 <= len(raw_key) <= IDEMPOTENCY_KEY_MAX_LEN
    ):
        raise IdempotencyValidationError(
            f"Idempotency-Key must be 1..{IDEMPOTENCY_KEY_MAX_LEN} characters."
        )
    if raw_key != raw_key.strip() or not raw_key:
        raise IdempotencyValidationError("Idempotency-Key cannot be blank.")
    return _hmac_digest(_TEST_IDEMPOTENCY_SECRET, raw_key)


def _request_fingerprint(
    operation: str, user_id: UUID, payload: dict[str, Any]
) -> bytes:
    canonical = json.dumps(
        {"op": operation, "uid": str(user_id), "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).digest()


def _ensure_django_search_path(schema_name: str) -> None:
    validated = validate_isolated_schema_name(schema_name)
    with connection.cursor() as dj_cur:
        dj_cur.execute(
            sql.SQL("SET search_path TO {}").format(sql.Identifier(validated))
        )


@contextmanager
def open_integrated_persistence_environment(
    harness: PostgresVerificationHarness,
) -> Iterator[str]:
    """Create the unified 17-table candidate schema inside `harness.schema_name`.

    Creates Django's native `django_session` table using Django's own
    `SchemaEditor.create_model(Session)` and then creates all 9 domain tables,
    6 security tables, and `idempotency_ledger` in the same ephemeral schema.
    """
    schema_name = validate_isolated_schema_name(harness.schema_name)
    override_kwargs: dict[str, Any] = {
        "SESSION_ENGINE": "django.contrib.sessions.backends.db",
        "SESSION_COOKIE_NAME": SESSION_COOKIE_NAME,
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "SESSION_SAVE_EVERY_REQUEST": False,
    }
    if "django.contrib.sessions" not in settings.INSTALLED_APPS:
        override_kwargs["INSTALLED_APPS"] = [
            *settings.INSTALLED_APPS,
            "django.contrib.sessions",
        ]

    with override_settings(**override_kwargs):
        from django.contrib.sessions.backends.db import SessionStore

        session_model = SessionStore.get_model_class()
        connection.close()
        try:
            _ensure_django_search_path(schema_name)
            with connection.schema_editor() as editor:
                editor.create_model(session_model)

            create_integrated_schema_objects(harness.conn_a, schema_name)
            yield schema_name
        finally:
            try:
                if connection.connection is not None:
                    with connection.cursor() as dj_cur:
                        dj_cur.execute("SET search_path TO public")
            finally:
                connection.close()


def create_integrated_schema_objects(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> None:
    """Create all 16 non-framework candidate tables + helpers in `verify_<hex>`."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                CREATE FUNCTION {s}.is_canonical_iso_weekdays(arr INT[])
                RETURNS BOOLEAN
                LANGUAGE SQL
                IMMUTABLE
                AS $$
                    SELECT arr IS NOT NULL
                       AND array_ndims(arr) = 1
                       AND cardinality(arr) BETWEEN 1 AND 7
                       AND NOT EXISTS (
                           SELECT 1 FROM unnest(arr) AS u(v)
                           WHERE v IS NULL OR v < 1 OR v > 7
                       )
                       AND NOT EXISTS (
                           SELECT 1 FROM generate_subscripts(arr, 1) AS i
                           WHERE i > 1 AND arr[i] <= arr[i - 1]
                       );
                $$;

                CREATE FUNCTION {s}.is_canonical_override_mask(arr TEXT[])
                RETURNS BOOLEAN
                LANGUAGE SQL
                IMMUTABLE
                AS $$
                    SELECT arr IS NOT NULL
                       AND (
                           cardinality(arr) = 0
                           OR (
                               array_ndims(arr) = 1
                               AND cardinality(arr) <= 6
                               AND NOT EXISTS (
                                   SELECT 1 FROM unnest(arr) AS u(v)
                                   WHERE v IS NULL OR v NOT IN (
                                       'title', 'description', 'category',
                                       'priority', 'effort', 'schedule'
                                   )
                               )
                               AND cardinality(arr) = (
                                   SELECT count(DISTINCT v) FROM unnest(arr) AS u(v)
                               )
                           )
                       );
                $$;

                -- 1. users (Domain table 1/9)
                CREATE TABLE {s}.users (
                    id UUID PRIMARY KEY,
                    email TEXT NOT NULL CHECK (
                        email = lower(btrim(email))
                        AND char_length(email) BETWEEN 3 AND 254
                    ),
                    password_hash TEXT NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL
                );
                CREATE UNIQUE INDEX users_email_ci_uq
                    ON {s}.users (lower(email));

                -- 2. categories (Domain table 2/9)
                CREATE TABLE {s}.categories (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.users(id) ON DELETE RESTRICT,
                    name TEXT NOT NULL CHECK (
                        name = btrim(name)
                        AND char_length(name) BETWEEN 1 AND 50
                        AND lower(name) <> 'uncategorized'
                    ),
                    version BIGINT NOT NULL DEFAULT 1 CHECK (version >= 1),
                    created_at TIMESTAMPTZ NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL,
                    UNIQUE (user_id, id)
                );
                CREATE UNIQUE INDEX categories_user_name_ci_uq
                    ON {s}.categories (user_id, lower(name));

                -- 3. tasks (Domain table 3/9)
                CREATE TABLE {s}.tasks (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.users(id) ON DELETE RESTRICT,
                    category_id UUID NULL,
                    title TEXT NOT NULL CHECK (
                        char_length(btrim(title)) BETWEEN 1 AND 200
                    ),
                    description TEXT NULL CHECK (
                        description IS NULL OR char_length(description) <= 2000
                    ),
                    priority TEXT NULL CHECK (
                        priority IS NULL OR priority IN ('low', 'medium', 'high')
                    ),
                    effort TEXT NULL CHECK (
                        effort IS NULL OR effort IN ('low', 'medium', 'high')
                    ),
                    status TEXT NOT NULL CHECK (status IN ('pending', 'completed')),
                    start_at TIMESTAMPTZ NULL,
                    due_at TIMESTAMPTZ NULL,
                    all_day_date DATE NULL,
                    completed_at TIMESTAMPTZ NULL,
                    detached_from_occurrence_id UUID NULL,
                    version BIGINT NOT NULL DEFAULT 1 CHECK (version >= 1),
                    reminder_semantic_generation BIGINT NOT NULL DEFAULT 1
                        CHECK (reminder_semantic_generation >= 1),
                    UNIQUE (user_id, id),
                    FOREIGN KEY (user_id, category_id)
                        REFERENCES {s}.categories (user_id, id)
                        ON DELETE RESTRICT,
                    CHECK (
                        (status = 'pending' AND completed_at IS NULL)
                        OR (status = 'completed' AND completed_at IS NOT NULL)
                    ),
                    CHECK (
                        (start_at IS NULL AND due_at IS NULL AND all_day_date IS NULL)
                        OR (
                            start_at IS NULL
                            AND due_at IS NULL
                            AND all_day_date IS NOT NULL
                        )
                        OR (
                            start_at IS NOT NULL
                            AND due_at IS NOT NULL
                            AND all_day_date IS NULL
                            AND due_at > start_at
                            AND due_at - start_at <= INTERVAL '23 hours 59 minutes'
                        )
                    )
                );
                CREATE INDEX tasks_user_category_idx
                    ON {s}.tasks (user_id, category_id);
                CREATE INDEX tasks_pending_due_idx
                    ON {s}.tasks (user_id, due_at)
                    WHERE status = 'pending' AND due_at IS NOT NULL;
                CREATE INDEX tasks_all_day_idx
                    ON {s}.tasks (user_id, all_day_date)
                    WHERE all_day_date IS NOT NULL;

                -- 4. recurring_series (Domain table 4/9)
                CREATE TABLE {s}.recurring_series (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.users(id) ON DELETE RESTRICT,
                    version BIGINT NOT NULL DEFAULT 1 CHECK (version >= 1),
                    reminder_semantic_generation BIGINT NOT NULL DEFAULT 1
                        CHECK (reminder_semantic_generation >= 1),
                    is_stopped BOOLEAN NOT NULL DEFAULT FALSE,
                    stopped_at TIMESTAMPTZ NULL,
                    UNIQUE (user_id, id),
                    CHECK (
                        (is_stopped = FALSE AND stopped_at IS NULL)
                        OR (is_stopped = TRUE AND stopped_at IS NOT NULL)
                    )
                );

                -- 5. recurrence_segments (Domain table 5/9)
                CREATE TABLE {s}.recurrence_segments (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    active_order INT NULL CHECK (
                        active_order IS NULL OR active_order >= 0
                    ),
                    title TEXT NOT NULL CHECK (
                        char_length(btrim(title)) BETWEEN 1 AND 200
                    ),
                    description TEXT NULL CHECK (
                        description IS NULL OR char_length(description) <= 2000
                    ),
                    category_id UUID NULL,
                    priority TEXT NULL CHECK (
                        priority IS NULL OR priority IN ('low', 'medium', 'high')
                    ),
                    effort TEXT NULL CHECK (
                        effort IS NULL OR effort IN ('low', 'medium', 'high')
                    ),
                    frequency TEXT NOT NULL CHECK (
                        frequency IN ('daily', 'weekly', 'monthly', 'yearly')
                    ),
                    interval_step INT NOT NULL CHECK (interval_step BETWEEN 1 AND 99),
                    anchor_date DATE NOT NULL,
                    first_occurrence_date DATE NOT NULL,
                    weekdays INT[] NULL,
                    end_type TEXT NOT NULL CHECK (
                        end_type IN ('never', 'date', 'count')
                    ),
                    end_date DATE NULL,
                    end_count INT NULL,
                    start_index INT NOT NULL CHECK (start_index >= 0),
                    end_index_exclusive INT NULL CHECK (
                        end_index_exclusive IS NULL
                        OR end_index_exclusive > start_index
                    ),
                    local_start_time TIME NULL CHECK (
                        local_start_time IS NULL
                        OR EXTRACT(SECOND FROM local_start_time) = 0
                    ),
                    duration_minutes INT NULL CHECK (
                        duration_minutes IS NULL
                        OR duration_minutes BETWEEN 1 AND 1439
                    ),
                    origin_timezone TEXT NULL,
                    UNIQUE (user_id, id),
                    UNIQUE (user_id, series_id, id),
                    FOREIGN KEY (user_id, series_id)
                        REFERENCES {s}.recurring_series (user_id, id)
                        ON DELETE RESTRICT,
                    FOREIGN KEY (user_id, category_id)
                        REFERENCES {s}.categories (user_id, id)
                        ON DELETE RESTRICT,
                    CHECK (first_occurrence_date >= anchor_date),
                    CHECK (
                        (
                            frequency = 'weekly'
                            AND {s}.is_canonical_iso_weekdays(weekdays)
                        )
                        OR (frequency <> 'weekly' AND weekdays IS NULL)
                    ),
                    CHECK (
                        (
                            end_type = 'never'
                            AND end_date IS NULL
                            AND end_count IS NULL
                        )
                        OR (
                            end_type = 'date'
                            AND end_date IS NOT NULL
                            AND end_count IS NULL
                            AND end_date >= first_occurrence_date
                        )
                        OR (
                            end_type = 'count'
                            AND end_date IS NULL
                            AND end_count IS NOT NULL
                            AND end_count BETWEEN 1 AND 999
                        )
                    ),
                    CHECK (
                        (
                            local_start_time IS NULL
                            AND duration_minutes IS NULL
                            AND origin_timezone IS NULL
                        )
                        OR (
                            local_start_time IS NOT NULL
                            AND duration_minutes IS NOT NULL
                            AND origin_timezone IS NOT NULL
                            AND char_length(btrim(origin_timezone)) > 0
                        )
                    )
                );
                CREATE UNIQUE INDEX segments_live_order_uq
                    ON {s}.recurrence_segments (series_id, active_order)
                    WHERE active_order IS NOT NULL;
                CREATE INDEX segments_user_category_idx
                    ON {s}.recurrence_segments (user_id, category_id);

                -- 6. recurrence_segment_sources (Domain table 6/9, #129 canonical)
                CREATE TABLE {s}.recurrence_segment_sources (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    target_segment_id UUID NOT NULL,
                    source_segment_id UUID NOT NULL,
                    source_order INT NOT NULL CHECK (source_order >= 0),
                    source_start_index INT NOT NULL CHECK (source_start_index >= 0),
                    source_end_index_exclusive INT NULL CHECK (
                        source_end_index_exclusive IS NULL
                        OR source_end_index_exclusive > source_start_index
                    ),
                    target_start_index INT NOT NULL DEFAULT 0 CHECK (
                        target_start_index >= 0
                    ),
                    target_end_index_exclusive INT NULL CHECK (
                        target_end_index_exclusive IS NULL
                        OR target_end_index_exclusive > target_start_index
                    ),
                    match_mode TEXT NOT NULL CHECK (
                        match_mode IN ('copy', 'date', 'explicit_anchor')
                    ),
                    CHECK (target_segment_id <> source_segment_id),
                    UNIQUE (target_segment_id, source_order),
                    FOREIGN KEY (user_id, series_id, target_segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, series_id, id)
                        ON DELETE RESTRICT,
                    FOREIGN KEY (user_id, series_id, source_segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, series_id, id)
                        ON DELETE RESTRICT
                );
                CREATE INDEX segment_sources_source_idx
                    ON {s}.recurrence_segment_sources (source_segment_id);

                -- 7. recurrence_exclusion_ranges (Domain table 7/9)
                CREATE TABLE {s}.recurrence_exclusion_ranges (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    source_segment_id UUID NOT NULL,
                    start_index INT NOT NULL CHECK (start_index >= 0),
                    end_index_exclusive INT NULL CHECK (
                        end_index_exclusive IS NULL
                        OR end_index_exclusive > start_index
                    ),
                    FOREIGN KEY (user_id, series_id, source_segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, series_id, id)
                        ON DELETE RESTRICT
                );
                CREATE INDEX exclusion_ranges_source_idx
                    ON {s}.recurrence_exclusion_ranges (source_segment_id, start_index);

                -- 8. occurrence_states (Domain 8/9; PD-02: no snapshot_category_id)
                CREATE TABLE {s}.occurrence_states (
                    occurrence_id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    origin_segment_id UUID NOT NULL,
                    original_slot_date DATE NOT NULL,
                    last_segment_id UUID NOT NULL,
                    last_slot_index INT NOT NULL CHECK (last_slot_index >= 0),
                    disposition TEXT NOT NULL CHECK (
                        disposition IN ('active', 'excluded', 'detached')
                    ),
                    status TEXT NULL CHECK (
                        status IS NULL OR status IN ('pending', 'completed')
                    ),
                    completed_at TIMESTAMPTZ NULL,
                    snapshot_start_at TIMESTAMPTZ NULL,
                    snapshot_due_at TIMESTAMPTZ NULL,
                    snapshot_all_day_date DATE NULL,
                    override_mask TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[] CHECK (
                        {s}.is_canonical_override_mask(override_mask)
                    ),
                    override_title TEXT NULL,
                    override_description TEXT NULL,
                    override_category_id UUID NULL,
                    override_priority TEXT NULL CHECK (
                        override_priority IS NULL
                        OR override_priority IN ('low', 'medium', 'high')
                    ),
                    override_effort TEXT NULL CHECK (
                        override_effort IS NULL
                        OR override_effort IN ('low', 'medium', 'high')
                    ),
                    override_start_at TIMESTAMPTZ NULL,
                    override_due_at TIMESTAMPTZ NULL,
                    override_all_day_date DATE NULL,
                    reminder_mode TEXT NULL CHECK (
                        reminder_mode IS NULL
                        OR reminder_mode IN ('inherit', 'off', 'custom')
                    ),
                    version BIGINT NOT NULL DEFAULT 1 CHECK (version >= 1),
                    UNIQUE (user_id, occurrence_id),
                    UNIQUE (origin_segment_id, original_slot_date),
                    UNIQUE (last_segment_id, last_slot_index),
                    FOREIGN KEY (user_id, series_id)
                        REFERENCES {s}.recurring_series (user_id, id)
                        ON DELETE RESTRICT,
                    FOREIGN KEY (user_id, series_id, origin_segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, series_id, id)
                        ON DELETE RESTRICT,
                    FOREIGN KEY (user_id, series_id, last_segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, series_id, id)
                        ON DELETE RESTRICT,
                    FOREIGN KEY (user_id, override_category_id)
                        REFERENCES {s}.categories (user_id, id)
                        ON DELETE RESTRICT,
                    -- Active vs tombstone invariant
                    CHECK (
                        (
                            disposition <> 'active'
                            AND status IS NULL
                            AND completed_at IS NULL
                            AND snapshot_start_at IS NULL
                            AND snapshot_due_at IS NULL
                            AND snapshot_all_day_date IS NULL
                            AND cardinality(override_mask) = 0
                            AND override_title IS NULL
                            AND override_description IS NULL
                            AND override_category_id IS NULL
                            AND override_priority IS NULL
                            AND override_effort IS NULL
                            AND override_start_at IS NULL
                            AND override_due_at IS NULL
                            AND override_all_day_date IS NULL
                            AND reminder_mode IS NULL
                        )
                        OR (
                            disposition = 'active'
                            AND status IS NOT NULL
                            AND reminder_mode IS NOT NULL
                        )
                    ),
                    -- Pending vs completed schedule snapshot invariant
                    CHECK (
                        disposition <> 'active'
                        OR (
                            status = 'pending'
                            AND completed_at IS NULL
                            AND snapshot_start_at IS NULL
                            AND snapshot_due_at IS NULL
                            AND snapshot_all_day_date IS NULL
                        )
                        OR (
                            status = 'completed'
                            AND completed_at IS NOT NULL
                            AND (
                                (
                                    snapshot_start_at IS NULL
                                    AND snapshot_due_at IS NULL
                                    AND snapshot_all_day_date IS NOT NULL
                                )
                                OR (
                                    snapshot_start_at IS NOT NULL
                                    AND snapshot_due_at IS NOT NULL
                                    AND snapshot_all_day_date IS NULL
                                    AND snapshot_due_at > snapshot_start_at
                                    AND snapshot_due_at - snapshot_start_at
                                        <= INTERVAL '23 hours 59 minutes'
                                )
                            )
                        )
                    ),
                    -- Mask-to-override-column alignment
                    CHECK (
                        ('title' = ANY(override_mask)
                            AND override_title IS NOT NULL
                            AND char_length(btrim(override_title)) BETWEEN 1 AND 200)
                        OR (NOT ('title' = ANY(override_mask))
                            AND override_title IS NULL)
                    ),
                    CHECK (
                        ('description' = ANY(override_mask)
                            AND (override_description IS NULL
                                OR char_length(override_description) <= 2000))
                        OR (NOT ('description' = ANY(override_mask))
                            AND override_description IS NULL)
                    ),
                    CHECK (
                        ('category' = ANY(override_mask))
                        OR (override_category_id IS NULL)
                    ),
                    CHECK (
                        ('priority' = ANY(override_mask))
                        OR (override_priority IS NULL)
                    ),
                    CHECK (
                        ('effort' = ANY(override_mask))
                        OR (override_effort IS NULL)
                    ),
                    CHECK (
                        (
                            'schedule' = ANY(override_mask)
                            AND (
                                (
                                    override_start_at IS NULL
                                    AND override_due_at IS NULL
                                    AND override_all_day_date IS NOT NULL
                                )
                                OR (
                                    override_start_at IS NOT NULL
                                    AND override_due_at IS NOT NULL
                                    AND override_all_day_date IS NULL
                                    AND override_due_at > override_start_at
                                    AND override_due_at - override_start_at
                                        <= INTERVAL '23 hours 59 minutes'
                                )
                            )
                        )
                        OR (
                            NOT ('schedule' = ANY(override_mask))
                            AND override_start_at IS NULL
                            AND override_due_at IS NULL
                            AND override_all_day_date IS NULL
                        )
                    )
                );
                CREATE INDEX occ_states_override_cat_idx
                    ON {s}.occurrence_states (user_id, override_category_id)
                    WHERE override_category_id IS NOT NULL;

                -- 9. reminders (Domain table 9/9 — full dual-XOR + same-owner FKs)
                CREATE TABLE {s}.reminders (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.users(id) ON DELETE RESTRICT,
                    task_id UUID NULL UNIQUE,
                    segment_id UUID NULL UNIQUE,
                    occurrence_id UUID NULL UNIQUE,
                    offset_minutes INT NULL,
                    local_reminder_time TIME NULL CHECK (
                        local_reminder_time IS NULL
                        OR EXTRACT(SECOND FROM local_reminder_time) = 0
                    ),
                    CHECK (num_nonnulls(task_id, segment_id, occurrence_id) = 1),
                    CHECK (
                        (
                            offset_minutes IS NOT NULL
                            AND local_reminder_time IS NULL
                            AND offset_minutes IN (0, 5, 15, 30, 60, 1440)
                        )
                        OR (
                            offset_minutes IS NULL
                            AND local_reminder_time IS NOT NULL
                        )
                    ),
                    FOREIGN KEY (user_id, task_id)
                        REFERENCES {s}.tasks (user_id, id)
                        ON DELETE CASCADE,
                    FOREIGN KEY (user_id, segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, id)
                        ON DELETE CASCADE,
                    FOREIGN KEY (user_id, occurrence_id)
                        REFERENCES {s}.occurrence_states (user_id, occurrence_id)
                        ON DELETE CASCADE
                );

                -- 10. account_security (Security table 1/6)
                CREATE TABLE {s}.account_security (
                    user_id UUID PRIMARY KEY
                        REFERENCES {s}.users(id) ON DELETE RESTRICT,
                    auth_epoch BIGINT NOT NULL DEFAULT 1 CHECK (auth_epoch >= 1),
                    created_at TIMESTAMPTZ NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL
                );

                -- 11. authenticated_sessions (Security table 2/6, FK -> django_session)
                CREATE TABLE {s}.authenticated_sessions (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL
                        REFERENCES {s}.users(id) ON DELETE RESTRICT,
                    session_key VARCHAR(40) NOT NULL UNIQUE
                        REFERENCES {s}.django_session(session_key) ON DELETE CASCADE,
                    issued_auth_epoch BIGINT NOT NULL CHECK (issued_auth_epoch >= 1),
                    issued_at TIMESTAMPTZ NOT NULL,
                    last_activity_at TIMESTAMPTZ NOT NULL,
                    absolute_expires_at TIMESTAMPTZ NOT NULL,
                    idle_expires_at TIMESTAMPTZ NOT NULL,
                    UNIQUE (user_id, id),
                    CHECK (last_activity_at >= issued_at),
                    CHECK (absolute_expires_at > issued_at),
                    CHECK (
                        idle_expires_at > issued_at
                        AND idle_expires_at <= absolute_expires_at
                    )
                );
                CREATE INDEX auth_sessions_user_idx
                    ON {s}.authenticated_sessions (user_id);

                -- 12. recovery_challenges (Security table 3/6)
                CREATE TABLE {s}.recovery_challenges (
                    id UUID PRIMARY KEY,
                    user_id UUID NULL REFERENCES {s}.users(id) ON DELETE RESTRICT,
                    target_digest BYTEA NOT NULL
                        CHECK (octet_length(target_digest) = 32),
                    issued_auth_epoch BIGINT NULL CHECK (
                        (user_id IS NULL AND issued_auth_epoch IS NULL)
                        OR (user_id IS NOT NULL AND issued_auth_epoch >= 1)
                    ),
                    code_digest BYTEA NOT NULL CHECK (octet_length(code_digest) = 32),
                    code_key_id VARCHAR(64) NOT NULL,
                    issued_at TIMESTAMPTZ NOT NULL,
                    expires_at TIMESTAMPTZ NOT NULL,
                    resend_after TIMESTAMPTZ NOT NULL,
                    invalid_attempts SMALLINT NOT NULL DEFAULT 0 CHECK (
                        invalid_attempts BETWEEN 0 AND 5
                    ),
                    state VARCHAR(16) NOT NULL CHECK (
                        state IN (
                            'active', 'verified', 'invalidated', 'expired', 'canceled'
                        )
                    ),
                    CHECK (expires_at > issued_at),
                    CHECK (resend_after > issued_at AND resend_after <= expires_at)
                );
                CREATE UNIQUE INDEX recovery_challenges_active_target_uq
                    ON {s}.recovery_challenges (target_digest)
                    WHERE state = 'active';

                -- 13. reset_grants (Security table 4/6)
                CREATE TABLE {s}.reset_grants (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.users(id) ON DELETE RESTRICT,
                    challenge_id UUID NOT NULL UNIQUE
                        REFERENCES {s}.recovery_challenges(id) ON DELETE CASCADE,
                    issued_auth_epoch BIGINT NOT NULL CHECK (issued_auth_epoch >= 1),
                    grant_digest BYTEA NOT NULL UNIQUE
                        CHECK (octet_length(grant_digest) = 32),
                    issued_at TIMESTAMPTZ NOT NULL,
                    expires_at TIMESTAMPTZ NOT NULL CHECK (expires_at > issued_at),
                    consumed_at TIMESTAMPTZ NULL,
                    revoked_at TIMESTAMPTZ NULL,
                    CHECK (NOT (consumed_at IS NOT NULL AND revoked_at IS NOT NULL))
                );

                -- 14. recovery_mail_outbox (Security table 5/6)
                CREATE TABLE {s}.recovery_mail_outbox (
                    id UUID PRIMARY KEY,
                    challenge_id UUID NOT NULL UNIQUE
                        REFERENCES {s}.recovery_challenges(id) ON DELETE CASCADE,
                    encrypted_payload BYTEA NULL,
                    key_id VARCHAR(64) NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL,
                    expires_at TIMESTAMPTZ NOT NULL CHECK (expires_at >= created_at),
                    state VARCHAR(16) NOT NULL CHECK (
                        state IN ('pending', 'claimed', 'sent', 'failed', 'canceled')
                    ),
                    attempts SMALLINT NOT NULL DEFAULT 0 CHECK (attempts >= 0),
                    next_attempt_at TIMESTAMPTZ NULL,
                    claim_until TIMESTAMPTZ NULL,
                    completed_at TIMESTAMPTZ NULL,
                    CHECK (
                        (
                            state IN ('pending', 'claimed')
                            AND encrypted_payload IS NOT NULL
                        )
                        OR (state IN ('sent', 'failed', 'canceled')
                            AND encrypted_payload IS NULL)
                    )
                );

                -- 15. auth_rate_buckets (Security table 6/6)
                CREATE TABLE {s}.auth_rate_buckets (
                    id UUID PRIMARY KEY,
                    user_id UUID NULL REFERENCES {s}.users(id) ON DELETE RESTRICT,
                    operation VARCHAR(40) NOT NULL CHECK (
                        operation IN (
                            'login', 'registration', 'recovery', 'change', 'delete'
                        )
                    ),
                    scope_kind VARCHAR(16) NOT NULL CHECK (
                        scope_kind IN (
                            'email_digest', 'ip_digest', 'account', 'grant', 'challenge'
                        )
                    ),
                    scope_digest BYTEA NOT NULL CHECK (octet_length(scope_digest) = 32),
                    window_start TIMESTAMPTZ NOT NULL,
                    window_end TIMESTAMPTZ NOT NULL CHECK (window_end > window_start),
                    count INT NOT NULL CHECK (count >= 0),
                    blocked_until TIMESTAMPTZ NULL,
                    UNIQUE (operation, scope_kind, scope_digest, window_start)
                );
                CREATE INDEX auth_rate_buckets_expiry_idx
                    ON {s}.auth_rate_buckets (window_end, blocked_until);

                -- 17. idempotency_ledger (16 is native django_session)
                CREATE TABLE {s}.idempotency_ledger (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES {s}.users(id) ON DELETE RESTRICT,
                    key_digest BYTEA NOT NULL CHECK (octet_length(key_digest) = 32),
                    request_fingerprint BYTEA NOT NULL
                        CHECK (octet_length(request_fingerprint) = 32),
                    status_code INT NOT NULL CHECK (status_code BETWEEN 200 AND 299),
                    response_body JSONB NOT NULL,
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


def list_schema_tables(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> tuple[str, ...]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = %s AND table_type = 'BASE TABLE'
            ORDER BY table_name ASC
            """,
            (validate_isolated_schema_name(schema_name),),
        )
        rows = tuple(str(r[0]) for r in cur.fetchall())
    conn.commit()
    return rows


def register_account(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    email: str,
    raw_password: str,
    now: datetime,
) -> None:
    """Atomically create `users` + `account_security` (epoch = 1)."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    norm_email = email.strip().lower()
    pw_hash = make_password(raw_password)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {s}.users (id, email, password_hash, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s)
                """
            ).format(s=s),
            (user_id, norm_email, pw_hash, now, now),
        )
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {s}.account_security (
                    user_id, auth_epoch, created_at, updated_at
                ) VALUES (%s, 1, %s, %s)
                """
            ).format(s=s),
            (user_id, now, now),
        )
    conn.commit()


def reserve_auth_rate_limit_rank0(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    operation: str,
    scope_kind: str,
    scope_key: str,
    limit: int,
    now: datetime,
    window: timedelta = timedelta(minutes=15),
    user_id: UUID | None = None,
) -> int:
    """Rank 0: reserve auth rate budget in a SEPARATE short committed tx."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    digest = _hmac_digest(_TEST_RATE_SECRET, f"{operation}:{scope_kind}:{scope_key}")
    epoch_secs = int(now.timestamp())
    w_secs = int(window.total_seconds())
    w_start = datetime.fromtimestamp((epoch_secs // w_secs) * w_secs, tz=timezone.utc)
    w_end = w_start + window

    with conn.cursor() as cur:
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
            (uuid4(), user_id, operation, scope_kind, digest, w_start, w_end),
        )
        cur.execute(
            sql.SQL(
                """
                SELECT id, count, blocked_until
                FROM {s}.auth_rate_buckets
                WHERE operation = %s
                  AND scope_kind = %s
                  AND scope_digest = %s
                  AND window_start = %s
                FOR UPDATE
                """
            ).format(s=s),
            (operation, scope_kind, digest, w_start),
        )
        row = cur.fetchone()
        assert row is not None
        bid, current_count, blocked_until = row[0], int(row[1]), row[2]
        if blocked_until is not None and now < blocked_until:
            conn.commit()
            raise RateLimitExceededError(
                operation=operation, blocked_until=blocked_until
            )
        new_count = current_count + 1
        if new_count > limit:
            block_end = min(now + window, w_end)
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.auth_rate_buckets
                    SET count = %s, blocked_until = %s
                    WHERE id = %s
                    """
                ).format(s=s),
                (new_count, block_end, bid),
            )
            conn.commit()
            raise RateLimitExceededError(operation=operation, blocked_until=block_end)
        cur.execute(
            sql.SQL("UPDATE {s}.auth_rate_buckets SET count = %s WHERE id = %s").format(
                s=s
            ),
            (new_count, bid),
        )
    conn.commit()
    return new_count


def issue_native_session_integrated(
    schema_name: str,
    *,
    user_id: UUID,
    raw_password: str,
    now: datetime,
) -> IntegratedSession:
    """Atomic single-tx Rank 1 -> native Django SessionStore -> Rank 2 issuance."""
    from django.contrib.sessions.backends.db import SessionStore

    validated = validate_isolated_schema_name(schema_name)
    _ensure_django_search_path(validated)

    with transaction.atomic():
        with connection.cursor() as dj_cur:
            dj_cur.execute(
                f"SELECT u.password_hash, s.auth_epoch "
                f'FROM "{validated}".users u '
                f'JOIN "{validated}".account_security s ON s.user_id = u.id '
                f"WHERE u.id = %s FOR UPDATE OF s",
                [str(user_id)],
            )
            row = dj_cur.fetchone()
            if row is None or not check_password(raw_password, row[0]):
                raise SessionAuthorizationError(
                    "Invalid credentials.", code="INVALID_CREDENTIALS"
                )
            epoch = int(row[1])

            idle_exp = now + IDLE_SESSION_TTL
            abs_exp = now + ABSOLUTE_SESSION_TTL
            store = SessionStore()
            store["paced_user_id"] = str(user_id)
            store["paced_auth_epoch"] = epoch
            store.set_expiry(idle_exp)
            store.create()
            skey = store.session_key
            assert skey is not None

            # Align native django_session.expire_date to injected `now`
            dj_cur.execute(
                f'UPDATE "{validated}".django_session '
                f"SET expire_date = %s WHERE session_key = %s",
                [idle_exp, skey],
            )
            mapping_id = uuid4()
            dj_cur.execute(
                f'INSERT INTO "{validated}".authenticated_sessions ('
                f"  id, user_id, session_key, issued_auth_epoch, issued_at,"
                f"  last_activity_at, absolute_expires_at, idle_expires_at"
                f") VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    str(mapping_id),
                    str(user_id),
                    skey,
                    epoch,
                    now,
                    now,
                    abs_exp,
                    idle_exp,
                ],
            )

    return IntegratedSession(
        mapping_id=mapping_id,
        user_id=user_id,
        session_key=skey,
        issued_auth_epoch=epoch,
        issued_at=now,
        idle_expires_at=idle_exp,
        absolute_expires_at=abs_exp,
    )


def _assert_no_rank0_lock_held(cur: psycopg.Cursor[Any], schema_name: str) -> None:
    """Verify Rank 0 (`auth_rate_buckets`) is NOT locked inside Ranks 1-6 tx."""
    cur.execute(
        """
        SELECT count(*)
        FROM pg_locks l
        JOIN pg_class c ON c.oid = l.relation
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE l.pid = pg_backend_pid()
          AND n.nspname = %s
          AND c.relname = 'auth_rate_buckets'
        """,
        (schema_name,),
    )
    row = cur.fetchone()
    assert row is not None and int(row[0]) == 0, (
        "Rank 0 lock on auth_rate_buckets MUST NOT be held into Ranks 1-6!"
    )


def _acquire_rank1_rank2_fences(
    cur: psycopg.Cursor[Any],
    schema_name: str,
    *,
    session_key: str,
    now: datetime,
    after_rank1_hook: Callable[[UUID, int], None] | None = None,
) -> tuple[UUID, UUID, int]:
    """Acquire Rank 1 (account_security) & Rank 2 (authenticated_sessions).

    Returns `(user_id, mapping_id, auth_epoch)` after verifying native
    `django_session` binding, active epoch, and 7d idle / 30d absolute expiry.
    """
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    _assert_no_rank0_lock_held(cur, schema_name)

    # First read owner_id without locking Rank 2 ahead of Rank 1!
    cur.execute(
        sql.SQL(
            "SELECT user_id FROM {s}.authenticated_sessions WHERE session_key = %s"
        ).format(s=s),
        (session_key,),
    )
    owner_row = cur.fetchone()
    if owner_row is None:
        raise SessionAuthorizationError("Unknown or revoked session mapping.")
    user_id: UUID = owner_row[0]

    # Rank 1: account_security FOR SHARE
    cur.execute(
        sql.SQL(
            "SELECT auth_epoch FROM {s}.account_security WHERE user_id = %s FOR SHARE"
        ).format(s=s),
        (user_id,),
    )
    sec_row = cur.fetchone()
    if sec_row is None:
        raise SessionAuthorizationError("Account no longer exists.")
    live_epoch = int(sec_row[0])
    if after_rank1_hook is not None:
        after_rank1_hook(user_id, live_epoch)

    # Rank 2: authenticated_sessions FOR SHARE + native django_session check
    cur.execute(
        sql.SQL(
            """
            SELECT a.id, a.issued_auth_epoch, a.idle_expires_at,
                   a.absolute_expires_at, d.expire_date
            FROM {s}.authenticated_sessions a
            JOIN {s}.django_session d ON d.session_key = a.session_key
            WHERE a.session_key = %s AND a.user_id = %s
            FOR SHARE OF a
            """
        ).format(s=s),
        (session_key, user_id),
    )
    s_row = cur.fetchone()
    if s_row is None:
        raise SessionAuthorizationError("Native Django session or mapping revoked.")
    mapping_id, issued_epoch, idle_exp, abs_exp, native_exp = s_row
    if int(issued_epoch) != live_epoch:
        raise SessionAuthorizationError("Session epoch revoked.")
    if now >= idle_exp or now >= abs_exp or now >= native_exp:
        raise SessionAuthorizationError("Session expired.")

    return user_id, mapping_id, live_epoch


def create_category_integrated(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    session_key: str,
    category_id: UUID,
    name: str,
    now: datetime,
) -> UUID:
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    try:
        with conn.cursor() as cur:
            user_id, _, _ = _acquire_rank1_rank2_fences(
                cur, schema_name, session_key=session_key, now=now
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.categories (
                        id, user_id, name, version, created_at, updated_at
                    ) VALUES (%s, %s, %s, 1, %s, %s)
                    """
                ).format(s=s),
                (category_id, user_id, name, now, now),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return category_id


def authenticated_create_task_with_reminder(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    session_key: str,
    idempotency_key: str,
    title: str,
    category_id: UUID | None,
    start_at: datetime | None,
    due_at: datetime | None,
    all_day_date: date | None,
    reminder_offset_minutes: int | None,
    reminder_local_time: time | None,
    now: datetime,
    task_id: UUID | None = None,
    after_rank3_hook: Callable[[], None] | None = None,
    after_rank1_hook: Callable[[UUID, int], None] | None = None,
    fail_before_commit: bool = False,
) -> IdempotentTaskResult:
    """Composed Rank 1->2->3 (Idempotency)->4 (Category)->5 (Task)->6 (Reminder)."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    key_digest = _validate_idempotency_key(idempotency_key)

    try:
        with conn.cursor() as cur:
            # Ranks 1 -> 2: Account & native Django session fences
            user_id, _, _ = _acquire_rank1_rank2_fences(
                cur,
                schema_name,
                session_key=session_key,
                now=now,
                after_rank1_hook=after_rank1_hook,
            )

            fp = _request_fingerprint(
                "create_task",
                user_id,
                {
                    "title": title,
                    "category_id": str(category_id) if category_id else None,
                    "start_at": start_at.isoformat() if start_at else None,
                    "due_at": due_at.isoformat() if due_at else None,
                    "all_day_date": all_day_date.isoformat() if all_day_date else None,
                    "reminder_offset": reminder_offset_minutes,
                    "reminder_local_time": (
                        reminder_local_time.isoformat() if reminder_local_time else None
                    ),
                },
            )

            # Rank 3: Idempotency reservation via INSERT ... ON CONFLICT DO NOTHING
            planned_task_id = task_id or uuid4()
            planned_rem_id = (
                uuid4()
                if (
                    reminder_offset_minutes is not None
                    or reminder_local_time is not None
                )
                else None
            )
            body = {
                "task_id": str(planned_task_id),
                "reminder_id": str(planned_rem_id) if planned_rem_id else None,
                "title": title,
            }
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.idempotency_ledger (
                        id, user_id, key_digest, request_fingerprint,
                        status_code, response_body, created_at, expires_at
                    ) VALUES (%s, %s, %s, %s, 201, %s::jsonb, %s, %s)
                    ON CONFLICT (user_id, key_digest) DO NOTHING
                    RETURNING id
                    """
                ).format(s=s),
                (
                    uuid4(),
                    user_id,
                    key_digest,
                    fp,
                    json.dumps(body),
                    now,
                    now + DEFAULT_IDEMPOTENCY_TTL,
                ),
            )
            inserted = cur.fetchone()
            if inserted is None:
                # Contender committed (or already existed) -> read & validate replay
                cur.execute(
                    sql.SQL(
                        """
                        SELECT request_fingerprint, status_code, response_body,
                               expires_at
                        FROM {s}.idempotency_ledger
                        WHERE user_id = %s AND key_digest = %s
                        """
                    ).format(s=s),
                    (user_id, key_digest),
                )
                existing = cur.fetchone()
                assert existing is not None
                stored_fp, status_code, stored_body, exp_at = existing
                if bytes(stored_fp) != fp:
                    raise IdempotencyKeyReusedError(
                        "Idempotency-Key reused with different request fingerprint."
                    )
                if now >= exp_at:
                    raise IdempotencyKeyExpiredError("Idempotency-Key expired.")
                conn.commit()
                return IdempotentTaskResult(
                    task_id=UUID(stored_body["task_id"]),
                    reminder_id=(
                        UUID(stored_body["reminder_id"])
                        if stored_body["reminder_id"]
                        else None
                    ),
                    replayed=True,
                    status_code=int(status_code),
                    body=dict(stored_body),
                )

            if after_rank3_hook is not None:
                after_rank3_hook()

            # Rank 4: Category FOR SHARE (if assigned)
            if category_id is not None:
                cur.execute(
                    sql.SQL(
                        "SELECT id FROM {s}.categories "
                        "WHERE user_id = %s AND id = %s FOR SHARE"
                    ).format(s=s),
                    (user_id, category_id),
                )
                if cur.fetchone() is None:
                    raise CategoryNotFoundError(f"Category {category_id} not found.")

            # Rank 5: Insert Task aggregate
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.tasks (
                        id, user_id, category_id, title, status,
                        start_at, due_at, all_day_date, version
                    ) VALUES (%s, %s, %s, %s, 'pending', %s, %s, %s, 1)
                    """
                ).format(s=s),
                (
                    planned_task_id,
                    user_id,
                    category_id,
                    title,
                    start_at,
                    due_at,
                    all_day_date,
                ),
            )

            # Rank 6: Dependent reminder row (full dual-XOR)
            if planned_rem_id is not None:
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {s}.reminders (
                            id, user_id, task_id, segment_id, occurrence_id,
                            offset_minutes, local_reminder_time
                        ) VALUES (%s, %s, %s, NULL, NULL, %s, %s)
                        """
                    ).format(s=s),
                    (
                        planned_rem_id,
                        user_id,
                        planned_task_id,
                        reminder_offset_minutes,
                        reminder_local_time,
                    ),
                )

            if fail_before_commit:
                raise InjectedIntegratedFailureError(
                    "Injected pre-commit failure after Rank 6 dependent writes."
                )

        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return IdempotentTaskResult(
        task_id=planned_task_id,
        reminder_id=planned_rem_id,
        replayed=False,
        status_code=201,
        body=body,
    )


def seed_series_with_completed_occurrence_and_reminder(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    series_id: UUID,
    segment_id: UUID,
    occurrence_id: UUID,
    category_id: UUID | None,
    anchor_date: date,
    completed_at: datetime,
    snapshot_start_at: datetime,
    snapshot_due_at: datetime,
) -> None:
    """Seed a weekly ISO-1..7 series, segment, completed occurrence & reminder."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.recurring_series (id, user_id, version) "
                "VALUES (%s, %s, 1)"
            ).format(s=s),
            (series_id, user_id),
        )
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {s}.recurrence_segments (
                    id, user_id, series_id, active_order, title, category_id,
                    frequency, interval_step, anchor_date, first_occurrence_date,
                    weekdays, end_type, end_date, end_count, start_index,
                    end_index_exclusive, local_start_time, duration_minutes,
                    origin_timezone
                ) VALUES (
                    %s, %s, %s, 0, 'Weekly Review', %s,
                    'weekly', 1, %s, %s,
                    ARRAY[1, 3, 5], 'count', NULL, 6, 0,
                    6, TIME '09:00', 60, 'UTC'
                )
                """
            ).format(s=s),
            (segment_id, user_id, series_id, category_id, anchor_date, anchor_date),
        )
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {s}.occurrence_states (
                    occurrence_id, user_id, series_id, origin_segment_id,
                    original_slot_date, last_segment_id, last_slot_index,
                    disposition, status, completed_at, snapshot_start_at,
                    snapshot_due_at, override_mask, override_category_id,
                    reminder_mode, version
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, 0,
                    'active', 'completed', %s, %s, %s,
                    ARRAY['category']::TEXT[], %s, 'custom', 1
                )
                """
            ).format(s=s),
            (
                occurrence_id,
                user_id,
                series_id,
                segment_id,
                anchor_date,
                segment_id,
                completed_at,
                snapshot_start_at,
                snapshot_due_at,
                category_id,
            ),
        )
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {s}.reminders (
                    id, user_id, task_id, segment_id, occurrence_id,
                    offset_minutes, local_reminder_time
                ) VALUES (%s, %s, NULL, NULL, %s, 15, NULL)
                """
            ).format(s=s),
            (uuid4(), user_id, occurrence_id),
        )
    conn.commit()


def authenticated_assign_occurrence_category(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    session_key: str,
    series_id: UUID,
    occurrence_id: UUID,
    category_id: UUID,
    expected_series_version: int,
    now: datetime,
    after_rank4_hook: Callable[[], None] | None = None,
) -> int:
    """Rank 1 -> 2 -> 4 (Category FOR SHARE) -> 5 (Series FOR UPDATE) -> 6 (State)."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    try:
        with conn.cursor() as cur:
            user_id, _, _ = _acquire_rank1_rank2_fences(
                cur, schema_name, session_key=session_key, now=now
            )
            # Rank 4: Category FOR SHARE
            cur.execute(
                sql.SQL(
                    "SELECT id FROM {s}.categories "
                    "WHERE user_id = %s AND id = %s FOR SHARE"
                ).format(s=s),
                (user_id, category_id),
            )
            if cur.fetchone() is None:
                raise CategoryNotFoundError(f"Category {category_id} deleted.")
            if after_rank4_hook is not None:
                after_rank4_hook()

            # Rank 5: recurring_series FOR UPDATE
            cur.execute(
                sql.SQL(
                    "SELECT version FROM {s}.recurring_series "
                    "WHERE user_id = %s AND id = %s FOR UPDATE"
                ).format(s=s),
                (user_id, series_id),
            )
            s_row = cur.fetchone()
            assert s_row is not None
            live_ver = int(s_row[0])
            if live_ver != expected_series_version:
                raise VersionConflictError(
                    expected=expected_series_version, actual=live_ver
                )

            # Rank 6: Update occurrence_states + bump series version
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.occurrence_states
                    SET override_category_id = %s,
                        override_mask = CASE
                            WHEN 'category' = ANY(override_mask) THEN override_mask
                            ELSE array_append(override_mask, 'category')
                        END,
                        version = version + 1
                    WHERE user_id = %s AND series_id = %s AND occurrence_id = %s
                    """
                ).format(s=s),
                (category_id, user_id, series_id, occurrence_id),
            )
            cur.execute(
                sql.SQL(
                    "UPDATE {s}.recurring_series SET version = version + 1 "
                    "WHERE user_id = %s AND id = %s RETURNING version"
                ).format(s=s),
                (user_id, series_id),
            )
            new_ver = int(cur.fetchone()[0])  # type: ignore[index]
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return new_ver


def authenticated_delete_category_pd02(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    session_key: str,
    category_id: UUID,
    now: datetime,
    after_rank4_hook: Callable[[], None] | None = None,
) -> CategoryDeletionOutcome:
    """Rank 1 -> 2 -> 4 (Category FOR UPDATE) -> 5 (Tasks, Series) -> 6 (Clear PD-02 A).

    Implements approved PD-02 Option A: clears category_id / override_category_id
    to NULL (Uncategorized) on all owned tasks, segments, and occurrence_states
    — INCLUDING completed tasks and completed occurrences — while preserving the
    explicit `'category'` flag in `override_mask`, then hard-deletes the category.
    """
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    try:
        with conn.cursor() as cur:
            user_id, _, _ = _acquire_rank1_rank2_fences(
                cur, schema_name, session_key=session_key, now=now
            )
            # Rank 4: Exclusive lock on category
            cur.execute(
                sql.SQL(
                    "SELECT id FROM {s}.categories "
                    "WHERE user_id = %s AND id = %s FOR UPDATE"
                ).format(s=s),
                (user_id, category_id),
            )
            if cur.fetchone() is None:
                raise CategoryNotFoundError(f"Category {category_id} not found.")
            if after_rank4_hook is not None:
                after_rank4_hook()

            # Rank 5a: Lock affected tasks sorted by UUID ASC
            cur.execute(
                sql.SQL(
                    """
                    SELECT id FROM {s}.tasks
                    WHERE user_id = %s AND category_id = %s
                    ORDER BY id ASC
                    FOR UPDATE
                    """
                ).format(s=s),
                (user_id, category_id),
            )
            task_ids = tuple(r[0] for r in cur.fetchall())

            # Rank 5b: Lock affected recurring_series sorted by UUID ASC
            cur.execute(
                sql.SQL(
                    """
                    SELECT id FROM {s}.recurring_series
                    WHERE user_id = %s AND id IN (
                        SELECT series_id FROM {s}.recurrence_segments
                        WHERE user_id = %s AND category_id = %s
                        UNION
                        SELECT series_id FROM {s}.occurrence_states
                        WHERE user_id = %s AND override_category_id = %s
                    )
                    ORDER BY id ASC
                    FOR UPDATE
                    """
                ).format(s=s),
                (user_id, user_id, category_id, user_id, category_id),
            )
            series_ids = tuple(r[0] for r in cur.fetchall())

            # Rank 6: Clear category links atomically (PD-02 Option A)
            if task_ids:
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.tasks
                        SET category_id = NULL, version = version + 1
                        WHERE user_id = %s AND id = ANY(%s)
                        """
                    ).format(s=s),
                    (user_id, list(task_ids)),
                )

            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.recurrence_segments
                    SET category_id = NULL
                    WHERE user_id = %s AND category_id = %s
                    RETURNING id
                    """
                ).format(s=s),
                (user_id, category_id),
            )
            cleared_segs = tuple(r[0] for r in cur.fetchall())

            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.occurrence_states
                    SET override_category_id = NULL, version = version + 1
                    WHERE user_id = %s AND override_category_id = %s
                    RETURNING occurrence_id
                    """
                ).format(s=s),
                (user_id, category_id),
            )
            cleared_occs = tuple(r[0] for r in cur.fetchall())

            if series_ids:
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.recurring_series
                        SET version = version + 1
                        WHERE user_id = %s AND id = ANY(%s)
                        """
                    ).format(s=s),
                    (user_id, list(series_ids)),
                )

            cur.execute(
                sql.SQL(
                    "DELETE FROM {s}.categories WHERE user_id = %s AND id = %s"
                ).format(s=s),
                (user_id, category_id),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return CategoryDeletionOutcome(
        category_id=category_id,
        cleared_task_ids=task_ids,
        cleared_segment_ids=cleared_segs,
        cleared_occurrence_ids=cleared_occs,
    )


def authenticated_stop_series_pd01(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    session_key: str,
    series_id: UUID,
    stop_after_index: int,
    now: datetime,
) -> int:
    """Stop repeating under PD-01 Option A: clip live slice & mark series stopped."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    try:
        with conn.cursor() as cur:
            user_id, _, _ = _acquire_rank1_rank2_fences(
                cur, schema_name, session_key=session_key, now=now
            )
            cur.execute(
                sql.SQL(
                    "SELECT version, is_stopped FROM {s}.recurring_series "
                    "WHERE user_id = %s AND id = %s FOR UPDATE"
                ).format(s=s),
                (user_id, series_id),
            )
            row = cur.fetchone()
            assert row is not None
            if bool(row[1]):
                raise SeriesStoppedError(series_id)

            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.recurrence_segments
                    SET end_index_exclusive = %s
                    WHERE user_id = %s AND series_id = %s
                      AND active_order IS NOT NULL
                    """
                ).format(s=s),
                (stop_after_index + 1, user_id, series_id),
            )
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.recurring_series
                    SET is_stopped = TRUE, stopped_at = %s, version = version + 1
                    WHERE user_id = %s AND id = %s
                    RETURNING version
                    """
                ).format(s=s),
                (now, user_id, series_id),
            )
            new_ver = int(cur.fetchone()[0])  # type: ignore[index]
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return new_ver


def authenticated_attempt_extend_series_pd01(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    session_key: str,
    series_id: UUID,
    new_end_count: int,
    now: datetime,
) -> int:
    """Enforce PD-01 Option A: extending/resuming a stopped series fails closed."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    try:
        with conn.cursor() as cur:
            user_id, _, _ = _acquire_rank1_rank2_fences(
                cur, schema_name, session_key=session_key, now=now
            )
            cur.execute(
                sql.SQL(
                    "SELECT version, is_stopped FROM {s}.recurring_series "
                    "WHERE user_id = %s AND id = %s FOR UPDATE"
                ).format(s=s),
                (user_id, series_id),
            )
            row = cur.fetchone()
            assert row is not None
            if bool(row[1]):
                raise SeriesStoppedError(series_id)

            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.recurrence_segments
                    SET end_count = %s, end_index_exclusive = %s
                    WHERE user_id = %s AND series_id = %s
                      AND active_order IS NOT NULL
                    """
                ).format(s=s),
                (new_end_count, new_end_count, user_id, series_id),
            )
            cur.execute(
                sql.SQL(
                    "UPDATE {s}.recurring_series SET version = version + 1 "
                    "WHERE user_id = %s AND id = %s RETURNING version"
                ).format(s=s),
                (user_id, series_id),
            )
            new_ver = int(cur.fetchone()[0])  # type: ignore[index]
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return new_ver


def revoke_all_sessions_integrated(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    new_raw_password: str,
    now: datetime,
) -> int:
    """Rank 1 (account_security FOR UPDATE) -> Rank 2 (sessions + native delete)."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    new_hash = make_password(new_raw_password)
    try:
        with conn.cursor() as cur:
            _assert_no_rank0_lock_held(cur, schema_name)
            cur.execute(
                sql.SQL(
                    "SELECT auth_epoch FROM {s}.account_security "
                    "WHERE user_id = %s FOR UPDATE"
                ).format(s=s),
                (user_id,),
            )
            row = cur.fetchone()
            assert row is not None
            next_epoch = int(row[0]) + 1

            cur.execute(
                sql.SQL(
                    """
                    SELECT session_key FROM {s}.authenticated_sessions
                    WHERE user_id = %s
                    ORDER BY id ASC
                    FOR UPDATE
                    """
                ).format(s=s),
                (user_id,),
            )
            skeys = [r[0] for r in cur.fetchall()]

            cur.execute(
                sql.SQL(
                    "UPDATE {s}.users SET password_hash = %s, updated_at = %s "
                    "WHERE id = %s"
                ).format(s=s),
                (new_hash, now, user_id),
            )
            cur.execute(
                sql.SQL(
                    "UPDATE {s}.account_security "
                    "SET auth_epoch = %s, updated_at = %s WHERE user_id = %s"
                ).format(s=s),
                (next_epoch, now, user_id),
            )
            if skeys:
                # Deleting native django_session cascades authenticated_sessions!
                cur.execute(
                    sql.SQL(
                        "DELETE FROM {s}.django_session WHERE session_key = ANY(%s)"
                    ).format(s=s),
                    (skeys,),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return next_epoch


def run_clearsessions_expired_purge(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    now: datetime,
) -> int:
    """Simulate Django's `clearsessions` deleting expired native `django_session`."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("DELETE FROM {s}.django_session WHERE expire_date < %s").format(
                s=s
            ),
            (now,),
        )
        deleted = cur.rowcount
    conn.commit()
    return int(deleted)


def destroy_account_integrated(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    user_email: str,
    fail_before_commit: bool = False,
    before_user_delete_hook: Callable[[psycopg.Cursor[Any], UUID], None] | None = None,
) -> None:
    """Rank 1 exclusive fence -> deterministic full deletion across all 17+ tables.

    Accepts `before_user_delete_hook(cur, user_id)` so PF-03 (#152) can purge
    `reminder_observations` and `reminder_delivery_claims` inside the exact
    same atomic account-destruction transaction!
    """
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    norm_email = user_email.strip().lower()
    target_digest = _hmac_digest(_TEST_TARGET_SECRET, norm_email)
    email_rate_digests = [
        _hmac_digest(_TEST_RATE_SECRET, f"{op}:email_digest:{norm_email}")
        for op in ("login", "registration", "recovery", "change", "delete")
    ]

    try:
        with conn.cursor() as cur:
            _assert_no_rank0_lock_held(cur, schema_name)
            # Rank 1: Exclusive account fence
            cur.execute(
                sql.SQL(
                    "SELECT auth_epoch FROM {s}.account_security "
                    "WHERE user_id = %s FOR UPDATE"
                ).format(s=s),
                (user_id,),
            )
            if cur.fetchone() is None:
                raise SessionAuthorizationError("Account already deleted.")

            # Rank 2: Lock & remove native django_session + authenticated_sessions
            cur.execute(
                sql.SQL(
                    "SELECT session_key FROM {s}.authenticated_sessions "
                    "WHERE user_id = %s ORDER BY id ASC FOR UPDATE"
                ).format(s=s),
                (user_id,),
            )
            skeys = [r[0] for r in cur.fetchall()]

            # Optional PF-03 technical tables hook (before deleting sessions/user!)
            if before_user_delete_hook is not None:
                before_user_delete_hook(cur, user_id)

            if skeys:
                cur.execute(
                    sql.SQL(
                        "DELETE FROM {s}.django_session WHERE session_key = ANY(%s)"
                    ).format(s=s),
                    (skeys,),
                )

            # Rank 3: Idempotency ledger
            cur.execute(
                sql.SQL("DELETE FROM {s}.idempotency_ledger WHERE user_id = %s").format(
                    s=s
                ),
                (user_id,),
            )

            # Ranks 6 -> 5 -> 4: Reminders, states, ranges, sources, segments,
            # series, tasks, categories
            for tbl in (
                "reminders",
                "occurrence_states",
                "recurrence_exclusion_ranges",
                "recurrence_segment_sources",
                "recurrence_segments",
                "recurring_series",
                "tasks",
                "categories",
            ):
                cur.execute(
                    sql.SQL("DELETE FROM {s}.{t} WHERE user_id = %s").format(
                        s=s, t=sql.Identifier(tbl)
                    ),
                    (user_id,),
                )

            # Recovery grants, outbox, challenges (cascade outbox/grants via challenge)
            cur.execute(
                sql.SQL("DELETE FROM {s}.reset_grants WHERE user_id = %s").format(s=s),
                (user_id,),
            )
            cur.execute(
                sql.SQL(
                    """
                    DELETE FROM {s}.recovery_challenges
                    WHERE user_id = %s OR target_digest = %s
                    """
                ).format(s=s),
                (user_id, target_digest),
            )

            # User-linked and email-target auth_rate_buckets (shared IP kept)
            cur.execute(
                sql.SQL(
                    """
                    DELETE FROM {s}.auth_rate_buckets
                    WHERE user_id = %s
                       OR (scope_kind = 'email_digest' AND scope_digest = ANY(%s))
                    """
                ).format(s=s),
                (user_id, email_rate_digests),
            )

            # Account security and user root last
            cur.execute(
                sql.SQL("DELETE FROM {s}.account_security WHERE user_id = %s").format(
                    s=s
                ),
                (user_id,),
            )
            cur.execute(
                sql.SQL("DELETE FROM {s}.users WHERE id = %s").format(s=s),
                (user_id,),
            )

            if fail_before_commit:
                raise InjectedIntegratedFailureError(
                    "Injected pre-commit failure during account destruction."
                )

        conn.commit()
    except Exception:
        conn.rollback()
        raise


def count_user_rows_across_schema(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    extra_user_tables: tuple[tuple[str, str], ...] = (),
) -> dict[str, int]:
    """Return exact row count per table belonging to `user_id` across the schema."""
    s = sql.Identifier(validate_isolated_schema_name(schema_name))
    direct_tables: list[tuple[str, str]] = [
        ("users", "id"),
        ("categories", "user_id"),
        ("tasks", "user_id"),
        ("recurring_series", "user_id"),
        ("recurrence_segments", "user_id"),
        ("recurrence_segment_sources", "user_id"),
        ("recurrence_exclusion_ranges", "user_id"),
        ("occurrence_states", "user_id"),
        ("reminders", "user_id"),
        ("account_security", "user_id"),
        ("authenticated_sessions", "user_id"),
        ("recovery_challenges", "user_id"),
        ("reset_grants", "user_id"),
        ("auth_rate_buckets", "user_id"),
        ("idempotency_ledger", "user_id"),
        *extra_user_tables,
    ]
    counts: dict[str, int] = {}
    with conn.cursor() as cur:
        for tbl, col in direct_tables:
            cur.execute(
                sql.SQL("SELECT count(*) FROM {s}.{t} WHERE {c} = %s").format(
                    s=s, t=sql.Identifier(tbl), c=sql.Identifier(col)
                ),
                (user_id,),
            )
            counts[tbl] = int(cur.fetchone()[0])  # type: ignore[index]

        # Outbox rows linked via user's challenges
        cur.execute(
            sql.SQL(
                """
                SELECT count(*) FROM {s}.recovery_mail_outbox o
                JOIN {s}.recovery_challenges c ON c.id = o.challenge_id
                WHERE c.user_id = %s
                """
            ).format(s=s),
            (user_id,),
        )
        counts["recovery_mail_outbox"] = int(cur.fetchone()[0])  # type: ignore[index]
    conn.commit()
    return counts
