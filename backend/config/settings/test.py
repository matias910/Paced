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
