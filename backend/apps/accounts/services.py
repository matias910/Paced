"""Explicit, signal-free account-creation and credential verification boundary."""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.hashers import check_password
from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator
from django.db import IntegrityError, transaction

from apps.accounts.models import AccountSecurity, User

EMAIL_MAX_LENGTH = 254
PASSWORD_MIN_LENGTH = 15
PASSWORD_MAX_LENGTH = 128
INITIAL_AUTH_EPOCH = 1

_EMAIL_VALIDATOR = EmailValidator(allowlist=[])


class AccountError(Exception):
    """Base error for account domain boundary failures."""


class AccountValidationError(AccountError):
    """Raised when account identity or password input violates policy."""

    def __init__(self, field: str, message: str) -> None:
        self.field = field
        self.message = message
        super().__init__(f"{field}: {message}")


class DuplicateEmailError(AccountError):
    """Raised when an account with the canonical email already exists."""


@dataclass(frozen=True, slots=True)
class CreatedAccount:
    """Explicit result of atomic `User` + `AccountSecurity` creation."""

    user: User
    security: AccountSecurity


def canonicalize_email(email: str) -> str:
    """Trim surrounding whitespace and lowercase email consistently."""
    if not isinstance(email, str):
        raise AccountValidationError("email", "Email must be a string.")
    if "\x00" in email:
        raise AccountValidationError("email", "Email contains invalid characters.")
    return email.strip().lower()


def validate_email_address(email: str) -> str:
    """Canonicalize and validate email format and length."""
    canonical = canonicalize_email(email)
    if not canonical:
        raise AccountValidationError("email", "Email is required.")
    if len(canonical) > EMAIL_MAX_LENGTH:
        raise AccountValidationError(
            "email",
            f"Email must be at most {EMAIL_MAX_LENGTH} characters.",
        )
    try:
        _EMAIL_VALIDATOR(canonical)
    except ValidationError as exc:
        raise AccountValidationError("email", "Enter a valid email address.") from exc
    return canonical


def validate_new_password(password: str) -> str:
    """Enforce Paced's 15-128 character password policy without normalization.

    Leading/trailing/internal spaces, Unicode characters, and symbols are
    preserved verbatim. Only NUL bytes are rejected.
    """
    if not isinstance(password, str):
        raise AccountValidationError("password", "Password must be a string.")
    if "\x00" in password:
        raise AccountValidationError(
            "password", "Password contains invalid characters."
        )
    length = len(password)
    if length < PASSWORD_MIN_LENGTH or length > PASSWORD_MAX_LENGTH:
        raise AccountValidationError(
            "password",
            f"Password must be between {PASSWORD_MIN_LENGTH} and "
            f"{PASSWORD_MAX_LENGTH} characters.",
        )
    return password


EMAIL_UNIQUE_CONSTRAINT_NAMES = frozenset({"users_email_ci_uq", "users_email_key"})


def is_email_uniqueness_violation(exc: IntegrityError) -> bool:
    """Return True only when `exc` is specifically a `users` email uniqueness error."""
    cause = getattr(exc, "__cause__", None)
    diag = getattr(cause, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if isinstance(constraint_name, str):
        return constraint_name in EMAIL_UNIQUE_CONSTRAINT_NAMES
    message = str(exc)
    return any(name in message for name in EMAIL_UNIQUE_CONSTRAINT_NAMES)


def create_account(
    *,
    email: str,
    password: str,
    is_active: bool = True,
    is_staff: bool = False,
    is_superuser: bool = False,
    using: str | None = None,
) -> CreatedAccount:
    """Validate inputs, hash password with Argon2id, and atomically create
    `User` and `AccountSecurity` without Django signals.
    """
    canonical_email = validate_email_address(email)
    raw_password = validate_new_password(password)

    user = User(
        email=canonical_email,
        is_active=is_active,
        is_staff=is_staff,
        is_superuser=is_superuser,
    )
    # Hash before opening the DB transaction so Argon2id CPU/memory work
    # does not hold a database connection open.
    user.set_password(raw_password)

    with transaction.atomic(using=using):
        try:
            user.save(using=using)
        except IntegrityError as exc:
            if is_email_uniqueness_violation(exc):
                raise DuplicateEmailError(
                    "An account with this email already exists."
                ) from exc
            raise

        security_manager = (
            AccountSecurity.objects
            if using is None
            else AccountSecurity.objects.using(using)
        )
        security = security_manager.create(
            user=user,
            auth_epoch=INITIAL_AUTH_EPOCH,
        )

    return CreatedAccount(user=user, security=security)


def verify_account_password(*, user: User, raw_password: str) -> bool:
    """Strictly read-only password verification via Django's password hashers.

    Never trims or normalizes `raw_password`, never mutates `user.password`,
    and never triggers an automatic database rehash write (preventing unguarded
    pre-fence overwrites during concurrent password rotation). Rejects
    oversized or invalid inputs before invoking Argon2id verification.
    """
    if not isinstance(raw_password, str):
        return False
    if not raw_password or "\x00" in raw_password:
        return False
    if len(raw_password) > PASSWORD_MAX_LENGTH:
        return False
    if not user.password:
        return False
    return check_password(raw_password, user.password)
