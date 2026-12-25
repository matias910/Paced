from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from threading import Event
from uuid import UUID

import pytest

from verification.postgres.harness import open_postgres_verification_harness
from verification.postgres.preview_lock_recomputation import (
    InjectedPreviewCommitFailureError,
    PlanStaleError,
    PlanVersionConflictError,
    PreviewPostCommitEffect,
    commit_series_mutation_under_root_lock_pg,
    create_preview_lock_schema_objects,
    preview_series_mutation_pg,
    seed_timed_daily_series,
    snapshot_preview_schema,
)
from verification.recurrence.identity_oracle import derive_occurrence_identity
from verification.recurrence.preview_parity_oracle import (
    MutationChanges,
    MutationRequest,
    PlannedOperation,
    PlanRejectionReason,
    PlanScope,
)
from verification.recurrence.segment_oracle import (
    Frequency,
    OccurrenceCoordinate,
    RecurrenceRule,
    SegmentSlice,
)


def _uuid(n: int) -> UUID:
    return UUID(int=0xFF000000_0000_4000_8000_000000000000 + n)


USER_1 = _uuid(1)
SERIES_1 = _uuid(100)
SEG_1 = _uuid(101)
SERIES_2 = _uuid(200)
SEG_2 = _uuid(201)
MON_JAN_4 = date(2027, 1, 4)


def _mwf_structural_request(*, series_id: UUID, segment_id: UUID) -> MutationRequest:
    selected_id = derive_occurrence_identity(segment_id, MON_JAN_4)
    return MutationRequest(
        owner_id=USER_1,
        series_id=series_id,
        selected_occurrence_id=selected_id,
        selected_coordinate=OccurrenceCoordinate(segment_id, 0),
        operation=PlannedOperation.EDIT_STRUCTURAL,
        scope=PlanScope.ALL,
        changes=MutationChanges(
            target_rule=RecurrenceRule(
                frequency=Frequency.WEEKLY,
                start_date=MON_JAN_4,
                interval=1,
                weekdays=(0, 2, 4),
                max_occurrences=3,
            ),
            target_slice=SegmentSlice(0, 3),
        ),
    )


