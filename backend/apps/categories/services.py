"""Category domain validation, owner-scoped listing, and idempotent creation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from django.db import IntegrityError, connection, transaction
from django.db.models import F
from django.db.models.functions import Lower
from django.utils import timezone

from apps.accounts.sessions import AuthorizedSession, authorized_session
from apps.categories.models import Category
from apps.core.idempotency import (
    IdempotentExecutionOutcome,
    IdempotentMutationResult,
    execute_idempotent_mutation,
)

CATEGORY_NAME_MIN_LENGTH = 1
CATEGORY_NAME_MAX_LENGTH = 50
RESERVED_CATEGORY_NAME = "uncategorized"


class CategoryError(Exception):
    """Base domain error for category operations."""


class CategoryValidationError(CategoryError):
    """Raised when a category name violates normalization or uniqueness rules."""

    def __init__(self, field: str, message: str) -> None:
        self.field = field
        self.message = message
        super().__init__(message)


class DuplicateCategoryNameError(CategoryValidationError):
    """Raised when an owner already has a case-insensitively matching category."""

    def __init__(
        self, message: str = "A category with this name already exists."
    ) -> None:
        super().__init__("name", message)


class CategoryNotFoundError(CategoryError):
    """Raised when a category does not exist or belongs to another owner."""


class CategoryVersionConflictError(CategoryError):
    """Raised when X-Expected-Version does not match the locked category version."""

    def __init__(self, *, current_version: int) -> None:
        self.current_version = current_version
        super().__init__(f"Category version conflict (current={current_version}).")


@dataclass(frozen=True, slots=True)
class CategoryRecord:
    """Serialized/domain representation of an owned category."""

    id: UUID
    name: str
    version: int

    def to_wire(self) -> dict[str, str]:
        return {
            "id": str(self.id),
            "name": self.name,
            "version": str(self.version),
        }


def normalize_category_name(raw_name: Any) -> str:
    """Validate and trim a category name according to frozen V1 rules."""
    if not isinstance(raw_name, str):
        raise CategoryValidationError("name", "Category name must be a string.")
    if "\x00" in raw_name:
        raise CategoryValidationError(
            "name", "Category name contains invalid characters."
        )
    trimmed = raw_name.strip()
    if len(trimmed) < CATEGORY_NAME_MIN_LENGTH:
        raise CategoryValidationError("name", "Category name cannot be blank.")
    if len(trimmed) > CATEGORY_NAME_MAX_LENGTH:
        raise CategoryValidationError(
            "name",
            f"Category name must be at most {CATEGORY_NAME_MAX_LENGTH} characters.",
        )
    if trimmed.lower() == RESERVED_CATEGORY_NAME:
        raise CategoryValidationError(
            "name", '"Uncategorized" is a reserved name and cannot be used.'
        )
    return trimmed


def list_owned_categories(
    *,
    session_key: str,
    now_fn: Callable[[], datetime] = timezone.now,
) -> list[CategoryRecord]:
    """Return all categories owned by the authenticated session in deterministic order.

    Holds Rank 1 + Rank 2 shared authorization locks through the read snapshot.
    Ordering: case-insensitive name ASC, exact name ASC, UUID ASC.
    """
    with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
        rows = (
            Category.objects.filter(user_id=auth_ctx.user_id)
            .only("id", "name", "version")
            .order_by(Lower("name").asc(), F("name").asc(), F("id").asc())
        )
        return [
            CategoryRecord(id=row.id, name=row.name, version=row.version)
            for row in rows
        ]


def create_owned_category(
    *,
    session_key: str,
    idempotency_key: str,
    name: str,
    now_fn: Callable[[], datetime] = timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> IdempotentExecutionOutcome:
    """Create an owner-scoped category atomically with Rank 3 idempotency."""
    normalized_name = normalize_category_name(name)

    def _mutate(auth_ctx: AuthorizedSession) -> IdempotentMutationResult:
        try:
            category = Category.objects.create(
                user_id=auth_ctx.user_id,
                name=normalized_name,
                version=1,
            )
        except IntegrityError as exc:
            err_text = str(exc).lower()
            if "categories_user_name_ci_uq" in err_text or "unique" in err_text:
                raise DuplicateCategoryNameError() from exc
            raise

        record = CategoryRecord(
            id=category.id,
            name=category.name,
            version=category.version,
        )
        return IdempotentMutationResult(
            status_code=201,
            body=record.to_wire(),
        )

    return execute_idempotent_mutation(
        session_key=session_key,
        idempotency_key=idempotency_key,
        operation="POST",
        normalized_path="/api/v1/categories/",
        payload={"name": normalized_name},
        mutate_fn=_mutate,
        now_fn=now_fn,
        before_commit_hook=before_commit_hook,
    )


def rename_owned_category(
    *,
    session_key: str,
    category_id: UUID,
    expected_version: int,
    name: str,
    now_fn: Callable[[], datetime] = timezone.now,
) -> CategoryRecord:
    """Atomically rename an owned category under Rank 4 row lock with version check.

    Lock order: Rank 1 (account_security FOR SHARE) -> Rank 2 (session FOR SHARE)
    -> Rank 4 (categories FOR UPDATE).
    """
    normalized_name = normalize_category_name(name)

    with transaction.atomic():
        with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
            with connection.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, name, version
                    FROM categories
                    WHERE id = %s AND user_id = %s
                    FOR UPDATE
                    """,
                    (category_id, auth_ctx.user_id),
                )
                row = cur.fetchone()
                if row is None:
                    raise CategoryNotFoundError("Category not found.")

                _, _, current_version = row
                if int(current_version) != expected_version:
                    raise CategoryVersionConflictError(
                        current_version=int(current_version)
                    )

                new_version = int(current_version) + 1
                now = now_fn()
                try:
                    cur.execute(
                        """
                        UPDATE categories
                        SET name = %s, version = %s, updated_at = %s
                        WHERE id = %s AND user_id = %s
                        """,
                        (
                            normalized_name,
                            new_version,
                            now,
                            category_id,
                            auth_ctx.user_id,
                        ),
                    )
                except IntegrityError as exc:
                    err_text = str(exc).lower()
                    if "categories_user_name_ci_uq" in err_text or "unique" in err_text:
                        raise DuplicateCategoryNameError() from exc
                    raise

            return CategoryRecord(
                id=category_id,
                name=normalized_name,
                version=new_version,
            )


