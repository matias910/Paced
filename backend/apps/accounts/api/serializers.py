"""Strict serializers and payload validators for Accounts API endpoints."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rest_framework import exceptions as drf_exceptions

from apps.accounts.models import User
from apps.accounts.services import (
    PASSWORD_MAX_LENGTH,
    AccountValidationError,
    validate_email_address,
    validate_new_password,
)

MAX_AUTH_REQUEST_BODY_BYTES = 4096
REGISTER_ALLOWED_FIELDS = frozenset({"email", "password", "password_confirmation"})
LOGIN_ALLOWED_FIELDS = frozenset({"email", "password"})


@dataclass(frozen=True, slots=True)
class ValidatedRegisterInput:
    email: str
    password: str


@dataclass(frozen=True, slots=True)
class ValidatedLoginInput:
    email: str
    password: str


def enforce_bounded_body(request: Any) -> None:
    """Reject oversized request bodies before JSON parsing or hashing."""
    django_request = getattr(request, "_request", request)
    body = getattr(django_request, "body", b"")
    if isinstance(body, (bytes, bytearray)) and len(body) > MAX_AUTH_REQUEST_BODY_BYTES:
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Request body exceeds the maximum allowed size."]}
        )


def validate_register_payload(data: Any) -> ValidatedRegisterInput:
    """Strictly validate OpenAPI `RegisterRequest` without trimming passwords.

    Rejects non-object payloads, unknown/privileged fields, missing fields,
    non-string values, invalid email format, password length outside 15-128,
    NUL bytes, and mismatched confirmation.
    """
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Expected a JSON object."]}
        )

    unknown_fields = sorted(set(data.keys()) - REGISTER_ALLOWED_FIELDS)
    if unknown_fields:
        raise drf_exceptions.ValidationError(
            {field: ["This field is not allowed."] for field in unknown_fields}
        )

    errors: dict[str, list[str]] = {}
    raw_email = data.get("email")
    raw_password = data.get("password")
    raw_confirmation = data.get("password_confirmation")

    canonical_email = ""
    if "email" not in data:
        errors["email"] = ["This field is required."]
    elif not isinstance(raw_email, str):
        errors["email"] = ["Email must be a string."]
    else:
        try:
            canonical_email = validate_email_address(raw_email)
        except AccountValidationError as exc:
            errors["email"] = [exc.message]

    validated_password = ""
    if "password" not in data:
        errors["password"] = ["This field is required."]
    elif not isinstance(raw_password, str):
        errors["password"] = ["Password must be a string."]
    else:
        try:
            validated_password = validate_new_password(raw_password)
        except AccountValidationError as exc:
            errors["password"] = [exc.message]

    if "password_confirmation" not in data:
        errors["password_confirmation"] = ["This field is required."]
    elif not isinstance(raw_confirmation, str):
        errors["password_confirmation"] = ["Password confirmation must be a string."]
    elif isinstance(raw_password, str) and raw_confirmation != raw_password:
        errors["password_confirmation"] = ["Passwords do not match."]

    if errors:
        raise drf_exceptions.ValidationError(errors)

    return ValidatedRegisterInput(
        email=canonical_email,
        password=validated_password,
    )


def validate_login_payload(data: Any) -> ValidatedLoginInput:
    """Strictly validate OpenAPI `LoginRequest` (`email`, `password` only).

    Preserves password verbatim (no trimming/normalization), rejects NUL bytes,
    empty or >128 char passwords, non-string values, and unknown fields.
    """
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Expected a JSON object."]}
        )

    unknown_fields = sorted(set(data.keys()) - LOGIN_ALLOWED_FIELDS)
    if unknown_fields:
        raise drf_exceptions.ValidationError(
            {field: ["This field is not allowed."] for field in unknown_fields}
        )

    errors: dict[str, list[str]] = {}
    raw_email = data.get("email")
    raw_password = data.get("password")

    canonical_email = ""
    if "email" not in data:
        errors["email"] = ["This field is required."]
    elif not isinstance(raw_email, str):
        errors["email"] = ["Email must be a string."]
    else:
        try:
            canonical_email = validate_email_address(raw_email)
        except AccountValidationError as exc:
            errors["email"] = [exc.message]

    validated_password = ""
    if "password" not in data:
        errors["password"] = ["This field is required."]
    elif not isinstance(raw_password, str):
        errors["password"] = ["Password must be a string."]
    elif not raw_password:
        errors["password"] = ["Password is required."]
    elif "\x00" in raw_password:
        errors["password"] = ["Password contains invalid characters."]
    elif len(raw_password) > PASSWORD_MAX_LENGTH:
        errors["password"] = [
            f"Password must be at most {PASSWORD_MAX_LENGTH} characters."
        ]
    else:
        validated_password = raw_password

    if errors:
        raise drf_exceptions.ValidationError(errors)

    return ValidatedLoginInput(
        email=canonical_email,
        password=validated_password,
    )


def serialize_account(user: User) -> dict[str, str]:
    """Serialize public `Account` schema (`id`, `email`) with zero secrets."""
    return {
        "id": str(user.id),
        "email": user.email,
    }
