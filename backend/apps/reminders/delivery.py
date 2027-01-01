"""Atomic observation renewal, FR04 account-wide delivery claims, and safe
SKIP LOCKED retention cleanup (Phase 06.5 M04).

Locking & correctness invariants:
- Global rank order: Rank 1 (`account_security` FOR SHARE) -> Rank 2
  (`django_session` + `authenticated_sessions` FOR SHARE) -> Rank 5
  (`tasks` or `recurring_series` FOR SHARE) -> Rank 6 (`reminder_observations`
  FOR UPDATE, `reminder_delivery_claims` atomic `ON CONFLICT DO NOTHING`).
- Persisted `reminder_semantic_generation` is ALWAYS read from PostgreSQL under
  the Rank 5 lock so A->B->A mutations invalidate obsolete observations while
  irrelevant edits (title/description/category/priority/effort) do not.
- Fresh server UTC time captured strictly after locks; grace window is
  `[trigger_at, trigger_at + 60s)`.
- No replay of committed delivery grants even if client never sees the response.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from django.db import DatabaseError, connection, transaction
from django.utils import timezone as dj_timezone

from apps.accounts.sessions import authorized_session
from apps.reminders.models import (
    Reminder,
    ReminderDeliveryClaim,
    ReminderObservation,
)
from apps.reminders.services import (
    resolve_all_day_trigger_utc,
    resolve_timed_trigger_utc,
)
from apps.reminders.tokens import (
    MAX_OBSERVATION_GAP,
    OBSERVE_MAX_BATCH,
    REMINDER_CHANNEL_VALUES,
    REMINDER_GRACE_WINDOW,
    ReminderRefError,
    VerifiedTriggerRef,
    compute_claim_retention_expiry,
    compute_context_digest,
    compute_logical_trigger_digest,
    mint_observation_ref,
    verify_observation_ref,
    verify_trigger_ref,
)
from apps.tasks.models import Task
from apps.tasks.recurrence.resolver import load_series_resolver

GRANT_DISPLAY_TTL = timedelta(seconds=15)


class ClaimDeniedError(Exception):
    """Structured HTTP 409 denial for `POST /reminder-delivery/claim/`."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


class DeliveryUnavailableError(Exception):
    """Raised when PostgreSQL is unavailable (fail closed 503)."""


@dataclass(frozen=True, slots=True)
class _LiveTriggerContext:
    activity_kind: str
    activity_id: UUID
    timing_kind: str
    effective_start_utc: datetime | None
    offset_minutes: int | None
    all_day_date: date | None
    local_reminder_time: time | None
    trigger_at: datetime
    trigger_digest: bytes
    context_digest: bytes
    semantic_generation: int
    title: str


