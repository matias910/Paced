"""PostgreSQL concurrent category lifecycle and lock ordering (V18).

Verification-only module using isolated ephemeral schemas via
`PostgresVerificationHarness`. Implements and verifies Paced's canonical
category-before-aggregate lock hierarchy (`docs/architecture/backend/
backend-transaction-strategy.md`, Section 2 Ranks 4-5):
  1. `categories` sorted by UUID ASC:
     - `FOR SHARE` when assigning/retaining a category on a task, recurrence
       segment, occurrence override, or detached occurrence.
     - `FOR UPDATE` (exclusive) when deleting a category.
  2. Affected `recurring_series` sorted by UUID ASC (`FOR UPDATE`).
  3. Affected `tasks` sorted by UUID ASC (`FOR UPDATE`).

Explicitly verifies inherited vs explicit-null category override semantics:
- Inherited (`'category'` absent from `override_mask`): tracks segment category.
- Explicit null (`'category'` in `override_mask`, `override_category_id IS NULL`):
  remains explicitly Uncategorized even when segment category changes.
- Explicit category override referencing a deleted category: cleared to
  `override_category_id = NULL` while KEEPING `'category'` in `override_mask`
  so the occurrence moves to Uncategorized rather than silently jumping to
  another segment category.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql


class CategoryLifecycleError(RuntimeError):
    """Base error for V18 category lifecycle and concurrency verification."""


class CategoryNotFoundError(CategoryLifecycleError):
    """Raised when a target category no longer exists."""


class CategoryOwnershipError(CategoryLifecycleError):
    """Raised when an actor attempts cross-owner category access/mutation."""


class CategoryStaleVersionError(CategoryLifecycleError):
    """Raised when an aggregate's expected version does not match current state."""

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


class CategoryFailureStage(StrEnum):
    """Deterministic pre-commit failure points for category deletion rollback."""

    AFTER_CATEGORY_LOCK = "after_category_lock"
    AFTER_SERIES_CLEAR = "after_series_clear"
    AFTER_TASK_CLEAR = "after_task_clear"
    AFTER_CATEGORY_DELETE_BEFORE_COMMIT = "after_category_delete_before_commit"


class InjectedCategoryFailureError(CategoryLifecycleError):
    """Raised intentionally at a configured failure stage to prove rollback."""

    def __init__(self, stage: CategoryFailureStage) -> None:
        self.stage = stage
        super().__init__(f"Injected category failure at {stage.value}.")


@dataclass(frozen=True, slots=True)
class CategoryDeletionOutcome:
    category_id: UUID
    locked_series_ids: tuple[UUID, ...]
    locked_task_ids: tuple[UUID, ...]
    updated_series_versions: dict[UUID, int]
    updated_task_versions: dict[UUID, int]


@dataclass(frozen=True, slots=True)
class CategoryWorkspaceSnapshot:
    categories: tuple[tuple[Any, ...], ...]
    recurring_series: tuple[tuple[Any, ...], ...]
    recurrence_segments: tuple[tuple[Any, ...], ...]
    occurrence_states: tuple[tuple[Any, ...], ...]
    tasks: tuple[tuple[Any, ...], ...]


