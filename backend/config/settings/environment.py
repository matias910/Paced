"""Environment configuration and validation helpers for Paced settings."""

from __future__ import annotations

import base64
import os
from collections.abc import Iterable, Mapping
from urllib.parse import urlparse

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

POSTGRES_SCHEMES = frozenset({"postgres", "postgresql", "pgsql"})


def required(name: str) -> str:
    value = os.environ.get(name)
    if not value or not value.strip():
        raise ImproperlyConfigured(f"Missing required environment variable: {name}")
    return value.strip()


def required_csv(name: str) -> list[str]:
    raw = required(name)
    items = [item.strip() for item in raw.split(",") if item.strip()]
    if not items:
        raise ImproperlyConfigured(
            f"Environment variable {name} must contain at least one value."
        )
    return items


def required_key_id(name: str) -> str:
    value = required(name)
    if len(value) > 64:
        raise ImproperlyConfigured(
            f"Environment variable {name} must be at most 64 characters."
        )
    return value


def _try_decode_aes256_bytes(value: str) -> bytes | None:
    """Decode a 32-byte AES-256 key from 64-char hex or base64url if possible."""
    if len(value) == 64:
        try:
            decoded = bytes.fromhex(value)
            if len(decoded) == 32:
                return decoded
        except ValueError:
            pass
    try:
        padded = value + "=" * (-len(value) % 4)
        candidate = base64.urlsafe_b64decode(padded.encode("ascii"))
        if len(candidate) == 32:
            return candidate
    except Exception:
        pass
    return None


def required_secret(
    name: str,
    *,
    min_bytes: int = 32,
    forbidden: Iterable[str] = (),
) -> str:
    value = required(name)
    if len(value.encode("utf-8")) < min_bytes:
        raise ImproperlyConfigured(
            f"Environment variable {name} must be at least {min_bytes} bytes."
        )
    for other in forbidden:
        if other and value == other:
            raise ImproperlyConfigured(
                f"Environment variable {name} must be independent from other secrets."
            )
    return value


def required_aes256_key(
    name: str,
    *,
    forbidden: Iterable[str] = (),
) -> str:
    """Validate a 32-byte AES-256 key encoded as 64 hex chars or base64url."""
    value = required(name)
    decoded = _try_decode_aes256_bytes(value)
    if decoded is None or len(decoded) != 32:
        raise ImproperlyConfigured(
            f"Environment variable {name} must decode to exactly 32 bytes "
            "(64 hex characters or 32-byte base64url)."
        )
    for other in forbidden:
        if not other:
            continue
        other_decoded = _try_decode_aes256_bytes(other)
        if (
            value == other
            or decoded == other.encode("utf-8")
            or (other_decoded is not None and decoded == other_decoded)
        ):
            raise ImproperlyConfigured(
                f"Environment variable {name} must be independent from other secrets."
            )
    return value


def ensure_mutually_independent_secrets(
    secrets_map: Mapping[str, str],
    *,
    aes256_keys: frozenset[str] = frozenset(),
) -> None:
    """Enforce pairwise mutual independence across all configured secrets.

    Compares both raw UTF-8 bytes and decoded 32-byte key material so an
    AES-256-GCM key cannot share underlying key bytes with any other secret
    regardless of hex/base64url/raw encoding.
    """
    representations: dict[str, set[bytes]] = {}
    for name, value in secrets_map.items():
        reps: set[bytes] = {value.encode("utf-8")}
        decoded = _try_decode_aes256_bytes(value)
        if name in aes256_keys and (decoded is None or len(decoded) != 32):
            raise ImproperlyConfigured(
                f"Environment variable {name} must decode to exactly 32 bytes "
                "(64 hex characters or 32-byte base64url)."
            )
        if decoded is not None:
            reps.add(decoded)
        representations[name] = reps

    names = list(secrets_map.keys())
    for idx, name_a in enumerate(names):
        reps_a = representations[name_a]
        for name_b in names[idx + 1 :]:
            if reps_a & representations[name_b]:
                raise ImproperlyConfigured(
                    f"Production secrets {name_a} and {name_b} must be "
                    "mutually independent."
                )


def production_database() -> dict[str, object]:
    """Parse and validate Neon/production PostgreSQL configuration from DATABASE_URL."""
    raw_url = required("DATABASE_URL")
    parsed = urlparse(raw_url)
    if parsed.scheme not in POSTGRES_SCHEMES:
        raise ImproperlyConfigured(
            "DATABASE_URL must use a PostgreSQL scheme (postgres:// or postgresql://)."
        )
    if not parsed.hostname or not parsed.path or parsed.path == "/":
        raise ImproperlyConfigured(
            "DATABASE_URL must specify a valid PostgreSQL host and database name."
        )
    try:
        config = dj_database_url.parse(
            raw_url,
            conn_max_age=0,
            conn_health_checks=True,
            ssl_require=True,
        )
    except Exception as exc:
        raise ImproperlyConfigured("DATABASE_URL is not a valid database URL.") from exc

    if config.get("ENGINE") != "django.db.backends.postgresql":
        raise ImproperlyConfigured("Production database must use PostgreSQL.")
    if not config.get("NAME") or not config.get("HOST"):
        raise ImproperlyConfigured(
            "DATABASE_URL must specify a PostgreSQL host and database name."
        )
    return config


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
