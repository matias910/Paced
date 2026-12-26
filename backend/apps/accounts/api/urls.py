"""Accounts API URL routing."""

from django.urls import path

from apps.accounts.api.views import (
    AccountView,
    CsrfBootstrapView,
    LoginView,
    LogoutView,
    RegisterView,
)

urlpatterns = [
    path("auth/csrf/", CsrfBootstrapView.as_view(), name="auth-csrf"),
    path("auth/register/", RegisterView.as_view(), name="auth-register"),
    path("auth/login/", LoginView.as_view(), name="auth-login"),
    path("auth/logout/", LogoutView.as_view(), name="auth-logout"),
    path("account/", AccountView.as_view(), name="account"),
]
