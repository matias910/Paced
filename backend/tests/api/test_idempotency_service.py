"""Real PostgreSQL tests for shared transactional idempotency service (T01 #182)."""

from __future__ import annotations

import threading
from datetime import timedelta
from uuid import uuid4

import pytest
from django.db import close_old_connections
from django.utils import timezone

from apps.accounts.services import create_account
from apps.accounts.sessions import (
    AuthorizedSession,
    SessionAuthenticationError,
    issue_authenticated_session,
    logout_current_session,
)
from apps.categories.models import Category
from apps.categories.services import create_owned_category
from apps.core.idempotency import (
    DEFAULT_IDEMPOTENCY_TTL,
    IdempotencyKeyExpiredError,
    IdempotencyKeyReusedError,
    IdempotentMutationResult,
    UnsafeReplayPayloadError,
    compute_request_fingerprint,
    execute_idempotent_mutation,
    purge_expired_idempotency_records,
)
from apps.core.models import IdempotencyLedger

VALID_PW = "t01-idempotency-passphrase-2026!"


class _InjectedFailure(RuntimeError):
    pass


def test_fingerprint_omitted_vs_null_and_ignores_secrets() -> None:
    fp_omitted = compute_request_fingerprint(
        operation="POST",
        normalized_path="/api/v1/tasks/",
        payload={"title": "Write tests"},
    )
    fp_null = compute_request_fingerprint(
        operation="POST",
        normalized_path="/api/v1/tasks/",
        payload={"title": "Write tests", "category_id": None},
    )
    fp_with_secret = compute_request_fingerprint(
        operation="POST",
        normalized_path="/api/v1/tasks/",
        payload={"title": "Write tests", "cookie": "secret=1", "password": "pw"},
    )
    assert fp_omitted != fp_null
    assert fp_omitted == fp_with_secret


@pytest.mark.django_db(transaction=True)
def test_concurrent_same_key_retry_blocks_and_replays_single_mutation() -> None:
    acc = create_account(email="idem-race@example.com", password=VALID_PW)
    sess = issue_authenticated_session(email=acc.user.email, password=VALID_PW)
    shared_key = f"race-{uuid4()}"

    barrier = threading.Barrier(2)
    entered_mutation = threading.Event()
    outcomes: list[object] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def _worker(worker_idx: int) -> None:
        close_old_connections()
        try:
            barrier.wait(timeout=5)

            def _before_commit() -> None:
                entered_mutation.set()
                # Hold open briefly so the other thread hits ON CONFLICT lock wait.
                threading.Event().wait(0.15)

            res = create_owned_category(
                session_key=sess.session_key,
                idempotency_key=shared_key,
                name="Deep Work",
                before_commit_hook=_before_commit if worker_idx == 0 else None,
            )
            with lock:
                outcomes.append(res)
        except BaseException as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)
        finally:
            close_old_connections()

    t0 = threading.Thread(target=_worker, args=(0,))
    t1 = threading.Thread(target=_worker, args=(1,))
    t0.start()
    t1.start()
    t0.join(timeout=10)
    t1.join(timeout=10)

    assert not errors, f"Unexpected worker errors: {errors}"
    assert len(outcomes) == 2
    assert sum(1 for o in outcomes if o.replayed is False) == 1
    assert sum(1 for o in outcomes if o.replayed is True) == 1
    assert outcomes[0].body == outcomes[1].body
    assert outcomes[0].status_code == 201
    assert Category.objects.filter(user_id=acc.user.id).count() == 1
    assert IdempotencyLedger.objects.filter(user_id=acc.user.id).count() == 1


@pytest.mark.django_db(transaction=True)
def test_rollback_releases_key_for_clean_retry() -> None:
    acc = create_account(email="idem-rollback@example.com", password=VALID_PW)
    sess = issue_authenticated_session(email=acc.user.email, password=VALID_PW)
    key = f"rollback-{uuid4()}"

    def _boom() -> None:
        raise _InjectedFailure("Simulated crash before commit")

    with pytest.raises(_InjectedFailure):
        create_owned_category(
            session_key=sess.session_key,
            idempotency_key=key,
            name="Errands",
            before_commit_hook=_boom,
        )

    # Zero domain rows AND zero ledger rows leaked.
    assert Category.objects.filter(user_id=acc.user.id).count() == 0
    assert IdempotencyLedger.objects.filter(user_id=acc.user.id).count() == 0

    # Retrying the same key now succeeds cleanly.
    retry = create_owned_category(
        session_key=sess.session_key,
        idempotency_key=key,
        name="Errands",
    )
    assert retry.replayed is False
    assert retry.status_code == 201
    assert Category.objects.filter(user_id=acc.user.id, name="Errands").count() == 1


