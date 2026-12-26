import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from typing import Any
from uuid import UUID

import psycopg
import pytest
from django.conf import settings
from django.middleware.csrf import get_token
from django.test import RequestFactory
from psycopg import sql

from verification.postgres.auth_rate_buckets import (
    CHANGE_PASSWORD_ACCOUNT_POLICY,
    LOGIN_EMAIL_POLICY,
    LOGIN_IP_POLICY,
    SECURITY_LOGGER_NAME,
    RateBucketRequest,
    RateLimitExceededError,
    RateScopeKind,
    create_rate_bucket_schema_objects,
    evaluate_csrf_and_auth_boundary,
    purge_expired_rate_buckets,
    reserve_rate_budget_atomically,
)
from verification.postgres.harness import open_postgres_verification_harness


def _uuid(n: int) -> UUID:
    return UUID(int=0xFE000000_0000_4000_8000_000000000000 + n)


USER_1 = _uuid(1)
T0 = datetime(2027, 6, 1, 12, 0, tzinfo=timezone.utc)


class _ListLogHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(self.format(record))


def test_concurrent_rate_reservations_never_exceed_configured_ceiling() -> None:
    """Spawn 10 real concurrent PostgreSQL connections racing against a limit-5
    bucket: prove STRICTLY 5 succeed and STRICTLY 5 fail with RateLimitExceededError
    (zero TOCTOU lost-update overruns!).
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_rate_bucket_schema_objects(harness.conn_a, s)

        worker_count = 10
        barrier = Barrier(worker_count)

        def _worker() -> tuple[str, Any]:
            # Open a dedicated real PostgreSQL connection per concurrent worker!
            conn = psycopg.connect(**harness.config.conninfo_kwargs(), autocommit=False)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        sql.SQL("SET search_path TO {}").format(sql.Identifier(s))
                    )
                conn.commit()

                barrier.wait(timeout=5.0)
                try:
                    res = reserve_rate_budget_atomically(
                        conn,
                        s,
                        (
                            RateBucketRequest(
                                policy=LOGIN_EMAIL_POLICY,
                                raw_identifier="alice@example.com",
                            ),
                            RateBucketRequest(
                                policy=LOGIN_IP_POLICY,
                                raw_identifier="203.0.113.10",
                            ),
                        ),
                        now=T0,
                    )
                    return ("allowed", res)
                except RateLimitExceededError as exc:
                    return ("throttled", exc)
            finally:
                conn.close()

        with ThreadPoolExecutor(max_workers=worker_count) as pool:
            futs = [pool.submit(_worker) for _ in range(worker_count)]
            outcomes = [f.result(timeout=10.0) for f in futs]

        allowed = [p for st, p in outcomes if st == "allowed"]
        throttled = [p for st, p in outcomes if st == "throttled"]
        assert len(allowed) == 5
        assert len(throttled) == 5
        assert all(exc.retry_after_seconds > 0 for exc in throttled)
        assert sorted(
            r.counts_by_scope[RateScopeKind.EMAIL_DIGEST] for r in allowed
        ) == [1, 2, 3, 4, 5]


def test_independent_budgets_expiration_no_permanent_lockout_and_real_vs_absent() -> (  # noqa: E501
    None
):
    """Verify:
    - Target email, IP, and account budgets operate independently.
    - Existing and nonexistent emails behave identically (same limits & errors).
    - Bounded temporary throttling clears automatically in the next window
      (NO permanent account lockout!) and expired buckets purge cleanly.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_rate_bucket_schema_objects(harness.conn_a, s)

        # 1. Exhaust real email (alice) & nonexistent email (ghost) identically (5 each)
        for email in ("Alice@Example.com", "ghost-absent@example.com"):
            for expected_count in range(1, 6):
                res = reserve_rate_budget_atomically(
                    harness.conn_a,
                    s,
                    (
                        RateBucketRequest(LOGIN_EMAIL_POLICY, email),
                        RateBucketRequest(LOGIN_IP_POLICY, "198.51.100.7"),
                    ),
                    now=T0,
                )
                assert res.counts_by_scope[RateScopeKind.EMAIL_DIGEST] == expected_count

            with pytest.raises(RateLimitExceededError) as exc_info:
                reserve_rate_budget_atomically(
                    harness.conn_b,
                    s,
                    (
                        RateBucketRequest(LOGIN_EMAIL_POLICY, email),
                        RateBucketRequest(LOGIN_IP_POLICY, "198.51.100.7"),
                    ),
                    now=T0 + timedelta(seconds=10),
                )
            assert exc_info.value.code == "RATE_LIMITED"
            assert exc_info.value.scope_kind == "email_digest"
            assert 1 <= exc_info.value.retry_after_seconds <= 900

        # 2. Independent target on the SAME IP still succeeds (IP count = 10 < 30)!
        bob_res = reserve_rate_budget_atomically(
            harness.conn_b,
            s,
            (
                RateBucketRequest(LOGIN_EMAIL_POLICY, "bob@example.com"),
                RateBucketRequest(LOGIN_IP_POLICY, "198.51.100.7"),
            ),
            now=T0 + timedelta(seconds=15),
        )
        assert bob_res.counts_by_scope[RateScopeKind.EMAIL_DIGEST] == 1
        assert bob_res.counts_by_scope[RateScopeKind.IP_DIGEST] == 11

        # 3. Independent account-scoped change_password budget is unaffected by
        #    alice's exhausted login email budget!
        acc_res = reserve_rate_budget_atomically(
            harness.conn_a,
            s,
            (
                RateBucketRequest(
                    CHANGE_PASSWORD_ACCOUNT_POLICY, str(USER_1), user_id=USER_1
                ),
            ),
            now=T0 + timedelta(seconds=20),
        )
        assert acc_res.counts_by_scope[RateScopeKind.ACCOUNT] == 1

        # 4. Window expiry -> NO permanent lockout! Advancing past 15m window
        #    allows alice immediately with count=1 in fresh window.
        next_window = T0 + timedelta(minutes=15)
        recovered = reserve_rate_budget_atomically(
            harness.conn_a,
            s,
            (
                RateBucketRequest(LOGIN_EMAIL_POLICY, "alice@example.com"),
                RateBucketRequest(LOGIN_IP_POLICY, "198.51.100.7"),
            ),
            now=next_window,
        )
        assert recovered.counts_by_scope[RateScopeKind.EMAIL_DIGEST] == 1
        assert recovered.counts_by_scope[RateScopeKind.IP_DIGEST] == 1

        # Expired prior-window rows purge cleanly while leaving current window!
        purged = purge_expired_rate_buckets(
            harness.conn_b, s, now=next_window, batch_size=50
        )
        assert purged == 5


