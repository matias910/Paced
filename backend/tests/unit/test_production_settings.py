"""Unit tests for production Django settings validation (Render + Neon)."""

from __future__ import annotations

import importlib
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
}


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


def test_production_settings_rejects_reused_secret_key(monkeypatch):
    _apply_env(
        monkeypatch,
        {"PACED_RATE_LIMIT_KEY": VALID_PROD_ENV["PACED_SECRET_KEY"]},
    )
    try:
        with pytest.raises(ImproperlyConfigured, match="independent"):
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
