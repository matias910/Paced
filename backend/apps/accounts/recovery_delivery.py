"""Local development and test-only recovery outbox delivery (NO real SMTP).

Security invariants:
- Never sends real email or talks to external SMTP/email providers.
- Refuses fail-closed to emit console output unless `settings.DEBUG` is True
  (never exposes recovery codes in production logs).
- Always scrubs outbox ciphertext via `complete_outbox_delivery` after delivery.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from django.conf import settings
from django.utils import timezone

from apps.accounts.recovery import (
    claim_pending_outbox_item,
    complete_outbox_delivery,
)
from apps.accounts.services import AccountError


class RecoveryDeliveryConfigurationError(AccountError):
    """Raised when local console delivery is invoked outside DEBUG mode."""


@dataclass(frozen=True, slots=True)
class DeliveredRecoveryMessage:
    outbox_id: UUID
    challenge_id: UUID
    recipient_email: str
    code: str
    expires_at: datetime


def deliver_pending_recovery_outbox(
    *,
    sink: Callable[[DeliveredRecoveryMessage], None] | None = None,
    max_items: int = 20,
    now_fn: Callable[[], datetime] = timezone.now,
) -> list[DeliveredRecoveryMessage]:
    """Claim and deliver up to `max_items` pending outbox entries to a fake/test
    `sink` or (ONLY when `settings.DEBUG=True`) local developer stdout.
    """
    if sink is None and not getattr(settings, "DEBUG", False):
        raise RecoveryDeliveryConfigurationError(
            "Local console recovery delivery is only permitted when DEBUG=True."
        )

    delivered: list[DeliveredRecoveryMessage] = []
    for _ in range(max_items):
        claimed = claim_pending_outbox_item(now_fn=now_fn)
        if claimed is None:
            break

        msg = DeliveredRecoveryMessage(
            outbox_id=claimed.outbox_id,
            challenge_id=claimed.challenge_id,
            recipient_email=claimed.payload.recipient_email,
            code=claimed.payload.code,
            expires_at=claimed.expires_at,
        )
        if sink is not None:
            sink(msg)
        else:
            print(
                f"[LOCAL DEV ONLY — NO SMTP] Paced recovery code for "
                f"{msg.recipient_email} (challenge {msg.challenge_id}): {msg.code}"
            )
        complete_outbox_delivery(
            outbox_id=claimed.outbox_id,
            succeeded=True,
            now_fn=now_fn,
        )
        delivered.append(msg)

    return delivered
