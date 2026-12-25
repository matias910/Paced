"""PostgreSQL optimistic locking, lock ordering, and atomic rollback (V15).

Verification-only module using disposable isolated schemas via
`PostgresVerificationHarness`. Exercises real PostgreSQL concurrency across
independent connections without Django application models or production
migrations.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql


class OptimisticLockError(RuntimeError):
    """Base error for V15 PostgreSQL locking and rollback verification."""


class StaleVersionError(OptimisticLockError):
    """Raised when a mutation's expected version does not match current state."""

    def __init__(
        self,
        *,
        aggregate_kind: str,
        aggregate_id: UUID,
        expected_version: int,
        actual_version: int,
    ) -> None:
        self.aggregate_kind = aggregate_kind
        self.aggregate_id = aggregate_id
        self.expected_version = expected_version
        self.actual_version = actual_version
        super().__init__(
            f"Stale {aggregate_kind} version for {aggregate_id}: "
            f"expected {expected_version}, found {actual_version}."
        )


class OwnershipAuthorizationError(OptimisticLockError):
    """Raised when an actor attempts to mutate an aggregate they do not own."""


class AggregateNotFoundError(OptimisticLockError):
    """Raised when the target aggregate does not exist for the acting owner."""


class InjectedMutationFailureError(OptimisticLockError):
    """Raised intentionally at a configured stage to verify full rollback."""

    def __init__(self, stage: FailureInjectionStage) -> None:
        self.stage = stage
        super().__init__(f"Injected failure at stage {stage.value}.")


class FailureInjectionStage(StrEnum):
    """Deterministic pre-commit failure points for atomicity verification."""

    AFTER_LOCK = "after_lock"
    AFTER_SEGMENT_WRITE = "after_segment_write"
    AFTER_STATE_UPSERT = "after_state_upsert"
    AFTER_REMINDER_UPDATE = "after_reminder_update"
    AFTER_DETACHED_TASK_INSERT = "after_detached_task_insert"
    AFTER_VERSION_BUMP_BEFORE_COMMIT = "after_version_bump_before_commit"


@dataclass(frozen=True, slots=True)
class ExternalEffectEvent:
    """Represents a post-commit side effect (e.g., reminder/notification dispatch)."""

    effect_kind: str
    user_id: UUID
    aggregate_id: UUID
    new_version: int
    summary: str


@dataclass(frozen=True, slots=True)
class SeriesMutationRequest:
    """Multi-table recurring-series mutation protected by optimistic locking."""

    user_id: UUID
    series_id: UUID
    expected_version: int
    segment_id: UUID
    new_title: str
    new_category_id: UUID | None = None
    update_category: bool = False
    occurrence_id: UUID | None = None
    occurrence_status: str = "completed"
    reminder_id: UUID | None = None
    reminder_offset_minutes: int | None = None
    detached_task_id: UUID | None = None
    detached_task_title: str | None = None
    effect_summary: str = "series_mutated"


@dataclass(frozen=True, slots=True)
class SeriesMutationResult:
    """Committed outcome of a recurring-series mutation."""

    series_id: UUID
    previous_version: int
    new_version: int
    title: str
    category_id: UUID | None


@dataclass(frozen=True, slots=True)
class BatchSeriesMutationResult:
    """Committed outcome of a multi-series batch mutation with lock ordering."""

    locked_order: tuple[UUID, ...]
    updated_versions: dict[UUID, int]


@dataclass(frozen=True, slots=True)
class CategoryDeletionResult:
    """Committed outcome of deleting a category and clearing all references."""

    category_id: UUID
    locked_series_order: tuple[UUID, ...]
    locked_task_order: tuple[UUID, ...]
    updated_series_versions: dict[UUID, int]
    updated_task_versions: dict[UUID, int]


@dataclass(frozen=True, slots=True)
class DatabaseSnapshot:
    """Full deterministic snapshot of all verification tables for rollback checks."""

    categories: tuple[tuple[Any, ...], ...]
    recurring_series: tuple[tuple[Any, ...], ...]
    recurrence_segments: tuple[tuple[Any, ...], ...]
    occurrence_states: tuple[tuple[Any, ...], ...]
    reminders: tuple[tuple[Any, ...], ...]
    tasks: tuple[tuple[Any, ...], ...]


