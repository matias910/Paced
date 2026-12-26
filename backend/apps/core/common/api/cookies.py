"""Reusable browser session cookie, CSRF rotation, and trusted IP helpers."""

from __future__ import annotations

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
    """Return the server-controlled client IP (`REMOTE_ADDR`).

    Never trusts arbitrary client-supplied `X-Forwarded-For` headers.
    """
    django_request = getattr(request, "_request", request)
    return str(django_request.META.get("REMOTE_ADDR", "")).strip()
