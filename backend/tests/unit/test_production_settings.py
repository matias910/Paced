"""Unit tests for production Django settings validation (Render + Neon)."""

from __future__ import annotations

import base64
import importlib
import itertools
import sys

import pytest
from django.core.exceptions import ImproperlyConfigured

VALID_PROD_ENV = {
    "PACED_SECRET_KEY": "prod-secret-key-at-least-32-bytes-long-0001",
    "PACED_ALLOWED_HOSTS": "paced-api.onrender.com, api.paced.example",
    "PACED_CSRF_TRUSTED_ORIGINS": "https://paced.pages.dev",
    "DATABASE_URL": "postgresql://user:pass@ep-cool-pooler.us-east-2.aws.neon.tech/paced",
    "PACED_RATE_LIMIT_KEY": "prod-rate-limit-key-at-least-32-bytes-0002",
    "PACED_RATE_LIMIT_KEY_ID": "prod-rl-v1",
    "PACED_IDEMPOTENCY_KEY": "prod-idempotency-key-at-least-32-bytes-003",
    "PACED_OCCURRENCE_LOCATOR_KEY": "prod-locator-key-at-least-32-bytes-00004",
    "PACED_RECOVERY_CODE_KEY": "prod-recovery-code-key-at-least-32-bytes-05",
    "PACED_RECOVERY_CODE_KEY_ID": "prod-rec-code-v1",
    "PACED_RECOVERY_TARGET_KEY": "prod-recovery-target-key-at-least-32-bytes6",
    "PACED_RECOVERY_TARGET_KEY_ID": "prod-rec-target-v1",
    "PACED_RECOVERY_OUTBOX_KEY": (
        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    ),
    "PACED_RECOVERY_OUTBOX_KEY_ID": "prod-rec-outbox-v1",
    "PACED_PROXY_SHARED_SECRET": "prod-proxy-shared-secret-at-least-32-bytes7",
}

ALL_SECRET_VARS = (
    "PACED_SECRET_KEY",
    "PACED_RATE_LIMIT_KEY",
    "PACED_IDEMPOTENCY_KEY",
    "PACED_OCCURRENCE_LOCATOR_KEY",
    "PACED_RECOVERY_CODE_KEY",
    "PACED_RECOVERY_TARGET_KEY",
    "PACED_RECOVERY_OUTBOX_KEY",
    "PACED_PROXY_SHARED_SECRET",
)

NON_OUTBOX_SECRET_VARS = tuple(
    name for name in ALL_SECRET_VARS if name != "PACED_RECOVERY_OUTBOX_KEY"
)


def _reload_production():
    sys.modules.pop("config.settings.production", None)
    return importlib.import_module("config.settings.production")


def _apply_env(monkeypatch: pytest.MonkeyPatch, overrides: dict[str, str | None]):
    for key, value in VALID_PROD_ENV.items():
        monkeypatch.setenv(key, value)
    for key, value in overrides.items():
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)


def test_production_settings_load_with_valid_env(monkeypatch):
    _apply_env(monkeypatch, {})
    try:
        mod = _reload_production()
        assert mod.DEBUG is False
        assert mod.ALLOWED_HOSTS == ["paced-api.onrender.com", "api.paced.example"]
        assert mod.CSRF_TRUSTED_ORIGINS == ["https://paced.pages.dev"]
        assert mod.SECURE_PROXY_SSL_HEADER == ("HTTP_X_FORWARDED_PROTO", "https")
        assert mod.SESSION_COOKIE_SECURE is True
        assert mod.SESSION_COOKIE_HTTPONLY is True
        assert mod.SESSION_COOKIE_SAMESITE == "Lax"
        assert mod.CSRF_COOKIE_SECURE is True
        assert mod.CSRF_COOKIE_HTTPONLY is True
        assert mod.CSRF_COOKIE_SAMESITE == "Lax"
        assert (
            mod.PACED_PROXY_SHARED_SECRET
            == (VALID_PROD_ENV["PACED_PROXY_SHARED_SECRET"])
        )

        db = mod.DATABASES["default"]
        assert db["ENGINE"] == "django.db.backends.postgresql"
        assert db["NAME"] == "paced"
        assert db["HOST"] == "ep-cool-pooler.us-east-2.aws.neon.tech"
        assert db["CONN_MAX_AGE"] == 0
        assert db["CONN_HEALTH_CHECKS"] is True
        assert db["OPTIONS"]["sslmode"] == "require"
    finally:
        sys.modules.pop("config.settings.production", None)


@pytest.mark.parametrize("missing_var", list(VALID_PROD_ENV.keys()))
def test_production_settings_missing_required_var_fails(monkeypatch, missing_var):
    _apply_env(monkeypatch, {missing_var: None})
    try:
        with pytest.raises(ImproperlyConfigured, match=missing_var):
            _reload_production()
    finally:
        sys.modules.pop("config.settings.production", None)


