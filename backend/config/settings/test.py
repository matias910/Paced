"""Disposable PostgreSQL connection tests; never the development database."""

from .base import *  # noqa: F403
from .environment import local_database

SECRET_KEY = "paced-test-only-not-for-deployment"
ALLOWED_HOSTS = ["testserver"]
DATABASES = local_database("paced_test")
PACED_RATE_LIMIT_KEY = (
    "paced-test-only-independent-rate-limit-hmac-key-not-for-deployment"
)
PACED_RATE_LIMIT_KEY_ID = "test-v1"
PACED_RATE_LIMIT_PREVIOUS_KEYS: dict[str, str] = {}

# Independent managed test-only keys for A08a recovery challenges & AEAD outbox.
PACED_RECOVERY_CODE_KEY = (
    "paced-test-only-independent-recovery-code-hmac-key-not-for-deployment"
)
PACED_RECOVERY_CODE_KEY_ID = "rec-code-test-v1"
PACED_RECOVERY_CODE_PREVIOUS_KEYS: dict[str, str] = {}

PACED_RECOVERY_TARGET_KEY = (
    "paced-test-only-independent-recovery-target-hmac-key-not-for-deployment"
)
PACED_RECOVERY_TARGET_KEY_ID = "rec-target-test-v1"

# 32-byte (64 hex chars) AES-256-GCM test-only outbox key.
PACED_RECOVERY_OUTBOX_KEY = (
    "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
)
PACED_RECOVERY_OUTBOX_KEY_ID = "rec-outbox-test-v1"
PACED_RECOVERY_OUTBOX_PREVIOUS_KEYS: dict[str, str] = {}

PACED_IDEMPOTENCY_KEY = (
    "paced-test-only-independent-idempotency-hmac-key-not-for-deployment"
)
PACED_OCCURRENCE_LOCATOR_KEY = (
    "paced-test-only-independent-occurrence-locator-hmac-key-not-for-prod"
)
