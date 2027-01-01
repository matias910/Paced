"""Infrastructure checks for Phase 06.2 backend foundations."""

import importlib

import pytest
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.urls import get_resolver
from rest_framework.test import APIRequestFactory

from config.settings.environment import local_database


def test_configured_account_models_and_csrf_route_only():
    assert settings.AUTH_USER_MODEL == "accounts.User"
    assert get_user_model()._meta.db_table == "users"

    account_models = {
        model.__name__ for model in apps.get_app_config("accounts").get_models()
    }
    assert account_models == {
        "User",
        "AccountSecurity",
        "AuthenticatedSession",
        "AuthRateBucket",
        "RecoveryChallenge",
        "ResetGrant",
        "RecoveryMailOutbox",
    }

    resolver = get_resolver()
    assert resolver.resolve("/api/v1/auth/csrf/").url_name == "auth-csrf"
    assert resolver.resolve("/api/v1/auth/register/").url_name == "auth-register"
    assert resolver.resolve("/api/v1/auth/login/").url_name == "auth-login"
    assert resolver.resolve("/api/v1/auth/logout/").url_name == "auth-logout"
    assert (
        resolver.resolve("/api/v1/auth/recovery/request/").url_name
        == "auth-recovery-request"
    )
    assert (
        resolver.resolve("/api/v1/auth/recovery/verify/").url_name
        == "auth-recovery-verify"
    )
    assert (
        resolver.resolve("/api/v1/auth/recovery/reset/").url_name
        == "auth-recovery-reset"
    )
    assert (
        resolver.resolve("/api/v1/auth/recovery/cancel/").url_name
        == "auth-recovery-cancel"
    )
    assert resolver.resolve("/api/v1/account/").url_name == "account"
    assert (
        resolver.resolve("/api/v1/account/change-password/").url_name
        == "account-change-password"
    )
    assert resolver.resolve("/api/v1/account/delete/").url_name == "account-delete"
    mounted_names = {pattern.name for pattern in resolver.url_patterns[0].url_patterns}
    assert mounted_names == {
        "auth-csrf",
        "auth-register",
        "auth-login",
        "auth-logout",
        "auth-recovery-request",
        "auth-recovery-verify",
        "auth-recovery-reset",
        "auth-recovery-cancel",
        "account",
        "account-change-password",
        "account-delete",
    }


def test_drf_request_factory_available():
    request = APIRequestFactory().get("/")
    assert request.method == "GET"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("PACED_DB_NAME", "paced_dev"),
        ("PACED_DB_HOST", "example.com"),
        ("PACED_DB_PORT", "invalid"),
        ("PACED_DB_PORT", "65536"),
    ],
)
def test_invalid_database_target_rejected(monkeypatch, field, value):
    monkeypatch.setenv(field, value)
    with pytest.raises(ImproperlyConfigured):
        local_database("paced_test")


def test_production_settings_fail_closed():
    with pytest.raises(ImproperlyConfigured, match="Missing required environment"):
        importlib.import_module("config.settings.production")


@pytest.mark.django_db
def test_disposable_postgres_connection():
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), 1")
        db_name, probe = cursor.fetchone()
        assert db_name in {"paced_test", "test_paced_test"}
        assert probe == 1
        cursor.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
            """
        )
        public_tables = {row[0] for row in cursor.fetchall()}
        assert {
            "users",
            "account_security",
            "authenticated_sessions",
            "auth_rate_buckets",
            "django_session",
        }.issubset(public_tables)
