"""Accounts API views (CSRF bootstrap, registration, login, logout, account)."""

from __future__ import annotations

import math
from typing import Any

from django.conf import settings
from django.middleware.csrf import get_token
from django.utils import timezone
from rest_framework import exceptions as drf_exceptions
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.api.serializers import (
    enforce_bounded_body,
    serialize_account,
    validate_change_password_payload,
    validate_delete_account_payload,
    validate_login_payload,
    validate_recovery_cancel_payload,
    validate_recovery_request_payload,
    validate_recovery_reset_payload,
    validate_recovery_verify_payload,
    validate_register_payload,
)
from apps.accounts.models import User
from apps.accounts.rate_limits import (
    CHANGE_PASSWORD_ACCOUNT_POLICY,
    CHANGE_PASSWORD_IP_POLICY,
    DELETE_ACCOUNT_IP_POLICY,
    DELETE_ACCOUNT_POLICY,
    LOGIN_EMAIL_POLICY,
    LOGIN_IP_POLICY,
    RECOVERY_EMAIL_POLICY,
    RECOVERY_IP_POLICY,
    RECOVERY_RESET_GRANT_POLICY,
    RECOVERY_RESET_IP_POLICY,
    RECOVERY_VERIFY_IP_POLICY,
    REGISTRATION_EMAIL_POLICY,
    REGISTRATION_IP_POLICY,
    RateBucketRequest,
    RateLimitConfigurationError,
    RateLimitExceededError,
    RateScopeKind,
    reserve_rate_budget,
    settle_rate_bucket_reservation,
)
from apps.accounts.recovery import (
    RECOVERY_CHALLENGE_TTL,
    RECOVERY_RESEND_COOLDOWN,
    RESET_GRANT_TTL,
    RecoveryChallengeInvalidError,
    ResetGrantInvalidError,
    cancel_recovery_challenge,
    consume_reset_grant_and_reset_password,
    request_recovery_challenge,
    verify_recovery_challenge,
)
from apps.accounts.recovery_crypto import RecoveryCryptoConfigurationError
from apps.accounts.services import AccountValidationError, DuplicateEmailError
from apps.accounts.sessions import (
    InvalidCurrentPasswordError,
    SessionAuthenticationError,
    authorized_session,
    change_account_password,
    delete_account_permanently,
    issue_authenticated_session,
    logout_current_session,
    register_account_with_session,
    renew_session_activity,
)
from apps.core.common.api.cookies import (
    apply_authenticated_session_cookie,
    detach_django_session_middleware,
    expire_session_cookie,
    get_client_ip,
    rotate_csrf_for_response,
)
from apps.core.common.api.csrf import EnforcePublicCsrfMixin
from apps.core.common.api.errors import (
    AuthenticationRequiredAPIError,
    DataUnavailableAPIError,
    InvalidCredentialsAPIError,
    RecoveryInvalidAPIError,
    RegistrationRejectedAPIError,
    ResetGrantInvalidAPIError,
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


class LoginView(EnforcePublicCsrfMixin, APIView):
    """POST /api/v1/auth/login/ — Authenticate with email and password."""

    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]

    def post(self, request: Any) -> Response:
        enforce_bounded_body(request)
        validated = validate_login_payload(request.data)

        client_ip = get_client_ip(request)
        rate_requests: list[RateBucketRequest] = [
            RateBucketRequest(LOGIN_EMAIL_POLICY, validated.email),
        ]
        if client_ip:
            rate_requests.append(
                RateBucketRequest(LOGIN_IP_POLICY, client_ip),
            )

        # Rank 0: Reserve login budgets BEFORE Argon2id verification.
        try:
            reservation = reserve_rate_budget(rate_requests)
        except RateLimitConfigurationError as exc:
            raise DataUnavailableAPIError() from exc

        django_request = getattr(request, "_request", request)
        prior_session_key = django_request.COOKIES.get(settings.SESSION_COOKIE_NAME)

        try:
            issued = issue_authenticated_session(
                email=validated.email,
                password=validated.password,
                prior_session_key=prior_session_key,
                update_last_login=True,
            )
        except SessionAuthenticationError as exc:
            raise InvalidCredentialsAPIError() from exc

        # Settle ONLY this request's own one-use target email reservation once so
        # the 5/15m target failure budget tracks failed attempts while IP 30/15m
        # remains charged.
        email_settlement = reservation.settlements_by_scope.get(
            RateScopeKind.EMAIL_DIGEST
        )
        if email_settlement is not None:
            settle_rate_bucket_reservation(email_settlement)

        user = User.objects.only("id", "email").get(id=issued.user_id)

        detach_django_session_middleware(request)
        new_csrf_token = rotate_csrf_for_response(request)

        response = Response(
            {
                "account": serialize_account(user),
                "csrf_token": new_csrf_token,
            },
            status=status.HTTP_200_OK,
            headers={"Cache-Control": "no-store"},
        )
        apply_authenticated_session_cookie(
            response,
            session_key=issued.session_key,
            expires_at=issued.idle_expires_at,
        )
        return response


