"""URL routes for reminder delivery endpoints."""

from django.urls import path

from apps.reminders.api.views import (
    ClaimReminderView,
    ObserveRemindersView,
    UpcomingRemindersView,
)

urlpatterns = [
    path(
        "reminder-delivery/upcoming/",
        UpcomingRemindersView.as_view(),
        name="reminder-delivery-upcoming",
    ),
    path(
        "reminder-delivery/observe/",
        ObserveRemindersView.as_view(),
        name="reminder-delivery-observe",
    ),
    path(
        "reminder-delivery/claim/",
        ClaimReminderView.as_view(),
        name="reminder-delivery-claim",
    ),
]