@pytest.mark.parametrize("blank_value", ["", "   "])
def test_production_settings_rejects_blank_proxy_secret(monkeypatch, blank_value):
    _apply_env(monkeypatch, {"PACED_PROXY_SHARED_SECRET": blank_value})
    try:
        with pytest.raises(ImproperlyConfigured, match="PACED_PROXY_SHARED_SECRET"):
            _reload_production()
    finally:
        sys.modules.pop("config.settings.production", None)


def test_production_settings_rejects_short_proxy_secret(monkeypatch):
    _apply_env(monkeypatch, {"PACED_PROXY_SHARED_SECRET": "too-short-proxy-secret"})
    try:
        with pytest.raises(ImproperlyConfigured, match="at least 32 bytes"):
            _reload_production()
    finally:
        sys.modules.pop("config.settings.production", None)


@pytest.mark.parametrize(
    ("key_a", "key_b"),
    list(itertools.combinations(ALL_SECRET_VARS, 2)),
)
def test_production_settings_rejects_reusing_any_two_secrets(monkeypatch, key_a, key_b):
    # Use a 64-char hex secret so it is valid for both HMAC secrets (>=32 bytes)
    # and PACED_RECOVERY_OUTBOX_KEY (exact 32-byte AES-256 key).
    duplicate_secret = (
        "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789"
    )
    _apply_env(monkeypatch, {key_a: duplicate_secret, key_b: duplicate_secret})
    try:
        with pytest.raises(ImproperlyConfigured, match="mutually independent"):
            _reload_production()
    finally:
        sys.modules.pop("config.settings.production", None)


@pytest.mark.parametrize("other_key", NON_OUTBOX_SECRET_VARS)
def test_production_settings_rejects_outbox_hex_matching_raw_bytes_of_other_secret(
    monkeypatch, other_key
):
    raw_32_ascii = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"
    assert len(raw_32_ascii.encode("utf-8")) == 32
    hex_encoded = raw_32_ascii.encode("utf-8").hex()

    _apply_env(
        monkeypatch,
        {
            other_key: raw_32_ascii,
            "PACED_RECOVERY_OUTBOX_KEY": hex_encoded,
        },
    )
    try:
        with pytest.raises(ImproperlyConfigured, match="mutually independent"):
            _reload_production()
    finally:
        sys.modules.pop("config.settings.production", None)


@pytest.mark.parametrize("other_key", NON_OUTBOX_SECRET_VARS)
def test_production_settings_rejects_outbox_b64_matching_hex_bytes_of_other_secret(
    monkeypatch, other_key
):
    raw_bytes = bytes(range(32, 64))
    hex_encoded = raw_bytes.hex()
    b64_encoded = base64.urlsafe_b64encode(raw_bytes).decode("ascii").rstrip("=")

    _apply_env(
        monkeypatch,
        {
            other_key: hex_encoded,
            "PACED_RECOVERY_OUTBOX_KEY": b64_encoded,
        },
    )
    try:
        with pytest.raises(ImproperlyConfigured, match="mutually independent"):
            _reload_production()
    finally:
        sys.modules.pop("config.settings.production", None)


@pytest.mark.parametrize(
    "bad_url",
    [
        "sqlite:///db.sqlite3",
        "mysql://user:pass@host/db",
        "postgresql://only-host-no-db",
        "not-a-url",
    ],
)
def test_production_settings_rejects_invalid_database_url(monkeypatch, bad_url):
    _apply_env(monkeypatch, {"DATABASE_URL": bad_url})
    try:
        with pytest.raises(ImproperlyConfigured):
            _reload_production()
    finally:
        sys.modules.pop("config.settings.production", None)


def test_production_settings_rejects_wildcard_allowed_hosts(monkeypatch):
    _apply_env(monkeypatch, {"PACED_ALLOWED_HOSTS": "*"})
    try:
        with pytest.raises(ImproperlyConfigured, match="wildcard"):
            _reload_production()
    finally:
        sys.modules.pop("config.settings.production", None)


def test_production_settings_rejects_http_csrf_origin(monkeypatch):
    _apply_env(monkeypatch, {"PACED_CSRF_TRUSTED_ORIGINS": "http://paced.pages.dev"})
    try:
        with pytest.raises(ImproperlyConfigured, match="https://"):
            _reload_production()
    finally:
        sys.modules.pop("config.settings.production", None)


def test_production_settings_rejects_short_secret(monkeypatch):
    _apply_env(monkeypatch, {"PACED_IDEMPOTENCY_KEY": "too-short"})
    try:
        with pytest.raises(ImproperlyConfigured, match="at least 32 bytes"):
            _reload_production()
    finally:
        sys.modules.pop("config.settings.production", None)


def test_production_settings_rejects_invalid_outbox_key(monkeypatch):
    _apply_env(monkeypatch, {"PACED_RECOVERY_OUTBOX_KEY": "not-32-bytes"})
    try:
        with pytest.raises(ImproperlyConfigured, match="32 bytes"):
            _reload_production()
    finally:
        sys.modules.pop("config.settings.production", None)
