"""Tasks and standalone workspace API URL routing."""

from django.urls import path

from apps.tasks.api.views import (
    ActivitiesView,
    InboxView,
    TaskCollectionView,
    TaskCompleteView,
    TaskDetailView,
    TaskDuplicateDraftView,
    TaskReopenView,
)

urlpatterns = [
    path("tasks/", TaskCollectionView.as_view(), name="tasks-collection"),
    path("tasks/<str:task_id>/", TaskDetailView.as_view(), name="tasks-detail"),
    path(
        "tasks/<str:task_id>/complete/",
        TaskCompleteView.as_view(),
        name="tasks-complete",
    ),
    path(
        "tasks/<str:task_id>/reopen/",
        TaskReopenView.as_view(),
        name="tasks-reopen",
    ),
    path(
        "tasks/<str:task_id>/duplicate-draft/",
        TaskDuplicateDraftView.as_view(),
        name="tasks-duplicate-draft",
    ),
    path("inbox/", InboxView.as_view(), name="inbox"),
    path("activities/", ActivitiesView.as_view(), name="activities"),
]
