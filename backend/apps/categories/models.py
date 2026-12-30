"""Owner-scoped Category persistence model (`categories`)."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower


class Category(models.Model):
    """User-owned category (`categories`).

    Database-enforced invariants (matching frozen Phase 06.1 schema):
    - `UNIQUE (user_id, id)` for same-owner composite foreign keys (`tasks`, etc.).
    - `UNIQUE (user_id, lower(name))` per-owner case-insensitive uniqueness.
    - `version >= 1` positive optimistic-concurrency version.
    - Trimmed non-blank name `1..50` chars, never reserved `"uncategorized"`
      (enforced via PostgreSQL CHECK constraint in migration).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="categories",
        db_index=False,
    )
    name = models.CharField(max_length=50)
    version = models.BigIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "categories"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "id"],
                name="categories_user_id_uq",
            ),
            models.UniqueConstraint(
                "user",
                Lower("name"),
                name="categories_user_name_ci_uq",
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name="categories_version_positive_chk",
            ),
        ]

    def __str__(self) -> str:
        return f"Category(id={self.id}, name={self.name!r}, version={self.version})"
