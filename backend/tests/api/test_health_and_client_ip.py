"""Tests for GET /api/v1/health/ and trusted proxy client IP extraction."""

from __future__ import annotations

import pytest
from django.test import override_settings
from rest_framework.test import APIClient, APIRequestFactory

from apps.core.common.api.cookies import get_client_ip

PROXY_SECRET = "trusted-proxy-shared-secret-at-least-32-bytes-long"


def test_health_endpoint_returns_200_without_auth():
    client = APIClient()
    response = client.get("/api/v1/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response["Cache-Control"] == "no-store"


def test_health_endpoint_rejects_post():
    client = APIClient()
    response = client.post("/api/v1/health/")
    assert response.status_code == 405


def test_client_ip_uses_remote_addr_by_default_and_ignores_spoofed_headers():
    factory = APIRequestFactory()
    request = factory.get(
        "/api/v1/auth/login/",
        REMOTE_ADDR="10.0.0.5",
        HTTP_X_FORWARDED_FOR="198.51.100.99",
        HTTP_CF_CONNECTING_IP="198.51.100.88",
        HTTP_X_PACED_CLIENT_IP="198.51.100.77",
        HTTP_X_PACED_PROXY_SECRET=PROXY_SECRET,
    )
    assert get_client_ip(request) == "10.0.0.5"


@override_settings(PACED_PROXY_SHARED_SECRET=PROXY_SECRET)
def test_client_ip_accepts_valid_ipv4_and_ipv6_from_trusted_proxy():
    factory = APIRequestFactory()
    req_v4 = factory.get(
        "/api/v1/auth/login/",
        REMOTE_ADDR="10.0.0.5",
        HTTP_X_PACED_PROXY_SECRET=PROXY_SECRET,
        HTTP_X_PACED_CLIENT_IP="203.0.113.42",
    )
    assert get_client_ip(req_v4) == "203.0.113.42"

    req_v6 = factory.get(
        "/api/v1/auth/login/",
        REMOTE_ADDR="10.0.0.5",
        HTTP_X_PACED_PROXY_SECRET=PROXY_SECRET,
        HTTP_X_PACED_CLIENT_IP="2001:0db8:0000:0000:0000:0000:0000:0001",
    )
    assert get_client_ip(req_v6) == "2001:db8::1"


@override_settings(PACED_PROXY_SHARED_SECRET=PROXY_SECRET)
@pytest.mark.parametrize(
    ("secret_header", "ip_header"),
    [
        ("", "203.0.113.42"),
        ("wrong-secret-attempt-that-does-not-match", "203.0.113.42"),
        (PROXY_SECRET, "not-an-ip"),
        (PROXY_SECRET, "203.0.113.42, 198.51.100.1"),
        (PROXY_SECRET, ""),
    ],
)
def test_client_ip_rejects_untrusted_or_malformed_proxy_headers(
    secret_header, ip_header
):
    factory = APIRequestFactory()
    request = factory.get(
        "/api/v1/auth/login/",
        REMOTE_ADDR="10.0.0.5",
        HTTP_X_FORWARDED_FOR="198.51.100.99",
        HTTP_X_PACED_PROXY_SECRET=secret_header,
        HTTP_X_PACED_CLIENT_IP=ip_header,
    )
    assert get_client_ip(request) == "10.0.0.5"


@override_settings(PACED_PROXY_SHARED_SECRET=PROXY_SECRET)
def test_trusted_proxy_headers_isolate_rate_limit_buckets_across_beta_users():
    """Two users behind the same Render proxy IP get distinct rate-limit identities,
    while a spoofed header without the shared secret falls back to REMOTE_ADDR.
    """
    from apps.accounts.rate_limits import (
        RateOperation,
        RateScopeKind,
        compute_scope_digest,
    )

    factory = APIRequestFactory()
    req_user_a = factory.post(
        "/api/v1/auth/login/",
        REMOTE_ADDR="10.0.0.5",
        HTTP_X_PACED_PROXY_SECRET=PROXY_SECRET,
        HTTP_X_PACED_CLIENT_IP="203.0.113.10",
    )
    req_user_b = factory.post(
        "/api/v1/auth/login/",
        REMOTE_ADDR="10.0.0.5",
        HTTP_X_PACED_PROXY_SECRET=PROXY_SECRET,
        HTTP_X_PACED_CLIENT_IP="203.0.113.20",
    )
    req_spoofed = factory.post(
        "/api/v1/auth/login/",
        REMOTE_ADDR="10.0.0.5",
        HTTP_X_PACED_PROXY_SECRET="spoofed-secret",
        HTTP_X_PACED_CLIENT_IP="203.0.113.99",
    )

    ip_a = get_client_ip(req_user_a)
    ip_b = get_client_ip(req_user_b)
    ip_spoof = get_client_ip(req_spoofed)

    assert ip_a == "203.0.113.10"
    assert ip_b == "203.0.113.20"
    assert ip_spoof == "10.0.0.5"

    digest_a = compute_scope_digest(RateOperation.LOGIN, RateScopeKind.IP_DIGEST, ip_a)
    digest_b = compute_scope_digest(RateOperation.LOGIN, RateScopeKind.IP_DIGEST, ip_b)
    digest_spoof = compute_scope_digest(
        RateOperation.LOGIN, RateScopeKind.IP_DIGEST, ip_spoof
    )
    digest_proxy = compute_scope_digest(
        RateOperation.LOGIN, RateScopeKind.IP_DIGEST, "10.0.0.5"
    )

    assert digest_a != digest_b
    assert digest_spoof == digest_proxy
