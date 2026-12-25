from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from typing import Any
from uuid import UUID

import psycopg
import pytest
from psycopg import errors as pg_errors
from psycopg import sql

from verification.postgres.category_races import (
    CategoryFailureStage,
    CategoryNotFoundError,
    CategoryOwnershipError,
    InjectedCategoryFailureError,
    assign_task_category,
    create_category_race_schema_objects,
    delete_category_atomically,
    detach_occurrence_carrying_category,
    resolve_effective_occurrence_category,
    snapshot_category_workspace,
    update_recurrence_segment_category,
)
from verification.postgres.harness import open_postgres_verification_harness


def _uuid(n: int) -> UUID:
    return UUID(int=0xF8000000_0000_4000_8000_000000000000 + n)


USER_A = _uuid(1)
USER_B = _uuid(2)


def _insert_category(
    conn: psycopg.Connection[Any],
    schema: str,
    *,
    cat_id: UUID,
    user_id: UUID,
    name: str,
    version: int = 1,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {}.categories (id, user_id, name, version) "
                "VALUES (%s, %s, %s, %s)"
            ).format(sql.Identifier(schema)),
            (cat_id, user_id, name, version),
        )


def _insert_series_segment(
    conn: psycopg.Connection[Any],
    schema: str,
    *,
    series_id: UUID,
    segment_id: UUID,
    user_id: UUID,
    title: str,
    category_id: UUID | None = None,
    version: int = 1,
) -> None:
    s = sql.Identifier(schema)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.recurring_series (id, user_id, version) "
                "VALUES (%s, %s, %s)"
            ).format(s=s),
            (series_id, user_id, version),
        )
        cur.execute(
            sql.SQL(
                "INSERT INTO {s}.recurrence_segments "
                "(id, user_id, series_id, title, category_id) "
                "VALUES (%s, %s, %s, %s, %s)"
            ).format(s=s),
            (segment_id, user_id, series_id, title, category_id),
        )