def create_locking_schema_objects(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> None:
    """Create disposable V15 tables with tenant-safe composite FKs and versions."""
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE {s}.categories (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    name TEXT NOT NULL CHECK (
                        char_length(btrim(name)) BETWEEN 1 AND 100
                    ),
                    version BIGINT NOT NULL CHECK (version >= 1),
                    UNIQUE (user_id, id)
                );

                CREATE TABLE {s}.recurring_series (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    version BIGINT NOT NULL CHECK (version >= 1),
                    UNIQUE (user_id, id)
                );

                CREATE TABLE {s}.recurrence_segments (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    title TEXT NOT NULL CHECK (
                        char_length(btrim(title)) BETWEEN 1 AND 200
                    ),
                    category_id UUID NULL,
                    UNIQUE (user_id, series_id, id),
                    FOREIGN KEY (user_id, series_id)
                        REFERENCES {s}.recurring_series (user_id, id)
                        ON DELETE CASCADE,
                    FOREIGN KEY (user_id, category_id)
                        REFERENCES {s}.categories (user_id, id)
                );

                CREATE TABLE {s}.occurrence_states (
                    occurrence_id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'completed')),
                    override_category_id UUID NULL,
                    FOREIGN KEY (user_id, series_id)
                        REFERENCES {s}.recurring_series (user_id, id)
                        ON DELETE CASCADE,
                    FOREIGN KEY (user_id, override_category_id)
                        REFERENCES {s}.categories (user_id, id)
                );

                CREATE TABLE {s}.reminders (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    series_id UUID NOT NULL,
                    offset_minutes INT NOT NULL CHECK (
                        offset_minutes BETWEEN 0 AND 43200
                    ),
                    FOREIGN KEY (user_id, series_id)
                        REFERENCES {s}.recurring_series (user_id, id)
                        ON DELETE CASCADE
                );

                CREATE TABLE {s}.tasks (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    category_id UUID NULL,
                    title TEXT NOT NULL CHECK (
                        char_length(btrim(title)) BETWEEN 1 AND 200
                    ),
                    version BIGINT NOT NULL CHECK (version >= 1),
                    UNIQUE (user_id, id),
                    FOREIGN KEY (user_id, category_id)
                        REFERENCES {s}.categories (user_id, id)
                );
                """
            ).format(s=s)
        )
    conn.commit()


def snapshot_database(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> DatabaseSnapshot:
    """Capture an ordered snapshot of every row in every V15 table."""
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT id, user_id, name, version FROM {s}.categories ORDER BY id ASC"
            ).format(s=s)
        )
        categories = tuple(cur.fetchall())

        cur.execute(
            sql.SQL(
                "SELECT id, user_id, version FROM {s}.recurring_series ORDER BY id ASC"
            ).format(s=s)
        )
        recurring_series = tuple(cur.fetchall())

        cur.execute(
            sql.SQL(
                "SELECT id, user_id, series_id, title, category_id "
                "FROM {s}.recurrence_segments ORDER BY id ASC"
            ).format(s=s)
        )
        recurrence_segments = tuple(cur.fetchall())

        cur.execute(
            sql.SQL(
                "SELECT occurrence_id, user_id, series_id, status, "
                "override_category_id "
                "FROM {s}.occurrence_states ORDER BY occurrence_id ASC"
            ).format(s=s)
        )
        occurrence_states = tuple(cur.fetchall())

        cur.execute(
            sql.SQL(
                "SELECT id, user_id, series_id, offset_minutes "
                "FROM {s}.reminders ORDER BY id ASC"
            ).format(s=s)
        )
        reminders = tuple(cur.fetchall())

        cur.execute(
            sql.SQL(
                "SELECT id, user_id, category_id, title, version "
                "FROM {s}.tasks ORDER BY id ASC"
            ).format(s=s)
        )
        tasks = tuple(cur.fetchall())
    conn.commit()
    return DatabaseSnapshot(
        categories=categories,
        recurring_series=recurring_series,
        recurrence_segments=recurrence_segments,
        occurrence_states=occurrence_states,
        reminders=reminders,
        tasks=tasks,
    )


def _maybe_inject_failure(
    fail_at: FailureInjectionStage | None,
    stage: FailureInjectionStage,
) -> None:
    if fail_at is stage:
        raise InjectedMutationFailureError(stage)


def mutate_series_optimistically(
    conn: psycopg.Connection[Any],
    schema_name: str,
    request: SeriesMutationRequest,
    *,
    fail_at: FailureInjectionStage | None = None,
    after_lock_hook: Callable[[int], None] | None = None,
    on_commit_effect: Callable[[ExternalEffectEvent], None] | None = None,
    enforce_app_category_ownership: bool = True,
) -> SeriesMutationResult:
    """Atomically mutate a recurring series with row-level lock & version check.

    Canonical lock hierarchy:
      1. Referenced category (if `update_category` and `new_category_id` set)
      2. Target `recurring_series` row (`SELECT ... FOR UPDATE`)

    Guarantees:
    - Under PostgreSQL READ COMMITTED, a concurrent transaction waiting on
      `FOR UPDATE` observes the newly committed version immediately upon wake
      and fails closed with `StaleVersionError`.
    - Cross-owner mutations fail closed with `OwnershipAuthorizationError`.
    - Any pre-commit failure (injected or database constraint) rolls back every
      table write and emits zero external effects.
    - `on_commit_effect` is invoked strictly AFTER `conn.commit()` returns.
    """
    s = sql.Identifier(schema_name)
    pending_effect: ExternalEffectEvent | None = None
    result: SeriesMutationResult | None = None

    try:
        with conn.cursor() as cur:
            # 1. Canonical lock hierarchy step 1: lock referenced category first
            #    (if provided) so category deletion and series updates never
            #    invert lock order.
            if (
                request.update_category
                and request.new_category_id is not None
                and enforce_app_category_ownership
            ):
                cur.execute(
                    sql.SQL(
                        "SELECT user_id FROM {s}.categories WHERE id = %s FOR SHARE"
                    ).format(s=s),
                    (request.new_category_id,),
                )
                cat_row = cur.fetchone()
                if cat_row is None:
                    raise AggregateNotFoundError(
                        f"Category {request.new_category_id} does not exist."
                    )
                if cat_row[0] != request.user_id:
                    raise OwnershipAuthorizationError(
                        "Cross-owner category reference is forbidden."
                    )

            # 2. Canonical lock hierarchy step 2: lock target series root.
            cur.execute(
                sql.SQL(
                    "SELECT user_id, version FROM {s}.recurring_series "
                    "WHERE id = %s FOR UPDATE"
                ).format(s=s),
                (request.series_id,),
            )
            series_row = cur.fetchone()
            if series_row is None:
                raise AggregateNotFoundError(
                    f"Series {request.series_id} does not exist."
                )
            owner_id, current_version = series_row[0], int(series_row[1])
            if owner_id != request.user_id:
                raise OwnershipAuthorizationError(
                    "Cross-owner recurring series mutation is forbidden."
                )

            if after_lock_hook is not None:
                after_lock_hook(current_version)

            _maybe_inject_failure(fail_at, FailureInjectionStage.AFTER_LOCK)

            if current_version != request.expected_version:
                raise StaleVersionError(
                    aggregate_kind="recurring_series",
                    aggregate_id=request.series_id,
                    expected_version=request.expected_version,
                    actual_version=current_version,
                )

            # 3. Update segment title (and optionally category)
            if request.update_category:
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.recurrence_segments
                        SET title = %s, category_id = %s
                        WHERE id = %s AND series_id = %s AND user_id = %s
                        RETURNING category_id
                        """
                    ).format(s=s),
                    (
                        request.new_title,
                        request.new_category_id,
                        request.segment_id,
                        request.series_id,
                        request.user_id,
                    ),
                )
            else:
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.recurrence_segments
                        SET title = %s
                        WHERE id = %s AND series_id = %s AND user_id = %s
                        RETURNING category_id
                        """
                    ).format(s=s),
                    (
                        request.new_title,
                        request.segment_id,
                        request.series_id,
                        request.user_id,
                    ),
                )
            seg_row = cur.fetchone()
            if seg_row is None:
                raise AggregateNotFoundError(
                    f"Segment {request.segment_id} not found for series."
                )
            final_category_id = seg_row[0]

            _maybe_inject_failure(fail_at, FailureInjectionStage.AFTER_SEGMENT_WRITE)

            # 4. Upsert occurrence state if requested
            if request.occurrence_id is not None:
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {s}.occurrence_states (
                            occurrence_id, user_id, series_id, status
                        ) VALUES (%s, %s, %s, %s)
                        ON CONFLICT (occurrence_id) DO UPDATE
                        SET status = EXCLUDED.status
                        WHERE {s}.occurrence_states.user_id = EXCLUDED.user_id
                          AND {s}.occurrence_states.series_id = EXCLUDED.series_id
                        """
                    ).format(s=s),
                    (
                        request.occurrence_id,
                        request.user_id,
                        request.series_id,
                        request.occurrence_status,
                    ),
                )

            _maybe_inject_failure(fail_at, FailureInjectionStage.AFTER_STATE_UPSERT)

            # 5. Update reminder offset if requested
            if (
                request.reminder_id is not None
                and request.reminder_offset_minutes is not None
            ):
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.reminders
                        SET offset_minutes = %s
                        WHERE id = %s AND series_id = %s AND user_id = %s
                        """
                    ).format(s=s),
                    (
                        request.reminder_offset_minutes,
                        request.reminder_id,
                        request.series_id,
                        request.user_id,
                    ),
                )
                if cur.rowcount != 1:
                    raise AggregateNotFoundError(
                        f"Reminder {request.reminder_id} not found for series."
                    )

            _maybe_inject_failure(fail_at, FailureInjectionStage.AFTER_REMINDER_UPDATE)

            # 6. Insert detached standalone task if requested
            if (
                request.detached_task_id is not None
                and request.detached_task_title is not None
            ):
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {s}.tasks (
                            id, user_id, category_id, title, version
                        ) VALUES (%s, %s, %s, %s, 1)
                        """
                    ).format(s=s),
                    (
                        request.detached_task_id,
                        request.user_id,
                        final_category_id,
                        request.detached_task_title,
                    ),
                )

            _maybe_inject_failure(
                fail_at, FailureInjectionStage.AFTER_DETACHED_TASK_INSERT
            )

            # 7. Defense-in-depth guarded version bump on aggregate root
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.recurring_series
                    SET version = version + 1
                    WHERE id = %s AND user_id = %s AND version = %s
                    RETURNING version
                    """
                ).format(s=s),
                (
                    request.series_id,
                    request.user_id,
                    request.expected_version,
                ),
            )
            ver_row = cur.fetchone()
            if ver_row is None:
                raise StaleVersionError(
                    aggregate_kind="recurring_series",
                    aggregate_id=request.series_id,
                    expected_version=request.expected_version,
                    actual_version=current_version,
                )
            new_version = int(ver_row[0])

            _maybe_inject_failure(
                fail_at,
                FailureInjectionStage.AFTER_VERSION_BUMP_BEFORE_COMMIT,
            )

        # Commit BEFORE emitting any external effect.
        conn.commit()
        result = SeriesMutationResult(
            series_id=request.series_id,
            previous_version=current_version,
            new_version=new_version,
            title=request.new_title,
            category_id=final_category_id,
        )
        pending_effect = ExternalEffectEvent(
            effect_kind="series_updated",
            user_id=request.user_id,
            aggregate_id=request.series_id,
            new_version=new_version,
            summary=request.effect_summary,
        )
    except Exception:
        conn.rollback()
        raise

    if on_commit_effect is not None and pending_effect is not None:
        on_commit_effect(pending_effect)

    assert result is not None
    return result


def batch_mutate_series_ordered(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    series_expected_versions: Sequence[tuple[UUID, int]],
    title_suffix: str,
    after_first_lock_hook: Callable[[UUID], None] | None = None,
    on_commit_effect: Callable[[ExternalEffectEvent], None] | None = None,
) -> BatchSeriesMutationResult:
    """Mutate multiple recurring series using strict ascending UUID lock order.

    Regardless of caller-supplied ordering, locks are acquired in canonical
    `ORDER BY id ASC` sequence to eliminate cyclic deadlocks between concurrent
    multi-aggregate operations.
    """
    if not series_expected_versions:
        raise ValueError("series_expected_versions must not be empty.")

    expected_by_id: dict[UUID, int] = {}
    for sid, expected_ver in series_expected_versions:
        if sid in expected_by_id:
            raise ValueError(f"Duplicate series_id in batch: {sid}")
        expected_by_id[sid] = expected_ver

    canonical_ids = tuple(sorted(expected_by_id.keys()))
    s = sql.Identifier(schema_name)
    updated_versions: dict[UUID, int] = {}
    effects: list[ExternalEffectEvent] = []

    try:
        with conn.cursor() as cur:
            # Lock each series strictly one by one in canonical ascending UUID
            # order so hooks can even observe deterministic lock progression.
            for idx, sid in enumerate(canonical_ids):
                cur.execute(
                    sql.SQL(
                        "SELECT user_id, version FROM {s}.recurring_series "
                        "WHERE id = %s FOR UPDATE"
                    ).format(s=s),
                    (sid,),
                )
                row = cur.fetchone()
                if row is None:
                    raise AggregateNotFoundError(f"Series {sid} does not exist.")
                if row[0] != user_id:
                    raise OwnershipAuthorizationError(
                        "Cross-owner batch series mutation is forbidden."
                    )
                current_version = int(row[1])
                if idx == 0 and after_first_lock_hook is not None:
                    after_first_lock_hook(sid)
                expected_ver = expected_by_id[sid]
                if current_version != expected_ver:
                    raise StaleVersionError(
                        aggregate_kind="recurring_series",
                        aggregate_id=sid,
                        expected_version=expected_ver,
                        actual_version=current_version,
                    )

            for sid in canonical_ids:
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.recurrence_segments
                        SET title = title || %s
                        WHERE series_id = %s AND user_id = %s
                        """
                    ).format(s=s),
                    (title_suffix, sid, user_id),
                )
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.recurring_series
                        SET version = version + 1
                        WHERE id = %s AND user_id = %s AND version = %s
                        RETURNING version
                        """
                    ).format(s=s),
                    (sid, user_id, expected_by_id[sid]),
                )
                ver_row = cur.fetchone()
                assert ver_row is not None
                new_ver = int(ver_row[0])
                updated_versions[sid] = new_ver
                effects.append(
                    ExternalEffectEvent(
                        effect_kind="series_batch_updated",
                        user_id=user_id,
                        aggregate_id=sid,
                        new_version=new_ver,
                        summary=f"batch:{title_suffix}",
                    )
                )

        conn.commit()
    except Exception:
        conn.rollback()
        raise

    if on_commit_effect is not None:
        for ev in effects:
            on_commit_effect(ev)

    return BatchSeriesMutationResult(
        locked_order=canonical_ids,
        updated_versions=updated_versions,
    )


def delete_category_and_clear_references(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    category_id: UUID,
    expected_category_version: int,
    after_category_lock_hook: Callable[[], None] | None = None,
    fail_before_commit: bool = False,
    on_commit_effect: Callable[[ExternalEffectEvent], None] | None = None,
) -> CategoryDeletionResult:
    """Delete a category across series, overrides, and tasks in canonical order.

    Canonical lock order (RA-25):
      1. `categories` row (`FOR UPDATE`)
      2. Referencing `recurring_series` rows (`ORDER BY id ASC FOR UPDATE`)
      3. Referencing `tasks` rows (`ORDER BY id ASC FOR UPDATE`)
    """
    s = sql.Identifier(schema_name)
    updated_series_versions: dict[UUID, int] = {}
    updated_task_versions: dict[UUID, int] = {}
    locked_series_ids: tuple[UUID, ...] = ()
    locked_task_ids: tuple[UUID, ...] = ()

    try:
        with conn.cursor() as cur:
            # Step 1: Lock target category first.
            cur.execute(
                sql.SQL(
                    "SELECT user_id, version FROM {s}.categories "
                    "WHERE id = %s FOR UPDATE"
                ).format(s=s),
                (category_id,),
            )
            cat_row = cur.fetchone()
            if cat_row is None:
                raise AggregateNotFoundError(f"Category {category_id} does not exist.")
            if cat_row[0] != user_id:
                raise OwnershipAuthorizationError(
                    "Cross-owner category deletion is forbidden."
                )
            current_cat_ver = int(cat_row[1])
            if after_category_lock_hook is not None:
                after_category_lock_hook()
            if current_cat_ver != expected_category_version:
                raise StaleVersionError(
                    aggregate_kind="category",
                    aggregate_id=category_id,
                    expected_version=expected_category_version,
                    actual_version=current_cat_ver,
                )

            # Step 2: Lock all referencing recurring_series in ascending id order.
            cur.execute(
                sql.SQL(
                    """
                    SELECT rs.id
                    FROM {s}.recurring_series rs
                    WHERE rs.user_id = %s
                      AND (
                          EXISTS (
                              SELECT 1 FROM {s}.recurrence_segments seg
                              WHERE seg.user_id = rs.user_id
                                AND seg.series_id = rs.id
                                AND seg.category_id = %s
                          )
                          OR EXISTS (
                              SELECT 1 FROM {s}.occurrence_states st
                              WHERE st.user_id = rs.user_id
                                AND st.series_id = rs.id
                                AND st.override_category_id = %s
                          )
                      )
                    ORDER BY rs.id ASC
                    FOR UPDATE
                    """
                ).format(s=s),
                (user_id, category_id, category_id),
            )
            locked_series_ids = tuple(row[0] for row in cur.fetchall())

            # Step 3: Lock all referencing tasks in ascending id order.
            cur.execute(
                sql.SQL(
                    """
                    SELECT id
                    FROM {s}.tasks
                    WHERE user_id = %s AND category_id = %s
                    ORDER BY id ASC
                    FOR UPDATE
                    """
                ).format(s=s),
                (user_id, category_id),
            )
            locked_task_ids = tuple(row[0] for row in cur.fetchall())

            # Clear references across segments, occurrence overrides, and tasks.
            if locked_series_ids:
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.recurrence_segments
                        SET category_id = NULL
                        WHERE user_id = %s AND category_id = %s
                        """
                    ).format(s=s),
                    (user_id, category_id),
                )
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.occurrence_states
                        SET override_category_id = NULL
                        WHERE user_id = %s AND override_category_id = %s
                        """
                    ).format(s=s),
                    (user_id, category_id),
                )
                for sid in locked_series_ids:
                    cur.execute(
                        sql.SQL(
                            """
                            UPDATE {s}.recurring_series
                            SET version = version + 1
                            WHERE id = %s AND user_id = %s
                            RETURNING version
                            """
                        ).format(s=s),
                        (sid, user_id),
                    )
                    v_row = cur.fetchone()
                    assert v_row is not None
                    updated_series_versions[sid] = int(v_row[0])

            if locked_task_ids:
                for tid in locked_task_ids:
                    cur.execute(
                        sql.SQL(
                            """
                            UPDATE {s}.tasks
                            SET category_id = NULL, version = version + 1
                            WHERE id = %s AND user_id = %s
                            RETURNING version
                            """
                        ).format(s=s),
                        (tid, user_id),
                    )
                    t_row = cur.fetchone()
                    assert t_row is not None
                    updated_task_versions[tid] = int(t_row[0])

            cur.execute(
                sql.SQL(
                    "DELETE FROM {s}.categories WHERE id = %s AND user_id = %s"
                ).format(s=s),
                (category_id, user_id),
            )

            if fail_before_commit:
                raise InjectedMutationFailureError(
                    FailureInjectionStage.AFTER_VERSION_BUMP_BEFORE_COMMIT
                )

        conn.commit()
    except Exception:
        conn.rollback()
        raise

    if on_commit_effect is not None:
        on_commit_effect(
            ExternalEffectEvent(
                effect_kind="category_deleted",
                user_id=user_id,
                aggregate_id=category_id,
                new_version=expected_category_version + 1,
                summary="category_deleted_and_references_cleared",
            )
        )

    return CategoryDeletionResult(
        category_id=category_id,
        locked_series_order=locked_series_ids,
        locked_task_order=locked_task_ids,
        updated_series_versions=updated_series_versions,
        updated_task_versions=updated_task_versions,
    )
