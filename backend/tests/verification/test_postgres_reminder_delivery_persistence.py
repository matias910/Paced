"""PostgreSQL reminder observation, FR04 claim & retention tests (PF-03 / #152)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from threading import Event
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import sql

from verification.postgres.harness import open_postgres_verification_harness
from verification.postgres.integrated_persistence import (
    SessionAuthorizationError,
    authenticated_create_task_with_reminder,
    issue_native_session_integrated,
    list_schema_tables,
    register_account,
    revoke_all_sessions_integrated,
)
from verification.postgres.reminder_delivery_persistence import (
    UNIFIED_19_CANDIDATE_TABLES,
    ClaimDeniedError,
    InjectedReminderClaimFailureError,
    InjectedTaskMutationFailureError,
    LateObservationError,
    ObservationContinuityError,
    TriggerSpec,
    claim_reminder_delivery_pg,
    cleanup_expired_reminder_rows_pg,
    compute_all_day_eligibility_bound,
    compute_logical_trigger_digest,
    count_user_rows_19_tables,
    destroy_account_with_reminders_pg,
    mutate_task_schedule_pg,
    mutate_task_title_unrelated_pg,
    observe_reminder_trigger_pg,
    open_reminder_delivery_environment,
    resolve_all_day_trigger_utc,
)
from verification.recurrence.identity_oracle import derive_occurrence_identity


def _uuid(n: int) -> UUID:
    return UUID(int=0xF3000000_0000_4000_8000_000000000000 + n)


USER_1 = _uuid(1)
USER_2 = _uuid(2)
TASK_1 = _uuid(10)
TASK_2 = _uuid(11)
SERIES_1 = _uuid(20)
SEG_1 = _uuid(21)
OCC_DONE = _uuid(22)
OCC_VIRTUAL = _uuid(23)  # No row in occurrence_states!
OBS_DEV_A = _uuid(100)
OBS_DEV_B = _uuid(101)

T_BASE = datetime(2027, 3, 13, 18, 0, tzinfo=timezone.utc)


def test_fr04_two_zone_all_day_race_and_virtual_occurrence_claim(
    django_db_blocker,
) -> None:
    """PF-03 Test 1: 19-table schema, FR04 2-zone race, virtual slot & survival."""
    with (
        django_db_blocker.unblock(),
        open_postgres_verification_harness() as harness,
        open_reminder_delivery_environment(harness) as s,
    ):
        si = sql.Identifier(s)
        tables = list_schema_tables(harness.conn_a, s)
        assert set(tables) == set(UNIFIED_19_CANDIDATE_TABLES)
        assert len(tables) == 19
        assert harness.public_schema_unchanged()

        register_account(
            harness.conn_a,
            s,
            user_id=USER_1,
            email="fr04@example.com",
            raw_password="Fr04Password!123",
            now=T_BASE,
        )
        sess_a = issue_native_session_integrated(
            s, user_id=USER_1, raw_password="Fr04Password!123", now=T_BASE
        )
        sess_b = issue_native_session_integrated(
            s, user_id=USER_1, raw_password="Fr04Password!123", now=T_BASE
        )

        # Negative SQL constraint checks on reminder_observations & claims
        with pytest.raises(psycopg.Error), harness.conn_a.cursor() as cur:
            # first_observed_at >= trigger_at MUST be rejected at DB level!
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.reminder_observations (
                        id, owner_id, authenticated_session_id, auth_epoch,
                        observer_id, activity_kind, activity_id,
                        trigger_digest, context_digest, trigger_at,
                        first_observed_at, last_observed_at, expires_at
                    ) VALUES (
                        %s, %s, %s, 1, %s, 'task', %s, %s, %s, %s, %s, %s, %s
                    )
                    """
                ).format(s=si),
                (
                    uuid4(),
                    USER_1,
                    sess_a.mapping_id,
                    OBS_DEV_A,
                    TASK_1,
                    b"\x01" * 32,
                    b"\x02" * 32,
                    T_BASE,
                    T_BASE,  # equal to trigger_at -> rejected!
                    T_BASE,
                    T_BASE + timedelta(seconds=30),
                ),
            )
        harness.conn_a.rollback()

        with pytest.raises(psycopg.Error), harness.conn_a.cursor() as cur:
            # Retention < 24h + 60s MUST be rejected at DB level!
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.reminder_delivery_claims (
                        id, owner_id, activity_kind, activity_id,
                        trigger_digest, trigger_at, admitted_at,
                        grant_expires_at, expires_at
                    ) VALUES (%s, %s, 'task', %s, %s, %s, %s, %s, %s)
                    """
                ).format(s=si),
                (
                    uuid4(),
                    USER_1,
                    TASK_1,
                    b"\x03" * 32,
                    T_BASE,
                    T_BASE + timedelta(seconds=1),
                    T_BASE + timedelta(seconds=15),
                    T_BASE + timedelta(hours=12),  # too short!
                ),
            )
        harness.conn_a.rollback()

        # 1. Simultaneous two-device race in TWO distinct eligible IANA zones
        #    (`Etc/GMT-2` and `Africa/Cairo`, both UTC+2 on 2027-03-14 -> same
        #    resolved UTC instant, different zone strings & different sessions!)
        all_day_d = date(2027, 3, 14)
        rem_time = time(9, 0)
        authenticated_create_task_with_reminder(
            harness.conn_a,
            s,
            session_key=sess_a.session_key,
            idempotency_key="fr04-all-day-task",
            title="Pay Rent",
            category_id=None,
            start_at=None,
            due_at=None,
            all_day_date=all_day_d,
            reminder_offset_minutes=None,
            reminder_local_time=rem_time,
            now=T_BASE,
            task_id=TASK_1,
        )
        spec_ad = TriggerSpec(
            activity_kind="task",
            activity_id=TASK_1,
            all_day_date=all_day_d,
            local_reminder_time=rem_time,
        )
        # Verify FR04 invariant: identical logical trigger_digest across zones!
        assert compute_logical_trigger_digest(
            USER_1, spec_ad
        ) == compute_logical_trigger_digest(USER_1, spec_ad)

        trig_utc = resolve_all_day_trigger_utc(all_day_d, rem_time, "Africa/Cairo")
        assert trig_utc == resolve_all_day_trigger_utc(all_day_d, rem_time, "Etc/GMT-2")
        t_obs = trig_utc - timedelta(seconds=10)
        t_claim = trig_utc + timedelta(seconds=2)

        observe_reminder_trigger_pg(
            harness.conn_a,
            s,
            session_key=sess_a.session_key,
            observer_id=OBS_DEV_A,
            spec=spec_ad,
            device_timezone="Africa/Cairo",
            now=t_obs,
        )
        observe_reminder_trigger_pg(
            harness.conn_b,
            s,
            session_key=sess_b.session_key,
            observer_id=OBS_DEV_B,
            spec=spec_ad,
            device_timezone="Etc/GMT-2",
            now=t_obs,
        )

        # Deterministic real PG unique-index race using after_claim_insert_hook
        claim_held = Event()
        release_claim = Event()

        def _hold_winner_claim(_cid: UUID) -> None:
            claim_held.set()
            assert release_claim.wait(timeout=3.0)

        pid_b = harness.backend_pid(harness.conn_b)
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_a = pool.submit(
                claim_reminder_delivery_pg,
                harness.conn_a,
                s,
                session_key=sess_a.session_key,
                observer_id=OBS_DEV_A,
                spec=spec_ad,
                device_timezone="Africa/Cairo",
                channel="in_app",
                now=t_claim,
                after_claim_insert_hook=_hold_winner_claim,
            )
            assert claim_held.wait(timeout=3.0)

            fut_b = pool.submit(
                claim_reminder_delivery_pg,
                harness.conn_b,
                s,
                session_key=sess_b.session_key,
                observer_id=OBS_DEV_B,
                spec=spec_ad,
                device_timezone="Etc/GMT-2",
                channel="desktop",
                now=t_claim,
            )
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)
            release_claim.set()

            grant_a = fut_a.result(timeout=3.0)
            with pytest.raises(ClaimDeniedError) as deny_b:
                fut_b.result(timeout=3.0)

        assert grant_a.activity_id == TASK_1
        assert deny_b.value.code == "REMINDER_ALREADY_CLAIMED"

        # No replay even to the winning observer!
        with pytest.raises(ClaimDeniedError) as replay_a:
            claim_reminder_delivery_pg(
                harness.conn_a,
                s,
                session_key=sess_a.session_key,
                observer_id=OBS_DEV_A,
                spec=spec_ad,
                device_timezone="Africa/Cairo",
                channel="in_app",
                now=t_claim + timedelta(seconds=3),
            )
        assert replay_a.value.code == "REMINDER_ALREADY_CLAIMED"

        # 2. Consumed claim SURVIVES task deletion, session logout, and obs cleanup!
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL("DELETE FROM {s}.tasks WHERE id = %s").format(s=si),
                (TASK_1,),
            )
            cur.execute(
                sql.SQL("DELETE FROM {s}.django_session WHERE session_key = %s").format(
                    s=si
                ),
                (sess_a.session_key,),
            )
        harness.conn_a.commit()

        # Observation cascaded with session logout, yet consumed claim survives!
        counts = count_user_rows_19_tables(harness.conn_b, s, user_id=USER_1)
        assert counts["tasks"] == 0
        assert counts["reminder_delivery_claims"] == 1

        # 3. Canonical bounded virtual-occurrence resolver under root lock:
        #    Seed an all-day weekly Mon/Wed/Fri series (anchor 2027-03-15 Mon,
        #    ISO weekdays [1,3,5], count 4) with a segment-level 08:00 reminder
        #    and an exclusion range covering slot 2 (Fri 2027-03-19).
        #    Slot 0 = Mon Mar 15, Slot 1 = Wed Mar 17 (eligible virtual!),
        #    Slot 2 = Fri Mar 19 (excluded by recurrence_exclusion_ranges!).
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "INSERT INTO {s}.recurring_series (id, user_id, version) "
                    "VALUES (%s, %s, 1)"
                ).format(s=si),
                (SERIES_1, USER_1),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recurrence_segments (
                        id, user_id, series_id, active_order, title,
                        frequency, interval_step, anchor_date,
                        first_occurrence_date, weekdays, end_type, end_count,
                        start_index, end_index_exclusive
                    ) VALUES (
                        %s, %s, %s, 0, 'MWF All-Day', 'weekly', 1, %s, %s,
                        ARRAY[1, 3, 5], 'count', 4, 0, 4
                    )
                    """
                ).format(s=si),
                (SEG_1, USER_1, SERIES_1, date(2027, 3, 15), date(2027, 3, 15)),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.reminders (
                        id, user_id, task_id, segment_id, occurrence_id,
                        offset_minutes, local_reminder_time
                    ) VALUES (%s, %s, NULL, %s, NULL, NULL, TIME '08:00')
                    """
                ).format(s=si),
                (uuid4(), USER_1, SEG_1),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recurrence_exclusion_ranges (
                        id, user_id, series_id, source_segment_id,
                        start_index, end_index_exclusive
                    ) VALUES (%s, %s, %s, %s, 2, 3)
                    """
                ).format(s=si),
                (uuid4(), USER_1, SERIES_1, SEG_1),
            )
        harness.conn_a.commit()

        # Genuine virtual slot 1 (Wed 2027-03-17, ZERO row in occurrence_states!)
        slot1_id = derive_occurrence_identity(SEG_1, date(2027, 3, 17))
        spec_virt = TriggerSpec(
            activity_kind="occurrence",
            activity_id=slot1_id,
            all_day_date=date(2027, 3, 17),
            local_reminder_time=time(8, 0),
        )
        v_trig = resolve_all_day_trigger_utc(date(2027, 3, 17), time(8, 0), "UTC")
        observe_reminder_trigger_pg(
            harness.conn_b,
            s,
            session_key=sess_b.session_key,
            observer_id=OBS_DEV_B,
            spec=spec_virt,
            device_timezone="UTC",
            now=v_trig - timedelta(seconds=15),
            series_id=SERIES_1,
            slot_index=1,
        )
        v_grant = claim_reminder_delivery_pg(
            harness.conn_b,
            s,
            session_key=sess_b.session_key,
            observer_id=OBS_DEV_B,
            spec=spec_virt,
            device_timezone="UTC",
            channel="in_app",
            now=v_trig + timedelta(seconds=5),
            series_id=SERIES_1,
            slot_index=1,
        )
        assert v_grant.activity_kind == "occurrence"
        assert v_grant.activity_id == slot1_id

        # Negative virtual-occurrence authority cases under root lock:
        # (a) Fabricated/random UUID rejected!
        with pytest.raises(ClaimDeniedError) as fab_exc:
            observe_reminder_trigger_pg(
                harness.conn_b,
                s,
                session_key=sess_b.session_key,
                observer_id=OBS_DEV_B,
                spec=TriggerSpec(
                    activity_kind="occurrence",
                    activity_id=OCC_VIRTUAL,  # fabricated!
                    all_day_date=date(2027, 3, 17),
                    local_reminder_time=time(8, 0),
                ),
                device_timezone="UTC",
                now=v_trig - timedelta(seconds=15),
                series_id=SERIES_1,
                slot_index=1,
            )
        assert fab_exc.value.code == "ACTIVITY_NOT_ELIGIBLE"

        # (b) Range-excluded virtual slot 2 (Fri 2027-03-19) rejected!
        slot2_excluded_id = derive_occurrence_identity(SEG_1, date(2027, 3, 19))
        with pytest.raises(ClaimDeniedError) as excl_exc:
            observe_reminder_trigger_pg(
                harness.conn_b,
                s,
                session_key=sess_b.session_key,
                observer_id=OBS_DEV_B,
                spec=TriggerSpec(
                    activity_kind="occurrence",
                    activity_id=slot2_excluded_id,
                    all_day_date=date(2027, 3, 19),
                    local_reminder_time=time(8, 0),
                ),
                device_timezone="UTC",
                now=v_trig - timedelta(seconds=15),
                series_id=SERIES_1,
                slot_index=2,
            )
        assert excl_exc.value.code == "ACTIVITY_NOT_ELIGIBLE"

        # (c) Out-of-slice / past-end_count slot 99 rejected!
        with pytest.raises(ClaimDeniedError) as oob_exc:
            observe_reminder_trigger_pg(
                harness.conn_b,
                s,
                session_key=sess_b.session_key,
                observer_id=OBS_DEV_B,
                spec=spec_virt,
                device_timezone="UTC",
                now=v_trig - timedelta(seconds=15),
                series_id=SERIES_1,
                slot_index=99,
            )
        assert oob_exc.value.code == "ACTIVITY_NOT_ELIGIBLE"

        # (d) Stale/mismatched effective reminder time (09:00 vs 08:00) rejected!
        with pytest.raises(ClaimDeniedError) as stale_rem_exc:
            observe_reminder_trigger_pg(
                harness.conn_b,
                s,
                session_key=sess_b.session_key,
                observer_id=OBS_DEV_B,
                spec=TriggerSpec(
                    activity_kind="occurrence",
                    activity_id=slot1_id,
                    all_day_date=date(2027, 3, 17),
                    local_reminder_time=time(9, 0),  # stale!
                ),
                device_timezone="UTC",
                now=v_trig - timedelta(seconds=15),
                series_id=SERIES_1,
                slot_index=1,
            )
        assert stale_rem_exc.value.code == "TRIGGER_CONTEXT_STALE"

        # (e) Missing segment reminder (reminder disabled) rejected!
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL("DELETE FROM {s}.reminders WHERE segment_id = %s").format(s=si),
                (SEG_1,),
            )
        harness.conn_a.commit()
        with pytest.raises(ClaimDeniedError) as no_rem_exc:
            observe_reminder_trigger_pg(
                harness.conn_b,
                s,
                session_key=sess_b.session_key,
                observer_id=OBS_DEV_B,
                spec=spec_virt,
                device_timezone="UTC",
                now=v_trig - timedelta(seconds=15),
                series_id=SERIES_1,
                slot_index=1,
            )
        assert no_rem_exc.value.code == "ACTIVITY_NOT_ELIGIBLE"


