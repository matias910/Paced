"""Tasks and minimal Inbox API URL routing."""

from django.urls import path

from apps.tasks.api.views import (
    ActivitiesView,
    InboxView,
    TaskCollectionView,
    TaskDetailView,
)

urlpatterns = [
    path("tasks/", TaskCollectionView.as_view(), name="tasks-collection"),
    path("tasks/<str:task_id>/", TaskDetailView.as_view(), name="tasks-detail"),
    path("inbox/", InboxView.as_view(), name="inbox"),
    path("activities/", ActivitiesView.as_view(), name="activities"),
]
