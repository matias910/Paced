"""Production PostgreSQL integration tests for Phase 06.2 A01 (Issue #159).

Verifies:
- Custom UUID4 `users` model and `account_security` table schema/constraints
- Email canonicalization, validation, and DB-enforced case-insensitive uniqueness
- Explicit signal-free atomic creation and full rollback on injected failure
- Argon2id password hashing, OWASP-compliant parameters, length/symbol preservation
"""

from __future__ import annotations

import uuid
from datetime import timezone as dt_timezone

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import Argon2PasswordHasher, identify_hasher
from django.db import IntegrityError, connection, transaction
from django.db.models.signals import post_save, pre_save

from apps.accounts.models import AccountSecurity, User
from apps.accounts.services import (
    EMAIL_MAX_LENGTH,
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    AccountValidationError,
    DuplicateEmailError,
    create_account,
    verify_account_password,
)

VALID_PASSWORD = "correct-horse-battery-staple!"


@pytest.mark.django_db
def test_user_and_account_security_schema_contract() -> None:
    user_model = get_user_model()
    assert user_model is User
    assert settings.AUTH_USER_MODEL == "accounts.User"
    assert User._meta.db_table == "users"
    assert AccountSecurity._meta.db_table == "account_security"
    assert User.USERNAME_FIELD == "email"
    assert User.EMAIL_FIELD == "email"
    assert User.REQUIRED_FIELDS == []

    # Approved schema omits username, first_name, last_name, display_name.
    concrete_user_columns = {field.column for field in User._meta.concrete_fields}
    assert concrete_user_columns == {
        "id",
        "email",
        "password",
        "is_active",
        "is_staff",
        "is_superuser",
        "created_at",
        "last_login",
    }
    for forbidden in ("username", "first_name", "last_name", "display_name"):
        assert not hasattr(User, forbidden)

    assert User._meta.get_field("email").max_length == EMAIL_MAX_LENGTH
    assert User._meta.get_field("password").max_length == 128

    concrete_security_columns = {
        field.column for field in AccountSecurity._meta.concrete_fields
    }
    assert concrete_security_columns == {
        "user_id",
        "auth_epoch",
        "created_at",
        "updated_at",
    }
    assert AccountSecurity._meta.pk.column == "user_id"

    # Confirm PostgreSQL schema, functional unique index, and check constraint exist.
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT indexname, indexdef
            FROM pg_indexes
            WHERE schemaname = 'public' AND tablename = 'users'
            """
        )
        user_indexes = dict(cursor.fetchall())
        assert "users_email_ci_uq" in user_indexes
        assert "UNIQUE INDEX" in user_indexes["users_email_ci_uq"]
        assert "lower" in user_indexes["users_email_ci_uq"].lower()

        cursor.execute(
            """
            SELECT conname
            FROM pg_constraint
            WHERE conrelid = 'public.account_security'::regclass
              AND contype = 'c'
            """
        )
        check_names = {row[0] for row in cursor.fetchall()}
        assert "account_security_auth_epoch_positive" in check_names


def test_no_django_signals_registered_for_accounts() -> None:
    for signal in (pre_save, post_save):
        for _, receiver in signal.receivers:
            target = receiver() if callable(receiver) else receiver
            if target is not None:
                module_name = getattr(target, "__module__", "")
                assert not module_name.startswith("apps.accounts")


@pytest.mark.django_db
def test_atomic_account_creation_uuid4_defaults_and_email_canonicalization() -> None:
    created = create_account(
        email="  Alice.Smith+Tag@Example.COM \t\n",
        password=VALID_PASSWORD,
    )

    user = created.user
    security = created.security

    assert isinstance(user.id, uuid.UUID)
    assert user.id.version == 4
    assert user.email == "alice.smith+tag@example.com"
    assert user.is_active is True
    assert user.is_staff is False
    assert user.is_superuser is False
    assert user.last_login is None
    assert user.created_at is not None
    assert user.created_at.tzinfo == dt_timezone.utc

    assert security.user_id == user.id
    assert security.auth_epoch == 1
    assert security.created_at is not None
    assert security.updated_at is not None

    # Reload from PostgreSQL to prove persistence and 1:1 linkage.
    persisted_user = User.objects.get_by_natural_key("  ALICE.SMITH+TAG@EXAMPLE.COM ")
    assert persisted_user.id == user.id
    assert persisted_user.security.auth_epoch == 1


@pytest.mark.django_db
def test_manager_create_user_and_create_superuser_use_atomic_boundary() -> None:
    regular = User.objects.create_user(
        email="  Member@Example.com ",
        password=VALID_PASSWORD,
    )
    assert regular.email == "member@example.com"
    assert regular.is_active is True
    assert regular.is_staff is False
    assert regular.is_superuser is False
    assert AccountSecurity.objects.get(user=regular).auth_epoch == 1

    admin = User.objects.create_superuser(
        email="  Admin@Example.com ",
        password=VALID_PASSWORD,
    )
    assert admin.email == "admin@example.com"
    assert admin.is_active is True
    assert admin.is_staff is True
    assert admin.is_superuser is True
    assert AccountSecurity.objects.get(user=admin).auth_epoch == 1

    with pytest.raises(ValueError, match="is_staff=True"):
        User.objects.create_superuser(
            email="badstaff@example.com",
            password=VALID_PASSWORD,
            is_staff=False,
        )
    with pytest.raises(ValueError, match="is_superuser=True"):
        User.objects.create_superuser(
            email="badsuper@example.com",
            password=VALID_PASSWORD,
            is_superuser=False,
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "invalid_email",
    [
        "",
        "   ",
        "not-an-email",
        "@example.com",
        "alice@",
        "alice@localhost",
        "alice smith@example.com",
        "alice\x00@example.com",
        f"{'a' * 245}@example.com",  # > 254 chars
        None,
        12345,
    ],
)
def test_email_format_validation_rejects_invalid_addresses(
    invalid_email: object,
) -> None:
    with pytest.raises(AccountValidationError) as exc_info:
        create_account(
            email=invalid_email,  # type: ignore[arg-type]
            password=VALID_PASSWORD,
        )
    assert exc_info.value.field == "email"
    assert User.objects.count() == 0
    assert AccountSecurity.objects.count() == 0


@pytest.mark.django_db
def test_database_enforced_case_insensitive_email_uniqueness() -> None:
    created = create_account(
        email="Alice@Example.com",
        password=VALID_PASSWORD,
    )

    # Boundary rejects case/whitespace variants cleanly.
    with pytest.raises(DuplicateEmailError):
        create_account(
            email="  ALICE@EXAMPLE.COM  ",
            password="another-valid-password-123!",
        )

    # Bypassing Python ORM normalization directly against PostgreSQL MUST fail
    # on the database-level `users_email_ci_uq` functional unique index.
    with pytest.raises(IntegrityError) as exc_info:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO users (
                        id, email, password, is_active, is_staff,
                        is_superuser, created_at, last_login
                    )
                    VALUES (%s, %s, %s, TRUE, FALSE, FALSE, NOW(), NULL)
                    """,
                    (
                        uuid.uuid4(),
                        "ALICE@EXAMPLE.COM",
                        created.user.password,
                    ),
                )
    assert "users_email_ci_uq" in str(exc_info.value)
    assert User.objects.count() == 1
    assert AccountSecurity.objects.count() == 1