def delete_owned_category(
    *,
    session_key: str,
    category_id: UUID,
    expected_version: int,
    idempotency_key: str,
    now_fn: Callable[[], datetime] = timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> IdempotentExecutionOutcome:
    """Atomically delete an owned category and detach standalone tasks.

    Lock order:
      Rank 1 (account_security FOR SHARE) -> Rank 2 (sessions FOR SHARE)
      -> Rank 3 (idempotency_keys) -> Rank 4 (categories FOR UPDATE)
      -> Rank 5 (affected tasks ORDER BY id ASC FOR UPDATE).

    Detaches all referencing standalone tasks (both pending and completed) by
    setting `category_id = NULL` and incrementing `version = version + 1` on
    affected rows only. Unaffected tasks remain untouched.

    Recurrence follow-up (deferred to Phase 06.4 R10/R11):
      Atomically clear `recurrence_segments` and `occurrence_states` category
      references per approved PD-02 Option A before deletion.
    """

    def _mutate(auth_ctx: AuthorizedSession) -> IdempotentMutationResult:
        now = now_fn()
        with connection.cursor() as cur:
            # Rank 4: lock target category row exclusively.
            cur.execute(
                """
                SELECT id, version
                FROM categories
                WHERE id = %s AND user_id = %s
                FOR UPDATE
                """,
                (category_id, auth_ctx.user_id),
            )
            row = cur.fetchone()
            if row is None:
                raise CategoryNotFoundError("Category not found.")

            _, current_version = row
            if int(current_version) != expected_version:
                raise CategoryVersionConflictError(current_version=int(current_version))

            # Rank 5: lock referencing standalone tasks in deterministic UUID order
            # to prevent deadlocks with concurrent task edits/assignments.
            cur.execute(
                """
                SELECT id
                FROM tasks
                WHERE user_id = %s AND category_id = %s
                ORDER BY id ASC
                FOR UPDATE
                """,
                (auth_ctx.user_id, category_id),
            )
            affected_task_ids = [r[0] for r in cur.fetchall()]

            if affected_task_ids:
                cur.execute(
                    """
                    UPDATE tasks
                    SET category_id = NULL, version = version + 1, updated_at = %s
                    WHERE user_id = %s AND id = ANY(%s)
                    """,
                    (now, auth_ctx.user_id, affected_task_ids),
                )

            # Rank 5b (PD-02 Option A): lock affected recurring_series in deterministic
            # UUID order, clear segment defaults and occurrence explicit overrides
            # (preserving completed snapshots and explicit-null mask semantics), and
            # bump series.version so stale plans/cursors fail closed.
            cur.execute(
                """
                SELECT DISTINCT series_id
                FROM (
                    SELECT series_id
                    FROM recurrence_segments
                    WHERE user_id = %s AND category_id = %s
                    UNION
                    SELECT series_id
                    FROM occurrence_states
                    WHERE user_id = %s AND override_category_id = %s
                ) affected
                ORDER BY series_id ASC
                """,
                (auth_ctx.user_id, category_id, auth_ctx.user_id, category_id),
            )
            affected_series_ids = [r[0] for r in cur.fetchall()]

            if affected_series_ids:
                cur.execute(
                    """
                    SELECT id
                    FROM recurring_series
                    WHERE user_id = %s AND id = ANY(%s)
                    ORDER BY id ASC
                    FOR UPDATE
                    """,
                    (auth_ctx.user_id, affected_series_ids),
                )
                cur.execute(
                    """
                    UPDATE recurrence_segments
                    SET category_id = NULL, updated_at = %s
                    WHERE user_id = %s AND category_id = %s
                    """,
                    (now, auth_ctx.user_id, category_id),
                )
                cur.execute(
                    """
                    UPDATE occurrence_states
                    SET override_category_id = NULL, updated_at = %s
                    WHERE user_id = %s AND override_category_id = %s
                    """,
                    (now, auth_ctx.user_id, category_id),
                )
                cur.execute(
                    """
                    UPDATE recurring_series
                    SET version = version + 1, updated_at = %s
                    WHERE user_id = %s AND id = ANY(%s)
                    """,
                    (now, auth_ctx.user_id, affected_series_ids),
                )

            cur.execute(
                "DELETE FROM categories WHERE id = %s AND user_id = %s",
                (category_id, auth_ctx.user_id),
            )

        return IdempotentMutationResult(status_code=204, body=None)

    return execute_idempotent_mutation(
        session_key=session_key,
        idempotency_key=idempotency_key,
        operation="DELETE",
        normalized_path=f"/api/v1/categories/{category_id}/",
        target_id=category_id,
        expected_version=expected_version,
        payload={},
        mutate_fn=_mutate,
        now_fn=now_fn,
        before_commit_hook=before_commit_hook,
    )