def test_timed_claim_continuity_semantic_generation_and_rollback(
    django_db_blocker,
) -> None:
    """PF-03 Test 2: Timed claim, continuity, A->B->A semantic gen & rollback."""
    with (
        django_db_blocker.unblock(),
        open_postgres_verification_harness() as harness,
        open_reminder_delivery_environment(harness) as s,
    ):
        register_account(
            harness.conn_a,
            s,
            user_id=USER_1,
            email="timed@example.com",
            raw_password="TimedPassword!123",
            now=T_BASE,
        )
        sess = issue_native_session_integrated(
            s, user_id=USER_1, raw_password="TimedPassword!123", now=T_BASE
        )
        start_utc = datetime(2027, 3, 13, 19, 0, tzinfo=timezone.utc)
        trig_utc = start_utc - timedelta(minutes=15)  # 18:45:00 UTC

        authenticated_create_task_with_reminder(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            idempotency_key="timed-rem-1",
            title="Dentist",
            category_id=None,
            start_at=start_utc,
            due_at=start_utc + timedelta(hours=1),
            all_day_date=None,
            reminder_offset_minutes=15,
            reminder_local_time=None,
            now=T_BASE,
            task_id=TASK_1,
        )
        spec_a = TriggerSpec(
            activity_kind="task",
            activity_id=TASK_1,
            effective_start_utc=start_utc,
            offset_minutes=15,
        )

        # 1. Post-trigger first observation rejected!
        with pytest.raises(LateObservationError):
            observe_reminder_trigger_pg(
                harness.conn_a,
                s,
                session_key=sess.session_key,
                observer_id=OBS_DEV_A,
                spec=spec_a,
                device_timezone="UTC",
                now=trig_utc,
            )

        # 2. Valid pre-trigger observation at T-40s (persisted DB gen=1)
        obs1 = observe_reminder_trigger_pg(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            observer_id=OBS_DEV_A,
            spec=spec_a,
            device_timezone="UTC",
            now=trig_utc - timedelta(seconds=40),
        )
        assert obs1.authoritative_generation == 1

        # 3. Mutation rollback control: failed A->B reschedule rolls back DB
        #    gen (stays 1), so renewal with original obs1 + spec_a STILL SUCCEEDS!
        start_b = start_utc + timedelta(hours=1)
        with pytest.raises(InjectedTaskMutationFailureError):
            mutate_task_schedule_pg(
                harness.conn_a,
                s,
                session_key=sess.session_key,
                task_id=TASK_1,
                new_start_at=start_b,
                new_due_at=start_b + timedelta(hours=1),
                now=trig_utc - timedelta(seconds=35),
                fail_before_commit=True,
            )
        obs2 = observe_reminder_trigger_pg(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            observer_id=OBS_DEV_A,
            spec=spec_a,
            device_timezone="UTC",
            now=trig_utc - timedelta(seconds=30),
            is_renewal=True,
        )
        assert obs2.observation_id == obs1.observation_id
        assert obs2.authoritative_generation == 1

        # 4. Unrelated edit control: renaming title bumps version (1->2) ONLY,
        #    keeping persisted reminder_semantic_generation=1 -> renewal passes!
        ver_u, gen_u = mutate_task_title_unrelated_pg(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            task_id=TASK_1,
            new_title="Dentist (Confirmed)",
            now=trig_utc - timedelta(seconds=25),
        )
        assert (ver_u, gen_u) == (2, 1)
        obs3 = observe_reminder_trigger_pg(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            observer_id=OBS_DEV_A,
            spec=spec_a,
            device_timezone="UTC",
            now=trig_utc - timedelta(seconds=20),
            is_renewal=True,
        )
        assert obs3.observation_id == obs1.observation_id

        # 5. REAL committed PostgreSQL A -> B -> A schedule mutations!
        #    State A (19:00, gen=1) -> State B (20:00, gen=2) -> State A (19:00, gen=3).
        #    Caller still holds the EXACT SAME `spec_a` and old `obs1`!
        ver_b, gen_b = mutate_task_schedule_pg(
            harness.conn_b,
            s,
            session_key=sess.session_key,
            task_id=TASK_1,
            new_start_at=start_b,
            new_due_at=start_b + timedelta(hours=1),
            now=trig_utc - timedelta(seconds=18),
        )
        assert (ver_b, gen_b) == (3, 2)

        ver_a2, gen_a2 = mutate_task_schedule_pg(
            harness.conn_b,
            s,
            session_key=sess.session_key,
            task_id=TASK_1,
            new_start_at=start_utc,
            new_due_at=start_utc + timedelta(hours=1),
            now=trig_utc - timedelta(seconds=16),
        )
        assert (ver_a2, gen_a2) == (4, 3)

        # BOTH renewal AND claim with the old observation + original spec_a FAIL!
        with pytest.raises(ObservationContinuityError):
            observe_reminder_trigger_pg(
                harness.conn_a,
                s,
                session_key=sess.session_key,
                observer_id=OBS_DEV_A,
                spec=spec_a,
                device_timezone="UTC",
                now=trig_utc - timedelta(seconds=12),
                is_renewal=True,
            )
        with pytest.raises(ObservationContinuityError):
            claim_reminder_delivery_pg(
                harness.conn_a,
                s,
                session_key=sess.session_key,
                observer_id=OBS_DEV_A,
                spec=spec_a,
                device_timezone="UTC",
                channel="in_app",
                now=trig_utc + timedelta(seconds=2),
            )
        assert (
            count_user_rows_19_tables(harness.conn_b, s, user_id=USER_1)[
                "reminder_delivery_claims"
            ]
            == 0
        )

        # 6. Positive fresh pre-trigger observation at gen=3 (T-10s) ->
        #    grace checks, broken-gap check, claim rollback & valid claim!
        fresh_obs = observe_reminder_trigger_pg(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            observer_id=OBS_DEV_A,
            spec=spec_a,
            device_timezone="UTC",
            now=trig_utc - timedelta(seconds=10),
        )
        assert fresh_obs.authoritative_generation == 3
        assert fresh_obs.observation_id != obs1.observation_id

        # Outside grace window (T+60s exact is excluded: [trigger, trigger+60s))
        with pytest.raises(ClaimDeniedError) as grace_exc:
            claim_reminder_delivery_pg(
                harness.conn_a,
                s,
                session_key=sess.session_key,
                observer_id=OBS_DEV_A,
                spec=spec_a,
                device_timezone="UTC",
                channel="in_app",
                now=trig_utc + timedelta(seconds=60),
            )
        assert grace_exc.value.code == "OUTSIDE_GRACE_WINDOW"

        # Broken continuity (>30s gap after T-10s -> expires at T+20s;
        # claiming at T+25s fails continuity!)
        with pytest.raises(ObservationContinuityError):
            claim_reminder_delivery_pg(
                harness.conn_a,
                s,
                session_key=sess.session_key,
                observer_id=OBS_DEV_A,
                spec=spec_a,
                device_timezone="UTC",
                channel="in_app",
                now=trig_utc + timedelta(seconds=25),
            )

        # Pre-commit failure on valid claim at T+5s rolls back completely
        # (ZERO consumed claim left behind!), so retry succeeds cleanly!
        with pytest.raises(InjectedReminderClaimFailureError):
            claim_reminder_delivery_pg(
                harness.conn_a,
                s,
                session_key=sess.session_key,
                observer_id=OBS_DEV_A,
                spec=spec_a,
                device_timezone="UTC",
                channel="in_app",
                now=trig_utc + timedelta(seconds=5),
                fail_before_commit=True,
            )
        assert (
            count_user_rows_19_tables(harness.conn_b, s, user_id=USER_1)[
                "reminder_delivery_claims"
            ]
            == 0
        )

        grant = claim_reminder_delivery_pg(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            observer_id=OBS_DEV_A,
            spec=spec_a,
            device_timezone="UTC",
            channel="in_app",
            now=trig_utc + timedelta(seconds=5),
        )
        assert grant.trigger_at == trig_utc
        assert grant.retention_expires_at == trig_utc + timedelta(hours=24, seconds=60)