class LogoutView(APIView):
    """POST /api/v1/auth/logout/ — Revoke current session and expire cookie."""

    def post(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        destroyed = logout_current_session(session_key=auth_session.session_key)
        if not destroyed:
            raise AuthenticationRequiredAPIError()

        detach_django_session_middleware(request)
        rotate_csrf_for_response(request)

        response = Response(
            status=status.HTTP_204_NO_CONTENT,
            headers={"Cache-Control": "no-store"},
        )
        expire_session_cookie(response)
        return response


class RecoveryRequestView(EnforcePublicCsrfMixin, APIView):
    """POST /api/v1/auth/recovery/request/ — Neutral real/decoy recovery request."""

    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]

    def post(self, request: Any) -> Response:
        enforce_bounded_body(request)
        validated = validate_recovery_request_payload(request.data)

        client_ip = get_client_ip(request)
        rate_requests: list[RateBucketRequest] = [
            RateBucketRequest(RECOVERY_EMAIL_POLICY, validated.email),
        ]
        if client_ip:
            rate_requests.append(RateBucketRequest(RECOVERY_IP_POLICY, client_ip))

        try:
            reserve_rate_budget(rate_requests)
            result = request_recovery_challenge(email=validated.email)
        except (RateLimitConfigurationError, RecoveryCryptoConfigurationError) as exc:
            raise DataUnavailableAPIError() from exc

        if result.cooldown_active:
            remaining = max(
                1,
                math.ceil((result.resend_after - timezone.now()).total_seconds()),
            )
            raise RateLimitExceededError(retry_after_seconds=remaining)

        detach_django_session_middleware(request)
        return Response(
            {
                "challenge_id": str(result.challenge_id),
                "expires_in_seconds": int(RECOVERY_CHALLENGE_TTL.total_seconds()),
                "resend_after_seconds": int(RECOVERY_RESEND_COOLDOWN.total_seconds()),
                "message": "If the account is eligible, a recovery code will be sent.",
            },
            status=status.HTTP_202_ACCEPTED,
            headers={"Cache-Control": "no-store"},
        )


class RecoveryVerifyView(EnforcePublicCsrfMixin, APIView):
    """POST /api/v1/auth/recovery/verify/ — Verify 6-digit code and issue grant."""

    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]

    def post(self, request: Any) -> Response:
        enforce_bounded_body(request)
        validated = validate_recovery_verify_payload(request.data)

        client_ip = get_client_ip(request)
        if client_ip:
            try:
                reserve_rate_budget(
                    [RateBucketRequest(RECOVERY_VERIFY_IP_POLICY, client_ip)]
                )
            except RateLimitConfigurationError as exc:
                raise DataUnavailableAPIError() from exc

        try:
            grant = verify_recovery_challenge(
                challenge_id=validated.challenge_id,
                code=validated.code,
            )
        except RecoveryCryptoConfigurationError as exc:
            raise DataUnavailableAPIError() from exc
        except RecoveryChallengeInvalidError as exc:
            raise RecoveryInvalidAPIError() from exc

        detach_django_session_middleware(request)
        return Response(
            {
                "reset_grant": grant.raw_grant,
                "expires_in_seconds": int(RESET_GRANT_TTL.total_seconds()),
            },
            status=status.HTTP_200_OK,
            headers={"Cache-Control": "no-store"},
        )