@pytest.mark.django_db(transaction=True)
def test_mismatch_expiry_purge_cross_owner_and_revoked_session() -> None:
    acc_a = create_account(email="idem-a@example.com", password=VALID_PW)
    acc_b = create_account(email="idem-b@example.com", password=VALID_PW)
    sess_a = issue_authenticated_session(email=acc_a.user.email, password=VALID_PW)
    sess_b = issue_authenticated_session(email=acc_b.user.email, password=VALID_PW)
    key = f"shared-key-{uuid4()}"

    base_now = timezone.now()
    first = create_owned_category(
        session_key=sess_a.session_key,
        idempotency_key=key,
        name="Health",
        now_fn=lambda: base_now,
    )
    assert first.replayed is False

    # Same owner + same key + different payload -> IdempotencyKeyReusedError.
    with pytest.raises(IdempotencyKeyReusedError):
        create_owned_category(
            session_key=sess_a.session_key,
            idempotency_key=key,
            name="Fitness",
            now_fn=lambda: base_now + timedelta(minutes=5),
        )

    # Different owner using the identical key string gets independent execution.
    other_owner = create_owned_category(
        session_key=sess_b.session_key,
        idempotency_key=key,
        name="Finance",
        now_fn=lambda: base_now + timedelta(minutes=5),
    )
    assert other_owner.replayed is False
    assert other_owner.body["name"] == "Finance"
    assert other_owner.body["id"] != first.body["id"]

    # After 24h TTL: unpurged key fails closed with IdempotencyKeyExpiredError.
    expired_now = base_now + DEFAULT_IDEMPOTENCY_TTL + timedelta(seconds=1)
    with pytest.raises(IdempotencyKeyExpiredError):
        create_owned_category(
            session_key=sess_a.session_key,
            idempotency_key=key,
            name="Health",
            now_fn=lambda: expired_now,
        )

    # Batched SKIP LOCKED cleanup removes expired rows only.
    fresh_key = f"fresh-{uuid4()}"
    create_owned_category(
        session_key=sess_a.session_key,
        idempotency_key=fresh_key,
        name="Reading",
        now_fn=lambda: base_now + timedelta(hours=20),
    )
    purged_first = purge_expired_idempotency_records(
        batch_size=10,
        now_fn=lambda: expired_now,
    )
    assert purged_first == 1
    purged_second = purge_expired_idempotency_records(
        batch_size=10,
        now_fn=lambda: base_now + DEFAULT_IDEMPOTENCY_TTL + timedelta(minutes=6),
    )
    assert purged_second == 1
    assert IdempotencyLedger.objects.filter(user_id=acc_a.user.id).count() == 1

    # Revoked session cannot replay even a valid non-expired key.
    logout_current_session(session_key=sess_a.session_key)
    with pytest.raises(SessionAuthenticationError):
        create_owned_category(
            session_key=sess_a.session_key,
            idempotency_key=fresh_key,
            name="Reading",
            now_fn=lambda: base_now + timedelta(hours=21),
        )


@pytest.mark.django_db(transaction=True)
def test_credential_hygiene_blocks_secret_bodies_and_strips_unsafe_headers() -> None:
    acc = create_account(email="idem-hygiene@example.com", password=VALID_PW)
    sess = issue_authenticated_session(email=acc.user.email, password=VALID_PW)

    def _unsafe_mutate(_ctx: AuthorizedSession) -> IdempotentMutationResult:
        return IdempotentMutationResult(
            status_code=201,
            body={"id": str(uuid4()), "csrf_token": "leak"},
        )

    with pytest.raises(UnsafeReplayPayloadError):
        execute_idempotent_mutation(
            session_key=sess.session_key,
            idempotency_key=f"hygiene-{uuid4()}",
            operation="POST",
            normalized_path="/api/v1/categories/",
            payload={"name": "Unsafe"},
            mutate_fn=_unsafe_mutate,
        )
    assert IdempotencyLedger.objects.filter(user_id=acc.user.id).count() == 0

    def _header_mutate(_ctx: AuthorizedSession) -> IdempotentMutationResult:
        return IdempotentMutationResult(
            status_code=201,
            body={"ok": True},
            headers={
                "Set-Cookie": "session=secret",
                "Authorization": "Bearer leak",
                "ETag": '"v1"',
            },
        )

    outcome = execute_idempotent_mutation(
        session_key=sess.session_key,
        idempotency_key=f"headers-{uuid4()}",
        operation="POST",
        normalized_path="/api/v1/categories/",
        payload={"name": "Headers"},
        mutate_fn=_header_mutate,
    )
    assert outcome.headers == {"etag": '"v1"'}
