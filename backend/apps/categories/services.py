"""Category domain validation, owner-scoped listing, and idempotent creation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from django.db import IntegrityError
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