class RecoveryResetView(EnforcePublicCsrfMixin, APIView):
    """POST /api/v1/auth/recovery/reset/ — Consume X-Reset-Grant and reset password."""

    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]

    def post(self, request: Any) -> Response:
        # Never allow reset grants in URL query parameters.
        if any(
            k in request.query_params
            for k in ("reset_grant", "grant", "token", "X-Reset-Grant")
        ):
            raise drf_exceptions.ValidationError(
                {
                    "non_field_errors": [
                        "Reset grants must be sent in the X-Reset-Grant header, "
                        "never in URLs."
                    ]
                }
            )

        raw_grant = str(request.META.get("HTTP_X_RESET_GRANT", "")).strip()
        if not raw_grant:
            raise ResetGrantInvalidAPIError()

        enforce_bounded_body(request)
        validated = validate_recovery_reset_payload(request.data)

        client_ip = get_client_ip(request)
        rate_requests: list[RateBucketRequest] = [
            RateBucketRequest(RECOVERY_RESET_GRANT_POLICY, raw_grant),
        ]
        if client_ip:
            rate_requests.append(RateBucketRequest(RECOVERY_RESET_IP_POLICY, client_ip))

        try:
            reserve_rate_budget(rate_requests)
            consume_reset_grant_and_reset_password(
                raw_grant=raw_grant,
                new_password=validated.new_password,
            )
        except (RateLimitConfigurationError, RecoveryCryptoConfigurationError) as exc:
            raise DataUnavailableAPIError() from exc
        except ResetGrantInvalidError as exc:
            raise ResetGrantInvalidAPIError() from exc
        except AccountValidationError as exc:
            raise drf_exceptions.ValidationError(
                {"new_password": [exc.message]}
            ) from exc

        # If the browser holds a current session cookie (even for an unrelated user),
        # clear only that current browser session so the browser signs out cleanly.
        current_session_key = request.COOKIES.get(settings.SESSION_COOKIE_NAME)
        if current_session_key:
            logout_current_session(session_key=current_session_key)

        detach_django_session_middleware(request)
        rotate_csrf_for_response(request)

        response = Response(
            status=status.HTTP_204_NO_CONTENT,
            headers={"Cache-Control": "no-store"},
        )
        expire_session_cookie(response)
        return response


class RecoveryCancelView(EnforcePublicCsrfMixin, APIView):
    """POST /api/v1/auth/recovery/cancel/ — Neutral challenge & grant cancel."""

    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]

    def post(self, request: Any) -> Response:
        enforce_bounded_body(request)
        validated = validate_recovery_cancel_payload(request.data)

        client_ip = get_client_ip(request)
        if client_ip:
            try:
                reserve_rate_budget(
                    [RateBucketRequest(RECOVERY_VERIFY_IP_POLICY, client_ip)]
                )
            except RateLimitConfigurationError as exc:
                raise DataUnavailableAPIError() from exc

        cancel_recovery_challenge(challenge_id=validated.challenge_id)

        detach_django_session_middleware(request)
        return Response(
            status=status.HTTP_204_NO_CONTENT,
            headers={"Cache-Control": "no-store"},
        )


