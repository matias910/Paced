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
    }

    resolver = get_resolver()
    match = resolver.resolve("/api/v1/auth/csrf/")
    assert match.url_name == "auth-csrf"
    # Only the public CSRF bootstrap route is mounted in A03a.
    assert len(resolver.url_patterns) == 1
    assert len(resolver.url_patterns[0].url_patterns) == 1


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
    with pytest.raises(ImproperlyConfigured, match="does not authorize"):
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