def create_category_race_schema_objects(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> None:
    """Create disposable V18 tables with tenant-safe composite FKs."""
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE {s}.categories (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    name TEXT NOT NULL CHECK (
                        name = btrim(name)
                        AND char_length(name) BETWEEN 1 AND 50
                        AND lower(name) <> 'uncategorized'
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
                    segment_id UUID NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'completed')),
                    override_mask TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
                    override_category_id UUID NULL,
                    snapshot_category_id UUID NULL,
                    CHECK (
                        override_category_id IS NULL
                        OR 'category' = ANY(override_mask)
                    ),
                    CHECK (
                        (status = 'pending' AND snapshot_category_id IS NULL)
                        OR status = 'completed'
                    ),
                    FOREIGN KEY (user_id, series_id)
                        REFERENCES {s}.recurring_series (user_id, id)
                        ON DELETE CASCADE,
                    FOREIGN KEY (user_id, series_id, segment_id)
                        REFERENCES {s}.recurrence_segments (user_id, series_id, id)
                        ON DELETE CASCADE,
                    FOREIGN KEY (user_id, override_category_id)
                        REFERENCES {s}.categories (user_id, id),
                    FOREIGN KEY (user_id, snapshot_category_id)
                        REFERENCES {s}.categories (user_id, id)
                );

                CREATE TABLE {s}.tasks (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    category_id UUID NULL,
                    title TEXT NOT NULL CHECK (
                        char_length(btrim(title)) BETWEEN 1 AND 200
                    ),
                    detached_from_occurrence_id UUID NULL,
                    version BIGINT NOT NULL CHECK (version >= 1),
                    UNIQUE (user_id, id),
                    FOREIGN KEY (user_id, category_id)
                        REFERENCES {s}.categories (user_id, id)
                );
                """
            ).format(s=s)
        )
    conn.commit()


def snapshot_category_workspace(
    conn: psycopg.Connection[Any],
    schema_name: str,
) -> CategoryWorkspaceSnapshot:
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
                "SELECT occurrence_id, user_id, series_id, segment_id, status, "
                "override_mask, override_category_id, snapshot_category_id "
                "FROM {s}.occurrence_states ORDER BY occurrence_id ASC"
            ).format(s=s)
        )
        occurrence_states = tuple(
            (r[0], r[1], r[2], r[3], r[4], tuple(r[5]), r[6], r[7])
            for r in cur.fetchall()
        )

        cur.execute(
            sql.SQL(
                "SELECT id, user_id, category_id, title, "
                "detached_from_occurrence_id, version "
                "FROM {s}.tasks ORDER BY id ASC"
            ).format(s=s)
        )
        tasks = tuple(cur.fetchall())
    conn.commit()
    return CategoryWorkspaceSnapshot(
        categories=categories,
        recurring_series=recurring_series,
        recurrence_segments=recurrence_segments,
        occurrence_states=occurrence_states,
        tasks=tasks,
    )


def resolve_effective_occurrence_category(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    occurrence_id: UUID,
) -> tuple[UUID | None, bool]:
    """Return `(effective_category_id, is_explicit_override)` for an occurrence."""
    s = sql.Identifier(schema_name)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                SELECT st.status, st.override_mask, st.override_category_id,
                       st.snapshot_category_id, seg.category_id
                FROM {s}.occurrence_states st
                JOIN {s}.recurrence_segments seg
                  ON seg.id = st.segment_id
                 AND seg.user_id = st.user_id
                 AND seg.series_id = st.series_id
                WHERE st.occurrence_id = %s AND st.user_id = %s
                """
            ).format(s=s),
            (occurrence_id, user_id),
        )
        row = cur.fetchone()
    conn.commit()
    assert row is not None
    status, mask, override_cat, snapshot_cat, seg_cat = row
    if status == "completed":
        return snapshot_cat, False
    if "category" in mask:
        return override_cat, True
    return seg_cat, False


def _lock_categories_shared_ordered(
    cur: psycopg.Cursor[Any],
    schema_name: str,
    *,
    user_id: UUID,
    category_ids: list[UUID],
) -> None:
    """Rank 4 shared lock in strict ascending UUID order before aggregate locks."""
    s = sql.Identifier(schema_name)
    for cat_id in sorted(set(category_ids)):
        cur.execute(
            sql.SQL(
                "SELECT user_id FROM {s}.categories WHERE id = %s FOR SHARE"
            ).format(s=s),
            (cat_id,),
        )
        row = cur.fetchone()
        if row is None:
            raise CategoryNotFoundError(f"Category {cat_id} does not exist.")
        if row[0] != user_id:
            raise CategoryOwnershipError("Cross-owner category reference is forbidden.")


