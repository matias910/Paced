"""Categories API URL routing."""

from django.urls import path

from apps.categories.api.views import CategoryCollectionView

urlpatterns = [
    path("categories/", CategoryCollectionView.as_view(), name="categories-collection"),
]
