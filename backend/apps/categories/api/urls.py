"""Categories API URL routing."""

from django.urls import path

from apps.categories.api.views import CategoryCollectionView, CategoryDetailView

urlpatterns = [
    path("categories/", CategoryCollectionView.as_view(), name="categories-collection"),
    path(
        "categories/<str:category_id>/",
        CategoryDetailView.as_view(),
        name="categories-detail",
    ),
]
