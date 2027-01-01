"""Lightweight unauthenticated health check endpoint for Render."""

from __future__ import annotations

from typing import Any

from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView


class HealthCheckView(APIView):
    """Return HTTP 200 {"status": "ok"} with no auth and no diagnostics."""

    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]
    http_method_names = ["get", "head", "options"]

    def get(self, request: Any) -> Response:
        del request
        return Response({"status": "ok"}, status=status.HTTP_200_OK)
