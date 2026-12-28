"""Local-dev-only management command to drain recovery outbox to stdout (no SMTP)."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.recovery_delivery import (
    RecoveryDeliveryConfigurationError,
    deliver_pending_recovery_outbox,
)


class Command(BaseCommand):
    help = (
        "Deliver pending recovery outbox items to local developer console (DEBUG only)."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        del args, options
        try:
            delivered = deliver_pending_recovery_outbox()
        except RecoveryDeliveryConfigurationError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            self.style.SUCCESS(
                f"Delivered {len(delivered)} local recovery outbox message(s)."
            )
        )
