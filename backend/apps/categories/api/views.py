"""Categories API views (list, create, rename, and preliminary delete)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from rest_framework import exceptions as drf_exceptions
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.sessions import SessionAuthenticationError, renew_session_activity
from apps.categories.api.serializers import (
    enforce_bounded_category_body,
    validate_category_write_payload,
)
from apps.categories.services import (
    CategoryNotFoundError,
    CategoryValidationError,
    CategoryVersionConflictError,
    create_owned_category,
    delete_owned_category,
    list_owned_categories,
    rename_owned_category,
)
from apps.core.common.api.cookies import (
    apply_authenticated_session_cookie,
    detach_django_session_middleware,
)
from apps.core.common.api.errors import (
    AuthenticationRequiredAPIError,
    DataUnavailableAPIError,
    IdempotencyKeyReusedAPIError,
    ResourceNotFoundAPIError,
    VersionConflictAPIError,
)
from apps.core.common.api.versions import extract_expected_version
from apps.core.idempotency import (
    IdempotencyConfigurationError,
    IdempotencyKeyExpiredError,
    IdempotencyKeyReusedError,
    extract_idempotency_key,
)


def _parse_category_uuid(raw_id: str) -> UUID:
    try:
        return UUID(str(raw_id))
    except ValueError as exc:
        raise ResourceNotFoundAPIError() from exc


class CategoryCollectionView(APIView):
    """GET & POST /api/v1/categories/ — Owner-scoped category list and create."""

    def get(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        try:
            categories = list_owned_categories(session_key=auth_session.session_key)
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc

        renewed = renew_session_activity(session_key=auth_session.session_key)
        detach_django_session_middleware(request)

        response = Response(
            {"results": [cat.to_wire() for cat in categories]},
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

    def post(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        idempotency_key = extract_idempotency_key(request)
        enforce_bounded_category_body(request)
        validated = validate_category_write_payload(request.data)

        try:
            outcome = create_owned_category(
                session_key=auth_session.session_key,
                idempotency_key=idempotency_key,
                name=validated.name,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except CategoryValidationError as exc:
            raise drf_exceptions.ValidationError({exc.field: [exc.message]}) from exc
        except (IdempotencyKeyReusedError, IdempotencyKeyExpiredError) as exc:
            raise IdempotencyKeyReusedAPIError(str(exc)) from exc
        except IdempotencyConfigurationError as exc:
            raise DataUnavailableAPIError() from exc

        renewed = renew_session_activity(session_key=auth_session.session_key)
        detach_django_session_middleware(request)

        headers = {"Cache-Control": "no-store", **outcome.headers}
        response = Response(
            outcome.body,
            status=outcome.status_code,
            headers=headers,
        )
        if renewed is not None:
            apply_authenticated_session_cookie(
                response,
                session_key=renewed.session_key,
                expires_at=renewed.idle_expires_at,
            )
        return response


class CategoryDetailView(APIView):
    """PATCH & DELETE /api/v1/categories/{category_id}/ — Rename & delete."""

    def patch(self, request: Any, category_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_category_uuid(category_id)
        expected_version = extract_expected_version(request)
        enforce_bounded_category_body(request)
        validated = validate_category_write_payload(request.data)

        try:
            updated = rename_owned_category(
                session_key=auth_session.session_key,
                category_id=parsed_id,
                expected_version=expected_version,
                name=validated.name,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except CategoryNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc
        except CategoryVersionConflictError as exc:
            raise VersionConflictAPIError(current_version=exc.current_version) from exc
        except CategoryValidationError as exc:
            raise drf_exceptions.ValidationError({exc.field: [exc.message]}) from exc

        renewed = renew_session_activity(session_key=auth_session.session_key)
        detach_django_session_middleware(request)

        response = Response(
            updated.to_wire(),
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

    def delete(self, request: Any, category_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_category_uuid(category_id)
        expected_version = extract_expected_version(request)
        idempotency_key = extract_idempotency_key(request)

        try:
            outcome = delete_owned_category(
                session_key=auth_session.session_key,
                category_id=parsed_id,
                expected_version=expected_version,
                idempotency_key=idempotency_key,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except CategoryNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc
        except CategoryVersionConflictError as exc:
            raise VersionConflictAPIError(current_version=exc.current_version) from exc
        except (IdempotencyKeyReusedError, IdempotencyKeyExpiredError) as exc:
            raise IdempotencyKeyReusedAPIError(str(exc)) from exc
        except IdempotencyConfigurationError as exc:
            raise DataUnavailableAPIError() from exc

        renewed = renew_session_activity(session_key=auth_session.session_key)
        detach_django_session_middleware(request)

        headers = {"Cache-Control": "no-store", **outcome.headers}
        response = Response(
            status=outcome.status_code,
            headers=headers,
        )
        if renewed is not None:
            apply_authenticated_session_cookie(
                response,
                session_key=renewed.session_key,
                expires_at=renewed.idle_expires_at,
            )
        return response
