"""Shared Django settings for the Paced backend."""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]

DEBUG = False
ALLOWED_HOSTS = []
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "rest_framework",
    "apps.core.apps.CoreConfig",
    "apps.accounts.apps.AccountsConfig",
    "apps.categories.apps.CategoriesConfig",
    "apps.tasks.apps.TasksConfig",
    "apps.reminders.apps.RemindersConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.core.common.api.middleware.ApiNoStoreMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]

AUTH_USER_MODEL = "accounts.User"

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
]

# Secure host-only cookie baseline (requires HTTPS; local HTTP development
# applies an explicit loopback-only override in config.settings.development).
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_NAME = "__Host-paced_session"
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_DOMAIN = None
SESSION_COOKIE_PATH = "/"
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
SESSION_SAVE_EVERY_REQUEST = False

CSRF_COOKIE_NAME = "__Host-paced_csrf"
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_DOMAIN = None
CSRF_COOKIE_PATH = "/"
CSRF_HEADER_NAME = "HTTP_X_CSRFTOKEN"
CSRF_FAILURE_VIEW = "apps.core.common.api.errors.csrf_failure_view"
CSRF_TRUSTED_ORIGINS: list[str] = []

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.core.common.api.authentication.PacedSessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "EXCEPTION_HANDLER": "apps.core.common.api.errors.paced_exception_handler",
    "UNAUTHENTICATED_USER": None,
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Independent HMAC key for Rank 0 authentication rate-limit digests.
# Must be supplied externally (>= 32 bytes, never equal to SECRET_KEY).
PACED_RATE_LIMIT_KEY = ""
PACED_RATE_LIMIT_KEY_ID = ""
PACED_RATE_LIMIT_PREVIOUS_KEYS: dict[str, str] = {}

# Independent HMAC key for Rank 3 idempotency ledger key digests (>= 32 bytes).
PACED_IDEMPOTENCY_KEY = ""

# Independent HMAC key for signed opaque owner-bound occurrence locators (>= 32 bytes).
PACED_OCCURRENCE_LOCATOR_KEY = ""

# Shared secret authenticating trusted client IP headers from the Pages proxy.
# When empty (local dev/tests), forwarding headers are ignored and REMOTE_ADDR is used.
PACED_PROXY_SHARED_SECRET = ""

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_TZ = True
