"""Accounts API URL routing."""

from django.urls import path

from apps.accounts.api.views import (
    AccountView,
    ChangePasswordView,
    CsrfBootstrapView,
    DeleteAccountView,
    LoginView,
    LogoutView,
    RecoveryCancelView,
    RecoveryRequestView,
    RecoveryResetView,
    RecoveryVerifyView,
    RegisterView,
)

urlpatterns = [
    path("auth/csrf/", CsrfBootstrapView.as_view(), name="auth-csrf"),
    path("auth/register/", RegisterView.as_view(), name="auth-register"),
    path("auth/login/", LoginView.as_view(), name="auth-login"),
    path("auth/logout/", LogoutView.as_view(), name="auth-logout"),
    path(
        "auth/recovery/request/",
        RecoveryRequestView.as_view(),
        name="auth-recovery-request",
    ),
    path(
        "auth/recovery/verify/",
        RecoveryVerifyView.as_view(),
        name="auth-recovery-verify",
    ),
    path(
        "auth/recovery/reset/",
        RecoveryResetView.as_view(),
        name="auth-recovery-reset",
    ),
    path(
        "auth/recovery/cancel/",
        RecoveryCancelView.as_view(),
        name="auth-recovery-cancel",
    ),
    path("account/", AccountView.as_view(), name="account"),
    path(
        "account/change-password/",
        ChangePasswordView.as_view(),
        name="account-change-password",
    ),
    path("account/delete/", DeleteAccountView.as_view(), name="account-delete"),
]