class AccountView(APIView):
    """GET /api/v1/account/ — Return authenticated owner identity & renew session."""

    def get(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        # Hold shared Rank 1 + Rank 2a/2b authorization locks through snapshot read.
        try:
            with authorized_session(session_key=auth_session.session_key) as ctx:
                user = User.objects.only("id", "email").get(id=ctx.user_id)
                payload = serialize_account(user)
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc

        # Renew session activity in a separate short transaction after accepted read.
        renewed = renew_session_activity(session_key=auth_session.session_key)

        detach_django_session_middleware(request)
        response = Response(
            payload,
            status=status.HTTP_200_OK,
            headers={"Cache-Control": "no-store"},
        )
        if renewed is not None:
            apply_authenticated_session_cookie(
                response,
                session_key=renewed.session_key,
                expires_at=renewed.idle_expires_at,
            )
        return response


class ChangePasswordView(APIView):
    """POST /api/v1/account/change-password/ — Replace password and revoke sessions."""

    def post(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        enforce_bounded_body(request)
        validated = validate_change_password_payload(request.data)

        # Rank 0: Independently committed atomic rate-budget reservation BEFORE hashing.
        client_ip = get_client_ip(request)
        rate_requests: list[RateBucketRequest] = [
            RateBucketRequest(
                policy=CHANGE_PASSWORD_ACCOUNT_POLICY,
                raw_identifier=str(auth_session.user_id),
                user_id=auth_session.user_id,
            ),
        ]
        if client_ip:
            rate_requests.append(
                RateBucketRequest(
                    policy=CHANGE_PASSWORD_IP_POLICY,
                    raw_identifier=client_ip,
                )
            )
        try:
            reservation = reserve_rate_budget(rate_requests)
        except RateLimitConfigurationError as exc:
            raise DataUnavailableAPIError() from exc

        try:
            change_account_password(
                session_key=auth_session.session_key,
                current_password=validated.current_password,
                new_password=validated.new_password,
            )
        except InvalidCurrentPasswordError as exc:
            raise drf_exceptions.ValidationError(
                {"current_password": [str(exc)]}
            ) from exc
        except AccountValidationError as exc:
            raise drf_exceptions.ValidationError(
                {"new_password": [exc.message]}
            ) from exc
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc

        # Successful password change settles this request's account failure budget.
        account_settlement = reservation.settlements_by_scope.get(RateScopeKind.ACCOUNT)
        if account_settlement is not None:
            settle_rate_bucket_reservation(account_settlement)

        detach_django_session_middleware(request)
        rotate_csrf_for_response(request)

        response = Response(
            status=status.HTTP_204_NO_CONTENT,
            headers={"Cache-Control": "no-store"},
        )
        expire_session_cookie(response)
        return response


class DeleteAccountView(APIView):
    """POST /api/v1/account/delete/ — Irreversibly delete authenticated account."""

    def post(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        enforce_bounded_body(request)
        validated = validate_delete_account_payload(request.data)

        client_ip = get_client_ip(request)
        rate_requests: list[RateBucketRequest] = [
            RateBucketRequest(
                policy=DELETE_ACCOUNT_POLICY,
                raw_identifier=str(auth_session.user_id),
                user_id=auth_session.user_id,
            ),
        ]
        if client_ip:
            rate_requests.append(
                RateBucketRequest(
                    policy=DELETE_ACCOUNT_IP_POLICY,
                    raw_identifier=client_ip,
                )
            )
        try:
            reserve_rate_budget(rate_requests)
        except RateLimitConfigurationError as exc:
            raise DataUnavailableAPIError() from exc

        try:
            delete_account_permanently(
                session_key=auth_session.session_key,
                current_password=validated.current_password,
            )
        except InvalidCurrentPasswordError as exc:
            raise drf_exceptions.ValidationError(
                {"current_password": [str(exc)]}
            ) from exc
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc

        detach_django_session_middleware(request)
        rotate_csrf_for_response(request)

        response = Response(
            status=status.HTTP_204_NO_CONTENT,
            headers={"Cache-Control": "no-store"},
        )
        expire_session_cookie(response)
        return response