def assign_task_category(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    task_id: UUID,
    expected_task_version: int,
    new_category_id: UUID | None,
    after_category_lock_hook: Callable[[], None] | None = None,
    enforce_app_ownership: bool = True,
) -> int:
    """Assign/clear a task's category obeying category-before-task lock order."""
    s = sql.Identifier(schema_name)
    try:
        with conn.cursor() as cur:
            if new_category_id is not None and enforce_app_ownership:
                _lock_categories_shared_ordered(
                    cur, schema_name, user_id=user_id, category_ids=[new_category_id]
                )
            if after_category_lock_hook is not None:
                after_category_lock_hook()

            cur.execute(
                sql.SQL(
                    "SELECT user_id, version FROM {s}.tasks WHERE id = %s FOR UPDATE"
                ).format(s=s),
                (task_id,),
            )
            task_row = cur.fetchone()
            if task_row is None:
                raise CategoryNotFoundError(f"Task {task_id} not found.")
            if task_row[0] != user_id:
                raise CategoryOwnershipError("Cross-owner task mutation forbidden.")
            current_ver = int(task_row[1])
            if current_ver != expected_task_version:
                raise CategoryStaleVersionError(
                    aggregate_kind="task",
                    aggregate_id=task_id,
                    expected_version=expected_task_version,
                    actual_version=current_ver,
                )

            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.tasks
                    SET category_id = %s, version = version + 1
                    WHERE id = %s AND user_id = %s AND version = %s
                    RETURNING version
                    """
                ).format(s=s),
                (new_category_id, task_id, user_id, expected_task_version),
            )
            ver_row = cur.fetchone()
            assert ver_row is not None
            new_ver = int(ver_row[0])
        conn.commit()
        return new_ver
    except Exception:
        conn.rollback()
        raise


def update_recurrence_segment_category(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    series_id: UUID,
    segment_id: UUID,
    expected_series_version: int,
    new_category_id: UUID | None,
    after_category_lock_hook: Callable[[], None] | None = None,
) -> int:
    """Update a segment's default category obeying category-before-series order."""
    s = sql.Identifier(schema_name)
    try:
        with conn.cursor() as cur:
            if new_category_id is not None:
                _lock_categories_shared_ordered(
                    cur, schema_name, user_id=user_id, category_ids=[new_category_id]
                )
            if after_category_lock_hook is not None:
                after_category_lock_hook()

            cur.execute(
                sql.SQL(
                    "SELECT user_id, version FROM {s}.recurring_series "
                    "WHERE id = %s FOR UPDATE"
                ).format(s=s),
                (series_id,),
            )
            s_row = cur.fetchone()
            if s_row is None:
                raise CategoryNotFoundError(f"Series {series_id} not found.")
            if s_row[0] != user_id:
                raise CategoryOwnershipError("Cross-owner series edit forbidden.")
            current_ver = int(s_row[1])
            if current_ver != expected_series_version:
                raise CategoryStaleVersionError(
                    aggregate_kind="recurring_series",
                    aggregate_id=series_id,
                    expected_version=expected_series_version,
                    actual_version=current_ver,
                )

            cur.execute(
                sql.SQL(
                    """
                    UPDATE {s}.recurrence_segments
                    SET category_id = %s
                    WHERE id = %s AND series_id = %s AND user_id = %s
                    """
                ).format(s=s),
                (new_category_id, segment_id, series_id, user_id),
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
                (series_id, user_id, expected_series_version),
            )
            ver_row = cur.fetchone()
            assert ver_row is not None
            new_ver = int(ver_row[0])
        conn.commit()
        return new_ver
    except Exception:
        conn.rollback()
        raise


