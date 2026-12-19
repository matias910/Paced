"""Disposable PostgreSQL connection tests; never the development database."""

from .base import *  # noqa: F403
from .environment import local_database

SECRET_KEY = "paced-test-only-not-for-deployment"
ALLOWED_HOSTS = ["testserver"]
DATABASES = local_database("paced_test")