def test_csrf_auth_boundary_and_zero_credentials_in_logs_or_storage() -> None:
    """Verify:
    - Real Django CsrfViewMiddleware rejects unsafe POST requests missing or
      mismatched CSRF tokens with structured 403 CSRF_FAILED.
    - Valid CSRF cookie + masked X-CSRFToken passes Django CSRF validation.
    - Unauthenticated protected route returns structured 403 AUTHENTICATION_REQUIRED
      (never 401 fake challenge).
    - Zero raw emails, IPs, passwords, or CSRF tokens appear in security logs
      or in PostgreSQL `auth_rate_buckets` storage!
    """
    logger = logging.getLogger(SECURITY_LOGGER_NAME)
    handler = _ListLogHandler()
    logger.addHandler(handler)
    prev_level = logger.level
    logger.setLevel(logging.INFO)

    secret_email = "sensitive-alice@example.com"
    secret_ip = "203.0.113.244"
    secret_password = "ultra-secret-password-never-log!"

    try:
        with open_postgres_verification_harness() as harness:
            s = harness.schema_name
            create_rate_bucket_schema_objects(harness.conn_a, s)

            # Trigger rate limit to exercise security log emission
            for _ in range(5):
                reserve_rate_budget_atomically(
                    harness.conn_a,
                    s,
                    (
                        RateBucketRequest(LOGIN_EMAIL_POLICY, secret_email),
                        RateBucketRequest(LOGIN_IP_POLICY, secret_ip),
                    ),
                    now=T0,
                )
            with pytest.raises(RateLimitExceededError):
                reserve_rate_budget_atomically(
                    harness.conn_b,
                    s,
                    (
                        RateBucketRequest(LOGIN_EMAIL_POLICY, secret_email),
                        RateBucketRequest(LOGIN_IP_POLICY, secret_ip),
                    ),
                    now=T0 + timedelta(seconds=5),
                )

            # Inspect raw PostgreSQL storage: ZERO raw email or raw IP!
            with harness.conn_a.cursor() as cur:
                cur.execute(
                    sql.SQL(
                        "SELECT scope_digest, operation, scope_kind "
                        "FROM {}.auth_rate_buckets"
                    ).format(sql.Identifier(s))
                )
                rows = cur.fetchall()
            harness.conn_a.commit()
            assert len(rows) == 2
            for digest, _op, _sk in rows:
                raw_bytes = bytes(digest)
                assert len(raw_bytes) == 32
                assert secret_email.encode("utf-8") not in raw_bytes
                assert secret_ip.encode("utf-8") not in raw_bytes

            # Real Django CsrfViewMiddleware boundary verification!
            factory = RequestFactory()

            # 1. Unsafe POST without CSRF cookie/header -> 403 CSRF_FAILED
            bad_post = factory.post(
                "/api/v1/auth/login/",
                data={"email": secret_email, "password": secret_password},
            )
            bad_resp = evaluate_csrf_and_auth_boundary(
                bad_post, require_authenticated=False, is_authenticated=False
            )
            assert bad_resp.status_code == 403
            assert json.loads(bad_resp.content) == {"code": "CSRF_FAILED"}

            # 2. Bootstrap real Django CSRF token & send cookie + X-CSRFToken -> 200
            boot_req = factory.get("/api/v1/auth/csrf/")
            masked_token = get_token(boot_req)
            csrf_cookie_val = boot_req.META["CSRF_COOKIE"]

            good_post = factory.post(
                "/api/v1/auth/login/",
                data={"email": secret_email, "password": secret_password},
                HTTP_X_CSRFTOKEN=masked_token,
            )
            good_post.COOKIES[settings.CSRF_COOKIE_NAME] = csrf_cookie_val
            good_resp = evaluate_csrf_and_auth_boundary(
                good_post, require_authenticated=False, is_authenticated=False
            )
            assert good_resp.status_code == 200

            # 3. Protected domain route with valid CSRF but unauthenticated ->
            #    403 AUTHENTICATION_REQUIRED (never 401!)
            unauth_post = factory.post(
                "/api/v1/tasks/",
                HTTP_X_CSRFTOKEN=masked_token,
            )
            unauth_post.COOKIES[settings.CSRF_COOKIE_NAME] = csrf_cookie_val
            unauth_resp = evaluate_csrf_and_auth_boundary(
                unauth_post, require_authenticated=True, is_authenticated=False
            )
            assert unauth_resp.status_code == 403
            assert json.loads(unauth_resp.content) == {
                "code": "AUTHENTICATION_REQUIRED"
            }

            # 4. Security logs emitted ZERO credentials, emails, IPs, or tokens!
            assert len(handler.messages) >= 3
            all_logs = "\n".join(handler.messages)
            for secret in (
                secret_email,
                secret_ip,
                secret_password,
                masked_token,
                csrf_cookie_val,
            ):
                assert secret not in all_logs
            assert harness.public_schema_unchanged()
    finally:
        logger.removeHandler(handler)
        logger.setLevel(prev_level)
