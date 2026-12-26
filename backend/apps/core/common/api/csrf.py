"""Reusable Django CSRF enforcement for public and authenticated unsafe API views."""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest, HttpResponse
from django.middleware.csrf import CsrfViewMiddleware
from rest_framework.permissions import SAFE_METHODS

from apps.core.common.api.errors import CsrfFailedAPIError


class _DjangoCsrfCheck(CsrfViewMiddleware):
    def _reject(self, request: HttpRequest, reason: str) -> str:
        return reason


def enforce_django_csrf(request: Any) -> None:
    """Enforce Django's native CSRF token, Origin, and HTTPS Referer checks.

    Works for both anonymous public auth endpoints (where DRF's
    `SessionAuthentication` does not run CSRF checks) and authenticated
    endpoints. Raises `CsrfFailedAPIError` (403 `CSRF_FAILED`) on rejection.
    """
    django_request: HttpRequest = getattr(request, "_request", request)
    check = _DjangoCsrfCheck(lambda req: HttpResponse())
    check.process_request(django_request)
    reason = check.process_view(django_request, None, (), {})
    if reason:
        raise CsrfFailedAPIError()


class EnforcePublicCsrfMixin:
    """DRF view mixin enforcing Django CSRF checks on unsafe anonymous requests."""

    def initial(self, request: Any, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)  # type: ignore[misc]
        if request.method not in SAFE_METHODS:
            enforce_django_csrf(request)
