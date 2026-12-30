"""Shared core persistence models (`idempotency_ledger`)."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class IdempotencyLedger(models.Model):
    """Owner-scoped transactional idempotency ledger (`idempotency_ledger`).

    Enforces `UNIQUE(user_id, key_digest)`, 2xx-only replayable statuses,
    strict `expires_at > created_at` bounds, and 24-hour default retention.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="idempotency_records",
        db_index=False,
    )
    key_digest = models.BinaryField()
    request_fingerprint = models.BinaryField()
    response_status = models.IntegerField()
    response_body = models.JSONField(null=True, blank=True)
    response_headers = models.JSONField(default=dict)
    created_at = models.DateTimeField()
    expires_at = models.DateTimeField()

    class Meta:
        db_table = "idempotency_ledger"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "key_digest"],
                name="idempotency_ledger_user_key_uq",
            ),
            models.CheckConstraint(
                condition=Q(response_status__gte=200) & Q(response_status__lte=299),
                name="idempotency_ledger_status_2xx_chk",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__gt=F("created_at")),
                name="idempotency_ledger_expires_after_created_chk",
            ),
        ]
        indexes = [
            models.Index(
                fields=["expires_at"],
                name="idempotency_ledger_expires_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"IdempotencyLedger(id={self.id}, user_id={self.user_id})"
