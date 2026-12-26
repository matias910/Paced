"""DRF session authentication backed by A02 persisted session authority."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.permissions import SAFE_METHODS

from apps.accounts.models import User
from apps.accounts.sessions import (
    AuthorizedSession,
    SessionAuthenticationError,
    validate_session,
)
from apps.core.common.api.csrf import enforce_django_csrf
from apps.core.common.api.errors import AuthenticationRequiredAPIError


class PacedSessionAuthentication(BaseAuthentication):
    """Authenticate requests strictly against Paced's persisted session authority.

    - Never accepts framework-only (`django_session` without
      `authenticated_sessions` mapping), expired, revoked, or inactive sessions.
    - Enforces Django CSRF checks on all unsafe authenticated requests.
    - Returns `None` from `authenticate_header` so unauthenticated requests
      always map to `403 AUTHENTICATION_REQUIRED` (never `401`).
    - Note: Request authentication validates identity at entry, but mutation
      use cases MUST still enter `authorized_session(...)` to hold Rank 1/2
      locks through commit.
    """

    def authenticate(
        self,
        request: Any,
    ) -> tuple[User, AuthorizedSession] | None:
        django_request = getattr(request, "_request", request)
        session_key = django_request.COOKIES.get(settings.SESSION_COOKIE_NAME)
        if not session_key:
            return None

        try:
            auth_session = validate_session(session_key=session_key)
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc

        user = User.objects.filter(id=auth_session.user_id, is_active=True).first()
        if user is None:
            raise AuthenticationRequiredAPIError()

        if request.method not in SAFE_METHODS:
            enforce_django_csrf(request)

        return (user, auth_session)

    def authenticate_header(self, request: Any) -> None:
        return None
