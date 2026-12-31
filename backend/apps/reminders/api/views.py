"""DRF API views for open-session reminder delivery (Phase 06.5 M03–M04)."""

from __future__ import annotations

from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rest_framework import exceptions as drf_exceptions
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.sessions import SessionAuthenticationError
from apps.core.common.api.errors import AuthenticationRequiredAPIError
from apps.reminders.delivery import (
    ClaimDeniedError,
    DeliveryUnavailableError,
    claim_reminder_delivery,
    observe_reminders,
)
from apps.reminders.discovery import (
    DiscoveryUnavailableError,
    discover_upcoming_reminders,
)
from apps.reminders.tokens import (
    OBSERVE_MAX_BATCH,
    REMINDER_CHANNEL_VALUES,
    UPCOMING_MAX_BATCH,
)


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


def _parse_uuid_field(raw: Any, field: str) -> UUID:
    if not isinstance(raw, str):
        raise drf_exceptions.ValidationError({field: ["Must be a valid UUID string."]})
    try:
        return UUID(raw)
    except (ValueError, TypeError) as exc:
        raise drf_exceptions.ValidationError(
            {field: ["Must be a valid UUID string."]}
        ) from exc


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


class ObserveRemindersView(APIView):
    """POST /api/v1/reminder-delivery/observe/."""

    def post(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        data = request.data
        if not isinstance(data, dict):
            raise drf_exceptions.ValidationError(
                {"non_field_errors": ["Request body must be a JSON object."]}
            )
        unknown = set(data.keys()) - {"observer_id", "timezone", "items"}
        if unknown:
            raise drf_exceptions.ValidationError(
                {k: ["This field is not allowed."] for k in sorted(unknown)}
            )

        observer_id = _parse_uuid_field(data.get("observer_id"), "observer_id")
        tz_name, tz_info = _extract_iana_timezone(data.get("timezone"))

        raw_items = data.get("items")
        if (
            not isinstance(raw_items, list)
            or len(raw_items) < 1
            or len(raw_items) > OBSERVE_MAX_BATCH
        ):
            raise drf_exceptions.ValidationError(
                {"items": [f"Must be a list of 1 to {OBSERVE_MAX_BATCH} items."]}
            )

        parsed_items: list[tuple[str, str | None]] = []
        for idx, item in enumerate(raw_items):
            if not isinstance(item, dict):
                raise drf_exceptions.ValidationError(
                    {f"items.{idx}": ["Must be a JSON object."]}
                )
            unknown_item = set(item.keys()) - {"trigger_ref", "observation_ref"}
            if unknown_item:
                raise drf_exceptions.ValidationError(
                    {
                        f"items.{idx}.{k}": ["This field is not allowed."]
                        for k in sorted(unknown_item)
                    }
                )
            t_ref = item.get("trigger_ref")
            if not isinstance(t_ref, str) or not t_ref:
                raise drf_exceptions.ValidationError(
                    {f"items.{idx}.trigger_ref": ["trigger_ref is required."]}
                )
            o_ref = item.get("observation_ref")
            if o_ref is not None and (not isinstance(o_ref, str) or not o_ref):
                raise drf_exceptions.ValidationError(
                    {
                        f"items.{idx}.observation_ref": [
                            "observation_ref must be a non-empty string or null."
                        ]
                    }
                )
            parsed_items.append((t_ref, o_ref))

        try:
            payload = observe_reminders(
                session_key=auth_session.session_key,
                observer_id=observer_id,
                timezone_name=tz_name,
                display_tz=tz_info,
                items=parsed_items,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except DeliveryUnavailableError:
            return _no_store_json(
                {
                    "code": "SERVICE_UNAVAILABLE",
                    "message": (
                        "Reminder observation service is temporarily unavailable."
                    ),
                },
                status_code=503,
            )

        return _no_store_json(payload, status_code=200)


class ClaimReminderView(APIView):
    """POST /api/v1/reminder-delivery/claim/."""

    def post(self, request: Any) -> Response:
        auth_session = request.auth
        if auth_session is None:
            raise AuthenticationRequiredAPIError()

        data = request.data
        if not isinstance(data, dict):
            raise drf_exceptions.ValidationError(
                {"non_field_errors": ["Request body must be a JSON object."]}
            )
        allowed = {
            "observer_id",
            "observation_ref",
            "trigger_ref",
            "timezone",
            "channel",
        }
        unknown = set(data.keys()) - allowed
        if unknown:
            raise drf_exceptions.ValidationError(
                {k: ["This field is not allowed."] for k in sorted(unknown)}
            )

        observer_id = _parse_uuid_field(data.get("observer_id"), "observer_id")
        tz_name, tz_info = _extract_iana_timezone(data.get("timezone"))

        obs_ref = data.get("observation_ref")
        if not isinstance(obs_ref, str) or not obs_ref:
            raise drf_exceptions.ValidationError(
                {"observation_ref": ["observation_ref is required."]}
            )
        trig_ref = data.get("trigger_ref")
        if not isinstance(trig_ref, str) or not trig_ref:
            raise drf_exceptions.ValidationError(
                {"trigger_ref": ["trigger_ref is required."]}
            )
        channel = data.get("channel")
        if channel not in REMINDER_CHANNEL_VALUES:
            raise drf_exceptions.ValidationError(
                {"channel": ["Must be 'in_app' or 'desktop'."]}
            )

        try:
            payload = claim_reminder_delivery(
                session_key=auth_session.session_key,
                observer_id=observer_id,
                observation_ref=obs_ref,
                trigger_ref=trig_ref,
                timezone_name=tz_name,
                display_tz=tz_info,
                channel=channel,
            )
        except SessionAuthenticationError as exc:
            raise AuthenticationRequiredAPIError() from exc
        except ClaimDeniedError as exc:
            return _no_store_json(
                {"code": exc.code, "message": exc.message},
                status_code=409,
            )
        except DeliveryUnavailableError:
            return _no_store_json(
                {
                    "code": "SERVICE_UNAVAILABLE",
                    "message": "Reminder claim service is temporarily unavailable.",
                },
                status_code=503,
            )

        return _no_store_json(payload, status_code=200)
