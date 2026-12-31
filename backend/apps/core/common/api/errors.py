"""Structured API error responses, CSRF failure view, and DRF exception mapping."""

from __future__ import annotations

from typing import Any

from django.db import DatabaseError
from django.http import Http404, HttpRequest, JsonResponse
from rest_framework import exceptions as drf_exceptions
from rest_framework import status
from rest_framework.response import Response


class PacedAPIError(Exception):
    """Typed API error mapped to Paced's structured error envelope."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers or {}
        super().__init__(f"{code}: {message}")


class CsrfFailedAPIError(PacedAPIError):
    """Structured 403 CSRF_FAILED error."""

    def __init__(
        self,
        message: str = "CSRF verification failed. Refresh and try again.",
    ) -> None:
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            code="CSRF_FAILED",
            message=message,
        )


class AuthenticationRequiredAPIError(PacedAPIError):
    """Structured 403 AUTHENTICATION_REQUIRED error (never 401 per API07)."""

    def __init__(
        self,
        message: str = "Authentication is required to access this resource.",
    ) -> None:
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            code="AUTHENTICATION_REQUIRED",
            message=message,
        )


class ForbiddenAPIError(PacedAPIError):
    """Structured 403 FORBIDDEN error for authorized but disallowed actions."""

    def __init__(
        self,
        message: str = "You do not have permission to perform this action.",
    ) -> None:
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            code="FORBIDDEN",
            message=message,
        )


class RegistrationRejectedAPIError(PacedAPIError):
    """Generic 400 REGISTRATION_REJECTED error without confirming email existence."""

    def __init__(
        self,
        message: str = (
            "Unable to complete registration. If you already have an account, "
            "try logging in or recovering your password."
        ),
    ) -> None:
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="REGISTRATION_REJECTED",
            message=message,
        )


class InvalidCredentialsAPIError(PacedAPIError):
    """Generic 403 INVALID_CREDENTIALS error for login failures."""

    def __init__(
        self,
        message: str = "Invalid email or password.",
    ) -> None:
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            code="INVALID_CREDENTIALS",
            message=message,
        )


class RecoveryInvalidAPIError(PacedAPIError):
    """Neutral 403 RECOVERY_INVALID error for invalid, expired, or decoy codes."""

    def __init__(
        self,
        message: str = "Recovery code is invalid or has expired.",
    ) -> None:
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            code="RECOVERY_INVALID",
            message=message,
        )


class ResetGrantInvalidAPIError(PacedAPIError):
    """Neutral 403 RESET_GRANT_INVALID error for missing, invalid, or expired grants."""

    def __init__(
        self,
        message: str = "Password reset authorization is invalid or has expired.",
    ) -> None:
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            code="RESET_GRANT_INVALID",
            message=message,
        )


class DataUnavailableAPIError(PacedAPIError):
    """Structured 503 DATA_UNAVAILABLE error when backend service is unavailable."""

    def __init__(
        self,
        message: str = "Service is temporarily unavailable. Please try again later.",
    ) -> None:
        super().__init__(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="DATA_UNAVAILABLE",
            message=message,
        )


class ResourceNotFoundAPIError(PacedAPIError):
    """Structured 404 RESOURCE_NOT_FOUND (missing or foreign-owner resource)."""

    def __init__(
        self,
        message: str = "The requested resource was not found.",
    ) -> None:
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            code="RESOURCE_NOT_FOUND",
            message=message,
        )


class IdempotencyKeyRequiredAPIError(PacedAPIError):
    """Structured 400 IDEMPOTENCY_KEY_REQUIRED error."""

    def __init__(
        self,
        message: str = (
            "A valid Idempotency-Key header (1 to 128 characters) is required."
        ),
    ) -> None:
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="IDEMPOTENCY_KEY_REQUIRED",
            message=message,
        )


class IdempotencyKeyReusedAPIError(PacedAPIError):
    """Structured 409 IDEMPOTENCY_KEY_REUSED error."""

    def __init__(
        self,
        message: str = (
            "This Idempotency-Key was already used for a different or expired request."
        ),
    ) -> None:
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            code="IDEMPOTENCY_KEY_REUSED",
            message=message,
        )


class ExpectedVersionRequiredAPIError(PacedAPIError):
    """Structured 400 EXPECTED_VERSION_REQUIRED error."""

    def __init__(
        self,
        message: str = (
            "A valid positive decimal X-Expected-Version header is required."
        ),
    ) -> None:
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="EXPECTED_VERSION_REQUIRED",
            message=message,
        )


class VersionConflictAPIError(PacedAPIError):
    """Structured 409 VERSION_CONFLICT error with optional current decimal version."""

    def __init__(
        self,
        message: str = (
            "The resource was modified by another request. Refresh and review."
        ),
        *,
        current_version: int | None = None,
    ) -> None:
        details: dict[str, Any] | None = None
        if current_version is not None:
            details = {"current_version": str(current_version)}
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            code="VERSION_CONFLICT",
            message=message,
            details=details,
        )


class ReminderIncompatibleAPIError(PacedAPIError):
    """Structured 400 REMINDER_INCOMPATIBLE error."""

    def __init__(
        self,
        message: str = "Reminder configuration is incompatible with the task schedule.",
    ) -> None:
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="REMINDER_INCOMPATIBLE",
            message=message,
        )


class OccurrenceRefRequiredAPIError(PacedAPIError):
    """Structured 400 OCCURRENCE_REF_REQUIRED error."""

    def __init__(
        self,
        message: str = "A valid occurrence_ref query parameter is required.",
    ) -> None:
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="OCCURRENCE_REF_REQUIRED",
            message=message,
        )


class OccurrenceRefStaleAPIError(PacedAPIError):
    """Structured 409 OCCURRENCE_REF_STALE error."""

    def __init__(
        self,
        message: str = (
            "Occurrence reference is stale or no longer valid. Refresh and try again."
        ),
    ) -> None:
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            code="OCCURRENCE_REF_STALE",
            message=message,
        )


class RecurrenceMappingAmbiguousAPIError(PacedAPIError):
    """Structured 409 RECURRENCE_MAPPING_AMBIGUOUS error (FR01 fail-closed)."""

    def __init__(
        self,
        message: str = (
            "Recurrence provenance mapping is ambiguous or unsupported; "
            "operation failed closed."
        ),
    ) -> None:
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            code="RECURRENCE_MAPPING_AMBIGUOUS",
            message=message,
        )


class PlanStaleAPIError(PacedAPIError):
    """Structured 409 PLAN_STALE error when plan expired or impact drifted."""

    def __init__(
        self,
        message: str = (
            "Previewed impact changed or plan expired before commit; "
            "generate a fresh plan."
        ),
    ) -> None:
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            code="PLAN_STALE",
            message=message,
        )


class CursorStaleAPIError(PacedAPIError):
    """Structured 409 CURSOR_STALE error for expired, invalid, or drifted cursors."""

    def __init__(
        self,
        message: str = (
            "Cursor is expired, invalid, or no longer matches the current projection."
        ),
    ) -> None:
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            code="CURSOR_STALE",
            message=message,
        )


class SeriesStoppedAPIError(PacedAPIError):
    """Structured 409 SERIES_STOPPED error (PD-01 Option A)."""

    def __init__(
        self,
        message: str = (
            "A stopped recurring series cannot be resumed or extended; "
            "create a new series instead."
        ),
    ) -> None:
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            code="SERIES_STOPPED",
            message=message,
        )


def build_error_payload(
    *,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": code,
        "message": message,
    }
    if details is not None:
        payload["details"] = details
    return payload


def api_error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> Response:
    response_headers = {"Cache-Control": "no-store"}
    if headers:
        response_headers.update(headers)
    return Response(
        build_error_payload(code=code, message=message, details=details),
        status=status_code,
        headers=response_headers,
    )


def csrf_failure_view(request: HttpRequest, reason: str = "") -> JsonResponse:
    """Django CSRF_FAILURE_VIEW returning structured 403 CSRF_FAILED JSON.

    Never echoes internal CSRF failure reasons, tokens, or HTML error pages.
    """
    del request, reason
    response = JsonResponse(
        build_error_payload(
            code="CSRF_FAILED",
            message="CSRF verification failed. Refresh and try again.",
        ),
        status=status.HTTP_403_FORBIDDEN,
    )
    response["Cache-Control"] = "no-store"
    return response


def _normalize_validation_details(detail: Any) -> dict[str, list[str]]:
    if isinstance(detail, dict):
        normalized: dict[str, list[str]] = {}
        for key, value in detail.items():
            if isinstance(value, list):
                normalized[str(key)] = [str(item) for item in value]
            elif isinstance(value, dict):
                nested = _normalize_validation_details(value)
                for nested_key, nested_vals in nested.items():
                    normalized[f"{key}.{nested_key}"] = nested_vals
            else:
                normalized[str(key)] = [str(value)]
        return normalized
    if isinstance(detail, list):
        return {"non_field_errors": [str(item) for item in detail]}
    return {"non_field_errors": [str(detail)]}


def paced_exception_handler(
    exc: Exception,
    context: dict[str, Any],
) -> Response | None:
    """Map typed Paced errors and DRF exceptions to API07 structured JSON."""
    if isinstance(exc, PacedAPIError):
        return api_error_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            details=exc.details,
            headers=exc.headers,
        )

    if isinstance(
        exc,
        (drf_exceptions.NotAuthenticated, drf_exceptions.AuthenticationFailed),
    ):
        return api_error_response(
            status_code=status.HTTP_403_FORBIDDEN,
            code="AUTHENTICATION_REQUIRED",
            message="Authentication is required to access this resource.",
        )

    if isinstance(exc, drf_exceptions.PermissionDenied):
        if "csrf" in str(exc).lower():
            return api_error_response(
                status_code=status.HTTP_403_FORBIDDEN,
                code="CSRF_FAILED",
                message="CSRF verification failed. Refresh and try again.",
            )
        return api_error_response(
            status_code=status.HTTP_403_FORBIDDEN,
            code="FORBIDDEN",
            message="You do not have permission to perform this action.",
        )

    if isinstance(exc, drf_exceptions.ValidationError):
        return api_error_response(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="VALIDATION_ERROR",
            message="The request contains invalid input.",
            details=_normalize_validation_details(exc.detail),
        )

    if isinstance(exc, (Http404, drf_exceptions.NotFound)):
        return api_error_response(
            status_code=status.HTTP_404_NOT_FOUND,
            code="RESOURCE_NOT_FOUND",
            message="The requested resource was not found.",
        )

    if isinstance(exc, DatabaseError):
        return api_error_response(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="DATA_UNAVAILABLE",
            message="Service is temporarily unavailable. Please try again later.",
        )

    from rest_framework.views import exception_handler as drf_exception_handler

    response = drf_exception_handler(exc, context)
    if response is None:
        return None

    status_code = response.status_code
    if status_code == status.HTTP_400_BAD_REQUEST:
        code = "VALIDATION_ERROR"
        message = "The request could not be processed."
    elif status_code == status.HTTP_403_FORBIDDEN:
        code = "FORBIDDEN"
        message = "You do not have permission to perform this action."
    elif status_code == status.HTTP_429_TOO_MANY_REQUESTS:
        code = "RATE_LIMIT_EXCEEDED"
        message = "Too many requests. Please try again later."
    else:
        code = "INTERNAL_ERROR" if status_code >= 500 else "VALIDATION_ERROR"
        message = "The request could not be processed."

    extra_headers: dict[str, str] = {}
    if "Retry-After" in response:
        extra_headers["Retry-After"] = response["Retry-After"]

    return api_error_response(
        status_code=status_code,
        code=code,
        message=message,
        headers=extra_headers,
    )
