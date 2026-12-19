"""Deployment settings are a deliberately closed boundary until authorization."""

from django.core.exceptions import ImproperlyConfigured

raise ImproperlyConfigured(
    "Paced Phase 06.0 does not authorize deployed settings or production startup."
)
