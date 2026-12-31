"""Django app configuration for reminder configurations."""

from django.apps import AppConfig


class RemindersConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.reminders"
    label = "reminders"