def detach_occurrence_carrying_category(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    series_id: UUID,
    occurrence_id: UUID,
    expected_series_version: int,
    detached_task_id: UUID,
    detached_title: str,
    carried_category_id: UUID | None,
    after_category_lock_hook: Callable[[], None] | None = None,
) -> int:
    """Detach an occurrence into a standalone task carrying a category.

    Acquires `FOR SHARE` on `carried_category_id` BEFORE locking `recurring_series`
    so concurrent category deletion either waits until the detached task commits
    (and then clears its reference too) or deletes the category first (causing
    detachment to fail cleanly with `CategoryNotFoundError`).
    """
    s = sql.Identifier(schema_name)
    try:
        with conn.cursor() as cur:
            if carried_category_id is not None:
                _lock_categories_shared_ordered(
                    cur,
                    schema_name,
                    user_id=user_id,
                    category_ids=[carried_category_id],
                )
            if after_category_lock_hook is not None:
                after_category_lock_hook()

            cur.execute(
                sql.SQL(
                    "SELECT user_id, version FROM {s}.recurring_series "
                    "WHERE id = %s FOR UPDATE"
                ).format(s=s),
                (series_id,),
            )
            s_row = cur.fetchone()
            if s_row is None:
                raise CategoryNotFoundError(f"Series {series_id} not found.")
            if s_row[0] != user_id:
                raise CategoryOwnershipError("Cross-owner detach forbidden.")
            current_ver = int(s_row[1])
            if current_ver != expected_series_version:
                raise CategoryStaleVersionError(
                    aggregate_kind="recurring_series",
                    aggregate_id=series_id,
                    expected_version=expected_series_version,
                    actual_version=current_ver,
                )

            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.tasks (
                        id, user_id, category_id, title,
                        detached_from_occurrence_id, version
                    ) VALUES (%s, %s, %s, %s, %s, 1)
                    """
                ).format(s=s),
                (
                    detached_task_id,
                    user_id,
                    carried_category_id,
                    detached_title,
                    occurrence_id,
                ),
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
                (series_id, user_id, expected_series_version),
            )
            ver_row = cur.fetchone()
            assert ver_row is not None
            new_ver = int(ver_row[0])
        conn.commit()
        return new_ver
    except Exception:
        conn.rollback()
        raise


def delete_category_atomically(
    conn: psycopg.Connection[Any],
    schema_name: str,
    *,
    user_id: UUID,
    category_id: UUID,
    expected_category_version: int,
    after_category_lock_hook: Callable[[], None] | None = None,
    fail_at: CategoryFailureStage | None = None,
) -> CategoryDeletionOutcome:
    """Atomically delete a category, clear every owned reference (segments,
    explicit overrides preserving explicit-null mask, completed snapshots,
    and standalone/detached tasks), and bump each affected surviving aggregate
    version strictly ONCE in canonical lock order.
    """
    s = sql.Identifier(schema_name)
    updated_series_versions: dict[UUID, int] = {}
    updated_task_versions: dict[UUID, int] = {}

    try:
        with conn.cursor() as cur:
            # Rank 4: Exclusive lock on target category FIRST.
            cur.execute(
                sql.SQL(
                    "SELECT user_id, version FROM {s}.categories "
                    "WHERE id = %s FOR UPDATE"
                ).format(s=s),
                (category_id,),
            )
            cat_row = cur.fetchone()
            if cat_row is None:
                raise CategoryNotFoundError(f"Category {category_id} not found.")
            if cat_row[0] != user_id:
                raise CategoryOwnershipError("Cross-owner category delete forbidden.")
            current_cat_ver = int(cat_row[1])
            if after_category_lock_hook is not None:
                after_category_lock_hook()
            if fail_at is CategoryFailureStage.AFTER_CATEGORY_LOCK:
                raise InjectedCategoryFailureError(fail_at)
            if current_cat_ver != expected_category_version:
                raise CategoryStaleVersionError(
                    aggregate_kind="category",
                    aggregate_id=category_id,
                    expected_version=expected_category_version,
                    actual_version=current_cat_ver,
                )

            # Rank 5a: Lock ALL affected recurring_series in ascending UUID order.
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
                                AND (
                                    st.override_category_id = %s
                                    OR st.snapshot_category_id = %s
                                )
                          )
                      )
                    ORDER BY rs.id ASC
                    FOR UPDATE
                    """
                ).format(s=s),
                (user_id, category_id, category_id, category_id),
            )
            locked_series = tuple(r[0] for r in cur.fetchall())

            # Rank 5b: Lock ALL affected tasks in ascending UUID order.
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
            locked_tasks = tuple(r[0] for r in cur.fetchall())

            # Clear segment defaults, explicit category overrides (KEEPING
            # 'category' in override_mask so explicit Uncategorized is preserved!),
            # and completed snapshots; bump each affected series version ONCE!
            if locked_series:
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
                cur.execute(
                    sql.SQL(
                        """
                        UPDATE {s}.occurrence_states
                        SET snapshot_category_id = NULL
                        WHERE user_id = %s AND snapshot_category_id = %s
                        """
                    ).format(s=s),
                    (user_id, category_id),
                )
                for sid in locked_series:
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

            if fail_at is CategoryFailureStage.AFTER_SERIES_CLEAR:
                raise InjectedCategoryFailureError(fail_at)

            # Clear task references and bump each affected task version ONCE!
            for tid in locked_tasks:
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

            if fail_at is CategoryFailureStage.AFTER_TASK_CLEAR:
                raise InjectedCategoryFailureError(fail_at)

            cur.execute(
                sql.SQL(
                    "DELETE FROM {s}.categories WHERE id = %s AND user_id = %s"
                ).format(s=s),
                (category_id, user_id),
            )

            if fail_at is CategoryFailureStage.AFTER_CATEGORY_DELETE_BEFORE_COMMIT:
                raise InjectedCategoryFailureError(fail_at)

        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return CategoryDeletionOutcome(
        category_id=category_id,
        locked_series_ids=locked_series,
        locked_task_ids=locked_tasks,
        updated_series_versions=updated_series_versions,
        updated_task_versions=updated_task_versions,
    )
