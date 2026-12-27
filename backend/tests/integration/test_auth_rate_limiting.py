"""Production PostgreSQL integration & concurrency tests for Phase 06.2 A03b (#166).

Covers all A03b acceptance criteria:
- `auth_rate_buckets` PostgreSQL constraints (invalid operation/scope/digest/count/
  window/blocked_until and composite uniqueness)
- Domain-separated HMAC-SHA256 digests, canonical email & IP parsing, fail-closed
  key validation, coordinated key rotation, and zero plaintext in DB/logs
- 10 concurrent contenders vs 5 available reservations under Barrier (exact 5/5)
- Atomic two-scope all-or-nothing (denied scope does not increment sibling scope)
- Registration (3/1h email, 10/1h IP) and Login (5/15m email, 30/15m IP) budgets,
  unrelated target separation, existing/nonexistent target parity, window expiry
- Lock-wait window-boundary recomputation
- Rank 0 nesting rejection and reservation survival across downstream rollback
- Bounded `FOR UPDATE SKIP LOCKED` concurrent expiry cleanup
- Real `429 RATE_LIMIT_EXCEEDED` + `Retry-After` + `Cache-Control: no-store` wire test
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from typing import Any

import pytest
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import override_settings
from django.urls import include, path
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.test import APIClient
from rest_framework.views import APIView

from apps.accounts.models import AuthRateBucket
from apps.accounts.rate_limits import (
    LOGIN_EMAIL_POLICY,
    LOGIN_IP_POLICY,
    MAX_TEMP_BACKOFF,
    RATE_LIMIT_LOGGER_NAME,
    REGISTRATION_EMAIL_POLICY,
    REGISTRATION_IP_POLICY,
    RateBucketRequest,
    RateLimitConfigurationError,
    RateLimitExceededError,
    RateLimitNestingError,
    RateOperation,
    RateScopeKind,
    align_fixed_window,
    compute_scope_digest,
    purge_expired_rate_buckets,
    reserve_rate_budget,
)
from apps.accounts.services import create_account
from apps.core.common.api.csrf import EnforcePublicCsrfMixin

T0 = datetime(2027, 5, 1, 12, 0, tzinfo=dt_timezone.utc)


def _fixed_clock(moment: datetime):
    return lambda: moment


# ---------------------------------------------------------------------------
# Test-only 429 wire probe (never mounted in config.urls)
# ---------------------------------------------------------------------------


class _RateLimitedProbeView(EnforcePublicCsrfMixin, APIView):
    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]

    def post(self, request: Any) -> Response:
        email = str(request.data.get("email", ""))
        client_ip = str(request.META.get("REMOTE_ADDR", "127.0.0.1"))
        reserve_rate_budget(
            (
                RateBucketRequest(LOGIN_EMAIL_POLICY, email),
                RateBucketRequest(LOGIN_IP_POLICY, client_ip),
            ),
            now_fn=_fixed_clock(T0),
        )
        return Response({"admitted": True}, status=200)


urlpatterns = [
    path("api/v1/", include("apps.accounts.api.urls")),
    path("api/v1/_test/rate-probe/", _RateLimitedProbeView.as_view()),
]


class _ListLogHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(self.format(record))


@pytest.mark.django_db
def test_auth_rate_buckets_postgres_constraints_and_indexes() -> None:
    w_start, w_end = align_fixed_window(T0, timedelta(minutes=15))
    valid_digest = compute_scope_digest(
        RateOperation.LOGIN,
        RateScopeKind.EMAIL_DIGEST,
        "alice@example.com",
    )
    assert len(valid_digest) == 32

    AuthRateBucket.objects.create(
        operation="login",
        scope_kind="email_digest",
        scope_digest=valid_digest,
        window_start=w_start,
        window_end=w_end,
        count=1,
        blocked_until=None,
    )

    invalid_cases: list[tuple[dict[str, Any], str]] = [
        (
            {
                "operation": "login",
                "scope_kind": "email_digest",
                "scope_digest": valid_digest,
                "window_start": w_start,
                "window_end": w_end,
                "count": 0,
            },
            "auth_rate_buckets_key_uq",
        ),
        (
            {
                "operation": "invalid_op",
                "scope_kind": "email_digest",
                "scope_digest": b"x" * 32,
                "window_start": w_start,
                "window_end": w_end,
                "count": 0,
            },
            "auth_rate_buckets_operation_chk",
        ),
        (
            {
                "operation": "login",
                "scope_kind": "raw_email",
                "scope_digest": b"x" * 32,
                "window_start": w_start,
                "window_end": w_end,
                "count": 0,
            },
            "auth_rate_buckets_scope_kind_chk",
        ),
        (
            {
                "operation": "login",
                "scope_kind": "email_digest",
                "scope_digest": b"short-digest",
                "window_start": w_start,
                "window_end": w_end,
                "count": 0,
            },
            "auth_rate_buckets_digest_len_chk",
        ),
        (
            {
                "operation": "login",
                "scope_kind": "email_digest",
                "scope_digest": b"y" * 32,
                "window_start": w_start,
                "window_end": w_start,
                "count": 0,
            },
            "auth_rate_buckets_window_bounds_chk",
        ),
        (
            {
                "operation": "login",
                "scope_kind": "email_digest",
                "scope_digest": b"z" * 32,
                "window_start": w_start,
                "window_end": w_end,
                "count": -1,
            },
            "auth_rate_buckets_count_nonneg_chk",
        ),
        (
            {
                "operation": "login",
                "scope_kind": "email_digest",
                "scope_digest": b"w" * 32,
                "window_start": w_start,
                "window_end": w_end,
                "count": 1,
                "blocked_until": w_end + timedelta(seconds=1),
            },
            "auth_rate_buckets_blocked_bounds_chk",
        ),
    ]
    for kwargs, constraint_name in invalid_cases:
        with pytest.raises(IntegrityError) as exc_info:
            with transaction.atomic():
                AuthRateBucket.objects.create(**kwargs)
        assert constraint_name in str(exc_info.value)


@pytest.mark.django_db(transaction=True)
def test_digest_domain_separation_key_validation_rotation_and_zero_plaintext() -> None:
    # 1. Canonicalization & domain separation.
    d1 = compute_scope_digest(
        RateOperation.LOGIN, RateScopeKind.EMAIL_DIGEST, "  Alice@Example.COM "
    )
    d2 = compute_scope_digest(
        RateOperation.LOGIN, RateScopeKind.EMAIL_DIGEST, "alice@example.com"
    )
    assert d1 == d2
    assert len(d1) == 32

    d_reg = compute_scope_digest(
        RateOperation.REGISTRATION, RateScopeKind.EMAIL_DIGEST, "alice@example.com"
    )
    assert d_reg != d1

    ip1 = compute_scope_digest(
        RateOperation.LOGIN, RateScopeKind.IP_DIGEST, "2001:0db8:0000:0000::0001"
    )
    ip2 = compute_scope_digest(
        RateOperation.LOGIN, RateScopeKind.IP_DIGEST, "2001:db8::1"
    )
    assert ip1 == ip2

    # 2. Fail-closed key validation (missing, short, SECRET_KEY reuse, missing key_id).
    with override_settings(PACED_RATE_LIMIT_KEY=""):
        with pytest.raises(RateLimitConfigurationError):
            compute_scope_digest(
                RateOperation.LOGIN, RateScopeKind.EMAIL_DIGEST, "alice@example.com"
            )
    with override_settings(PACED_RATE_LIMIT_KEY="too-short-key"):
        with pytest.raises(RateLimitConfigurationError):
            compute_scope_digest(
                RateOperation.LOGIN, RateScopeKind.EMAIL_DIGEST, "alice@example.com"
            )
    with override_settings(
        PACED_RATE_LIMIT_KEY="paced-test-only-not-for-deployment",
    ):
        with pytest.raises(RateLimitConfigurationError, match="SECRET_KEY"):
            compute_scope_digest(
                RateOperation.LOGIN, RateScopeKind.EMAIL_DIGEST, "alice@example.com"
            )
    with override_settings(PACED_RATE_LIMIT_KEY_ID=""):
        with pytest.raises(RateLimitConfigurationError):
            compute_scope_digest(
                RateOperation.LOGIN, RateScopeKind.EMAIL_DIGEST, "alice@example.com"
            )

    # 3. Coordinated key rotation preserves active window budget without reset!
    key_v1 = "rotation-key-v1-independent-32-plus-bytes-secret"
    key_v2 = "rotation-key-v2-independent-32-plus-bytes-secret"
    secret_email = "rotate-user@example.com"
    secret_ip = "198.51.100.77"

    with override_settings(
        PACED_RATE_LIMIT_KEY=key_v1,
        PACED_RATE_LIMIT_KEY_ID="k-v1",
        PACED_RATE_LIMIT_PREVIOUS_KEYS={},
    ):
        for _ in range(3):
            reserve_rate_budget(
                (RateBucketRequest(LOGIN_EMAIL_POLICY, secret_email),),
                now_fn=_fixed_clock(T0),
            )

    # Rotate to key_v2 while keeping key_v1 in PACED_RATE_LIMIT_PREVIOUS_KEYS.
    logger = logging.getLogger(RATE_LIMIT_LOGGER_NAME)
    handler = _ListLogHandler()
    logger.addHandler(handler)
    prev_level = logger.level
    logger.setLevel(logging.INFO)
    try:
        with override_settings(
            PACED_RATE_LIMIT_KEY=key_v2,
            PACED_RATE_LIMIT_KEY_ID="k-v2",
            PACED_RATE_LIMIT_PREVIOUS_KEYS={"k-v1": key_v1},
        ):
            # 2 more attempts succeed (3 from v1 + 2 from v2 = 5/5).
            for expected_total in (4, 5):
                res = reserve_rate_budget(
                    (
                        RateBucketRequest(LOGIN_EMAIL_POLICY, secret_email),
                        RateBucketRequest(LOGIN_IP_POLICY, secret_ip),
                    ),
                    now_fn=_fixed_clock(T0 + timedelta(seconds=10)),
                )
                assert res.counts_by_scope[RateScopeKind.EMAIL_DIGEST] == expected_total

            # 6th attempt in same window is BLOCKED!
            with pytest.raises(RateLimitExceededError) as exc_info:
                reserve_rate_budget(
                    (
                        RateBucketRequest(LOGIN_EMAIL_POLICY, secret_email),
                        RateBucketRequest(LOGIN_IP_POLICY, secret_ip),
                    ),
                    now_fn=_fixed_clock(T0 + timedelta(seconds=20)),
                )
            assert 1 <= exc_info.value.retry_after_seconds <= 900

            # Next window admits fresh reservations automatically.
            next_window_res = reserve_rate_budget(
                (RateBucketRequest(LOGIN_EMAIL_POLICY, secret_email),),
                now_fn=_fixed_clock(T0 + timedelta(minutes=15)),
            )
            assert next_window_res.counts_by_scope[RateScopeKind.EMAIL_DIGEST] == 1
    finally:
        logger.removeHandler(handler)
        logger.setLevel(prev_level)

    # 4. Zero raw email or IP in PostgreSQL rows OR security logs!
    for bucket in AuthRateBucket.objects.all():
        raw_bytes = bytes(bucket.scope_digest)
        assert len(raw_bytes) == 32
        assert secret_email.encode() not in raw_bytes
        assert secret_ip.encode() not in raw_bytes

    all_logs = "\n".join(handler.messages)
    assert "auth_rate_limited" in all_logs
    assert secret_email not in all_logs
    assert secret_ip not in all_logs
    assert key_v1 not in all_logs
    assert key_v2 not in all_logs


@pytest.mark.django_db(transaction=True)
def test_ten_concurrent_contenders_exact_five_admissions() -> None:
    contenders = 10
    barrier = threading.Barrier(contenders)
    admitted: list[int] = []
    rejected: list[int] = []
    lock = threading.Lock()

    def _contender(idx: int) -> None:
        try:
            barrier.wait(timeout=5.0)
            res = reserve_rate_budget(
                (
                    RateBucketRequest(LOGIN_EMAIL_POLICY, "  Race@Example.COM "),
                    RateBucketRequest(LOGIN_IP_POLICY, "203.0.113.10"),
                ),
                now_fn=_fixed_clock(T0),
            )
            with lock:
                admitted.append(res.counts_by_scope[RateScopeKind.EMAIL_DIGEST])
        except RateLimitExceededError as exc:
            assert 1 <= exc.retry_after_seconds <= int(MAX_TEMP_BACKOFF.total_seconds())
            with lock:
                rejected.append(exc.retry_after_seconds)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=contenders) as pool:
        futures = [pool.submit(_contender, i) for i in range(contenders)]
        for fut in futures:
            fut.result(timeout=10.0)

    assert sorted(admitted) == [1, 2, 3, 4, 5]
    assert len(rejected) == 5

    email_digest = compute_scope_digest(
        RateOperation.LOGIN, RateScopeKind.EMAIL_DIGEST, "race@example.com"
    )
    ip_digest = compute_scope_digest(
        RateOperation.LOGIN, RateScopeKind.IP_DIGEST, "203.0.113.10"
    )
    email_bucket = AuthRateBucket.objects.get(scope_digest=email_digest)
    ip_bucket = AuthRateBucket.objects.get(scope_digest=ip_digest)
    assert email_bucket.count == 5
    assert email_bucket.blocked_until is not None
    # Denied attempts MUST NOT have incremented the IP scope past 5!
    assert ip_bucket.count == 5


@pytest.mark.django_db(transaction=True)
def test_multi_scope_all_or_nothing_parity_window_boundary_and_rank0_survival() -> None:
    # Existing account vs nonexistent account receive identical budgets.
    create_account(
        email="exists@example.com",
        password="correct-horse-battery-staple!",
    )

    # Registration budget: 3/hour email, 10/hour IP.
    for i in range(1, 4):
        res = reserve_rate_budget(
            (
                RateBucketRequest(REGISTRATION_EMAIL_POLICY, "exists@example.com"),
                RateBucketRequest(REGISTRATION_IP_POLICY, "198.51.100.20"),
            ),
            now_fn=_fixed_clock(T0),
        )
        assert res.counts_by_scope[RateScopeKind.EMAIL_DIGEST] == i
        assert res.counts_by_scope[RateScopeKind.IP_DIGEST] == i

    # 4th attempt for same email is denied AND IP count stays 3 (all-or-nothing!).
    with pytest.raises(RateLimitExceededError):
        reserve_rate_budget(
            (
                RateBucketRequest(REGISTRATION_EMAIL_POLICY, "  EXISTS@example.com "),
                RateBucketRequest(REGISTRATION_IP_POLICY, "198.51.100.20"),
            ),
            now_fn=_fixed_clock(T0 + timedelta(minutes=1)),
        )
    ip_digest = compute_scope_digest(
        RateOperation.REGISTRATION, RateScopeKind.IP_DIGEST, "198.51.100.20"
    )
    assert AuthRateBucket.objects.get(scope_digest=ip_digest).count == 3

    # Unrelated nonexistent email from same IP still admitted (IP increments to 4).
    other = reserve_rate_budget(
        (
            RateBucketRequest(REGISTRATION_EMAIL_POLICY, "nonexistent@example.com"),
            RateBucketRequest(REGISTRATION_IP_POLICY, "198.51.100.20"),
        ),
        now_fn=_fixed_clock(T0 + timedelta(minutes=2)),
    )
    assert other.counts_by_scope[RateScopeKind.EMAIL_DIGEST] == 1
    assert other.counts_by_scope[RateScopeKind.IP_DIGEST] == 4

    # Lock-wait window boundary: clock crosses window_end between alignment and
    # post-lock check -> retries cleanly into the next window without reserving
    # into the ended window!
    clock_ticks = iter(
        [
            T0 + timedelta(minutes=14, seconds=59),  # initial alignment (12:00-12:15)
            T0 + timedelta(minutes=15, seconds=1),  # post-lock check (window ended!)
            T0 + timedelta(minutes=15, seconds=1),  # retry alignment (12:15-12:30)
            T0 + timedelta(minutes=15, seconds=1),  # retry post-lock check
        ]
    )
    boundary_res = reserve_rate_budget(
        (RateBucketRequest(LOGIN_EMAIL_POLICY, "boundary@example.com"),),
        now_fn=lambda: next(clock_ticks),
    )
    assert boundary_res.window_end == T0 + timedelta(minutes=30)
    assert boundary_res.counts_by_scope[RateScopeKind.EMAIL_DIGEST] == 1

    # Nesting inside an outer transaction is rejected fail-closed!
    with pytest.raises(RateLimitNestingError):
        with transaction.atomic():
            reserve_rate_budget(
                (RateBucketRequest(LOGIN_EMAIL_POLICY, "nested@example.com"),),
                now_fn=_fixed_clock(T0),
            )

    # Rank 0 reservation committed BEFORE downstream rolled-back work SURVIVES!
    reserve_rate_budget(
        (RateBucketRequest(LOGIN_EMAIL_POLICY, "survive@example.com"),),
        now_fn=_fixed_clock(T0),
    )
    with pytest.raises(RuntimeError, match="downstream auth failure"):
        with transaction.atomic():
            raise RuntimeError("downstream auth failure")

    survive_digest = compute_scope_digest(
        RateOperation.LOGIN, RateScopeKind.EMAIL_DIGEST, "survive@example.com"
    )
    assert AuthRateBucket.objects.get(scope_digest=survive_digest).count == 1


@pytest.mark.django_db(transaction=True)
def test_bounded_skip_locked_expiry_cleanup_concurrency() -> None:
    past = T0 - timedelta(hours=2)
    future = T0 + timedelta(hours=2)

    # Create 3 expired buckets and 1 live bucket.
    for idx in range(3):
        reserve_rate_budget(
            (RateBucketRequest(LOGIN_EMAIL_POLICY, f"expired{idx}@example.com"),),
            now_fn=_fixed_clock(past),
        )
    reserve_rate_budget(
        (RateBucketRequest(LOGIN_EMAIL_POLICY, "live@example.com"),),
        now_fn=_fixed_clock(future),
    )
    assert AuthRateBucket.objects.count() == 4

    locked_target = AuthRateBucket.objects.filter(window_end__lte=T0).first()
    assert locked_target is not None

    row_locked = threading.Event()
    release_row = threading.Event()

    def _hold_expired_row() -> None:
        try:
            with transaction.atomic():
                with connection.cursor() as cur:
                    cur.execute(
                        "SELECT id FROM auth_rate_buckets WHERE id = %s FOR UPDATE",
                        (locked_target.id,),
                    )
                    row_locked.set()
                    assert release_row.wait(timeout=3.0)
        finally:
            close_old_connections()

    def _run_purge() -> int:
        try:
            return purge_expired_rate_buckets(batch_size=10, now_fn=_fixed_clock(T0))
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_hold = pool.submit(_hold_expired_row)
        assert row_locked.wait(timeout=3.0)

        # SKIP LOCKED deletes the 2 unlocked expired rows immediately without blocking!
        deleted_first = pool.submit(_run_purge).result(timeout=3.0)
        assert deleted_first == 2

        release_row.set()
        fut_hold.result(timeout=3.0)

    # Second purge removes the remaining released expired row; live row untouched.
    assert purge_expired_rate_buckets(batch_size=10, now_fn=_fixed_clock(T0)) == 1
    assert AuthRateBucket.objects.count() == 1


@pytest.mark.django_db(transaction=True)
@override_settings(ROOT_URLCONF=__name__)
def test_429_rate_limit_exceeded_wire_response_headers_and_no_leak() -> None:
    client = APIClient(enforce_csrf_checks=True)
    boot = client.get("/api/v1/auth/csrf/", secure=True)
    csrf_token = boot.json()["csrf_token"]

    target_email = "wire-429@example.com"
    for _ in range(5):
        ok = client.post(
            "/api/v1/_test/rate-probe/",
            data={"email": target_email},
            format="json",
            secure=True,
            HTTP_X_CSRFTOKEN=csrf_token,
            HTTP_ORIGIN="https://testserver",
            HTTP_REFERER="https://testserver/",
        )
        assert ok.status_code == 200
        assert ok["Cache-Control"] == "no-store"

    limited = client.post(
        "/api/v1/_test/rate-probe/",
        data={"email": target_email},
        format="json",
        secure=True,
        HTTP_X_CSRFTOKEN=csrf_token,
        HTTP_ORIGIN="https://testserver",
        HTTP_REFERER="https://testserver/",
    )
    assert limited.status_code == 429
    assert limited["Cache-Control"] == "no-store"
    retry_after = int(limited["Retry-After"])
    assert 1 <= retry_after <= 900
    assert limited.json() == {
        "code": "RATE_LIMIT_EXCEEDED",
        "message": "Too many requests. Please try again later.",
    }
    body_text = limited.content.decode()
    assert target_email not in body_text
    assert "email_digest" not in body_text
    assert "127.0.0.1" not in body_text


@pytest.mark.django_db(transaction=True)
def test_one_use_login_settlement_prevents_double_refund_and_expired_window() -> None:
    """A06a backend guard #2: settlement handle is strictly one-use per request
    and only refunds while the original bucket window is still live.
    """
    # Reserve 3 attempts (simulating 2 prior failures + 1 current attempt).
    for _ in range(2):
        reserve_rate_budget(
            (RateBucketRequest(LOGIN_EMAIL_POLICY, "settle@example.com"),),
            now_fn=_fixed_clock(T0),
        )
    res = reserve_rate_budget(
        (RateBucketRequest(LOGIN_EMAIL_POLICY, "settle@example.com"),),
        now_fn=_fixed_clock(T0 + timedelta(seconds=5)),
    )
    settlement = res.settlements_by_scope[RateScopeKind.EMAIL_DIGEST]
    digest = compute_scope_digest(
        RateOperation.LOGIN, RateScopeKind.EMAIL_DIGEST, "settle@example.com"
    )
    assert AuthRateBucket.objects.get(scope_digest=digest).count == 3

    # First settle refunds ONLY this request (3 -> 2).
    assert settlement.settle(now_fn=_fixed_clock(T0 + timedelta(seconds=6))) is True
    assert settlement.is_settled is True
    assert AuthRateBucket.objects.get(scope_digest=digest).count == 2

    # Second settle on the same handle is a no-op (MUST NOT erase other failures!).
    assert settlement.settle(now_fn=_fixed_clock(T0 + timedelta(seconds=7))) is False
    assert AuthRateBucket.objects.get(scope_digest=digest).count == 2

    # Settlement after original window expired is refused (returns False).
    res_exp = reserve_rate_budget(
        (RateBucketRequest(LOGIN_EMAIL_POLICY, "settle-exp@example.com"),),
        now_fn=_fixed_clock(T0),
    )
    exp_settlement = res_exp.settlements_by_scope[RateScopeKind.EMAIL_DIGEST]
    exp_digest = compute_scope_digest(
        RateOperation.LOGIN, RateScopeKind.EMAIL_DIGEST, "settle-exp@example.com"
    )
    assert exp_settlement.settle(now_fn=_fixed_clock(T0 + timedelta(minutes=16))) is (
        False
    )
    assert AuthRateBucket.objects.get(scope_digest=exp_digest).count == 1