def _insert_state(
    conn: psycopg.Connection[Any],
    schema: str,
    *,
    occurrence_id: UUID,
    user_id: UUID,
    series_id: UUID,
    segment_id: UUID,
    status: str = "pending",
    override_mask: list[str] | None = None,
    override_category_id: UUID | None = None,
    snapshot_category_id: UUID | None = None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {}.occurrence_states (
                    occurrence_id, user_id, series_id, segment_id, status,
                    override_mask, override_category_id, snapshot_category_id
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """
            ).format(sql.Identifier(schema)),
            (
                occurrence_id,
                user_id,
                series_id,
                segment_id,
                status,
                override_mask or [],
                override_category_id,
                snapshot_category_id,
            ),
        )


def _insert_task(
    conn: psycopg.Connection[Any],
    schema: str,
    *,
    task_id: UUID,
    user_id: UUID,
    title: str,
    category_id: UUID | None = None,
    version: int = 1,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {}.tasks (id, user_id, category_id, title, version) "
                "VALUES (%s, %s, %s, %s, %s)"
            ).format(sql.Identifier(schema)),
            (task_id, user_id, category_id, title, version),
        )


def test_category_deletion_racing_with_task_assignment_both_orderings() -> None:
    """Verify both real concurrent lock orderings between category deletion and
    category assignment:
    1. Delete acquires FOR UPDATE first -> assignment blocks on FOR SHARE,
       wakes after delete commits, fails cleanly with CategoryNotFoundError.
    2. Assignment acquires FOR SHARE first -> delete blocks on FOR UPDATE,
       wakes AFTER assignment commits, discovers the newly assigned task,
       clears it to NULL, bumps its version, and deletes category cleanly.
    3. Symmetric barrier race -> zero deadlocks, zero dangling references.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_category_race_schema_objects(harness.conn_a, s)

        # Case 1: Delete acquires exclusive lock FIRST
        cat_1 = _uuid(101)
        t_existing = _uuid(102)
        t_assigning = _uuid(103)
        _insert_category(harness.conn_a, s, cat_id=cat_1, user_id=USER_A, name="Ops")
        _insert_task(
            harness.conn_a,
            s,
            task_id=t_existing,
            user_id=USER_A,
            title="Existing ops task",
            category_id=cat_1,
            version=1,
        )
        _insert_task(
            harness.conn_a,
            s,
            task_id=t_assigning,
            user_id=USER_A,
            title="Inbox task",
            category_id=None,
            version=1,
        )
        harness.conn_a.commit()

        del_locked = Event()
        release_del = Event()

        def _hold_del() -> None:
            del_locked.set()
            assert release_del.wait(timeout=3.0)

        pid_b = harness.backend_pid(harness.conn_b)
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_del = pool.submit(
                delete_category_atomically,
                harness.conn_a,
                s,
                user_id=USER_A,
                category_id=cat_1,
                expected_category_version=1,
                after_category_lock_hook=_hold_del,
            )
            assert del_locked.wait(timeout=3.0)

            fut_assign = pool.submit(
                assign_task_category,
                harness.conn_b,
                s,
                user_id=USER_A,
                task_id=t_assigning,
                expected_task_version=1,
                new_category_id=cat_1,
            )
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

            release_del.set()
            del_out = fut_del.result(timeout=3.0)
            with pytest.raises(CategoryNotFoundError):
                fut_assign.result(timeout=3.0)

        assert del_out.updated_task_versions == {t_existing: 2}
        snap_1 = snapshot_category_workspace(harness.conn_b, s)
        assert snap_1.categories == ()
        # t_assigning kept version 1 and category_id None (no dangling ref!)
        task_map_1 = {r[0]: (r[2], r[5]) for r in snap_1.tasks}
        assert task_map_1[t_existing] == (None, 2)
        assert task_map_1[t_assigning] == (None, 1)

        # Case 2: Assignment acquires FOR SHARE FIRST -> Delete waits, then
        # discovers and clears the newly assigned task cleanly!
        cat_2 = _uuid(111)
        t_race = _uuid(112)
        _insert_category(harness.conn_a, s, cat_id=cat_2, user_id=USER_A, name="Health")
        _insert_task(
            harness.conn_a,
            s,
            task_id=t_race,
            user_id=USER_A,
            title="New health task",
            category_id=None,
            version=1,
        )
        harness.conn_a.commit()

        assign_locked = Event()
        release_assign = Event()

        def _hold_assign() -> None:
            assign_locked.set()
            assert release_assign.wait(timeout=3.0)

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_a = pool.submit(
                assign_task_category,
                harness.conn_a,
                s,
                user_id=USER_A,
                task_id=t_race,
                expected_task_version=1,
                new_category_id=cat_2,
                after_category_lock_hook=_hold_assign,
            )
            assert assign_locked.wait(timeout=3.0)

            fut_d = pool.submit(
                delete_category_atomically,
                harness.conn_b,
                s,
                user_id=USER_A,
                category_id=cat_2,
                expected_category_version=1,
            )
            # Delete blocks waiting on assign's FOR SHARE lock!
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

            release_assign.set()
            ver_after_assign = fut_a.result(timeout=3.0)
            del_out_2 = fut_d.result(timeout=3.0)

        assert ver_after_assign == 2
        # Delete observed the committed assignment, cleared it, bumped 2 -> 3!
        assert del_out_2.updated_task_versions == {t_race: 3}
        snap_2 = snapshot_category_workspace(harness.conn_a, s)
        assert snap_2.categories == ()
        task_map_2 = {r[0]: (r[2], r[5]) for r in snap_2.tasks}
        assert task_map_2[t_race] == (None, 3)

        # Case 3: Symmetric barrier race -> zero deadlocks, category deleted cleanly
        cat_3 = _uuid(121)
        t_sym = _uuid(122)
        _insert_category(harness.conn_a, s, cat_id=cat_3, user_id=USER_A, name="Race")
        _insert_task(
            harness.conn_a,
            s,
            task_id=t_sym,
            user_id=USER_A,
            title="Barrier task",
            category_id=None,
            version=1,
        )
        harness.conn_a.commit()

        barrier = Barrier(2)

        def _do_delete() -> Any:
            barrier.wait(timeout=3.0)
            return delete_category_atomically(
                harness.conn_a,
                s,
                user_id=USER_A,
                category_id=cat_3,
                expected_category_version=1,
            )

        def _do_assign() -> str:
            barrier.wait(timeout=3.0)
            try:
                assign_task_category(
                    harness.conn_b,
                    s,
                    user_id=USER_A,
                    task_id=t_sym,
                    expected_task_version=1,
                    new_category_id=cat_3,
                )
                return "assigned_before_delete"
            except CategoryNotFoundError:
                return "rejected_after_delete"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_del = pool.submit(_do_delete)
            f_asg = pool.submit(_do_assign)
            f_del.result(timeout=3.0)
            assign_outcome = f_asg.result(timeout=3.0)

        assert assign_outcome in {"assigned_before_delete", "rejected_after_delete"}
        snap_3 = snapshot_category_workspace(harness.conn_a, s)
        assert snap_3.categories == ()
        assert {r[0]: r[2] for r in snap_3.tasks}[t_sym] is None


def test_category_deletion_racing_with_recurrence_edits_and_detachment() -> None:
    """Verify category deletion racing with:
    1. Recurrence segment category edit (category-before-series prevents deadlock).
    2. Occurrence detachment carrying the category (if detach commits first,
       delete discovers & clears the newly detached task; if delete wins first,
       detach fails cleanly with CategoryNotFoundError and creates no task).
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_category_race_schema_objects(harness.conn_a, s)

        cat_del = _uuid(201)
        series_1, seg_1 = _uuid(210), _uuid(211)
        series_2, seg_2 = _uuid(220), _uuid(221)
        occ_detach = _uuid(230)
        detached_task_1 = _uuid(231)
        detached_task_2 = _uuid(232)

        _insert_category(
            harness.conn_a, s, cat_id=cat_del, user_id=USER_A, name="Sprint"
        )
        _insert_series_segment(
            harness.conn_a,
            s,
            series_id=series_1,
            segment_id=seg_1,
            user_id=USER_A,
            title="Daily sync",
            category_id=None,
            version=1,
        )
        _insert_series_segment(
            harness.conn_a,
            s,
            series_id=series_2,
            segment_id=seg_2,
            user_id=USER_A,
            title="Weekly review",
            category_id=cat_del,
            version=4,
        )
        harness.conn_a.commit()

        # 1. Detach holds FOR SHARE on cat_del while creating detached_task_1 ->
        #    Delete waits on FOR UPDATE, then clears BOTH series_2 AND the newly
        #    materialized detached_task_1!
        detach_locked = Event()
        release_detach = Event()
        pid_b = harness.backend_pid(harness.conn_b)

        def _hold_detach() -> None:
            detach_locked.set()
            assert release_detach.wait(timeout=3.0)

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_det = pool.submit(
                detach_occurrence_carrying_category,
                harness.conn_a,
                s,
                user_id=USER_A,
                series_id=series_2,
                occurrence_id=occ_detach,
                expected_series_version=4,
                detached_task_id=detached_task_1,
                detached_title="Detached weekly review",
                carried_category_id=cat_del,
                after_category_lock_hook=_hold_detach,
            )
            assert detach_locked.wait(timeout=3.0)

            fut_del = pool.submit(
                delete_category_atomically,
                harness.conn_b,
                s,
                user_id=USER_A,
                category_id=cat_del,
                expected_category_version=1,
            )
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

            release_detach.set()
            ver_after_detach = fut_det.result(timeout=3.0)
            del_out = fut_del.result(timeout=3.0)

        assert ver_after_detach == 5
        assert del_out.updated_series_versions == {series_2: 6}
        assert del_out.updated_task_versions == {detached_task_1: 2}

        snap = snapshot_category_workspace(harness.conn_a, s)
        assert snap.categories == ()
        # Detached task survived lineage/category deletion with category_id=None
        assert snap.tasks == (
            (
                detached_task_1,
                USER_A,
                None,
                "Detached weekly review",
                occ_detach,
                2,
            ),
        )

        # 2. Delete wins first vs concurrent recurrence edit & detach -> both
        #    fail cleanly with CategoryNotFoundError (zero dangling refs!).
        cat_del_2 = _uuid(251)
        _insert_category(
            harness.conn_a, s, cat_id=cat_del_2, user_id=USER_A, name="Temp"
        )
        harness.conn_a.commit()

        del_locked_2 = Event()
        release_del_2 = Event()

        def _hold_del_2() -> None:
            del_locked_2.set()
            assert release_del_2.wait(timeout=3.0)

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_del_2 = pool.submit(
                delete_category_atomically,
                harness.conn_a,
                s,
                user_id=USER_A,
                category_id=cat_del_2,
                expected_category_version=1,
                after_category_lock_hook=_hold_del_2,
            )
            assert del_locked_2.wait(timeout=3.0)

            fut_edit = pool.submit(
                update_recurrence_segment_category,
                harness.conn_b,
                s,
                user_id=USER_A,
                series_id=series_1,
                segment_id=seg_1,
                expected_series_version=1,
                new_category_id=cat_del_2,
            )
            assert harness.wait_until_lock_waiting(pid_b, timeout_seconds=3.0)

            release_del_2.set()
            fut_del_2.result(timeout=3.0)
            with pytest.raises(CategoryNotFoundError):
                fut_edit.result(timeout=3.0)

        with pytest.raises(CategoryNotFoundError):
            detach_occurrence_carrying_category(
                harness.conn_b,
                s,
                user_id=USER_A,
                series_id=series_1,
                occurrence_id=_uuid(299),
                expected_series_version=1,
                detached_task_id=detached_task_2,
                detached_title="Should not exist",
                carried_category_id=cat_del_2,
            )

        snap_final = snapshot_category_workspace(harness.conn_a, s)
        assert detached_task_2 not in {t[0] for t in snap_final.tasks}
        assert {r[0]: r[2] for r in snap_final.recurring_series}[series_1] == 1


def test_inherited_vs_explicit_null_overrides_single_version_bump_and_rollback() -> (
    None
):
    """Verify:
    - Inherited vs explicit null vs explicit category override vs completed
      snapshot semantics when deleting a category.
    - Each affected surviving series bumps version strictly ONCE even when
      touched across segment + override + snapshot; unrelated series untouched.
    - Complete rollback across every injected failure stage.
    - Cross-owner delete/assign rejected at both service & composite-FK layers.
    """
    with open_postgres_verification_harness() as harness:
        s = harness.schema_name
        create_category_race_schema_objects(harness.conn_a, s)

        cat_a = _uuid(301)
        cat_b = _uuid(302)
        cat_c = _uuid(303)
        cat_other_user = _uuid(304)
        for cid, uid, nm in (
            (cat_a, USER_A, "Work"),
            (cat_b, USER_A, "Personal"),
            (cat_c, USER_A, "Focus"),
            (cat_other_user, USER_B, "OtherUserCat"),
        ):
            _insert_category(harness.conn_a, s, cat_id=cid, user_id=uid, name=nm)

        # Series 1 (segment default = cat_a):
        #   - occ_inh: inherited ('category' NOT in mask)
        #   - occ_exp_null: explicit null ('category' in mask, override=None)
        #   - occ_snap: completed snapshot with snapshot_category_id = cat_a
        s1, seg1 = _uuid(310), _uuid(311)
        occ_inh, occ_exp_null, occ_snap = _uuid(312), _uuid(313), _uuid(314)
        _insert_series_segment(
            harness.conn_a,
            s,
            series_id=s1,
            segment_id=seg1,
            user_id=USER_A,
            title="S1",
            category_id=cat_a,
            version=5,
        )
        _insert_state(
            harness.conn_a,
            s,
            occurrence_id=occ_inh,
            user_id=USER_A,
            series_id=s1,
            segment_id=seg1,
            override_mask=[],
        )
        _insert_state(
            harness.conn_a,
            s,
            occurrence_id=occ_exp_null,
            user_id=USER_A,
            series_id=s1,
            segment_id=seg1,
            override_mask=["category"],
            override_category_id=None,
        )
        _insert_state(
            harness.conn_a,
            s,
            occurrence_id=occ_snap,
            user_id=USER_A,
            series_id=s1,
            segment_id=seg1,
            status="completed",
            snapshot_category_id=cat_a,
        )

        # Series 2 (segment default = cat_b), with occ_override explicitly set to
        # cat_a! Deleting cat_a MUST turn occ_override into explicit NULL
        # (Uncategorized), NOT silently jump back to inheriting cat_b!
        s2, seg2 = _uuid(320), _uuid(321)
        occ_override = _uuid(322)
        _insert_series_segment(
            harness.conn_a,
            s,
            series_id=s2,
            segment_id=seg2,
            user_id=USER_A,
            title="S2",
            category_id=cat_b,
            version=2,
        )
        _insert_state(
            harness.conn_a,
            s,
            occurrence_id=occ_override,
            user_id=USER_A,
            series_id=s2,
            segment_id=seg2,
            override_mask=["category"],
            override_category_id=cat_a,
        )

        # Unrelated series 3 (segment default = cat_b, no cat_a refs) -> untouched!
        s3, seg3 = _uuid(330), _uuid(331)
        _insert_series_segment(
            harness.conn_a,
            s,
            series_id=s3,
            segment_id=seg3,
            user_id=USER_A,
            title="S3",
            category_id=cat_b,
            version=7,
        )
        t_other = _uuid(340)
        _insert_task(
            harness.conn_a,
            s,
            task_id=t_other,
            user_id=USER_A,
            title="Task",
            category_id=cat_b,
            version=1,
        )
        harness.conn_a.commit()

        baseline = snapshot_category_workspace(harness.conn_b, s)

        # 1. Cross-owner delete & assign rejected (service + DB composite FK)
        with pytest.raises(CategoryOwnershipError):
            delete_category_atomically(
                harness.conn_a,
                s,
                user_id=USER_A,
                category_id=cat_other_user,
                expected_category_version=1,
            )
        with pytest.raises(CategoryOwnershipError):
            assign_task_category(
                harness.conn_a,
                s,
                user_id=USER_A,
                task_id=t_other,
                expected_task_version=1,
                new_category_id=cat_other_user,
            )
        with pytest.raises(pg_errors.ForeignKeyViolation):
            assign_task_category(
                harness.conn_a,
                s,
                user_id=USER_A,
                task_id=t_other,
                expected_task_version=1,
                new_category_id=cat_other_user,
                enforce_app_ownership=False,
            )
        assert snapshot_category_workspace(harness.conn_b, s) == baseline

        # 2. Complete rollback at EVERY injected failure stage
        for stage in CategoryFailureStage:
            with pytest.raises(InjectedCategoryFailureError) as exc_info:
                delete_category_atomically(
                    harness.conn_a,
                    s,
                    user_id=USER_A,
                    category_id=cat_a,
                    expected_category_version=1,
                    fail_at=stage,
                )
            assert exc_info.value.stage is stage
            assert snapshot_category_workspace(harness.conn_b, s) == baseline

        # 3. Real commit of deleting cat_a
        out = delete_category_atomically(
            harness.conn_a,
            s,
            user_id=USER_A,
            category_id=cat_a,
            expected_category_version=1,
        )
        # Canonical ascending UUID lock order; s1 bumped 5 -> 6 ONCE despite
        # having segment + snapshot refs; s2 bumped 2 -> 3; s3 untouched (7)!
        assert out.locked_series_ids == (s1, s2)
        assert out.updated_series_versions == {s1: 6, s2: 3}
        snap_after = snapshot_category_workspace(harness.conn_b, s)
        ver_map = {r[0]: r[2] for r in snap_after.recurring_series}
        assert ver_map == {s1: 6, s2: 3, s3: 7}

        # Check effective categories immediately after deleting cat_a:
        assert resolve_effective_occurrence_category(
            harness.conn_b, s, user_id=USER_A, occurrence_id=occ_inh
        ) == (None, False)
        assert resolve_effective_occurrence_category(
            harness.conn_b, s, user_id=USER_A, occurrence_id=occ_exp_null
        ) == (None, True)
        assert resolve_effective_occurrence_category(
            harness.conn_b, s, user_id=USER_A, occurrence_id=occ_snap
        ) == (None, False)
        # occ_override stays EXPLICIT NULL (Uncategorized), NOT jumping to cat_b!
        assert resolve_effective_occurrence_category(
            harness.conn_b, s, user_id=USER_A, occurrence_id=occ_override
        ) == (None, True)

        # Now reassign s1's segment default to cat_c:
        # - occ_inh (inherited) tracks cat_c!
        # - occ_exp_null (explicit null) STAYS None!
        new_s1_ver = update_recurrence_segment_category(
            harness.conn_a,
            s,
            user_id=USER_A,
            series_id=s1,
            segment_id=seg1,
            expected_series_version=6,
            new_category_id=cat_c,
        )
        assert new_s1_ver == 7
        assert resolve_effective_occurrence_category(
            harness.conn_b, s, user_id=USER_A, occurrence_id=occ_inh
        ) == (cat_c, False)
        assert resolve_effective_occurrence_category(
            harness.conn_b, s, user_id=USER_A, occurrence_id=occ_exp_null
        ) == (None, True)
        assert harness.public_schema_unchanged()
