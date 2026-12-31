"""Recurrence API views for R02-R04 (preview, create, resolve, complete, reopen)."""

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
    OccurrenceRefRequiredAPIError,
    OccurrenceRefStaleAPIError,
    PlanStaleAPIError,
    RecurrenceMappingAmbiguousAPIError,
    ReminderIncompatibleAPIError,
    ResourceNotFoundAPIError,
    SeriesStoppedAPIError,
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
from apps.tasks.api.plan_serializers import (
    validate_confirm_plan_payload,
    validate_edit_options_payload,
    validate_plan_request_payload,
)
from apps.tasks.api.recurrence_serializers import (
    validate_convert_to_series_payload,
    validate_preview_series_payload,
    validate_series_create_payload,
)
from apps.tasks.api.serializers import enforce_bounded_task_body
from apps.tasks.recurrence.deletions import (
    commit_occurrence_delete,
    commit_occurrence_detach,
    commit_stop_repeating,
)
from apps.tasks.recurrence.edits import commit_occurrence_edit
from apps.tasks.recurrence.lifecycle import (
    complete_occurrence,
    reopen_occurrence,
)
from apps.tasks.recurrence.plans import (
    PlanStaleError,
    SeriesStoppedError,
    get_occurrence_edit_options,
    plan_occurrence_mutation,
)
from apps.tasks.recurrence.resolver import (
    AmbiguousProvenanceError,
    OccurrenceNotFoundError,
    OccurrenceRefRequiredError,
    OccurrenceRefStaleError,
    duplicate_occurrence_draft,
    get_resolved_occurrence,
)
from apps.tasks.recurrence.services import (
    SeriesNotFoundError,
    convert_task_to_series,
    create_recurring_series,
    get_owned_series_summary,
    preview_recurring_series,
)
from apps.tasks.services import (
    TaskNotFoundError,
    TaskReminderIncompatibleError,
    TaskValidationError,
    TaskVersionConflictError,
)


def _parse_uuid_or_404(raw_id: str) -> UUID:
    try:
        return UUID(str(raw_id))
    except ValueError as exc:
        raise ResourceNotFoundAPIError() from exc


def _finalize_response(
    request: Any,
    session_key: str,
    body: Any,
    *,
    status_code: int,
    extra_headers: dict[str, str] | None = None,
) -> Response:
    renewed = renew_session_activity(session_key=session_key)
    detach_django_session_middleware(request)
    headers = {"Cache-Control": "no-store", **(extra_headers or {})}
    response = Response(body, status=status_code, headers=headers)
    if renewed is not None:
        apply_authenticated_session_cookie(
            response,
            session_key=renewed.session_key,
            expires_at=renewed.idle_expires_at,
        )
    return response