def test_time_dependent_drift_rejects_plan_stale_under_root_lock_with_same_version() -> (  # noqa: E501
    None
):
    """PF-01 core proof:
    - Generate preview at T1 (08:55 UTC, 5m before Tue Jan 5 09:00-10:00 starts):
      Tue & Thu are pending future (0 protected detached, version = 5).
    - Attempt commit at T2a (09:05 UTC, Tue is NOW currently active) AND at T2b
      (10:05 UTC, Tue is NOW overdue) while recurring_series.version is STILL 5!
    - Under real PostgreSQL `recurring_series FOR UPDATE`, lock-time recomputation
      detects the impact change and rejects with `PLAN_STALE`, leaving DB state
      and version 5 untouched and emitting ZERO post-commit effects.
    - Simultaneously proves real lock contention on `series_1` via `pg_stat_activity`
      while unrelated `series_2` proceeds independently without blocking.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_preview_lock_schema_objects(harness.conn_a, s)
        seed_timed_daily_series(
            harness.conn_a,
            s,
            user_id=USER_1,
            series_id=SERIES_1,
            segment_id=SEG_1,
            title="Daily Standup",
            anchor_date=MON_JAN_4,
            max_occurrences=5,
            local_start_time=time(9, 0),
            duration_minutes=60,
            origin_timezone="UTC",
            version=5,
        )
        seed_timed_daily_series(
            harness.conn_a,
            s,
            user_id=USER_1,
            series_id=SERIES_2,
            segment_id=SEG_2,
            title="Unrelated Series",
            anchor_date=MON_JAN_4,
            max_occurrences=5,
            local_start_time=time(14, 0),
            duration_minutes=30,
            origin_timezone="UTC",
            version=1,
        )
        baseline = snapshot_preview_schema(harness.conn_b, s)

        req_1 = _mwf_structural_request(series_id=SERIES_1, segment_id=SEG_1)
        req_2 = _mwf_structural_request(series_id=SERIES_2, segment_id=SEG_2)
        tue_id = derive_occurrence_identity(SEG_1, date(2027, 1, 5))
        thu_id = derive_occurrence_identity(SEG_1, date(2027, 1, 7))

        # 1. Preview at T1 = 2027-01-05 08:55 UTC (before Tue 09:00 starts)
        t1 = datetime(2027, 1, 5, 8, 55, tzinfo=timezone.utc)
        plan_t1 = preview_series_mutation_pg(
            harness.conn_a,
            s,
            req_1,
            preview_as_of=t1,
            ttl=timedelta(hours=2),
        )
        assert plan_t1.expected_version == 5
        assert plan_t1.impact.protected_detached_ids == ()
        assert plan_t1.impact.invalidated_future_pending_ids == (tue_id, thu_id)
        # Preview never modifies PostgreSQL state
        assert snapshot_preview_schema(harness.conn_b, s) == baseline

        # Preview for unrelated series_2 at T1 (still pending future at 09:05!)
        plan_s2 = preview_series_mutation_pg(
            harness.conn_b,
            s,
            req_2,
            preview_as_of=t1,
            ttl=timedelta(hours=2),
        )

        # 2. Commit series_1 at T2a = 09:05 UTC (Tue transitioned future -> ACTIVE,
        #    version is STILL 5!) while proving real FOR UPDATE contention on
        #    series_1 AND non-blocking progress on unrelated series_2!
        t2_active = datetime(2027, 1, 5, 9, 5, tzinfo=timezone.utc)
        lock_acquired = Event()
        release_lock = Event()
        effects_s1: list[PreviewPostCommitEffect] = []

        def _hold_root_lock(observed_ver: int) -> None:
            assert observed_ver == 5
            lock_acquired.set()
            assert release_lock.wait(timeout=3.0)

        pid_b = harness.backend_pid(harness.conn_b)
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_a = pool.submit(
                commit_series_mutation_under_root_lock_pg,
                harness.conn_a,
                s,
                plan_t1,
                req_1,
                commit_as_of=t2_active,
                after_root_lock_hook=_hold_root_lock,
                on_commit_effect=effects_s1.append,
            )
            assert lock_acquired.wait(timeout=3.0)

            # Unrelated series_2 commits cleanly on conn_b while series_1 is locked!
            s2_res = commit_series_mutation_under_root_lock_pg(
                harness.conn_b,
                s,
                plan_s2,
                req_2,
                commit_as_of=t2_active,
            )
            assert s2_res.new_version == 2

            # Now conn_b competes for the SAME series_1 root lock -> blocks!
            fut_b_blocked = pool.submit(
                commit_series_mutation_under_root_lock_pg,
                harness.conn_b,
                s,
                plan_t1,
                req_1,
                commit_as_of=t2_active,
                on_commit_effect=effects_s1.append,
            )
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

            release_lock.set()
            with pytest.raises(PlanStaleError) as exc_a:
                fut_a.result(timeout=3.0)
            with pytest.raises(PlanStaleError) as exc_b:
                fut_b_blocked.result(timeout=3.0)

        assert exc_a.value.code == "PLAN_STALE"
        assert exc_a.value.reason is PlanRejectionReason.IMPACT_DRIFT
        assert exc_b.value.code == "PLAN_STALE"
        assert effects_s1 == []

        # 3. Also verify future -> OVERDUE transition at T2b = 10:05 UTC (version 5!)
        t2_overdue = datetime(2027, 1, 5, 10, 5, tzinfo=timezone.utc)
        with pytest.raises(PlanStaleError) as exc_od:
            commit_series_mutation_under_root_lock_pg(
                harness.conn_a,
                s,
                plan_t1,
                req_1,
                commit_as_of=t2_overdue,
                on_commit_effect=effects_s1.append,
            )
        assert exc_od.value.code == "PLAN_STALE"
        assert exc_od.value.reason is PlanRejectionReason.IMPACT_DRIFT
        assert effects_s1 == []

        # Series 1 version remained strictly 5 with ZERO changes or detached tasks!
        after = snapshot_preview_schema(harness.conn_b, s)
        s1_series = [r for r in after.recurring_series if r[0] == SERIES_1]
        assert s1_series == [(SERIES_1, USER_1, 5)]
        assert [r for r in after.recurrence_segments if r[2] == SERIES_1] == [
            r for r in baseline.recurrence_segments if r[2] == SERIES_1
        ]
        assert after.occurrence_states == ()
        assert after.tasks == ()


def test_control_case_equivalent_impact_commits_and_failure_rolls_back() -> None:
    """PF-01 control & rollback proofs:
    1. Preview at T1 (08:50 UTC) committed at T2 (08:58 UTC, no status boundary
       crossed -> equivalent impact):
       - Injected pre-commit failure rolls back EVERY table, leaves version 5,
         and emits 0 post-commit effects.
       - Valid commit succeeds, matches preview impact, bumps version 5 -> 6
         strictly once, and emits post-commit effect strictly once (verified
         visible on peer conn_b inside the callback!).
       - Competing commit with same version-5 plan rejects with VERSION_CONFLICT.
    2. Fresh preview at T3 (09:05 UTC, Tue active -> detached!) committed at T4
       (09:08 UTC, Tue still active -> equivalent impact!) commits cleanly and
       persists the detached standalone task in PostgreSQL.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_preview_lock_schema_objects(harness.conn_a, s)
        seed_timed_daily_series(
            harness.conn_a,
            s,
            user_id=USER_1,
            series_id=SERIES_1,
            segment_id=SEG_1,
            title="Daily Standup",
            anchor_date=MON_JAN_4,
            max_occurrences=5,
            local_start_time=time(9, 0),
            duration_minutes=60,
            origin_timezone="UTC",
            version=5,
        )
        baseline = snapshot_preview_schema(harness.conn_b, s)
        req_1 = _mwf_structural_request(series_id=SERIES_1, segment_id=SEG_1)

        t1 = datetime(2027, 1, 5, 8, 50, tzinfo=timezone.utc)
        t2_same_impact = datetime(2027, 1, 5, 8, 58, tzinfo=timezone.utc)
        plan = preview_series_mutation_pg(harness.conn_a, s, req_1, preview_as_of=t1)
        assert plan.expected_version == 5

        # 1. Pre-commit failure on valid plan rolls back completely (0 partial writes)
        emitted: list[PreviewPostCommitEffect] = []
        with pytest.raises(InjectedPreviewCommitFailureError):
            commit_series_mutation_under_root_lock_pg(
                harness.conn_a,
                s,
                plan,
                req_1,
                commit_as_of=t2_same_impact,
                fail_before_commit=True,
                on_commit_effect=emitted.append,
            )
        assert emitted == []
        assert snapshot_preview_schema(harness.conn_b, s) == baseline

        # 2. Control case succeeds under real FOR UPDATE contention: conn_a holds
        #    the root lock, conn_b queues behind it with the same version-5 plan,
        #    conn_a commits (5 -> 6) and emits effect once (verified on conn_b),
        #    and conn_b immediately rejects with VERSION_CONFLICT!
        peer_seen_version: list[int] = []
        ctrl_lock_acquired = Event()
        ctrl_release_lock = Event()

        def _hold_control_lock(observed_ver: int) -> None:
            assert observed_ver == 5
            ctrl_lock_acquired.set()
            assert ctrl_release_lock.wait(timeout=3.0)

        def _effect_check(ev: PreviewPostCommitEffect) -> None:
            emitted.append(ev)
            with harness.conn_a.cursor() as cur:
                cur.execute(
                    f'SELECT version FROM "{s}".recurring_series WHERE id = %s',
                    (SERIES_1,),
                )
                row = cur.fetchone()
                assert row is not None
                peer_seen_version.append(int(row[0]))
            harness.conn_a.commit()

        pid_b = harness.backend_pid(harness.conn_b)
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_winner = pool.submit(
                commit_series_mutation_under_root_lock_pg,
                harness.conn_a,
                s,
                plan,
                req_1,
                commit_as_of=t2_same_impact,
                after_root_lock_hook=_hold_control_lock,
                on_commit_effect=_effect_check,
            )
            assert ctrl_lock_acquired.wait(timeout=3.0)

            fut_loser = pool.submit(
                commit_series_mutation_under_root_lock_pg,
                harness.conn_b,
                s,
                plan,
                req_1,
                commit_as_of=t2_same_impact,
                on_commit_effect=emitted.append,
            )
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

            ctrl_release_lock.set()
            res = fut_winner.result(timeout=3.0)
            with pytest.raises(PlanVersionConflictError) as vc_exc:
                fut_loser.result(timeout=3.0)

        assert res.previous_version == 5
        assert res.new_version == 6
        assert res.applied_impact == plan.impact
        assert res.created_detached_task_ids == ()
        assert len(emitted) == 1
        assert peer_seen_version == [6]
        assert snapshot_preview_schema(harness.conn_b, s).recurring_series[0][2] == 6
        assert vc_exc.value.code == "VERSION_CONFLICT"
        assert (vc_exc.value.expected_version, vc_exc.value.actual_version) == (5, 6)

        # 3. Control case with protected detached task (preview at 09:05 when Tue
        #    is active, commit at 09:08 while Tue is still active -> commits &
        #    persists detached standalone task in PostgreSQL!)
        seed_timed_daily_series(
            harness.conn_a,
            s,
            user_id=USER_1,
            series_id=SERIES_2,
            segment_id=SEG_2,
            title="Active Detach Series",
            anchor_date=MON_JAN_4,
            max_occurrences=5,
            local_start_time=time(9, 0),
            duration_minutes=60,
            origin_timezone="UTC",
            version=1,
        )
        req_2 = _mwf_structural_request(series_id=SERIES_2, segment_id=SEG_2)
        t3 = datetime(2027, 1, 5, 9, 5, tzinfo=timezone.utc)
        t4 = datetime(2027, 1, 5, 9, 8, tzinfo=timezone.utc)
        plan_active = preview_series_mutation_pg(
            harness.conn_a, s, req_2, preview_as_of=t3
        )
        tue_s2_id = derive_occurrence_identity(SEG_2, date(2027, 1, 5))
        assert plan_active.impact.protected_detached_ids == (tue_s2_id,)

        emitted_s2: list[PreviewPostCommitEffect] = []
        res_s2 = commit_series_mutation_under_root_lock_pg(
            harness.conn_a,
            s,
            plan_active,
            req_2,
            commit_as_of=t4,
            on_commit_effect=emitted_s2.append,
        )
        assert res_s2.new_version == 2
        assert res_s2.applied_impact == plan_active.impact
        assert len(res_s2.created_detached_task_ids) == 1
        assert len(emitted_s2) == 1
        assert emitted_s2[0].detached_count == 1

        final_snap = snapshot_preview_schema(harness.conn_b, s)
        assert len(final_snap.tasks) == 1
        assert final_snap.tasks[0][3] == tue_s2_id
        assert harness.public_table_count() == 0
