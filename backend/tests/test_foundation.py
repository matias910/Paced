"""Infrastructure checks, not feature or security acceptance tests."""

import importlib

import pytest
from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.urls import get_resolver
from rest_framework.test import APIRequestFactory

from config.settings.environment import local_database


def test_no_application_models_or_routes():
    assert not list(apps.get_models())
    assert not get_resolver().url_patterns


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


def test_disposable_postgres_connection(django_db_blocker):
    # Intentionally do not use a schema-creating test fixture or migrations.
    with django_db_blocker.unblock(), connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), 1")
        assert cursor.fetchone() == ("paced_test", 1)
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema = 'public'"
        )
        assert cursor.fetchone() == (0,)
