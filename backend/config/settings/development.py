"""Local development only."""

from .base import *  # noqa: F403
from .environment import local_database, required

SECRET_KEY = required("PACED_SECRET_KEY")
DEBUG = True
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
DATABASES = local_database("paced_dev")
