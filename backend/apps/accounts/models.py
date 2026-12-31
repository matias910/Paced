"""Production account identity and account-security persistence models."""

from __future__ import annotations

import uuid
from typing import Any

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.models import PermissionsMixin
from django.db import models
from django.db.models.functions import Lower

from apps.accounts.managers import UserManager


class User(AbstractBaseUser, PermissionsMixin):
    """Paced account identity model backed by the `users` table."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(max_length=254, unique=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    class Meta:
        db_table = "users"
        constraints = [
            models.UniqueConstraint(
                Lower("email"),
                name="users_email_ci_uq",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if isinstance(self.email, str):
            self.email = self.__class__.objects.normalize_email(self.email)

    def save(self, *args: Any, **kwargs: Any) -> None:
        if isinstance(self.email, str):
            self.email = self.__class__.objects.normalize_email(self.email)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.email


class AccountSecurity(models.Model):
    """Account-level authorization epoch and revocation fence (`account_security`)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="security",
    )
    auth_epoch = models.BigIntegerField(default=1, db_default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "account_security"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(auth_epoch__gt=0),
                name="account_security_auth_epoch_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"AccountSecurity(user_id={self.user_id}, auth_epoch={self.auth_epoch})"


class AuthenticatedSession(models.Model):
    """Server-side authenticated session metadata (`authenticated_sessions`).

    Maps a native Django database session (`django_session.session_key`) to its
    owning `User`, `issued_auth_epoch`, and authoritative 7-day idle / 30-day
    absolute expiration timestamps.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="authenticated_sessions",
        db_index=False,
    )
    session = models.OneToOneField(
        "sessions.Session",
        to_field="session_key",
        db_column="session_key",
        on_delete=models.DO_NOTHING,
        db_constraint=False,
        related_name="authenticated_session",
    )
    issued_auth_epoch = models.BigIntegerField()
    issued_at = models.DateTimeField()
    last_activity_at = models.DateTimeField()
    absolute_expires_at = models.DateTimeField()
    idle_expires_at = models.DateTimeField()

    class Meta:
        db_table = "authenticated_sessions"
        indexes = [
            models.Index(fields=["user"], name="auth_sessions_user_idx"),
            models.Index(fields=["idle_expires_at"], name="auth_sessions_idle_exp_idx"),
            models.Index(
                fields=["absolute_expires_at"],
                name="auth_sessions_abs_exp_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "id"],
                name="auth_sessions_user_id_uq",
            ),
            models.CheckConstraint(
                condition=models.Q(issued_auth_epoch__gt=0),
                name="auth_sessions_epoch_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(last_activity_at__gte=models.F("issued_at")),
                name="auth_sessions_activity_gte_issued",
            ),
            models.CheckConstraint(
                condition=models.Q(absolute_expires_at__gt=models.F("issued_at")),
                name="auth_sessions_abs_exp_gt_issued",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(idle_expires_at__gt=models.F("issued_at"))
                    & models.Q(idle_expires_at__lte=models.F("absolute_expires_at"))
                ),
                name="auth_sessions_idle_exp_bounds",
            ),
        ]

    @property
    def session_key(self) -> str:
        return str(self.session_id)

    def __str__(self) -> str:
        return (
            f"AuthenticatedSession(id={self.id}, user_id={self.user_id}, "
            f"epoch={self.issued_auth_epoch})"
        )


RATE_BUCKET_ALLOWED_OPERATIONS = (
    "login",
    "registration",
    "recovery_request",
    "recovery_verify",
    "recovery_reset",
    "change_password",
    "delete_account",
)
RATE_BUCKET_ALLOWED_SCOPE_KINDS = (
    "email_digest",
    "ip_digest",
    "account",
    "grant",
    "challenge",
)


class AuthRateBucket(models.Model):
    """Rank 0 transactional authentication rate-limit bucket (`auth_rate_buckets`).

    Stores only 32-byte domain-separated keyed HMAC-SHA256 digests (`scope_digest`),
    never raw emails, IP addresses, or credentials.
    """

    ALLOWED_OPERATIONS = RATE_BUCKET_ALLOWED_OPERATIONS
    ALLOWED_SCOPE_KINDS = RATE_BUCKET_ALLOWED_SCOPE_KINDS

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="auth_rate_buckets",
        db_index=False,
    )
    operation = models.CharField(max_length=40)
    scope_kind = models.CharField(max_length=16)
    scope_digest = models.BinaryField()
    window_start = models.DateTimeField()
    window_end = models.DateTimeField()
    count = models.IntegerField(default=0)
    blocked_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "auth_rate_buckets"
        indexes = [
            models.Index(
                fields=["window_end", "blocked_until"],
                name="auth_rate_buckets_expiry_idx",
            ),
            models.Index(fields=["user"], name="auth_rate_buckets_user_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["operation", "scope_kind", "scope_digest", "window_start"],
                name="auth_rate_buckets_key_uq",
            ),
            models.CheckConstraint(
                condition=models.Q(operation__in=RATE_BUCKET_ALLOWED_OPERATIONS),
                name="auth_rate_buckets_operation_chk",
            ),
            models.CheckConstraint(
                condition=models.Q(scope_kind__in=RATE_BUCKET_ALLOWED_SCOPE_KINDS),
                name="auth_rate_buckets_scope_kind_chk",
            ),
            models.CheckConstraint(
                condition=models.Q(window_end__gt=models.F("window_start")),
                name="auth_rate_buckets_window_bounds_chk",
            ),
            models.CheckConstraint(
                condition=models.Q(count__gte=0),
                name="auth_rate_buckets_count_nonneg_chk",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(blocked_until__isnull=True)
                    | (
                        models.Q(blocked_until__gt=models.F("window_start"))
                        & models.Q(blocked_until__lte=models.F("window_end"))
                    )
                ),
                name="auth_rate_buckets_blocked_bounds_chk",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"AuthRateBucket(operation={self.operation}, "
            f"scope_kind={self.scope_kind}, count={self.count})"
        )


RECOVERY_CHALLENGE_STATES = (
    "active",
    "verified",
    "invalidated",
    "expired",
    "canceled",
)

RECOVERY_OUTBOX_STATES = (
    "pending",
    "claimed",
    "sent",
    "failed",
    "canceled",
)


class RecoveryChallenge(models.Model):
    """Password recovery challenge (`recovery_challenges`, real or decoy).

    Stores only keyed 32-byte HMAC digests (`target_digest`, `code_digest`) and
    external key identifiers (`code_key_id`), never raw 6-digit codes or raw
    recipient email addresses.
    """

    ALLOWED_STATES = RECOVERY_CHALLENGE_STATES

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="recovery_challenges",
        db_index=False,
    )
    target_digest = models.BinaryField()
    issued_auth_epoch = models.BigIntegerField(null=True, blank=True)
    code_digest = models.BinaryField()
    code_key_id = models.CharField(max_length=64)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    resend_after = models.DateTimeField()
    invalid_attempts = models.SmallIntegerField(default=0)
    state = models.CharField(max_length=16, default="active")

    class Meta:
        db_table = "recovery_challenges"
        indexes = [
            models.Index(
                fields=["target_digest"],
                name="rec_challenges_target_idx",
            ),
            models.Index(fields=["user"], name="rec_challenges_user_idx"),
            models.Index(fields=["expires_at"], name="rec_challenges_expires_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["target_digest"],
                condition=models.Q(state="active"),
                name="rec_challenges_active_target_uq",
            ),
            models.CheckConstraint(
                condition=models.Q(state__in=RECOVERY_CHALLENGE_STATES),
                name="rec_challenges_state_chk",
            ),
            models.CheckConstraint(
                condition=models.Q(invalid_attempts__gte=0, invalid_attempts__lte=5),
                name="rec_challenges_attempts_bounds_chk",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(expires_at__gt=models.F("issued_at"))
                    & models.Q(resend_after__gte=models.F("issued_at"))
                    & models.Q(resend_after__lte=models.F("expires_at"))
                ),
                name="rec_challenges_time_bounds_chk",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(user__isnull=True, issued_auth_epoch__isnull=True)
                    | models.Q(user__isnull=False, issued_auth_epoch__gt=0)
                ),
                name="rec_challenges_real_or_decoy_chk",
            ),
        ]

    def __str__(self) -> str:
        return f"RecoveryChallenge(id={self.id}, state={self.state})"


class ResetGrant(models.Model):
    """Single-use epoch-bound password reset authorization (`reset_grants`).

    Stores only the 32-byte digest (`grant_digest`) of a 256-bit CSPRNG opaque
    grant; never persists raw grant tokens.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reset_grants",
        db_index=False,
    )
    challenge = models.OneToOneField(
        RecoveryChallenge,
        on_delete=models.CASCADE,
        related_name="reset_grant",
    )
    issued_auth_epoch = models.BigIntegerField()
    grant_digest = models.BinaryField(unique=True)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "reset_grants"
        indexes = [
            models.Index(fields=["user"], name="reset_grants_user_idx"),
            models.Index(fields=["expires_at"], name="reset_grants_expires_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(issued_auth_epoch__gt=0),
                name="reset_grants_epoch_positive_chk",
            ),
            models.CheckConstraint(
                condition=models.Q(expires_at__gt=models.F("issued_at")),
                name="reset_grants_time_bounds_chk",
            ),
            models.CheckConstraint(
                condition=~(
                    models.Q(consumed_at__isnull=False)
                    & models.Q(revoked_at__isnull=False)
                ),
                name="reset_grants_terminal_mutex_chk",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"ResetGrant(id={self.id}, user_id={self.user_id}, "
            f"epoch={self.issued_auth_epoch})"
        )


class RecoveryMailOutbox(models.Model):
    """AEAD-encrypted password recovery email outbox (`recovery_mail_outbox`).

    Decouples neutral public recovery responses from email delivery and scrubs
    ciphertext (`encrypted_payload = NULL`) on all terminal states (`sent`,
    `failed`, `canceled`).
    """

    ALLOWED_STATES = RECOVERY_OUTBOX_STATES

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    challenge = models.OneToOneField(
        RecoveryChallenge,
        on_delete=models.CASCADE,
        related_name="mail_outbox",
    )
    encrypted_payload = models.BinaryField(null=True, blank=True)
    key_id = models.CharField(max_length=64)
    created_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    state = models.CharField(max_length=16, default="pending")
    attempts = models.SmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    claim_until = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "recovery_mail_outbox"
        indexes = [
            models.Index(
                fields=["state", "next_attempt_at"],
                name="rec_outbox_dispatch_idx",
            ),
            models.Index(fields=["expires_at"], name="rec_outbox_expires_idx"),
            models.Index(fields=["claim_until"], name="rec_outbox_claim_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(state__in=RECOVERY_OUTBOX_STATES),
                name="rec_outbox_state_chk",
            ),
            models.CheckConstraint(
                condition=models.Q(attempts__gte=0),
                name="rec_outbox_attempts_nonneg_chk",
            ),
            models.CheckConstraint(
                condition=models.Q(expires_at__gt=models.F("created_at")),
                name="rec_outbox_time_bounds_chk",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        models.Q(state__in=("pending", "claimed"))
                        & models.Q(encrypted_payload__isnull=False)
                    )
                    | (
                        models.Q(state__in=("sent", "failed", "canceled"))
                        & models.Q(encrypted_payload__isnull=True)
                    )
                ),
                name="rec_outbox_ciphertext_state_chk",
            ),
        ]

    def __str__(self) -> str:
        return f"RecoveryMailOutbox(id={self.id}, state={self.state})"
