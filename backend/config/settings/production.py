"""Production Django settings for Render + Neon PostgreSQL deployment."""

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403
from .environment import (
    ensure_mutually_independent_secrets,
    production_database,
    required_aes256_key,
    required_csv,
    required_key_id,
    required_secret,
)

DEBUG = False

SECRET_KEY = required_secret("PACED_SECRET_KEY", min_bytes=32)

ALLOWED_HOSTS = required_csv("PACED_ALLOWED_HOSTS")
if "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured(
        "PACED_ALLOWED_HOSTS must not contain wildcard '*' in production."
    )

CSRF_TRUSTED_ORIGINS = required_csv("PACED_CSRF_TRUSTED_ORIGINS")
for _origin in CSRF_TRUSTED_ORIGINS:
    if not _origin.startswith("https://"):
        raise ImproperlyConfigured(
            "All PACED_CSRF_TRUSTED_ORIGINS entries must use https:// in production."
        )

# Render terminates TLS at the edge proxy and forwards X-Forwarded-Proto: https.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_CONTENT_TYPE_NOSNIFF = True

# Neon PostgreSQL over SSL with serverless-safe connection pooling settings.
DATABASES = {
    "default": production_database(),
}

# Independent cryptographic keys (mandatory; no development fallbacks in production).
PACED_RATE_LIMIT_KEY = required_secret("PACED_RATE_LIMIT_KEY", min_bytes=32)
PACED_RATE_LIMIT_KEY_ID = required_key_id("PACED_RATE_LIMIT_KEY_ID")
PACED_RATE_LIMIT_PREVIOUS_KEYS: dict[str, str] = {}

PACED_IDEMPOTENCY_KEY = required_secret("PACED_IDEMPOTENCY_KEY", min_bytes=32)

PACED_OCCURRENCE_LOCATOR_KEY = required_secret(
    "PACED_OCCURRENCE_LOCATOR_KEY", min_bytes=32
)

PACED_RECOVERY_CODE_KEY = required_secret("PACED_RECOVERY_CODE_KEY", min_bytes=32)
PACED_RECOVERY_CODE_KEY_ID = required_key_id("PACED_RECOVERY_CODE_KEY_ID")
PACED_RECOVERY_CODE_PREVIOUS_KEYS: dict[str, str] = {}

PACED_RECOVERY_TARGET_KEY = required_secret("PACED_RECOVERY_TARGET_KEY", min_bytes=32)
PACED_RECOVERY_TARGET_KEY_ID = required_key_id("PACED_RECOVERY_TARGET_KEY_ID")

PACED_RECOVERY_OUTBOX_KEY = required_aes256_key("PACED_RECOVERY_OUTBOX_KEY")
PACED_RECOVERY_OUTBOX_KEY_ID = required_key_id("PACED_RECOVERY_OUTBOX_KEY_ID")
PACED_RECOVERY_OUTBOX_PREVIOUS_KEYS: dict[str, str] = {}

# Mandatory shared secret for trusted Cloudflare Pages -> Render client IP forwarding.
PACED_PROXY_SHARED_SECRET = required_secret("PACED_PROXY_SHARED_SECRET", min_bytes=32)

ensure_mutually_independent_secrets(
    {
        "PACED_SECRET_KEY": SECRET_KEY,
        "PACED_RATE_LIMIT_KEY": PACED_RATE_LIMIT_KEY,
        "PACED_IDEMPOTENCY_KEY": PACED_IDEMPOTENCY_KEY,
        "PACED_OCCURRENCE_LOCATOR_KEY": PACED_OCCURRENCE_LOCATOR_KEY,
        "PACED_RECOVERY_CODE_KEY": PACED_RECOVERY_CODE_KEY,
        "PACED_RECOVERY_TARGET_KEY": PACED_RECOVERY_TARGET_KEY,
        "PACED_RECOVERY_OUTBOX_KEY": PACED_RECOVERY_OUTBOX_KEY,
        "PACED_PROXY_SHARED_SECRET": PACED_PROXY_SHARED_SECRET,
    },
    aes256_keys=frozenset({"PACED_RECOVERY_OUTBOX_KEY"}),
)