@pytest.mark.django_db
def test_account_security_positive_auth_epoch_constraint_and_bigint_range() -> None:
    created = create_account(email="epoch@example.com", password=VALID_PASSWORD)
    security = created.security

    # Database default = 1 when omitted in raw SQL insert.
    raw_user_id = uuid.uuid4()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO users (
                id, email, password, is_active, is_staff,
                is_superuser, created_at, last_login
            )
            VALUES (%s, %s, %s, TRUE, FALSE, FALSE, NOW(), NULL)
            """,
            (raw_user_id, "rawdefault@example.com", created.user.password),
        )
        cursor.execute(
            """
            INSERT INTO account_security (user_id, created_at, updated_at)
            VALUES (%s, NOW(), NOW())
            RETURNING auth_epoch
            """,
            (raw_user_id,),
        )
        assert cursor.fetchone() == (1,)

    # Zero and negative epochs are rejected by PostgreSQL CHECK constraint.
    for invalid_epoch in (0, -1, -9999999999):
        with pytest.raises(IntegrityError) as exc_info:
            with transaction.atomic():
                AccountSecurity.objects.filter(pk=security.pk).update(
                    auth_epoch=invalid_epoch
                )
        assert "account_security_auth_epoch_positive" in str(exc_info.value)

    # BIGINT values beyond 32-bit signed integer max succeed.
    large_epoch = 2**40
    AccountSecurity.objects.filter(pk=security.pk).update(auth_epoch=large_epoch)
    security.refresh_from_db()
    assert security.auth_epoch == large_epoch


@pytest.mark.django_db(transaction=True)
def test_injected_failure_rolls_back_user_and_account_security_atomically(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fail_security_create(*args: object, **kwargs: object) -> None:
        raise RuntimeError("Injected failure after user insert")

    monkeypatch.setattr(AccountSecurity.objects, "create", _fail_security_create)

    with pytest.raises(RuntimeError, match="Injected failure after user insert"):
        create_account(email="rollback@example.com", password=VALID_PASSWORD)

    assert User.objects.count() == 0
    assert AccountSecurity.objects.count() == 0


@pytest.mark.django_db
def test_argon2id_hashing_parameters_and_verification() -> None:
    assert settings.PASSWORD_HASHERS[0] == (
        "django.contrib.auth.hashers.Argon2PasswordHasher"
    )
    hasher = Argon2PasswordHasher()
    # Must meet or exceed approved OWASP minimum (19 MiB, t>=2, p>=1).
    assert hasher.memory_cost >= 19 * 1024
    assert hasher.time_cost >= 2
    assert hasher.parallelism >= 1

    first = create_account(email="argon1@example.com", password=VALID_PASSWORD)
    second = create_account(email="argon2@example.com", password=VALID_PASSWORD)

    encoded = first.user.password
    assert encoded.startswith("argon2$argon2id$")
    assert len(encoded) <= 128
    assert VALID_PASSWORD not in encoded
    assert isinstance(identify_hasher(encoded), Argon2PasswordHasher)
    assert encoded != second.user.password

    # Correct password accepted; incorrect/invalid passwords rejected.
    assert first.user.check_password(VALID_PASSWORD) is True
    assert verify_account_password(user=first.user, raw_password=VALID_PASSWORD) is True
    assert first.user.check_password(f"{VALID_PASSWORD}x") is False
    assert (
        verify_account_password(user=first.user, raw_password=f"{VALID_PASSWORD}x")
        is False
    )
    assert verify_account_password(user=first.user, raw_password="") is False
    assert (
        verify_account_password(
            user=first.user,
            raw_password="a" * (PASSWORD_MAX_LENGTH + 1),
        )
        is False
    )
    assert (
        verify_account_password(
            user=first.user,
            raw_password=f"{VALID_PASSWORD}\x00",
        )
        is False
    )


@pytest.mark.django_db
def test_password_preserves_whitespace_symbols_and_unicode_without_normalization() -> (
    None
):
    tricky_password = "  P@ss w0rd! \t#€—🚀  "
    created = create_account(
        email="whitespace@example.com",
        password=tricky_password,
    )
    user = created.user

    assert user.check_password(tricky_password) is True
    assert verify_account_password(user=user, raw_password=tricky_password) is True
    # Trimmed or case-folded variants MUST fail!
    assert user.check_password(tricky_password.strip()) is False
    assert user.check_password(tricky_password.lower()) is False
    assert verify_account_password(user=user, raw_password=tricky_password.strip()) is (
        False
    )

    # All-whitespace password meeting length policy is preserved verbatim.
    spaces_15 = " " * PASSWORD_MIN_LENGTH
    spaces_account = create_account(email="spaces@example.com", password=spaces_15)
    assert spaces_account.user.check_password(spaces_15) is True
    assert spaces_account.user.check_password(" " * (PASSWORD_MIN_LENGTH - 1)) is False
    assert spaces_account.user.check_password(" " * (PASSWORD_MIN_LENGTH + 1)) is False


@pytest.mark.django_db
def test_password_length_and_character_policy_boundaries() -> None:
    # Exact lower (15) and upper (128) boundaries succeed.
    min_pw = "a" * PASSWORD_MIN_LENGTH
    max_pw = "Z" * PASSWORD_MAX_LENGTH

    min_account = create_account(email="minpw@example.com", password=min_pw)
    max_account = create_account(email="maxpw@example.com", password=max_pw)
    assert min_account.user.check_password(min_pw) is True
    assert max_account.user.check_password(max_pw) is True

    # Below 15, above 128, NUL byte, and non-string values are rejected before persist.
    invalid_passwords: list[object] = [
        "",
        "a" * (PASSWORD_MIN_LENGTH - 1),
        "b" * (PASSWORD_MAX_LENGTH + 1),
        "valid-prefix-123\x00suffix",
        None,
        123456789012345,
    ]
    for idx, bad_pw in enumerate(invalid_passwords):
        with pytest.raises(AccountValidationError) as exc_info:
            create_account(
                email=f"invalid{idx}@example.com",
                password=bad_pw,  # type: ignore[arg-type]
            )
        assert exc_info.value.field == "password"

    assert User.objects.count() == 2
    assert AccountSecurity.objects.count() == 2
