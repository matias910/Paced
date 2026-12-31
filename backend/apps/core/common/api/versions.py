"""Shared optimistic-concurrency header parsing (`X-Expected-Version`)."""

from __future__ import annotations

import re
from typing import Any

from apps.core.common.api.errors import ExpectedVersionRequiredAPIError

MAX_BIGINT_VERSION = 9_223_372_036_854_775_807
_POSITIVE_DECIMAL_RE = re.compile(r"^[1-9][0-9]{0,18}$")


def extract_expected_version(request: Any) -> int:
    """Validate and parse required positive decimal `X-Expected-Version` header."""
    django_request = getattr(request, "_request", request)
    raw = django_request.META.get("HTTP_X_EXPECTED_VERSION")
    if not isinstance(raw, str):
        raise ExpectedVersionRequiredAPIError()
    stripped = raw.strip()
    if not _POSITIVE_DECIMAL_RE.match(stripped):
        raise ExpectedVersionRequiredAPIError()
    parsed = int(stripped)
    if parsed < 1 or parsed > MAX_BIGINT_VERSION:
        raise ExpectedVersionRequiredAPIError()
    return parsed
