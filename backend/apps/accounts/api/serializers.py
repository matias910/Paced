"""Strict serializers and payload validators for Accounts API endpoints."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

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
CHANGE_PASSWORD_ALLOWED_FIELDS = frozenset(
    {"current_password", "new_password", "password_confirmation"}
)
RECOVERY_REQUEST_ALLOWED_FIELDS = frozenset({"email"})
RECOVERY_VERIFY_ALLOWED_FIELDS = frozenset({"challenge_id", "code"})
RECOVERY_RESET_ALLOWED_FIELDS = frozenset({"new_password", "password_confirmation"})
RECOVERY_CANCEL_ALLOWED_FIELDS = frozenset({"challenge_id"})
DELETE_ACCOUNT_ALLOWED_FIELDS = frozenset({"current_password", "confirm_irreversible"})


@dataclass(frozen=True, slots=True)
class ValidatedRegisterInput:
    email: str
    password: str


@dataclass(frozen=True, slots=True)
class ValidatedLoginInput:
    email: str
    password: str


@dataclass(frozen=True, slots=True)
class ValidatedChangePasswordInput:
    current_password: str
    new_password: str


@dataclass(frozen=True, slots=True)
class ValidatedRecoveryRequestInput:
    email: str


@dataclass(frozen=True, slots=True)
class ValidatedRecoveryVerifyInput:
    challenge_id: UUID
    code: str


@dataclass(frozen=True, slots=True)
class ValidatedRecoveryResetInput:
    new_password: str


@dataclass(frozen=True, slots=True)
class ValidatedRecoveryCancelInput:
    challenge_id: UUID


@dataclass(frozen=True, slots=True)
class ValidatedDeleteAccountInput:
    current_password: str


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


def validate_change_password_payload(data: Any) -> ValidatedChangePasswordInput:
    """Strictly validate OpenAPI `ChangePasswordRequest` without trimming passwords.

    Rejects non-object payloads, unknown fields, missing fields, non-string values,
    NUL bytes, policy violations (15-128 chars), mismatched confirmation, and
    identical current/new passwords.
    """
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Expected a JSON object."]}
        )

    unknown_fields = sorted(set(data.keys()) - CHANGE_PASSWORD_ALLOWED_FIELDS)
    if unknown_fields:
        raise drf_exceptions.ValidationError(
            {field: ["This field is not allowed."] for field in unknown_fields}
        )

    errors: dict[str, list[str]] = {}
    raw_current = data.get("current_password")
    raw_new = data.get("new_password")
    raw_confirmation = data.get("password_confirmation")

    validated_current = ""
    if "current_password" not in data:
        errors["current_password"] = ["This field is required."]
    elif not isinstance(raw_current, str):
        errors["current_password"] = ["Current password must be a string."]
    elif not raw_current:
        errors["current_password"] = ["Current password is required."]
    elif "\x00" in raw_current:
        errors["current_password"] = ["Password contains invalid characters."]
    elif len(raw_current) > PASSWORD_MAX_LENGTH:
        errors["current_password"] = [
            f"Password must be at most {PASSWORD_MAX_LENGTH} characters."
        ]
    else:
        validated_current = raw_current

    validated_new = ""
    if "new_password" not in data:
        errors["new_password"] = ["This field is required."]
    elif not isinstance(raw_new, str):
        errors["new_password"] = ["New password must be a string."]
    else:
        try:
            validated_new = validate_new_password(raw_new)
        except AccountValidationError as exc:
            errors["new_password"] = [exc.message]

    if "password_confirmation" not in data:
        errors["password_confirmation"] = ["This field is required."]
    elif not isinstance(raw_confirmation, str):
        errors["password_confirmation"] = ["Password confirmation must be a string."]
    elif isinstance(raw_new, str) and raw_confirmation != raw_new:
        errors["password_confirmation"] = ["Passwords do not match."]

    if (
        "current_password" not in errors
        and "new_password" not in errors
        and validated_new == validated_current
    ):
        errors["new_password"] = [
            "New password must be different from your current password."
        ]

    if errors:
        raise drf_exceptions.ValidationError(errors)

    return ValidatedChangePasswordInput(
        current_password=validated_current,
        new_password=validated_new,
    )


def _parse_uuid_field(
    raw: Any, field_name: str, errors: dict[str, list[str]]
) -> UUID | None:
    if not isinstance(raw, str):
        errors[field_name] = ["Must be a valid UUID string."]
        return None
    try:
        return UUID(raw.strip())
    except ValueError:
        errors[field_name] = ["Must be a valid UUID string."]
        return None


def validate_recovery_request_payload(data: Any) -> ValidatedRecoveryRequestInput:
    """Strictly validate OpenAPI `RecoveryRequest` (`email` only)."""
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Expected a JSON object."]}
        )

    unknown = sorted(set(data.keys()) - RECOVERY_REQUEST_ALLOWED_FIELDS)
    if unknown:
        raise drf_exceptions.ValidationError(
            {field: ["This field is not allowed."] for field in unknown}
        )

    errors: dict[str, list[str]] = {}
    raw_email = data.get("email")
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

    if errors:
        raise drf_exceptions.ValidationError(errors)

    return ValidatedRecoveryRequestInput(email=canonical_email)


def validate_recovery_verify_payload(data: Any) -> ValidatedRecoveryVerifyInput:
    """Strictly validate OpenAPI `RecoveryVerify` (`challenge_id`, 6-digit `code`)."""
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Expected a JSON object."]}
        )

    unknown = sorted(set(data.keys()) - RECOVERY_VERIFY_ALLOWED_FIELDS)
    if unknown:
        raise drf_exceptions.ValidationError(
            {field: ["This field is not allowed."] for field in unknown}
        )

    errors: dict[str, list[str]] = {}
    parsed_id: UUID | None = None
    if "challenge_id" not in data:
        errors["challenge_id"] = ["This field is required."]
    else:
        parsed_id = _parse_uuid_field(data.get("challenge_id"), "challenge_id", errors)

    raw_code = data.get("code")
    validated_code = ""
    if "code" not in data:
        errors["code"] = ["This field is required."]
    elif (
        not isinstance(raw_code, str)
        or len(raw_code) != 6
        or not raw_code.isascii()
        or not raw_code.isdigit()
    ):
        errors["code"] = ["Recovery code must be exactly 6 digits."]
    else:
        validated_code = raw_code

    if errors or parsed_id is None:
        raise drf_exceptions.ValidationError(errors)

    return ValidatedRecoveryVerifyInput(challenge_id=parsed_id, code=validated_code)


def validate_recovery_reset_payload(data: Any) -> ValidatedRecoveryResetInput:
    """Strictly validate OpenAPI `RecoveryReset` without trimming passwords."""
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Expected a JSON object."]}
        )

    unknown = sorted(set(data.keys()) - RECOVERY_RESET_ALLOWED_FIELDS)
    if unknown:
        raise drf_exceptions.ValidationError(
            {field: ["This field is not allowed."] for field in unknown}
        )

    errors: dict[str, list[str]] = {}
    raw_new = data.get("new_password")
    raw_conf = data.get("password_confirmation")

    validated_new = ""
    if "new_password" not in data:
        errors["new_password"] = ["This field is required."]
    elif not isinstance(raw_new, str):
        errors["new_password"] = ["New password must be a string."]
    else:
        try:
            validated_new = validate_new_password(raw_new)
        except AccountValidationError as exc:
            errors["new_password"] = [exc.message]

    if "password_confirmation" not in data:
        errors["password_confirmation"] = ["This field is required."]
    elif not isinstance(raw_conf, str):
        errors["password_confirmation"] = ["Password confirmation must be a string."]
    elif isinstance(raw_new, str) and raw_conf != raw_new:
        errors["password_confirmation"] = ["Passwords do not match."]

    if errors:
        raise drf_exceptions.ValidationError(errors)

    return ValidatedRecoveryResetInput(new_password=validated_new)


def validate_recovery_cancel_payload(data: Any) -> ValidatedRecoveryCancelInput:
    """Strictly validate OpenAPI `RecoveryCancel` (`challenge_id` only)."""
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Expected a JSON object."]}
        )

    unknown = sorted(set(data.keys()) - RECOVERY_CANCEL_ALLOWED_FIELDS)
    if unknown:
        raise drf_exceptions.ValidationError(
            {field: ["This field is not allowed."] for field in unknown}
        )

    errors: dict[str, list[str]] = {}
    parsed_id: UUID | None = None
    if "challenge_id" not in data:
        errors["challenge_id"] = ["This field is required."]
    else:
        parsed_id = _parse_uuid_field(data.get("challenge_id"), "challenge_id", errors)

    if errors or parsed_id is None:
        raise drf_exceptions.ValidationError(errors)

    return ValidatedRecoveryCancelInput(challenge_id=parsed_id)


def validate_delete_account_payload(data: Any) -> ValidatedDeleteAccountInput:
    """Strictly validate OpenAPI `DeleteAccountRequest`.

    Requires `current_password` (verbatim, non-empty, <=128, no NUL) and
    `confirm_irreversible` strictly equal to boolean `True`.
    """
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Expected a JSON object."]}
        )

    unknown = sorted(set(data.keys()) - DELETE_ACCOUNT_ALLOWED_FIELDS)
    if unknown:
        raise drf_exceptions.ValidationError(
            {field: ["This field is not allowed."] for field in unknown}
        )

    errors: dict[str, list[str]] = {}
    raw_current = data.get("current_password")
    validated_current = ""
    if "current_password" not in data:
        errors["current_password"] = ["This field is required."]
    elif not isinstance(raw_current, str):
        errors["current_password"] = ["Current password must be a string."]
    elif not raw_current:
        errors["current_password"] = ["Current password is required."]
    elif "\x00" in raw_current:
        errors["current_password"] = ["Password contains invalid characters."]
    elif len(raw_current) > PASSWORD_MAX_LENGTH:
        errors["current_password"] = [
            f"Password must be at most {PASSWORD_MAX_LENGTH} characters."
        ]
    else:
        validated_current = raw_current

    raw_confirm = data.get("confirm_irreversible")
    if "confirm_irreversible" not in data:
        errors["confirm_irreversible"] = ["This field is required."]
    elif raw_confirm is not True:
        errors["confirm_irreversible"] = [
            "You must explicitly confirm that account deletion is irreversible."
        ]

    if errors:
        raise drf_exceptions.ValidationError(errors)

    return ValidatedDeleteAccountInput(current_password=validated_current)


def serialize_account(user: User) -> dict[str, str]:
    """Serialize public `Account` schema (`id`, `email`) with zero secrets."""
    return {
        "id": str(user.id),
        "email": user.email,
    }
