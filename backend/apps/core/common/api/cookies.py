"""Reusable browser session cookie, CSRF rotation, and trusted IP helpers."""

from __future__ import annotations

import hmac
import ipaddress
from datetime import datetime
from typing import Any

from django.conf import settings
from django.http import HttpResponseBase
from django.middleware.csrf import get_token, rotate_token


def apply_authenticated_session_cookie(
    response: HttpResponseBase,
    *,
    session_key: str,
    expires_at: datetime,
) -> None:
    """Set Paced's authenticated session cookie with approved security flags.

    Must ONLY be called after the backing session transaction has committed.
    """
    response.set_cookie(
        key=settings.SESSION_COOKIE_NAME,
        value=session_key,
        expires=expires_at,
        path=settings.SESSION_COOKIE_PATH,
        domain=settings.SESSION_COOKIE_DOMAIN,
        secure=settings.SESSION_COOKIE_SECURE,
        httponly=settings.SESSION_COOKIE_HTTPONLY,
        samesite=settings.SESSION_COOKIE_SAMESITE,
    )


def expire_session_cookie(response: HttpResponseBase) -> None:
    """Expire/clear the browser's session cookie with matching attributes."""
    response.delete_cookie(
        key=settings.SESSION_COOKIE_NAME,
        path=settings.SESSION_COOKIE_PATH,
        domain=settings.SESSION_COOKIE_DOMAIN,
        samesite=settings.SESSION_COOKIE_SAMESITE,
    )
    cookie = response.cookies.get(settings.SESSION_COOKIE_NAME)
    if cookie is not None:
        cookie["secure"] = settings.SESSION_COOKIE_SECURE
        cookie["httponly"] = settings.SESSION_COOKIE_HTTPONLY


def rotate_csrf_for_response(request: Any) -> str:
    """Rotate Django's CSRF secret and return the new masked token."""
    django_request = getattr(request, "_request", request)
    rotate_token(django_request)
    return get_token(django_request)


def detach_django_session_middleware(request: Any) -> None:
    """Prevent Django's `SessionMiddleware.process_response` from overwriting
    or deleting an explicitly committed session cookie.
    """
    django_request = getattr(request, "_request", request)
    session = getattr(django_request, "session", None)
    if session is not None:
        session.accessed = False
        session.modified = False
    django_request.COOKIES.pop(settings.SESSION_COOKIE_NAME, None)


def get_client_ip(request: Any) -> str:
    """Return the verified client IP address.

    - Never trusts arbitrary client-supplied `X-Forwarded-For` or
      `CF-Connecting-IP` headers.
    - When `settings.PACED_PROXY_SHARED_SECRET` is configured, trusts
      `X-Paced-Client-IP` ONLY if `X-Paced-Proxy-Secret` matches in
      constant time AND the value parses as a valid IPv4/IPv6 address.
    - Otherwise falls back to `REMOTE_ADDR` (preserving local dev behavior).
    """
    django_request = getattr(request, "_request", request)
    expected_secret = getattr(settings, "PACED_PROXY_SHARED_SECRET", "")
    if isinstance(expected_secret, str) and expected_secret:
        provided_secret = str(django_request.META.get("HTTP_X_PACED_PROXY_SECRET", ""))
        if provided_secret and hmac.compare_digest(provided_secret, expected_secret):
            forwarded_ip = str(
                django_request.META.get("HTTP_X_PACED_CLIENT_IP", "")
            ).strip()
            if forwarded_ip:
                try:
                    return str(ipaddress.ip_address(forwarded_ip))
                except ValueError:
                    pass
    return str(django_request.META.get("REMOTE_ADDR", "")).strip()
