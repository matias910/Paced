"""Strict payload validators for Categories API endpoints."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rest_framework import exceptions as drf_exceptions

from apps.categories.services import CategoryValidationError, normalize_category_name

CATEGORY_WRITE_ALLOWED_FIELDS = frozenset({"name"})
MAX_CATEGORY_REQUEST_BODY_BYTES = 4096


@dataclass(frozen=True, slots=True)
class ValidatedCategoryWriteInput:
    name: str


def enforce_bounded_category_body(request: Any) -> None:
    django_request = getattr(request, "_request", request)
    body = getattr(django_request, "body", b"")
    if (
        isinstance(body, (bytes, bytearray))
        and len(body) > MAX_CATEGORY_REQUEST_BODY_BYTES
    ):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Request body exceeds the maximum allowed size."]}
        )


def validate_category_write_payload(data: Any) -> ValidatedCategoryWriteInput:
    """Strictly validate OpenAPI `CategoryWrite` (`{"name": "..."}`)."""
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Expected a JSON object."]}
        )

    unknown_fields = sorted(set(data.keys()) - CATEGORY_WRITE_ALLOWED_FIELDS)
    if unknown_fields:
        raise drf_exceptions.ValidationError(
            {field: ["This field is not allowed."] for field in unknown_fields}
        )

    if "name" not in data:
        raise drf_exceptions.ValidationError({"name": ["This field is required."]})

    try:
        normalized = normalize_category_name(data["name"])
    except CategoryValidationError as exc:
        raise drf_exceptions.ValidationError({exc.field: [exc.message]}) from exc

    return ValidatedCategoryWriteInput(name=normalized)
