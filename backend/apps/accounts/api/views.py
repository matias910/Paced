"""Accounts API views (Phase 06.2 A03a: public CSRF bootstrap only)."""

from __future__ import annotations

from typing import Any

from django.middleware.csrf import get_token
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView


class CsrfBootstrapView(APIView):
    """GET /api/v1/auth/csrf/ — Public masked CSRF token bootstrap.

    Uses Django's native `get_token()` so `CsrfViewMiddleware` sets the
    HttpOnly CSRF cookie without creating a Django session.
    """

    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]

    def get(self, request: Any) -> Response:
        django_request = getattr(request, "_request", request)
        csrf_token = get_token(django_request)
        return Response(
            {"csrf_token": csrf_token},
            status=status.HTTP_200_OK,
            headers={"Cache-Control": "no-store"},
        )
