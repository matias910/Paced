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
    CursorStaleAPIError,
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
    reopen_standalone_task,
)
from apps.tasks.workspace import (
    CursorStaleError,
    WorkspaceValidationError,
    query_activities,
    query_inbox,
    query_overdue,
    query_overview,
    query_timeline,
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


def _workspace_get_response(request: Any, payload: dict[str, Any]) -> Response:
    auth_session = request.auth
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


class TimelineView(APIView):
    """GET /api/v1/timeline/?timezone=<IANA>&start_date=&end_date=."""

    def get(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()
        tz_name, tz_info = extract_display_timezone(request)
        try:
            payload = query_timeline(
                session_key=auth_session.session_key,
                display_timezone=tz_name,
                display_tz=tz_info,
                raw_start_date=request.query_params.get("start_date"),
                raw_end_date=request.query_params.get("end_date"),
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except WorkspaceValidationError as exc:
            raise drf_exceptions.ValidationError({exc.field: [exc.message]}) from exc
        return _workspace_get_response(request, payload)


class InboxView(APIView):
    """GET /api/v1/inbox/?timezone=<IANA> — Independent unscheduled pending tasks."""

    def get(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()
        tz_name, tz_info = extract_display_timezone(request)
        try:
            payload = query_inbox(
                session_key=auth_session.session_key,
                display_timezone=tz_name,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        return _workspace_get_response(request, payload)


class OverdueView(APIView):
    """GET /api/v1/overdue/?timezone=<IANA> — All eligible pending overdue items."""

    def get(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()
        tz_name, tz_info = extract_display_timezone(request)
        try:
            payload = query_overdue(
                session_key=auth_session.session_key,
                display_timezone=tz_name,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        return _workspace_get_response(request, payload)


class OverviewView(APIView):
    """GET /api/v1/overview/?timezone=<IANA> — Exact workspace-wide counters."""

    def get(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()
        tz_name, tz_info = extract_display_timezone(request)
        try:
            payload = query_overview(
                session_key=auth_session.session_key,
                display_timezone=tz_name,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        return _workspace_get_response(request, payload)


class ActivitiesView(APIView):
    """GET /api/v1/activities/?timezone=<IANA> — Bounded Tasks view + signed cursor."""

    def get(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()
        tz_name, tz_info = extract_display_timezone(request)
        qp = request.query_params
        try:
            payload = query_activities(
                session_key=auth_session.session_key,
                display_timezone=tz_name,
                display_tz=tz_info,
                search=qp.get("search"),
                category=qp.get("category"),
                priority=qp.get("priority"),
                effort=qp.get("effort"),
                status_filter=qp.get("status"),
                raw_start_date=qp.get("start_date"),
                raw_end_date=qp.get("end_date"),
                sort_by=qp.get("sort"),
                direction=qp.get("direction"),
                cursor=qp.get("cursor"),
                raw_page_size=qp.get("page_size"),
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except WorkspaceValidationError as exc:
            raise drf_exceptions.ValidationError({exc.field: [exc.message]}) from exc
        except CursorStaleError as exc:
            raise CursorStaleAPIError(str(exc)) from exc
        return _workspace_get_response(request, payload)
