"""Local development only (explicit loopback HTTP cookie override)."""

import os

from .base import *  # noqa: F403
from .environment import local_database, required

SECRET_KEY = required("PACED_SECRET_KEY")
DEBUG = True
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
DATABASES = local_database("paced_dev")

# Browsers reject `__Host-` cookies without HTTPS. Local loopback HTTP uses
# explicit non-prefixed cookie names unless PACED_DEV_SECURE_COOKIES=1.
if os.environ.get("PACED_DEV_SECURE_COOKIES", "").lower() not in {"1", "true", "yes"}:
    SESSION_COOKIE_NAME = "paced_dev_session"
    SESSION_COOKIE_SECURE = False
    CSRF_COOKIE_NAME = "paced_dev_csrf"
    CSRF_COOKIE_SECURE = False

PACED_RATE_LIMIT_KEY = os.environ.get("PACED_RATE_LIMIT_KEY", "")
PACED_RATE_LIMIT_KEY_ID = os.environ.get("PACED_RATE_LIMIT_KEY_ID", "dev-v1")

PACED_RECOVERY_CODE_KEY = os.environ.get("PACED_RECOVERY_CODE_KEY", "")
PACED_RECOVERY_CODE_KEY_ID = os.environ.get("PACED_RECOVERY_CODE_KEY_ID", "dev-code-v1")
PACED_RECOVERY_TARGET_KEY = os.environ.get("PACED_RECOVERY_TARGET_KEY", "")
PACED_RECOVERY_TARGET_KEY_ID = os.environ.get(
    "PACED_RECOVERY_TARGET_KEY_ID", "dev-target-v1"
)
PACED_RECOVERY_OUTBOX_KEY = os.environ.get("PACED_RECOVERY_OUTBOX_KEY", "")
PACED_RECOVERY_OUTBOX_KEY_ID = os.environ.get(
    "PACED_RECOVERY_OUTBOX_KEY_ID", "dev-outbox-v1"
)
PACED_IDEMPOTENCY_KEY = os.environ.get(
    "PACED_IDEMPOTENCY_KEY",
    "paced-dev-only-independent-idempotency-hmac-key-not-for-prod",
)
PACED_OCCURRENCE_LOCATOR_KEY = os.environ.get(
    "PACED_OCCURRENCE_LOCATOR_KEY",
    "paced-dev-only-independent-occurrence-locator-hmac-key-not-for-prod",
)
