"""Shared IANA timezone query parameter validation."""

from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rest_framework import exceptions as drf_exceptions


def extract_display_timezone(request: Any) -> tuple[str, ZoneInfo]:
    """Validate and parse required `?timezone=<IANA>` query parameter."""
    raw = request.query_params.get("timezone")
    if not isinstance(raw, str) or not raw.strip():
        raise drf_exceptions.ValidationError(
            {"timezone": ["A valid IANA timezone query parameter is required."]}
        )
    tz_name = raw.strip()
    if len(tz_name) > 100 or "\x00" in tz_name:
        raise drf_exceptions.ValidationError(
            {"timezone": ["Invalid IANA timezone identifier."]}
        )
    try:
        tz_info = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
        raise drf_exceptions.ValidationError(
            {"timezone": ["Invalid IANA timezone identifier."]}
        ) from exc
    return tz_name, tz_info