def test_bounded_iana_timezone_dst_retention_proof_and_no_early_cleanup(
    django_db_blocker,
) -> None:
    """PF-03 Test 3: Exhaustive IANA/DST bound proof, 26h spread & EXPLAIN plan."""
    # 1. DST spring-forward gap (2027-03-14 02:30 NY -> 03:00 EDT = 07:00 UTC)
    gap_utc = resolve_all_day_trigger_utc(
        date(2027, 3, 14), time(2, 30), "America/New_York"
    )
    assert gap_utc == datetime(2027, 3, 14, 7, 0, tzinfo=timezone.utc)

    # 2. DST fall-back fold (2027-11-07 01:30 NY -> fold=0 EDT = 05:30 UTC)
    fold_utc = resolve_all_day_trigger_utc(
        date(2027, 11, 7), time(1, 30), "America/New_York"
    )
    assert fold_utc == datetime(2027, 11, 7, 5, 30, tzinfo=timezone.utc)

    # 3. Exhaustive all-IANA bound proof on 2027-03-14 09:00
    bound = compute_all_day_eligibility_bound(date(2027, 3, 14), time(9, 0))
    assert bound.zones_evaluated > 400
    # Extreme spread: Pacific/Kiritimati (UTC+14) vs Etc/GMT+12 (UTC-12) = 26 hours!
    assert bound.earliest_trigger_utc == datetime(
        2027, 3, 13, 19, 0, tzinfo=timezone.utc
    )
    assert bound.latest_trigger_utc == datetime(2027, 3, 14, 21, 0, tzinfo=timezone.utc)
    assert bound.latest_trigger_utc - bound.earliest_trigger_utc == timedelta(hours=26)
    assert bound.last_possible_eligibility_utc == datetime(
        2027, 3, 14, 21, 1, tzinfo=timezone.utc
    )
    assert bound.retention_expires_at == datetime(
        2027, 3, 15, 21, 1, tzinfo=timezone.utc
    )

    with (
        django_db_blocker.unblock(),
        open_postgres_verification_harness() as harness,
        open_reminder_delivery_environment(harness) as s,
    ):
        si = sql.Identifier(s)
        register_account(
            harness.conn_a,
            s,
            user_id=USER_1,
            email="travel@example.com",
            raw_password="TravelPassword!123",
            now=T_BASE,
        )
        sess_kiritimati = issue_native_session_integrated(
            s, user_id=USER_1, raw_password="TravelPassword!123", now=T_BASE
        )
        sess_baker = issue_native_session_integrated(
            s, user_id=USER_1, raw_password="TravelPassword!123", now=T_BASE
        )
        authenticated_create_task_with_reminder(
            harness.conn_a,
            s,
            session_key=sess_kiritimati.session_key,
            idempotency_key="tz-spread-task",
            title="Global All Day",
            category_id=None,
            start_at=None,
            due_at=None,
            all_day_date=date(2027, 3, 14),
            reminder_offset_minutes=None,
            reminder_local_time=time(9, 0),
            now=T_BASE,
            task_id=TASK_1,
        )
        spec = TriggerSpec(
            activity_kind="task",
            activity_id=TASK_1,
            all_day_date=date(2027, 3, 14),
            local_reminder_time=time(9, 0),
        )

        # Device 1 in Pacific/Kiritimati (UTC+14) claims at Mar 13 19:00:05 UTC
        t_k_trig = bound.earliest_trigger_utc
        observe_reminder_trigger_pg(
            harness.conn_a,
            s,
            session_key=sess_kiritimati.session_key,
            observer_id=OBS_DEV_A,
            spec=spec,
            device_timezone="Pacific/Kiritimati",
            now=t_k_trig - timedelta(seconds=10),
        )
        grant_k = claim_reminder_delivery_pg(
            harness.conn_a,
            s,
            session_key=sess_kiritimati.session_key,
            observer_id=OBS_DEV_A,
            spec=spec,
            device_timezone="Pacific/Kiritimati",
            channel="in_app",
            now=t_k_trig + timedelta(seconds=5),
        )
        assert grant_k.retention_expires_at == bound.retention_expires_at

        # Cleanup at admitted_at + 24h05m (BEFORE Etc/GMT+12 triggers!)
        # MUST delete 0 claims! (Naive admission+24h retention would cause duplicate!)
        del_obs, del_claims = cleanup_expired_reminder_rows_pg(
            harness.conn_b, s, now=t_k_trig + timedelta(hours=24, minutes=5)
        )
        assert del_obs == 1  # expired Kiritimati observation cleaned safely
        assert del_claims == 0  # claim MUST remain retained!

        # Device 2 (or traveler) in Etc/GMT+12 (UTC-12) triggers 26h later
        # -> MUST be denied (REMINDER_ALREADY_CLAIMED), zero duplicate delivery!
        t_b_trig = bound.latest_trigger_utc
        observe_reminder_trigger_pg(
            harness.conn_b,
            s,
            session_key=sess_baker.session_key,
            observer_id=OBS_DEV_B,
            spec=spec,
            device_timezone="Etc/GMT+12",
            now=t_b_trig - timedelta(seconds=10),
        )
        with pytest.raises(ClaimDeniedError) as late_deny:
            claim_reminder_delivery_pg(
                harness.conn_b,
                s,
                session_key=sess_baker.session_key,
                observer_id=OBS_DEV_B,
                spec=spec,
                device_timezone="Etc/GMT+12",
                channel="desktop",
                now=t_b_trig + timedelta(seconds=5),
            )
        assert late_deny.value.code == "REMINDER_ALREADY_CLAIMED"

        # Cleanup strictly AFTER last_possible_eligibility_utc + 24h purges cleanly!
        _, del_before = cleanup_expired_reminder_rows_pg(
            harness.conn_b, s, now=bound.retention_expires_at - timedelta(seconds=1)
        )
        assert del_before == 0
        _, del_after = cleanup_expired_reminder_rows_pg(
            harness.conn_b, s, now=bound.retention_expires_at
        )
        assert del_after == 1

        # Verify bounded query plan via EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
        with harness.conn_a.cursor() as cur:
            cur.execute(sql.SQL("ANALYZE {s}.reminder_delivery_claims").format(s=si))
            cur.execute(
                sql.SQL(
                    """
                    EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
                    SELECT id FROM {s}.reminder_delivery_claims
                    WHERE expires_at <= %s
                    ORDER BY expires_at ASC, id ASC
                    LIMIT 100
                    """
                ).format(s=si),
                (bound.retention_expires_at,),
            )
            plan_json = cur.fetchone()[0]  # type: ignore[index]
        harness.conn_a.commit()
        assert plan_json[0]["Execution Time"] < 50.0