class SeriesPreviewView(APIView):
    """POST /api/v1/series/preview/ — Read-only preview of up to 5 nominal slots."""

    def post(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        enforce_bounded_task_body(request)
        validated = validate_preview_series_payload(request.data)

        try:
            body = preview_recurring_series(
                session_key=auth_session.session_key,
                pattern=validated.pattern,
                rule=validated.rule,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except TaskValidationError as exc:
            raise drf_exceptions.ValidationError({exc.field: [exc.message]}) from exc

        return _finalize_response(
            request,
            auth_session.session_key,
            body,
            status_code=status.HTTP_200_OK,
        )


class SeriesCollectionView(APIView):
    """POST /api/v1/series/?timezone=<IANA> — Save new recurring series."""

    def post(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        tz_name, tz_info = extract_display_timezone(request)
        idempotency_key = extract_idempotency_key(request)
        enforce_bounded_task_body(request)

        try:
            validated = validate_series_create_payload(request.data)
        except TaskReminderIncompatibleError as exc:
            raise ReminderIncompatibleAPIError(str(exc)) from exc

        try:
            outcome = create_recurring_series(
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
                pattern=validated.pattern,
                rule=validated.rule,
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

        return _finalize_response(
            request,
            auth_session.session_key,
            outcome.body,
            status_code=outcome.status_code,
            extra_headers=outcome.headers,
        )


class SeriesDetailView(APIView):
    """GET /api/v1/series/{series_id}/ — Read lineage identity and version."""

    def get(self, request: Any, series_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_uuid_or_404(series_id)

        try:
            body = get_owned_series_summary(
                session_key=auth_session.session_key,
                series_id=parsed_id,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except SeriesNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc

        return _finalize_response(
            request,
            auth_session.session_key,
            body,
            status_code=status.HTTP_200_OK,
        )


class TaskConvertToSeriesView(APIView):
    """POST /api/v1/tasks/{task_id}/convert-to-series/?timezone=<IANA>."""

    def post(self, request: Any, task_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_uuid_or_404(task_id)
        tz_name, tz_info = extract_display_timezone(request)
        expected_version = extract_expected_version(request)
        idempotency_key = extract_idempotency_key(request)
        enforce_bounded_task_body(request)

        try:
            validated = validate_convert_to_series_payload(request.data)
        except TaskReminderIncompatibleError as exc:
            raise ReminderIncompatibleAPIError(str(exc)) from exc

        try:
            outcome = convert_task_to_series(
                session_key=auth_session.session_key,
                task_id=parsed_id,
                expected_version=expected_version,
                idempotency_key=idempotency_key,
                display_timezone=tz_name,
                display_tz=tz_info,
                raw_fingerprint_payload=validated.fingerprint_payload,
                pattern=validated.pattern,
                rule=validated.rule,
                changes=validated.changes,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except TaskNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc
        except TaskVersionConflictError as exc:
            raise VersionConflictAPIError(
                current_version=str(exc.current_version)
            ) from exc
        except TaskReminderIncompatibleError as exc:
            raise ReminderIncompatibleAPIError(str(exc)) from exc
        except TaskValidationError as exc:
            raise drf_exceptions.ValidationError({exc.field: [exc.message]}) from exc
        except (IdempotencyKeyReusedError, IdempotencyKeyExpiredError) as exc:
            raise IdempotencyKeyReusedAPIError(str(exc)) from exc
        except IdempotencyConfigurationError as exc:
            raise DataUnavailableAPIError() from exc

        return _finalize_response(
            request,
            auth_session.session_key,
            outcome.body,
            status_code=outcome.status_code,
            extra_headers=outcome.headers,
        )


class OccurrenceDetailView(APIView):
    """GET /api/v1/occurrences/{occurrence_id}/?timezone=<IANA>&occurrence_ref=<ref>."""

    def get(self, request: Any, occurrence_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_uuid_or_404(occurrence_id)
        _, tz_info = extract_display_timezone(request)
        raw_ref = request.query_params.get("occurrence_ref")

        try:
            body = get_resolved_occurrence(
                session_key=auth_session.session_key,
                occurrence_id=parsed_id,
                occurrence_ref=raw_ref,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except OccurrenceRefRequiredError as exc:
            raise OccurrenceRefRequiredAPIError(str(exc)) from exc
        except OccurrenceRefStaleError as exc:
            raise OccurrenceRefStaleAPIError(str(exc)) from exc
        except AmbiguousProvenanceError as exc:
            raise RecurrenceMappingAmbiguousAPIError(str(exc)) from exc
        except OccurrenceNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc

        return _finalize_response(
            request,
            auth_session.session_key,
            body,
            status_code=status.HTTP_200_OK,
        )


class OccurrenceDuplicateDraftView(APIView):
    """GET /api/v1/occurrences/{occurrence_id}/duplicate-draft/ (zero writes)."""

    def get(self, request: Any, occurrence_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_uuid_or_404(occurrence_id)
        _, tz_info = extract_display_timezone(request)
        raw_ref = request.query_params.get("occurrence_ref")

        try:
            body = duplicate_occurrence_draft(
                session_key=auth_session.session_key,
                occurrence_id=parsed_id,
                occurrence_ref=raw_ref,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except OccurrenceRefRequiredError as exc:
            raise OccurrenceRefRequiredAPIError(str(exc)) from exc
        except OccurrenceRefStaleError as exc:
            raise OccurrenceRefStaleAPIError(str(exc)) from exc
        except AmbiguousProvenanceError as exc:
            raise RecurrenceMappingAmbiguousAPIError(str(exc)) from exc
        except OccurrenceNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc

        return _finalize_response(
            request,
            auth_session.session_key,
            body,
            status_code=status.HTTP_200_OK,
        )


class OccurrenceCompleteView(APIView):
    """POST /api/v1/occurrences/{occurrence_id}/complete/."""

    def post(self, request: Any, occurrence_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_uuid_or_404(occurrence_id)
        _, tz_info = extract_display_timezone(request)
        expected_version = extract_expected_version(request)
        raw_ref = request.query_params.get("occurrence_ref")

        try:
            body = complete_occurrence(
                session_key=auth_session.session_key,
                occurrence_id=parsed_id,
                occurrence_ref=raw_ref,
                expected_version=expected_version,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except OccurrenceRefRequiredError as exc:
            raise OccurrenceRefRequiredAPIError(str(exc)) from exc
        except OccurrenceRefStaleError as exc:
            raise OccurrenceRefStaleAPIError(str(exc)) from exc
        except AmbiguousProvenanceError as exc:
            raise RecurrenceMappingAmbiguousAPIError(str(exc)) from exc
        except OccurrenceNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc
        except TaskVersionConflictError as exc:
            raise VersionConflictAPIError(
                current_version=str(exc.current_version)
            ) from exc

        return _finalize_response(
            request,
            auth_session.session_key,
            body,
            status_code=status.HTTP_200_OK,
        )


class OccurrenceReopenView(APIView):
    """POST /api/v1/occurrences/{occurrence_id}/reopen/."""

    def post(self, request: Any, occurrence_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_uuid_or_404(occurrence_id)
        _, tz_info = extract_display_timezone(request)
        expected_version = extract_expected_version(request)
        raw_ref = request.query_params.get("occurrence_ref")

        try:
            body = reopen_occurrence(
                session_key=auth_session.session_key,
                occurrence_id=parsed_id,
                occurrence_ref=raw_ref,
                expected_version=expected_version,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except OccurrenceRefRequiredError as exc:
            raise OccurrenceRefRequiredAPIError(str(exc)) from exc
        except OccurrenceRefStaleError as exc:
            raise OccurrenceRefStaleAPIError(str(exc)) from exc
        except AmbiguousProvenanceError as exc:
            raise RecurrenceMappingAmbiguousAPIError(str(exc)) from exc
        except OccurrenceNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc
        except TaskVersionConflictError as exc:
            raise VersionConflictAPIError(
                current_version=str(exc.current_version)
            ) from exc

        return _finalize_response(
            request,
            auth_session.session_key,
            body,
            status_code=status.HTTP_200_OK,
        )


class OccurrenceEditOptionsView(APIView):
    """POST /api/v1/occurrences/{occurrence_id}/edit-options/ (read-only)."""

    def post(self, request: Any, occurrence_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_uuid_or_404(occurrence_id)
        _, tz_info = extract_display_timezone(request)
        expected_version = extract_expected_version(request)
        raw_ref = request.query_params.get("occurrence_ref")
        enforce_bounded_task_body(request)
        changes = validate_edit_options_payload(request.data)

        try:
            body = get_occurrence_edit_options(
                session_key=auth_session.session_key,
                occurrence_id=parsed_id,
                occurrence_ref=raw_ref,
                expected_version=expected_version,
                changes=changes,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except OccurrenceRefRequiredError as exc:
            raise OccurrenceRefRequiredAPIError(str(exc)) from exc
        except OccurrenceRefStaleError as exc:
            raise OccurrenceRefStaleAPIError(str(exc)) from exc
        except AmbiguousProvenanceError as exc:
            raise RecurrenceMappingAmbiguousAPIError(str(exc)) from exc
        except SeriesStoppedError as exc:
            raise SeriesStoppedAPIError(str(exc)) from exc
        except OccurrenceNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc
        except TaskVersionConflictError as exc:
            raise VersionConflictAPIError(
                current_version=str(exc.current_version)
            ) from exc
        except TaskValidationError as exc:
            raise drf_exceptions.ValidationError({exc.field: [exc.message]}) from exc

        return _finalize_response(
            request,
            auth_session.session_key,
            body,
            status_code=status.HTTP_200_OK,
        )


class OccurrencePlanView(APIView):
    """POST /api/v1/occurrences/{occurrence_id}/plan/ (read-only impact plan)."""

    def post(self, request: Any, occurrence_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_uuid_or_404(occurrence_id)
        tz_name, tz_info = extract_display_timezone(request)
        expected_version = extract_expected_version(request)
        raw_ref = request.query_params.get("occurrence_ref")
        enforce_bounded_task_body(request)
        validated = validate_plan_request_payload(request.data)

        try:
            body = plan_occurrence_mutation(
                session_key=auth_session.session_key,
                occurrence_id=parsed_id,
                occurrence_ref=raw_ref,
                expected_version=expected_version,
                operation=validated.operation,
                scope=validated.scope,
                changes=validated.changes,
                normalized_request=validated.normalized_request,
                display_timezone=tz_name,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except OccurrenceRefRequiredError as exc:
            raise OccurrenceRefRequiredAPIError(str(exc)) from exc
        except OccurrenceRefStaleError as exc:
            raise OccurrenceRefStaleAPIError(str(exc)) from exc
        except AmbiguousProvenanceError as exc:
            raise RecurrenceMappingAmbiguousAPIError(str(exc)) from exc
        except SeriesStoppedError as exc:
            raise SeriesStoppedAPIError(str(exc)) from exc
        except PlanStaleError as exc:
            raise PlanStaleAPIError(str(exc)) from exc
        except OccurrenceNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc
        except TaskVersionConflictError as exc:
            raise VersionConflictAPIError(
                current_version=str(exc.current_version)
            ) from exc
        except TaskValidationError as exc:
            raise drf_exceptions.ValidationError({exc.field: [exc.message]}) from exc

        return _finalize_response(
            request,
            auth_session.session_key,
            body,
            status_code=status.HTTP_200_OK,
        )


class OccurrenceEditCommitView(APIView):
    """POST /api/v1/occurrences/{occurrence_id}/edit/ — Commit confirmed edit plan."""

    def post(self, request: Any, occurrence_id: str) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        parsed_id = _parse_uuid_or_404(occurrence_id)
        tz_name, tz_info = extract_display_timezone(request)
        expected_version = extract_expected_version(request)
        idempotency_key = extract_idempotency_key(request)
        raw_ref = request.query_params.get("occurrence_ref")
        enforce_bounded_task_body(request)
        validated = validate_confirm_plan_payload(request.data)

        try:
            outcome = commit_occurrence_edit(
                session_key=auth_session.session_key,
                occurrence_id=parsed_id,
                occurrence_ref=raw_ref,
                expected_version=expected_version,
                idempotency_key=idempotency_key,
                confirmation_token=validated.confirmation_token,
                display_timezone=tz_name,
                display_tz=tz_info,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except OccurrenceRefRequiredError as exc:
            raise OccurrenceRefRequiredAPIError(str(exc)) from exc
        except OccurrenceRefStaleError as exc:
            raise OccurrenceRefStaleAPIError(str(exc)) from exc
        except AmbiguousProvenanceError as exc:
            raise RecurrenceMappingAmbiguousAPIError(str(exc)) from exc
        except SeriesStoppedError as exc:
            raise SeriesStoppedAPIError(str(exc)) from exc
        except PlanStaleError as exc:
            raise PlanStaleAPIError(str(exc)) from exc
        except OccurrenceNotFoundError as exc:
            raise ResourceNotFoundAPIError() from exc
        except TaskVersionConflictError as exc:
            raise VersionConflictAPIError(
                current_version=str(exc.current_version)
            ) from exc
        except TaskReminderIncompatibleError as exc:
            raise ReminderIncompatibleAPIError(str(exc)) from exc
        except TaskValidationError as exc:
            raise drf_exceptions.ValidationError({exc.field: [exc.message]}) from exc
        except (IdempotencyKeyReusedError, IdempotencyKeyExpiredError) as exc:
            raise IdempotencyKeyReusedAPIError(str(exc)) from exc
        except IdempotencyConfigurationError as exc:
            raise DataUnavailableAPIError() from exc

        return _finalize_response(
            request,
            auth_session.session_key,
            outcome.body,
            status_code=outcome.status_code,
            extra_headers=outcome.headers,
        )


def _commit_plan_view(request: Any, occurrence_id: str, commit_fn: Any) -> Response:
    auth_session = request.auth
    if auth_session is None:
        raise AuthenticationRequiredAPIError()

    parsed_id = _parse_uuid_or_404(occurrence_id)
    tz_name, tz_info = extract_display_timezone(request)
    expected_version = extract_expected_version(request)
    idempotency_key = extract_idempotency_key(request)
    raw_ref = request.query_params.get("occurrence_ref")
    enforce_bounded_task_body(request)
    validated = validate_confirm_plan_payload(request.data)

    try:
        outcome = commit_fn(
            session_key=auth_session.session_key,
            occurrence_id=parsed_id,
            occurrence_ref=raw_ref,
            expected_version=expected_version,
            idempotency_key=idempotency_key,
            confirmation_token=validated.confirmation_token,
            display_timezone=tz_name,
            display_tz=tz_info,
        )
    except SessionAuthenticationError as exc:
        raise AuthenticationRequiredAPIError() from exc
    except OccurrenceRefRequiredError as exc:
        raise OccurrenceRefRequiredAPIError(str(exc)) from exc
    except OccurrenceRefStaleError as exc:
        raise OccurrenceRefStaleAPIError(str(exc)) from exc
    except AmbiguousProvenanceError as exc:
        raise RecurrenceMappingAmbiguousAPIError(str(exc)) from exc
    except SeriesStoppedError as exc:
        raise SeriesStoppedAPIError(str(exc)) from exc
    except PlanStaleError as exc:
        raise PlanStaleAPIError(str(exc)) from exc
    except OccurrenceNotFoundError as exc:
        raise ResourceNotFoundAPIError() from exc
    except TaskVersionConflictError as exc:
        raise VersionConflictAPIError(current_version=str(exc.current_version)) from exc
    except TaskReminderIncompatibleError as exc:
        raise ReminderIncompatibleAPIError(str(exc)) from exc
    except TaskValidationError as exc:
        raise drf_exceptions.ValidationError({exc.field: [exc.message]}) from exc
    except (IdempotencyKeyReusedError, IdempotencyKeyExpiredError) as exc:
        raise IdempotencyKeyReusedAPIError(str(exc)) from exc
    except IdempotencyConfigurationError as exc:
        raise DataUnavailableAPIError() from exc

    return _finalize_response(
        request,
        auth_session.session_key,
        outcome.body,
        status_code=outcome.status_code,
        extra_headers=outcome.headers,
    )


class OccurrenceDeleteCommitView(APIView):
    """POST /api/v1/occurrences/{occurrence_id}/delete/."""

    def post(self, request: Any, occurrence_id: str) -> Response:
        return _commit_plan_view(request, occurrence_id, commit_occurrence_delete)


class OccurrenceStopRepeatingCommitView(APIView):
    """POST /api/v1/occurrences/{occurrence_id}/stop-repeating/."""

    def post(self, request: Any, occurrence_id: str) -> Response:
        return _commit_plan_view(request, occurrence_id, commit_stop_repeating)


class OccurrenceDetachCommitView(APIView):
    """POST /api/v1/occurrences/{occurrence_id}/detach/."""

    def post(self, request: Any, occurrence_id: str) -> Response:
        return _commit_plan_view(request, occurrence_id, commit_occurrence_detach)
