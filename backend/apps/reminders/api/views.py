"""DRF API views for open-session reminder delivery (Phase 06.5 M03–M04)."""

from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rest_framework import exceptions as drf_exceptions
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.sessions import SessionAuthenticationError
from apps.core.common.api.errors import AuthenticationRequiredAPIError
from apps.reminders.discovery import (
    DiscoveryUnavailableError,
    discover_upcoming_reminders,
)
from apps.reminders.tokens import UPCOMING_MAX_BATCH


def _extract_iana_timezone(
    raw_tz: Any, *, field: str = "timezone"
) -> tuple[str, ZoneInfo]:
    if not isinstance(raw_tz, str) or not raw_tz.strip() or len(raw_tz) > 100:
        raise drf_exceptions.ValidationError(
            {field: ["A valid IANA timezone is required."]}
        )
    tz_name = raw_tz.strip()
    try:
        tz_info = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise drf_exceptions.ValidationError(
            {field: ["Must be a valid IANA timezone identifier."]}
        ) from exc
    return tz_name, tz_info


def _no_store_json(payload: dict[str, Any], *, status_code: int = 200) -> Response:
    resp = Response(payload, status=status_code)
    resp["Cache-Control"] = "no-store"
    return resp


class UpcomingRemindersView(APIView):
    """GET /api/v1/reminder-delivery/upcoming/?timezone=<IANA>&limit=<1..100>."""

    def get(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        tz_name, tz_info = _extract_iana_timezone(request.query_params.get("timezone"))

        raw_limit = request.query_params.get("limit")
        limit = UPCOMING_MAX_BATCH
        if raw_limit is not None and raw_limit != "":
            try:
                parsed_limit = int(raw_limit)
            except (TypeError, ValueError) as exc:
                raise drf_exceptions.ValidationError(
                    {"limit": ["Must be an integer between 1 and 100."]}
                ) from exc
            if parsed_limit < 1 or parsed_limit > UPCOMING_MAX_BATCH:
                raise drf_exceptions.ValidationError(
                    {"limit": ["Must be an integer between 1 and 100."]}
                )
            limit = parsed_limit

        try:
            payload = discover_upcoming_reminders(
                session_key=auth_session.session_key,
                timezone_name=tz_name,
                display_tz=tz_info,
                limit=limit,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except DiscoveryUnavailableError:
            return _no_store_json(
                {
                    "code": "SERVICE_UNAVAILABLE",
                    "message": (
                        "Authoritative reminder discovery is temporarily unavailable."
                    ),
                },
                status_code=503,
            )

        return _no_store_json(payload, status_code=200)
