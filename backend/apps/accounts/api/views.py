"""Accounts API views (A03a CSRF bootstrap + A04 registration)."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.middleware.csrf import get_token
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.api.serializers import (
    enforce_bounded_body,
    serialize_account,
    validate_register_payload,
)
from apps.accounts.rate_limits import (
    REGISTRATION_EMAIL_POLICY,
    REGISTRATION_IP_POLICY,
    RateBucketRequest,
    RateLimitConfigurationError,
    reserve_rate_budget,
)
from apps.accounts.services import DuplicateEmailError
from apps.accounts.sessions import register_account_with_session
from apps.core.common.api.cookies import (
    apply_authenticated_session_cookie,
    detach_django_session_middleware,
    get_client_ip,
    rotate_csrf_for_response,
)
from apps.core.common.api.csrf import EnforcePublicCsrfMixin
from apps.core.common.api.errors import (
    DataUnavailableAPIError,
    RegistrationRejectedAPIError,
)


class CsrfBootstrapView(APIView):
    """GET /api/v1/auth/csrf/ — Public masked CSRF token bootstrap.

    Uses Django's native `get_token()` so `CsrfViewMiddleware` sets the
    HttpOnly CSRF cookie without creating a Django session.
    """

    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]

    def get(self, request: Any) -> Response:
        django_request = getattr(request, "_request", request)
        csrf_token = get_token(django_request)
        return Response(
            {"csrf_token": csrf_token},
            status=status.HTTP_200_OK,
            headers={"Cache-Control": "no-store"},
        )


class RegisterView(EnforcePublicCsrfMixin, APIView):
    """POST /api/v1/auth/register/ — Register and auto-authenticate new account."""

    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]

    def post(self, request: Any) -> Response:
        enforce_bounded_body(request)
        validated = validate_register_payload(request.data)

        client_ip = get_client_ip(request)
        rate_requests: list[RateBucketRequest] = [
            RateBucketRequest(REGISTRATION_EMAIL_POLICY, validated.email),
        ]
        if client_ip:
            rate_requests.append(
                RateBucketRequest(REGISTRATION_IP_POLICY, client_ip),
            )

        # Rank 0: Reserve rate budget in independent committed tx BEFORE Argon2.
        try:
            reserve_rate_budget(rate_requests)
        except RateLimitConfigurationError as exc:
            raise DataUnavailableAPIError() from exc

        django_request = getattr(request, "_request", request)
        prior_session_key = django_request.COOKIES.get(settings.SESSION_COOKIE_NAME)

        try:
            registered = register_account_with_session(
                email=validated.email,
                password=validated.password,
                prior_session_key=prior_session_key,
            )
        except DuplicateEmailError as exc:
            raise RegistrationRejectedAPIError() from exc

        # Commit succeeded: detach SessionMiddleware, rotate CSRF, emit cookie.
        detach_django_session_middleware(request)
        new_csrf_token = rotate_csrf_for_response(request)

        response = Response(
            {
                "account": serialize_account(registered.user),
                "csrf_token": new_csrf_token,
            },
            status=status.HTTP_201_CREATED,
            headers={"Cache-Control": "no-store"},
        )
        apply_authenticated_session_cookie(
            response,
            session_key=registered.session.session_key,
            expires_at=registered.session.idle_expires_at,
        )
        return response
