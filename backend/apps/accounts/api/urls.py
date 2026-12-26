"""Accounts API URL routing."""

from django.urls import path

from apps.accounts.api.views import CsrfBootstrapView, RegisterView

urlpatterns = [
    path("auth/csrf/", CsrfBootstrapView.as_view(), name="auth-csrf"),
    path("auth/register/", RegisterView.as_view(), name="auth-register"),
]
