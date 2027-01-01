"""Root URL configuration for Paced backend."""

from django.urls import include, path

from apps.core.common.api.health import HealthCheckView

urlpatterns = [
    path("api/v1/", include("apps.accounts.api.urls")),
    path("api/v1/", include("apps.categories.api.urls")),
    path("api/v1/", include("apps.tasks.api.urls")),
    path("api/v1/", include("apps.reminders.api.urls")),
    path("api/v1/health/", HealthCheckView.as_view(), name="health"),
]