def _format_utc_z(dt: datetime) -> str:
    return (
        dt.astimezone(dt_timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def _revalidate_live_trigger_under_root_lock(
    *,
    user_id: UUID,
    v_ref: VerifiedTriggerRef,
    timezone_name: str,
    display_tz: ZoneInfo,
    server_now: datetime,
) -> _LiveTriggerContext | None:
    """Re-resolve canonical activity under Rank 5 FOR SHARE lock and validate
    that its current effective reminder still matches `v_ref`'s logical trigger."""
    if v_ref.activity_kind == "task":
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT id, title, status, start_at, all_day_date,
                       reminder_semantic_generation
                FROM tasks
                WHERE id = %s AND user_id = %s
                FOR SHARE
                """,
                (v_ref.activity_id, user_id),
            )
            row = cur.fetchone()
        if row is None:
            return None
        t_id, title, status, start_at, all_day_date, sem_gen = row
        if status != "pending":
            return None
        rem = Reminder.objects.filter(user_id=user_id, task_id=t_id).first()
        if rem is None:
            return None

        if v_ref.timing_kind == "timed":
            if start_at is None or rem.offset_minutes is None:
                return None
            eff_start = start_at.astimezone(dt_timezone.utc)
            offset = int(rem.offset_minutes)
            if (
                v_ref.effective_start_utc != eff_start.replace(microsecond=0)
                or v_ref.offset_minutes != offset
            ):
                return None
            trig_at = resolve_timed_trigger_utc(
                start_at=eff_start, offset_minutes=offset
            )
            td = compute_logical_trigger_digest(
                owner_id=user_id,
                activity_kind="task",
                activity_id=t_id,
                timing_kind="timed",
                effective_start_utc=eff_start,
                offset_minutes=offset,
            )
            cd = compute_context_digest(
                owner_id=user_id,
                activity_kind="task",
                activity_id=t_id,
                trigger_digest=td,
                trigger_at=trig_at,
                timezone_name=timezone_name,
                semantic_generation=int(sem_gen),
            )
            return _LiveTriggerContext(
                activity_kind="task",
                activity_id=t_id,
                timing_kind="timed",
                effective_start_utc=eff_start,
                offset_minutes=offset,
                all_day_date=None,
                local_reminder_time=None,
                trigger_at=trig_at,
                trigger_digest=td,
                context_digest=cd,
                semantic_generation=int(sem_gen),
                title=str(title),
            )

        if v_ref.timing_kind == "all_day":
            if all_day_date is None or rem.local_reminder_time is None:
                return None
            if (
                v_ref.all_day_date != all_day_date
                or v_ref.local_reminder_time != rem.local_reminder_time
            ):
                return None
            trig_at = resolve_all_day_trigger_utc(
                floating_date=all_day_date,
                local_time=rem.local_reminder_time,
                tz_name=timezone_name,
            )
            td = compute_logical_trigger_digest(
                owner_id=user_id,
                activity_kind="task",
                activity_id=t_id,
                timing_kind="all_day",
                all_day_date=all_day_date,
                local_reminder_time=rem.local_reminder_time,
            )
            cd = compute_context_digest(
                owner_id=user_id,
                activity_kind="task",
                activity_id=t_id,
                trigger_digest=td,
                trigger_at=trig_at,
                timezone_name=timezone_name,
                semantic_generation=int(sem_gen),
            )
            return _LiveTriggerContext(
                activity_kind="task",
                activity_id=t_id,
                timing_kind="all_day",
                effective_start_utc=None,
                offset_minutes=None,
                all_day_date=all_day_date,
                local_reminder_time=rem.local_reminder_time,
                trigger_at=trig_at,
                trigger_digest=td,
                context_digest=cd,
                semantic_generation=int(sem_gen),
                title=str(title),
            )
        return None

    # Recurring occurrence: lock root RecurringSeries FOR SHARE and resolve canonically
    if v_ref.series_id is None or v_ref.segment_id is None or v_ref.slot_index is None:
        return None

    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT id, reminder_semantic_generation
            FROM recurring_series
            WHERE id = %s AND user_id = %s
            FOR SHARE
            """,
            (v_ref.series_id, user_id),
        )
        s_row = cur.fetchone()
    if s_row is None:
        return None
    _, sem_gen = s_row

    resolver = load_series_resolver(user_id=user_id, series_id=v_ref.series_id)
    seg = resolver.segments_by_id.get(v_ref.segment_id)
    if seg is None or seg.active_order is None:
        return None

    resolved = resolver.resolve_live_slot(
        seg, v_ref.slot_index, now=server_now, display_tz=display_tz
    )
    if (
        resolved is None
        or resolved.occurrence_id != v_ref.activity_id
        or resolved.status != "pending"
        or resolved.effective_reminder_timing is None
    ):
        return None

    timing = resolved.effective_reminder_timing
    if v_ref.timing_kind == "timed" and timing["kind"] == "timed":
        if resolved.effective_start_at is None:
            return None
        eff_start = resolved.effective_start_at.astimezone(dt_timezone.utc)
        offset = int(timing["offset_minutes"])
        if (
            v_ref.effective_start_utc != eff_start.replace(microsecond=0)
            or v_ref.offset_minutes != offset
        ):
            return None
        trig_at = resolve_timed_trigger_utc(start_at=eff_start, offset_minutes=offset)
        td = compute_logical_trigger_digest(
            owner_id=user_id,
            activity_kind="occurrence",
            activity_id=resolved.occurrence_id,
            timing_kind="timed",
            effective_start_utc=eff_start,
            offset_minutes=offset,
        )
        cd = compute_context_digest(
            owner_id=user_id,
            activity_kind="occurrence",
            activity_id=resolved.occurrence_id,
            trigger_digest=td,
            trigger_at=trig_at,
            timezone_name=timezone_name,
            semantic_generation=int(sem_gen),
        )
        return _LiveTriggerContext(
            activity_kind="occurrence",
            activity_id=resolved.occurrence_id,
            timing_kind="timed",
            effective_start_utc=eff_start,
            offset_minutes=offset,
            all_day_date=None,
            local_reminder_time=None,
            trigger_at=trig_at,
            trigger_digest=td,
            context_digest=cd,
            semantic_generation=int(sem_gen),
            title=resolved.title,
        )

    if v_ref.timing_kind == "all_day" and timing["kind"] == "all_day":
        if resolved.effective_all_day_date is None:
            return None
        hh, mm = timing["local_time"].split(":")
        lt = time(int(hh), int(mm))
        if (
            v_ref.all_day_date != resolved.effective_all_day_date
            or v_ref.local_reminder_time != lt
        ):
            return None
        trig_at = resolve_all_day_trigger_utc(
            floating_date=resolved.effective_all_day_date,
            local_time=lt,
            tz_name=timezone_name,
        )
        td = compute_logical_trigger_digest(
            owner_id=user_id,
            activity_kind="occurrence",
            activity_id=resolved.occurrence_id,
            timing_kind="all_day",
            all_day_date=resolved.effective_all_day_date,
            local_reminder_time=lt,
        )
        cd = compute_context_digest(
            owner_id=user_id,
            activity_kind="occurrence",
            activity_id=resolved.occurrence_id,
            trigger_digest=td,
            trigger_at=trig_at,
            timezone_name=timezone_name,
            semantic_generation=int(sem_gen),
        )
        return _LiveTriggerContext(
            activity_kind="occurrence",
            activity_id=resolved.occurrence_id,
            timing_kind="all_day",
            effective_start_utc=None,
            offset_minutes=None,
            all_day_date=resolved.effective_all_day_date,
            local_reminder_time=lt,
            trigger_at=trig_at,
            trigger_digest=td,
            context_digest=cd,
            semantic_generation=int(sem_gen),
            title=resolved.title,
        )

    return None


def _reject_obs_item(trigger_ref: str, reason_code: str) -> dict[str, Any]:
    return {
        "trigger_ref": trigger_ref,
        "status": "rejected",
        "observation_ref": None,
        "trigger_at": None,
        "expires_at": None,
        "reason_code": reason_code,
    }


def observe_reminders(
    *,
    session_key: str,
    observer_id: UUID,
    timezone_name: str,
    display_tz: ZoneInfo,
    items: Sequence[tuple[str, str | None]],
    now_fn: Callable[[], datetime] = dj_timezone.now,
) -> dict[str, Any]:
    """Record first pre-trigger observations or renew contiguous evidence."""
    if not items or len(items) > OBSERVE_MAX_BATCH:
        raise ValueError(
            f"items must contain between 1 and {OBSERVE_MAX_BATCH} entries."
        )

    try:
        with transaction.atomic():
            with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
                server_now = now_fn().astimezone(dt_timezone.utc)
                results: list[dict[str, Any]] = []

                for raw_trigger_ref, raw_obs_ref in items:
                    try:
                        v_trig = verify_trigger_ref(
                            raw_trigger_ref,
                            owner_id=auth_ctx.user_id,
                            session_id=auth_ctx.session_id,
                            auth_epoch=auth_ctx.auth_epoch,
                            now=server_now,
                        )
                    except ReminderRefError:
                        results.append(
                            _reject_obs_item(raw_trigger_ref, "INVALID_REFERENCE")
                        )
                        continue

                    live = _revalidate_live_trigger_under_root_lock(
                        user_id=auth_ctx.user_id,
                        v_ref=v_trig,
                        timezone_name=timezone_name,
                        display_tz=display_tz,
                        server_now=server_now,
                    )
                    if live is None:
                        results.append(
                            _reject_obs_item(raw_trigger_ref, "ACTIVITY_NOT_ELIGIBLE")
                        )
                        continue

                    if ReminderDeliveryClaim.objects.filter(
                        owner_id=auth_ctx.user_id,
                        trigger_digest=live.trigger_digest,
                    ).exists():
                        results.append(
                            _reject_obs_item(
                                raw_trigger_ref, "REMINDER_ALREADY_CLAIMED"
                            )
                        )
                        continue

                    grace_end = live.trigger_at + REMINDER_GRACE_WINDOW
                    if server_now >= grace_end:
                        results.append(
                            _reject_obs_item(raw_trigger_ref, "OUTSIDE_GRACE_WINDOW")
                        )
                        continue

                    new_exp = min(server_now + MAX_OBSERVATION_GAP, grace_end)
                    if new_exp <= server_now:
                        results.append(
                            _reject_obs_item(raw_trigger_ref, "OUTSIDE_GRACE_WINDOW")
                        )
                        continue

                    if raw_obs_ref is None:
                        # First observation MUST be strictly before trigger_at
                        if server_now >= live.trigger_at:
                            results.append(
                                _reject_obs_item(
                                    raw_trigger_ref, "OBSERVATION_CONTINUITY_BROKEN"
                                )
                            )
                            continue

                        obs = (
                            ReminderObservation.objects.select_for_update()
                            .filter(
                                owner_id=auth_ctx.user_id,
                                authenticated_session_id=auth_ctx.session_id,
                                observer_id=observer_id,
                                trigger_digest=live.trigger_digest,
                                context_digest=live.context_digest,
                            )
                            .first()
                        )
                        if obs is None:
                            obs = ReminderObservation.objects.create(
                                owner_id=auth_ctx.user_id,
                                authenticated_session_id=auth_ctx.session_id,
                                auth_epoch=auth_ctx.auth_epoch,
                                observer_id=observer_id,
                                activity_kind=live.activity_kind,
                                activity_id=live.activity_id,
                                trigger_digest=live.trigger_digest,
                                context_digest=live.context_digest,
                                trigger_at=live.trigger_at,
                                first_observed_at=server_now,
                                last_observed_at=server_now,
                                expires_at=new_exp,
                            )
                        else:
                            obs.last_observed_at = server_now
                            obs.expires_at = new_exp
                            obs.save(update_fields=["last_observed_at", "expires_at"])
                    else:
                        # Contiguous renewal of prior unexpired observation
                        try:
                            v_obs = verify_observation_ref(
                                raw_obs_ref,
                                owner_id=auth_ctx.user_id,
                                session_id=auth_ctx.session_id,
                                auth_epoch=auth_ctx.auth_epoch,
                                observer_id=observer_id,
                                now=server_now,
                            )
                        except ReminderRefError:
                            results.append(
                                _reject_obs_item(
                                    raw_trigger_ref, "OBSERVATION_CONTINUITY_BROKEN"
                                )
                            )
                            continue

                        obs = (
                            ReminderObservation.objects.select_for_update()
                            .filter(
                                id=v_obs.observation_id,
                                owner_id=auth_ctx.user_id,
                                authenticated_session_id=auth_ctx.session_id,
                                auth_epoch=auth_ctx.auth_epoch,
                                observer_id=observer_id,
                            )
                            .first()
                        )
                        if (
                            obs is None
                            or bytes(obs.trigger_digest) != live.trigger_digest
                            or bytes(obs.context_digest) != live.context_digest
                            or obs.first_observed_at >= live.trigger_at
                            or obs.expires_at < server_now
                        ):
                            results.append(
                                _reject_obs_item(
                                    raw_trigger_ref, "OBSERVATION_CONTINUITY_BROKEN"
                                )
                            )
                            continue

                        obs.last_observed_at = server_now
                        obs.expires_at = new_exp
                        obs.save(update_fields=["last_observed_at", "expires_at"])

                    signed_obs_ref = mint_observation_ref(
                        observation_id=obs.id,
                        owner_id=auth_ctx.user_id,
                        session_id=auth_ctx.session_id,
                        auth_epoch=auth_ctx.auth_epoch,
                        observer_id=observer_id,
                        expires_at=obs.expires_at,
                    )
                    results.append(
                        {
                            "trigger_ref": raw_trigger_ref,
                            "status": "accepted",
                            "observation_ref": signed_obs_ref,
                            "trigger_at": _format_utc_z(live.trigger_at),
                            "expires_at": _format_utc_z(obs.expires_at),
                            "reason_code": None,
                        }
                    )

                return {
                    "server_now": _format_utc_z(server_now),
                    "results": results,
                }
    except DatabaseError as exc:
        raise DeliveryUnavailableError(
            "Reminder observation service is temporarily unavailable."
        ) from exc


def claim_reminder_delivery(
    *,
    session_key: str,
    observer_id: UUID,
    observation_ref: str,
    trigger_ref: str,
    timezone_name: str,
    display_tz: ZoneInfo,
    channel: str,
    now_fn: Callable[[], datetime] = dj_timezone.now,
    before_commit_hook: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Atomically claim single FR04 account-wide delivery admission."""
    if channel not in REMINDER_CHANNEL_VALUES:
        raise ValueError(f"Invalid channel: {channel!r}")

    try:
        with transaction.atomic():
            with authorized_session(session_key=session_key, now_fn=now_fn) as auth_ctx:
                server_now = now_fn().astimezone(dt_timezone.utc)

                try:
                    v_trig = verify_trigger_ref(
                        trigger_ref,
                        owner_id=auth_ctx.user_id,
                        session_id=auth_ctx.session_id,
                        auth_epoch=auth_ctx.auth_epoch,
                        now=server_now,
                    )
                except ReminderRefError as exc:
                    raise ClaimDeniedError(
                        "ACTIVITY_NOT_ELIGIBLE",
                        "Trigger reference is invalid or expired.",
                    ) from exc

                try:
                    v_obs = verify_observation_ref(
                        observation_ref,
                        owner_id=auth_ctx.user_id,
                        session_id=auth_ctx.session_id,
                        auth_epoch=auth_ctx.auth_epoch,
                        observer_id=observer_id,
                        now=server_now,
                    )
                except ReminderRefError as exc:
                    raise ClaimDeniedError(
                        "OBSERVATION_CONTINUITY_BROKEN",
                        "Observation continuity reference is invalid or expired.",
                    ) from exc

                # Rank 5: Revalidate canonical activity & persisted semantic generation
                live = _revalidate_live_trigger_under_root_lock(
                    user_id=auth_ctx.user_id,
                    v_ref=v_trig,
                    timezone_name=timezone_name,
                    display_tz=display_tz,
                    server_now=server_now,
                )
                if live is None:
                    raise ClaimDeniedError(
                        "ACTIVITY_NOT_ELIGIBLE",
                        "Activity is no longer eligible for this reminder.",
                    )

                # Fresh server time grace window check: [trigger_at, trigger_at + 60s)
                grace_end = live.trigger_at + REMINDER_GRACE_WINDOW
                if server_now < live.trigger_at or server_now >= grace_end:
                    raise ClaimDeniedError(
                        "OUTSIDE_GRACE_WINDOW",
                        "Reminder is outside its authoritative delivery grace window.",
                    )

                # Rank 6a: Lock observation row & verify pre-trigger continuity
                obs = (
                    ReminderObservation.objects.select_for_update()
                    .filter(
                        id=v_obs.observation_id,
                        owner_id=auth_ctx.user_id,
                        authenticated_session_id=auth_ctx.session_id,
                        auth_epoch=auth_ctx.auth_epoch,
                        observer_id=observer_id,
                    )
                    .first()
                )
                if (
                    obs is None
                    or bytes(obs.trigger_digest) != live.trigger_digest
                    or bytes(obs.context_digest) != live.context_digest
                    or obs.first_observed_at >= live.trigger_at
                    or obs.expires_at < server_now
                ):
                    raise ClaimDeniedError(
                        "OBSERVATION_CONTINUITY_BROKEN",
                        "Pre-trigger observation evidence is missing or stale.",
                    )

                # Rank 6b: Atomic account-wide unique admission (FR04)
                claim_id = uuid4()
                grant_expires_at = min(server_now + GRANT_DISPLAY_TTL, grace_end)
                retention_expires_at = compute_claim_retention_expiry(
                    timing_kind=live.timing_kind,
                    trigger_at=live.trigger_at,
                    all_day_date=live.all_day_date,
                    local_reminder_time=live.local_reminder_time,
                )

                with connection.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO reminder_delivery_claims (
                            id, owner_id, activity_kind, activity_id,
                            trigger_digest, trigger_at, admitted_at,
                            grant_expires_at, expires_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (owner_id, trigger_digest) DO NOTHING
                        RETURNING id
                        """,
                        (
                            claim_id,
                            auth_ctx.user_id,
                            live.activity_kind,
                            live.activity_id,
                            live.trigger_digest,
                            live.trigger_at,
                            server_now,
                            grant_expires_at,
                            retention_expires_at,
                        ),
                    )
                    inserted = cur.fetchone()

                if inserted is None:
                    raise ClaimDeniedError(
                        "REMINDER_ALREADY_CLAIMED",
                        "This reminder has already been claimed for this account.",
                    )

                if before_commit_hook is not None:
                    before_commit_hook()

                timing_wire = (
                    {"kind": "timed", "offset_minutes": live.offset_minutes}
                    if live.timing_kind == "timed"
                    else {
                        "kind": "all_day",
                        "local_time": live.local_reminder_time.strftime("%H:%M")
                        if live.local_reminder_time
                        else "09:00",
                    }
                )
                return {
                    "claim_id": str(claim_id),
                    "activity_kind": live.activity_kind,
                    "activity_id": str(live.activity_id),
                    "channel": channel,
                    "trigger_at": _format_utc_z(live.trigger_at),
                    "grant_expires_at": _format_utc_z(grant_expires_at),
                    "server_now": _format_utc_z(server_now),
                    "display": {
                        "title": live.title,
                        "timing": timing_wire,
                    },
                }
    except DatabaseError as exc:
        raise DeliveryUnavailableError(
            "Reminder claim service is temporarily unavailable."
        ) from exc


def cleanup_expired_reminder_rows(
    *,
    batch_size: int = 200,
    now_fn: Callable[[], datetime] = dj_timezone.now,
) -> dict[str, int]:
    """Safely purge expired observations and claims in bounded SKIP LOCKED batches.

    Never acquires owner/aggregate locks after dependent locks and never deletes
    claims before their 24h post-last-eligibility `expires_at` bound.
    """
    now = now_fn().astimezone(dt_timezone.utc)
    limit = max(1, min(int(batch_size), 1000))

    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(
                """
                WITH expired AS (
                    SELECT id
                    FROM reminder_observations
                    WHERE expires_at <= %s
                    ORDER BY expires_at, id
                    FOR UPDATE SKIP LOCKED
                    LIMIT %s
                )
                DELETE FROM reminder_observations ro
                USING expired
                WHERE ro.id = expired.id
                """,
                (now, limit),
            )
            deleted_obs = cur.rowcount

            cur.execute(
                """
                WITH expired AS (
                    SELECT id
                    FROM reminder_delivery_claims
                    WHERE expires_at <= %s
                    ORDER BY expires_at, id
                    FOR UPDATE SKIP LOCKED
                    LIMIT %s
                )
                DELETE FROM reminder_delivery_claims rc
                USING expired
                WHERE rc.id = expired.id
                """,
                (now, limit),
            )
            deleted_claims = cur.rowcount

    return {
        "deleted_observations": int(deleted_obs),
        "deleted_claims": int(deleted_claims),
    }


__all__ = [
    "ClaimDeniedError",
    "DeliveryUnavailableError",
    "Task",
    "claim_reminder_delivery",
    "cleanup_expired_reminder_rows",
    "observe_reminders",
]
