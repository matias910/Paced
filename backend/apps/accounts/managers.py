"""Custom manager for Paced's email-identified User model."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib.auth.base_user import BaseUserManager

if TYPE_CHECKING:
    from apps.accounts.models import User


class UserManager(BaseUserManager["User"]):
    """Manager enforcing canonical email lookup and explicit account creation."""

    use_in_migrations = True

    @classmethod
    def normalize_email(cls, email: str | None) -> str:
        """Trim surrounding whitespace and lowercase the entire email address."""
        if not email:
            return ""
        return email.strip().lower()

    def get_by_natural_key(self, username: str | None) -> User:
        return self.get(email=self.normalize_email(username))

    def create_user(
        self,
        email: str,
        password: str | None = None,
        **extra_fields: Any,
    ) -> User:
        from apps.accounts.services import create_account

        is_active = bool(extra_fields.pop("is_active", True))
        is_staff = bool(extra_fields.pop("is_staff", False))
        is_superuser = bool(extra_fields.pop("is_superuser", False))
        if extra_fields:
            unexpected = ", ".join(sorted(extra_fields))
            raise TypeError(f"Unexpected User fields: {unexpected}")

        created = create_account(
            email=email,
            password=password,  # type: ignore[arg-type]
            is_active=is_active,
            is_staff=is_staff,
            is_superuser=is_superuser,
            using=self._db,
        )
        return created.user

    def create_superuser(
        self,
        email: str,
        password: str | None = None,
        **extra_fields: Any,
    ) -> User:
        extra_fields.setdefault("is_active", True)
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")

        return self.create_user(email=email, password=password, **extra_fields)
