"""Read only explicitly supplied disposable database configuration."""

import os

from django.core.exceptions import ImproperlyConfigured


def required(name):
    value = os.environ.get(name)
    if not value or not value.strip():
        raise ImproperlyConfigured(f"Missing required environment variable: {name}")
    return value


def local_database(expected_name):
    """Reject non-loopback or incorrect database targets before connecting."""
    name = required("PACED_DB_NAME")
    host = required("PACED_DB_HOST")
    if name != expected_name:
        raise ImproperlyConfigured(f"Foundation requires database {expected_name}")
    if host not in {"127.0.0.1", "::1", "localhost"}:
        raise ImproperlyConfigured("Foundation database must be on loopback")
    try:
        port = int(required("PACED_DB_PORT"))
    except ValueError as exc:
        raise ImproperlyConfigured("PACED_DB_PORT must be numeric") from exc
    if not 1 <= port <= 65535:
        raise ImproperlyConfigured("PACED_DB_PORT is out of range")
    return {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": name,
            "HOST": host,
            "PORT": port,
            "USER": required("PACED_DB_USER"),
            "PASSWORD": required("PACED_DB_PASSWORD"),
        }
    }
