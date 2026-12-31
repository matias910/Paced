"""Tasks and standalone workspace API views."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from rest_framework import exceptions as drf_exceptions
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.sessions import SessionAuthenticationError, renew_session_activity
from apps.core.common.api.cookies import (
    apply_authenticated_session_cookie,
    detach_django_session_middleware,
)
from apps.core.common.api.errors import (
    AuthenticationRequiredAPIError,
    DataUnavailableAPIError,
    IdempotencyKeyReusedAPIError,
    ReminderIncompatibleAPIError,
    ResourceNotFoundAPIError,
    VersionConflictAPIError,
)
from apps.core.common.api.timezones import extract_display_timezone
from apps.core.common.api.versions import extract_expected_version
from apps.core.idempotency import (
    IdempotencyConfigurationError,
    IdempotencyKeyExpiredError,
    IdempotencyKeyReusedError,
    extract_idempotency_key,
)
from apps.tasks.api.serializers import (
    enforce_bounded_task_body,
    validate_task_create_payload,
    validate_task_patch_payload,
)
from apps.tasks.services import (
    TaskNotFoundError,
    TaskReminderIncompatibleError,
    TaskValidationError,
    TaskVersionConflictError,
    complete_standalone_task,
    create_standalone_task,
    delete_standalone_task,
    duplicate_task_draft,
    edit_standalone_task,
    get_owned_task,
    list_inbox_tasks,
    list_standalone_activities,
    reopen_standalone_task,
)


def _parse_task_uuid(raw_id: str) -> UUID:
    try:
        return UUID(str(raw_id))
    except ValueError as exc:
        raise ResourceNotFoundAPIError() from exc


class TaskCollectionView(APIView):
    """POST /api/v1/tasks/?timezone=<IANA> — Create independent task."""

    def post(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        tz_name, tz_info = extract_display_timezone(request)
        idempotency_key = extract_idempotency_key(request)
        enforce_bounded_task_body(request)

        try:
            validated = validate_task_create_payload(request.data)
        except TaskReminderIncompatibleError as exc:
            raise ReminderIncompatibleAPIError(str(exc)) from exc

        try:
            outcome = create_standalone_task(
                session_key=auth_session.session_key,
                idempotency_key=idempotency_key,
                display_timezone=tz_name,
                display_tz=tz_info,
                raw_fingerprint_payload=validated.fingerprint_payload,
                title=validated.title,
                description=validated.description,
                category_id=validated.category_id,
                priority=validated.priority,
                effort=validated.effort,
                schedule=validated.schedule,
                reminder=validated.reminder,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except TaskReminderIncompatibleError as exc:
            raise ReminderIncompatibleAPIError(str(exc)) from exc
        except TaskValidationError as exc:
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


class TaskDetailView(APIView):
    """GET, PATCH, and DELETE /api/v1/tasks/{task_id}/."""

    def get(self, request: Any, task_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_task_uuid(task_id)
        _, tz_info = extract_display_timezone(request)

        try:
            payload = get_owned_task(
                session_key=auth_session.session_key,
                task_id=parsed_id,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except TaskNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc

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

    def patch(self, request: Any, task_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_task_uuid(task_id)
        _, tz_info = extract_display_timezone(request)
        expected_version = extract_expected_version(request)
        enforce_bounded_task_body(request)

        try:
            validated = validate_task_patch_payload(request.data)
        except TaskReminderIncompatibleError as exc:
            raise ReminderIncompatibleAPIError(str(exc)) from exc

        try:
            payload = edit_standalone_task(
                session_key=auth_session.session_key,
                task_id=parsed_id,
                expected_version=expected_version,
                display_tz=tz_info,
                title=validated.title,
                description=validated.description,
                category_id=validated.category_id,
                priority=validated.priority,
                effort=validated.effort,
                schedule=validated.schedule,
                reminder=validated.reminder,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except TaskNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc
        except TaskVersionConflictError as exc:
            raise VersionConflictAPIError(current_version=exc.current_version) from exc
        except TaskReminderIncompatibleError as exc:
            raise ReminderIncompatibleAPIError(str(exc)) from exc
        except TaskValidationError as exc:
            raise drf_exceptions.ValidationError({exc.field: [exc.message]}) from exc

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

    def delete(self, request: Any, task_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_task_uuid(task_id)
        expected_version = extract_expected_version(request)
        idempotency_key = extract_idempotency_key(request)

        try:
            outcome = delete_standalone_task(
                session_key=auth_session.session_key,
                task_id=parsed_id,
                expected_version=expected_version,
                idempotency_key=idempotency_key,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except TaskNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc
        except TaskVersionConflictError as exc:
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


class TaskCompleteView(APIView):
    """POST /api/v1/tasks/{task_id}/complete/?timezone=<IANA>."""

    def post(self, request: Any, task_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_task_uuid(task_id)
        _, tz_info = extract_display_timezone(request)
        expected_version = extract_expected_version(request)

        try:
            payload = complete_standalone_task(
                session_key=auth_session.session_key,
                task_id=parsed_id,
                expected_version=expected_version,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except TaskNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc
        except TaskVersionConflictError as exc:
            raise VersionConflictAPIError(current_version=exc.current_version) from exc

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


class TaskReopenView(APIView):
    """POST /api/v1/tasks/{task_id}/reopen/?timezone=<IANA>."""

    def post(self, request: Any, task_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_task_uuid(task_id)
        _, tz_info = extract_display_timezone(request)
        expected_version = extract_expected_version(request)

        try:
            payload = reopen_standalone_task(
                session_key=auth_session.session_key,
                task_id=parsed_id,
                expected_version=expected_version,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except TaskNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc
        except TaskVersionConflictError as exc:
            raise VersionConflictAPIError(current_version=exc.current_version) from exc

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


class TaskDuplicateDraftView(APIView):
    """GET /api/v1/tasks/{task_id}/duplicate-draft/?timezone=<IANA>."""

    def get(self, request: Any, task_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_task_uuid(task_id)
        _, tz_info = extract_display_timezone(request)

        try:
            payload = duplicate_task_draft(
                session_key=auth_session.session_key,
                task_id=parsed_id,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except TaskNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc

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


class InboxView(APIView):
    """GET /api/v1/inbox/?timezone=<IANA> — List unscheduled independent tasks."""

    def get(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        tz_name, tz_info = extract_display_timezone(request)

        try:
            payload = list_inbox_tasks(
                session_key=auth_session.session_key,
                display_timezone=tz_name,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc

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


class ActivitiesView(APIView):
    """GET /api/v1/activities/?timezone=<IANA> — Standalone tasks projection."""

    def get(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        tz_name, tz_info = extract_display_timezone(request)

        try:
            payload = list_standalone_activities(
                session_key=auth_session.session_key,
                display_timezone=tz_name,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc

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
