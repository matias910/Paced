"""Tasks and standalone workspace API URL routing."""

from django.urls import path

from apps.tasks.api.recurrence_views import (
    OccurrenceCompleteView,
    OccurrenceDeleteCommitView,
    OccurrenceDetachCommitView,
    OccurrenceDetailView,
    OccurrenceDuplicateDraftView,
    OccurrenceEditCommitView,
    OccurrenceEditOptionsView,
    OccurrencePlanView,
    OccurrenceReopenView,
    OccurrenceStopRepeatingCommitView,
    SeriesCollectionView,
    SeriesDetailView,
    SeriesPreviewView,
    TaskConvertToSeriesView,
)
from apps.tasks.api.views import (
    ActivitiesView,
    InboxView,
    OverdueView,
    OverviewView,
    TaskCollectionView,
    TaskCompleteView,
    TaskDetailView,
    TaskDuplicateDraftView,
    TaskReopenView,
    TimelineView,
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
    path(
        "tasks/<str:task_id>/convert-to-series/",
        TaskConvertToSeriesView.as_view(),
        name="tasks-convert-to-series",
    ),
    path("series/preview/", SeriesPreviewView.as_view(), name="series-preview"),
    path("series/", SeriesCollectionView.as_view(), name="series-collection"),
    path("series/<str:series_id>/", SeriesDetailView.as_view(), name="series-detail"),
    path(
        "occurrences/<str:occurrence_id>/",
        OccurrenceDetailView.as_view(),
        name="occurrences-detail",
    ),
    path(
        "occurrences/<str:occurrence_id>/duplicate-draft/",
        OccurrenceDuplicateDraftView.as_view(),
        name="occurrences-duplicate-draft",
    ),
    path(
        "occurrences/<str:occurrence_id>/complete/",
        OccurrenceCompleteView.as_view(),
        name="occurrences-complete",
    ),
    path(
        "occurrences/<str:occurrence_id>/reopen/",
        OccurrenceReopenView.as_view(),
        name="occurrences-reopen",
    ),
    path(
        "occurrences/<str:occurrence_id>/edit-options/",
        OccurrenceEditOptionsView.as_view(),
        name="occurrences-edit-options",
    ),
    path(
        "occurrences/<str:occurrence_id>/plan/",
        OccurrencePlanView.as_view(),
        name="occurrences-plan",
    ),
    path(
        "occurrences/<str:occurrence_id>/edit/",
        OccurrenceEditCommitView.as_view(),
        name="occurrences-edit",
    ),
    path(
        "occurrences/<str:occurrence_id>/delete/",
        OccurrenceDeleteCommitView.as_view(),
        name="occurrences-delete",
    ),
    path(
        "occurrences/<str:occurrence_id>/stop-repeating/",
        OccurrenceStopRepeatingCommitView.as_view(),
        name="occurrences-stop-repeating",
    ),
    path(
        "occurrences/<str:occurrence_id>/detach/",
        OccurrenceDetachCommitView.as_view(),
        name="occurrences-detach",
    ),
    path("timeline/", TimelineView.as_view(), name="timeline"),
    path("inbox/", InboxView.as_view(), name="inbox"),
    path("overdue/", OverdueView.as_view(), name="overdue"),
    path("overview/", OverviewView.as_view(), name="overview"),
    path("activities/", ActivitiesView.as_view(), name="activities"),
]
