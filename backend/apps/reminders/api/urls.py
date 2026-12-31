"""URL routes for reminder delivery endpoints."""

from django.urls import path

from apps.reminders.api.views import UpcomingRemindersView

urlpatterns = [
    path(
        "reminder-delivery/upcoming/",
        UpcomingRemindersView.as_view(),
        name="reminder-delivery-upcoming",
    ),
]