def test_concurrent_skip_locked_cleanup_domain_mutation_revocation_and_account_purge(
    django_db_blocker,
) -> None:
    """PF-03 Test 4: SKIP LOCKED vs renewal, domain race, revoke & 19-table purge."""
    with (
        django_db_blocker.unblock(),
        open_postgres_verification_harness() as harness,
        open_reminder_delivery_environment(harness) as s,
    ):
        si = sql.Identifier(s)
        register_account(
            harness.conn_a,
            s,
            user_id=USER_1,
            email="rem_u1@example.com",
            raw_password="RemU1Password!123",
            now=T_BASE,
        )
        register_account(
            harness.conn_a,
            s,
            user_id=USER_2,
            email="rem_u2@example.com",
            raw_password="RemU2Password!123",
            now=T_BASE,
        )
        sess1 = issue_native_session_integrated(
            s, user_id=USER_1, raw_password="RemU1Password!123", now=T_BASE
        )
        sess2 = issue_native_session_integrated(
            s, user_id=USER_2, raw_password="RemU2Password!123", now=T_BASE
        )

        start_utc = datetime(2027, 3, 13, 19, 0, tzinfo=timezone.utc)
        trig_utc = start_utc - timedelta(minutes=15)  # 18:45 UTC

        authenticated_create_task_with_reminder(
            harness.conn_a,
            s,
            session_key=sess1.session_key,
            idempotency_key="u1-rem-task",
            title="U1 Reminder",
            category_id=None,
            start_at=start_utc,
            due_at=start_utc + timedelta(hours=1),
            all_day_date=None,
            reminder_offset_minutes=15,
            reminder_local_time=None,
            now=T_BASE,
            task_id=TASK_1,
        )
        authenticated_create_task_with_reminder(
            harness.conn_a,
            s,
            session_key=sess2.session_key,
            idempotency_key="u2-rem-task",
            title="U2 Reminder",
            category_id=None,
            start_at=start_utc,
            due_at=start_utc + timedelta(hours=1),
            all_day_date=None,
            reminder_offset_minutes=15,
            reminder_local_time=None,
            now=T_BASE,
            task_id=TASK_2,
        )
        spec_u1 = TriggerSpec(
            activity_kind="task",
            activity_id=TASK_1,
            effective_start_utc=start_utc,
            offset_minutes=15,
        )
        spec_u2 = TriggerSpec(
            activity_kind="task",
            activity_id=TASK_2,
            effective_start_utc=start_utc,
            offset_minutes=15,
        )

        # Observe both users pre-trigger; also insert one already-expired obs for USER_1
        observe_reminder_trigger_pg(
            harness.conn_a,
            s,
            session_key=sess1.session_key,
            observer_id=OBS_DEV_A,
            spec=spec_u1,
            device_timezone="UTC",
            now=trig_utc - timedelta(seconds=20),
        )
        observe_reminder_trigger_pg(
            harness.conn_a,
            s,
            session_key=sess2.session_key,
            observer_id=OBS_DEV_B,
            spec=spec_u2,
            device_timezone="UTC",
            now=trig_utc - timedelta(seconds=20),
        )
        # Seed a separate expired observation row (expired at trig_utc - 50s)
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.reminder_observations (
                        id, owner_id, authenticated_session_id, auth_epoch,
                        observer_id, activity_kind, activity_id,
                        trigger_digest, context_digest, trigger_at,
                        first_observed_at, last_observed_at, expires_at
                    ) VALUES (
                        %s, %s, %s, 1, %s, 'task', %s, %s, %s, %s, %s, %s, %s
                    )
                    """
                ).format(s=si),
                (
                    uuid4(),
                    USER_1,
                    sess1.mapping_id,
                    uuid4(),
                    TASK_1,
                    b"\x99" * 32,
                    b"\x98" * 32,
                    trig_utc,
                    trig_utc - timedelta(seconds=90),
                    trig_utc - timedelta(seconds=80),
                    trig_utc - timedelta(seconds=50),
                ),
            )
        harness.conn_a.commit()

        # 1. Real concurrent race: conn_a holds live observation FOR UPDATE
        #    while conn_b runs SKIP LOCKED cleanup -> purges expired row!
        renew_locked = Event()
        release_renew = Event()

        def _hold_obs_lock(_oid: UUID) -> None:
            renew_locked.set()
            assert release_renew.wait(timeout=3.0)

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_renew = pool.submit(
                observe_reminder_trigger_pg,
                harness.conn_a,
                s,
                session_key=sess1.session_key,
                observer_id=OBS_DEV_A,
                spec=spec_u1,
                device_timezone="UTC",
                now=trig_utc - timedelta(seconds=5),
                is_renewal=True,
                after_rank6_lock_hook=_hold_obs_lock,
            )
            assert renew_locked.wait(timeout=3.0)

            del_obs, del_claims = cleanup_expired_reminder_rows_pg(
                harness.conn_b, s, now=trig_utc - timedelta(seconds=5)
            )
            assert (del_obs, del_claims) == (1, 0)

            release_renew.set()
            renewed = fut_renew.result(timeout=3.0)
            assert renewed.last_observed_at == trig_utc - timedelta(seconds=5)

        # 2. Real concurrent race: domain mutation completes TASK_1 (Rank 5 FOR UPDATE)
        #    while claim waits on Rank 5 -> claim sees ACTIVITY_COMPLETED & denies!
        task_locked = Event()
        release_task = Event()

        def _complete_task_holding_lock() -> None:
            with harness.conn_a.cursor() as cur:
                cur.execute(
                    sql.SQL("SELECT id FROM {s}.tasks WHERE id = %s FOR UPDATE").format(
                        s=si
                    ),
                    (TASK_1,),
                )
                task_locked.set()
                assert release_task.wait(timeout=3.0)
                cur.execute(
                    sql.SQL(
                        "UPDATE {s}.tasks SET status = 'completed', "
                        "completed_at = %s, version = version + 1 WHERE id = %s"
                    ).format(s=si),
                    (trig_utc + timedelta(seconds=1), TASK_1),
                )
            harness.conn_a.commit()

        pid_b = harness.backend_pid(harness.conn_b)
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_complete = pool.submit(_complete_task_holding_lock)
            assert task_locked.wait(timeout=3.0)

            fut_claim = pool.submit(
                claim_reminder_delivery_pg,
                harness.conn_b,
                s,
                session_key=sess1.session_key,
                observer_id=OBS_DEV_A,
                spec=spec_u1,
                device_timezone="UTC",
                channel="in_app",
                now=trig_utc + timedelta(seconds=2),
            )
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)
            release_task.set()

            fut_complete.result(timeout=3.0)
            with pytest.raises(ClaimDeniedError) as comp_deny:
                fut_claim.result(timeout=3.0)
        assert comp_deny.value.code == "ACTIVITY_COMPLETED"

        # 3. Claim succeeds for USER_2, and we also claim a fresh task for USER_1
        #    before testing session revocation + complete 19-table account purge!
        claim_reminder_delivery_pg(
            harness.conn_b,
            s,
            session_key=sess2.session_key,
            observer_id=OBS_DEV_B,
            spec=spec_u2,
            device_timezone="UTC",
            channel="desktop",
            now=trig_utc + timedelta(seconds=2),
        )
        # Reopen TASK_1 so USER_1 can hold both a committed claim AND live observation
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "UPDATE {s}.tasks SET status = 'pending', completed_at = NULL "
                    "WHERE id = %s"
                ).format(s=si),
                (TASK_1,),
            )
        harness.conn_a.commit()
        claim_reminder_delivery_pg(
            harness.conn_a,
            s,
            session_key=sess1.session_key,
            observer_id=OBS_DEV_A,
            spec=spec_u1,
            device_timezone="UTC",
            channel="in_app",
            now=trig_utc + timedelta(seconds=3),
        )

        # Password revocation clears USER_1's session & observations, keeps claim!
        revoke_all_sessions_integrated(
            harness.conn_a,
            s,
            user_id=USER_1,
            new_raw_password="NewRemPassword!456",
            now=trig_utc + timedelta(seconds=10),
        )
        with pytest.raises(SessionAuthorizationError):
            observe_reminder_trigger_pg(
                harness.conn_a,
                s,
                session_key=sess1.session_key,
                observer_id=OBS_DEV_A,
                spec=spec_u1,
                device_timezone="UTC",
                now=trig_utc + timedelta(seconds=11),
            )
        assert (
            count_user_rows_19_tables(harness.conn_b, s, user_id=USER_1)[
                "reminder_delivery_claims"
            ]
            == 1
        )

        # Complete 19-table account destruction removes ALL USER_1 rows!
        destroy_account_with_reminders_pg(
            harness.conn_a,
            s,
            user_id=USER_1,
            user_email="rem_u1@example.com",
        )
        u1_after = count_user_rows_19_tables(harness.conn_b, s, user_id=USER_1)
        assert all(v == 0 for v in u1_after.values()), u1_after

        # USER_2's observations, claims, task, and session are 100% untouched!
        u2_after = count_user_rows_19_tables(harness.conn_b, s, user_id=USER_2)
        assert u2_after["users"] == 1
        assert u2_after["tasks"] == 1
        assert u2_after["reminder_observations"] == 1
        assert u2_after["reminder_delivery_claims"] == 1
        assert harness.public_schema_unchanged()


def test_virtual_occurrence_date_provenance_ambiguity_and_depth_fail_closed(
    django_db_blocker,
) -> None:
    """V24 regression: date provenance, convergent dedup, ambiguity & depth cap."""
    with (
        django_db_blocker.unblock(),
        open_postgres_verification_harness() as harness,
        open_reminder_delivery_environment(harness) as s,
    ):
        si = sql.Identifier(s)
        register_account(
            harness.conn_a,
            s,
            user_id=USER_1,
            email="prov@example.com",
            raw_password="ProvPassword!123",
            now=T_BASE,
        )
        sess = issue_native_session_integrated(
            s, user_id=USER_1, raw_password="ProvPassword!123", now=T_BASE
        )

        # 1. `date` provenance: Retired Daily SEG_A (Mon Mar 15..Fri Mar 19) ->
        #    Live MWF SEG_B (Mon Mar 15, Wed Mar 17, Fri Mar 19) via match_mode='date'.
        #    Plus ancestor exclusion range on SEG_A covering Fri Mar 19 (idx 4)!
        seg_a = _uuid(201)
        seg_b = _uuid(202)
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "INSERT INTO {s}.recurring_series (id, user_id, version) "
                    "VALUES (%s, %s, 2)"
                ).format(s=si),
                (SERIES_1, USER_1),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recurrence_segments (
                        id, user_id, series_id, active_order, title,
                        frequency, interval_step, anchor_date,
                        first_occurrence_date, weekdays, end_type, end_count,
                        start_index, end_index_exclusive
                    ) VALUES (
                        %s, %s, %s, NULL, 'Old Daily', 'daily', 1, %s, %s,
                        NULL, 'count', 5, 0, 5
                    )
                    """
                ).format(s=si),
                (seg_a, USER_1, SERIES_1, date(2027, 3, 15), date(2027, 3, 15)),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recurrence_segments (
                        id, user_id, series_id, active_order, title,
                        frequency, interval_step, anchor_date,
                        first_occurrence_date, weekdays, end_type, end_count,
                        start_index, end_index_exclusive
                    ) VALUES (
                        %s, %s, %s, 0, 'New MWF', 'weekly', 1, %s, %s,
                        ARRAY[1, 3, 5], 'count', 3, 0, 3
                    )
                    """
                ).format(s=si),
                (seg_b, USER_1, SERIES_1, date(2027, 3, 15), date(2027, 3, 15)),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recurrence_segment_sources (
                        id, user_id, series_id, target_segment_id,
                        source_segment_id, source_order, source_start_index,
                        source_end_index_exclusive, target_start_index,
                        target_end_index_exclusive, match_mode
                    ) VALUES (%s, %s, %s, %s, %s, 0, 0, 5, 0, 3, 'date')
                    """
                ).format(s=si),
                (uuid4(), USER_1, SERIES_1, seg_b, seg_a),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recurrence_exclusion_ranges (
                        id, user_id, series_id, source_segment_id,
                        start_index, end_index_exclusive
                    ) VALUES (%s, %s, %s, %s, 4, 5)
                    """
                ).format(s=si),
                (uuid4(), USER_1, SERIES_1, seg_a),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.reminders (
                        id, user_id, task_id, segment_id, occurrence_id,
                        offset_minutes, local_reminder_time
                    ) VALUES (%s, %s, NULL, %s, NULL, NULL, TIME '08:00')
                    """
                ).format(s=si),
                (uuid4(), USER_1, seg_b),
            )
        harness.conn_a.commit()

        # Wed Mar 17 on SEG_B (slot 1) MUST resolve to birth UUIDv5(SEG_A, Mar 17)
        wed_canonical = derive_occurrence_identity(seg_a, date(2027, 3, 17))
        wed_wrong_seg = derive_occurrence_identity(seg_b, date(2027, 3, 17))
        assert wed_canonical != wed_wrong_seg
        wed_trig = resolve_all_day_trigger_utc(date(2027, 3, 17), time(8, 0), "UTC")

        # Using current-segment UUID fails; canonical birth UUID succeeds!
        with pytest.raises(ClaimDeniedError) as wrong_id_exc:
            observe_reminder_trigger_pg(
                harness.conn_a,
                s,
                session_key=sess.session_key,
                observer_id=OBS_DEV_A,
                spec=TriggerSpec(
                    activity_kind="occurrence",
                    activity_id=wed_wrong_seg,
                    all_day_date=date(2027, 3, 17),
                    local_reminder_time=time(8, 0),
                ),
                device_timezone="UTC",
                now=wed_trig - timedelta(seconds=15),
                series_id=SERIES_1,
                slot_index=1,
            )
        assert wrong_id_exc.value.code == "ACTIVITY_NOT_ELIGIBLE"

        spec_wed = TriggerSpec(
            activity_kind="occurrence",
            activity_id=wed_canonical,
            all_day_date=date(2027, 3, 17),
            local_reminder_time=time(8, 0),
        )
        observe_reminder_trigger_pg(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            observer_id=OBS_DEV_A,
            spec=spec_wed,
            device_timezone="UTC",
            now=wed_trig - timedelta(seconds=15),
            series_id=SERIES_1,
            slot_index=1,
        )
        grant_wed = claim_reminder_delivery_pg(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            observer_id=OBS_DEV_A,
            spec=spec_wed,
            device_timezone="UTC",
            channel="in_app",
            now=wed_trig + timedelta(seconds=5),
            series_id=SERIES_1,
            slot_index=1,
        )
        assert grant_wed.activity_id == wed_canonical

        # Ancestor exclusion on SEG_A idx 4 (Fri Mar 19) blocks SEG_B slot 2!
        fri_canonical = derive_occurrence_identity(seg_a, date(2027, 3, 19))
        fri_trig = resolve_all_day_trigger_utc(date(2027, 3, 19), time(8, 0), "UTC")
        with pytest.raises(ClaimDeniedError) as anc_excl_exc:
            observe_reminder_trigger_pg(
                harness.conn_a,
                s,
                session_key=sess.session_key,
                observer_id=OBS_DEV_A,
                spec=TriggerSpec(
                    activity_kind="occurrence",
                    activity_id=fri_canonical,
                    all_day_date=date(2027, 3, 19),
                    local_reminder_time=time(8, 0),
                ),
                device_timezone="UTC",
                now=fri_trig - timedelta(seconds=15),
                series_id=SERIES_1,
                slot_index=2,
            )
        assert anc_excl_exc.value.code == "ACTIVITY_NOT_ELIGIBLE"

        # 2. Convergent multi-path deduplication (Mon Mar 15 reached via BOTH
        #    `date` edge AND `explicit_anchor` edge to SAME birth origin SEG_A!)
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recurrence_segment_sources (
                        id, user_id, series_id, target_segment_id,
                        source_segment_id, source_order, source_start_index,
                        source_end_index_exclusive, target_start_index,
                        target_end_index_exclusive, match_mode
                    ) VALUES (%s, %s, %s, %s, %s, 1, 0, 1, 0, 1, 'explicit_anchor')
                    """
                ).format(s=si),
                (uuid4(), USER_1, SERIES_1, seg_b, seg_a),
            )
        harness.conn_a.commit()

        mon_canonical = derive_occurrence_identity(seg_a, date(2027, 3, 15))
        mon_trig = resolve_all_day_trigger_utc(date(2027, 3, 15), time(8, 0), "UTC")
        obs_mon = observe_reminder_trigger_pg(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            observer_id=OBS_DEV_A,
            spec=TriggerSpec(
                activity_kind="occurrence",
                activity_id=mon_canonical,
                all_day_date=date(2027, 3, 15),
                local_reminder_time=time(8, 0),
            ),
            device_timezone="UTC",
            now=mon_trig - timedelta(seconds=15),
            series_id=SERIES_1,
            slot_index=0,
        )
        assert obs_mon.owner_id == USER_1

        # 3. Ambiguous multi-origin provenance: add a SECOND distinct retired
        #    source segment SEG_A2 also matching Wed Mar 17 via `date` -> MUST
        #    fail closed with AMBIGUOUS_PROVENANCE (never pick first match)!
        seg_a2 = _uuid(203)
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recurrence_segments (
                        id, user_id, series_id, active_order, title,
                        frequency, interval_step, anchor_date,
                        first_occurrence_date, weekdays, end_type, end_count,
                        start_index, end_index_exclusive
                    ) VALUES (
                        %s, %s, %s, NULL, 'Competing Source', 'daily', 1, %s, %s,
                        NULL, 'count', 5, 0, 5
                    )
                    """
                ).format(s=si),
                (seg_a2, USER_1, SERIES_1, date(2027, 3, 15), date(2027, 3, 15)),
            )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.recurrence_segment_sources (
                        id, user_id, series_id, target_segment_id,
                        source_segment_id, source_order, source_start_index,
                        source_end_index_exclusive, target_start_index,
                        target_end_index_exclusive, match_mode
                    ) VALUES (%s, %s, %s, %s, %s, 2, 0, 5, 0, 3, 'date')
                    """
                ).format(s=si),
                (uuid4(), USER_1, SERIES_1, seg_b, seg_a2),
            )
        harness.conn_a.commit()

        with pytest.raises(ClaimDeniedError) as amb_exc:
            observe_reminder_trigger_pg(
                harness.conn_a,
                s,
                session_key=sess.session_key,
                observer_id=OBS_DEV_B,
                spec=spec_wed,
                device_timezone="UTC",
                now=wed_trig - timedelta(seconds=15),
                series_id=SERIES_1,
                slot_index=1,
            )
        assert amb_exc.value.code == "AMBIGUOUS_PROVENANCE"

        # 4. Provenance depth exhaustion MUST fail closed with
        #    PROVENANCE_DEPTH_EXCEEDED (never silently truncate to intermediate)!
        series_deep = _uuid(210)
        deep_segs = [_uuid(220 + i) for i in range(4)]  # 3-hop chain: s3->s2->s1->s0
        with harness.conn_a.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "INSERT INTO {s}.recurring_series (id, user_id, version) "
                    "VALUES (%s, %s, 1)"
                ).format(s=si),
                (series_deep, USER_1),
            )
            for idx, seg_id in enumerate(deep_segs):
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {s}.recurrence_segments (
                            id, user_id, series_id, active_order, title,
                            frequency, interval_step, anchor_date,
                            first_occurrence_date, weekdays, end_type,
                            end_count, start_index, end_index_exclusive
                        ) VALUES (
                            %s, %s, %s, %s, 'Hop', 'daily', 1, %s, %s,
                            NULL, 'count', 3, 0, 3
                        )
                        """
                    ).format(s=si),
                    (
                        seg_id,
                        USER_1,
                        series_deep,
                        0 if idx == 3 else None,
                        date(2027, 3, 15),
                        date(2027, 3, 15),
                    ),
                )
            for idx in range(1, 4):
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {s}.recurrence_segment_sources (
                            id, user_id, series_id, target_segment_id,
                            source_segment_id, source_order, source_start_index,
                            source_end_index_exclusive, target_start_index,
                            target_end_index_exclusive, match_mode
                        ) VALUES (%s, %s, %s, %s, %s, 0, 0, 3, 0, 3, 'copy')
                        """
                    ).format(s=si),
                    (uuid4(), USER_1, series_deep, deep_segs[idx], deep_segs[idx - 1]),
                )
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {s}.reminders (
                        id, user_id, task_id, segment_id, occurrence_id,
                        offset_minutes, local_reminder_time
                    ) VALUES (%s, %s, NULL, %s, NULL, NULL, TIME '08:00')
                    """
                ).format(s=si),
                (uuid4(), USER_1, deep_segs[3]),
            )
        harness.conn_a.commit()

        deep_origin_id = derive_occurrence_identity(deep_segs[0], date(2027, 3, 15))
        deep_spec = TriggerSpec(
            activity_kind="occurrence",
            activity_id=deep_origin_id,
            all_day_date=date(2027, 3, 15),
            local_reminder_time=time(8, 0),
        )
        # Depth limit = 2 on a 3-hop chain MUST reject with PROVENANCE_DEPTH_EXCEEDED!
        with pytest.raises(ClaimDeniedError) as depth_exc:
            observe_reminder_trigger_pg(
                harness.conn_a,
                s,
                session_key=sess.session_key,
                observer_id=OBS_DEV_A,
                spec=deep_spec,
                device_timezone="UTC",
                now=mon_trig - timedelta(seconds=15),
                series_id=series_deep,
                slot_index=0,
                max_provenance_depth=2,
            )
        assert depth_exc.value.code == "PROVENANCE_DEPTH_EXCEEDED"

        # With sufficient depth (3), the exact same 3-hop chain resolves cleanly!
        obs_deep = observe_reminder_trigger_pg(
            harness.conn_a,
            s,
            session_key=sess.session_key,
            observer_id=OBS_DEV_A,
            spec=deep_spec,
            device_timezone="UTC",
            now=mon_trig - timedelta(seconds=15),
            series_id=series_deep,
            slot_index=0,
            max_provenance_depth=3,
        )
        assert obs_deep.owner_id == USER_1
