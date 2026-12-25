# Paced V1 — Database constraints and indexing

**Phase 06.1 Pre-Freeze Reconciliation (PF-04 / `#153`) | PostgreSQL design candidate, not executable DDL.** DB01–DB12, RE01–RE08, FR01–FR05, and PD-01/PD-02 (Option A / Option A, approved 2026-12-25) are reflected below and verified in disposable PostgreSQL 18.3 candidate schemas (`PF-01`–`PF-03`). Gates G1–G4 remain open pending V24 final review and schema freeze. No production models, migrations, or endpoints have been created.

## 1. Enforcement layers

- Database: enforce row shape, uniqueness, references, same-user category identity, permitted value sets and valid scheduling combinations wherever possible.
- Domain service: authorize each request against the authenticated account, validate timezone/rule semantics, scope eligibility, cross-table reminder compatibility, exact slot identity, history and atomic operations.
- Frontend: immediate validation and understandable errors only; never authoritative.
- Django migrations own schema creation. Verify actual FK, check and unique constraints in PostgreSQL, including constraints Django cannot express directly; do not assume application-level validation or delete policies are native database constraints.

## 2. Key and ownership contract

| Table | Primary key | Additional uniqueness | References / delete policy |
| --- | --- | --- | --- |
| users | id UUID | lower(email), after canonical normalization | Account ownership; irreversible deletion through authenticated account-deletion service. |
| categories | id UUID | (user_id, id), (user_id, lower(name)) | user_id → users; remove category only after clearing all category references. |
| tasks | id UUID | — | user_id → users; (user_id, category_id) → categories(user_id, id), optional category. |
| recurring_series | id UUID | (user_id, id) | user_id → users; aggregate root with `is_stopped`/`stopped_at` guard (`PD-01` Option A). |
| recurrence_segments | id UUID | (user_id, id); (user_id, series_id, id); partial unique (series_id, active_order) | composite owner/lineage FK; category same user (`ON DELETE RESTRICT`). |
| recurrence_segment_sources | id UUID | (target_segment_id, source_order) | same-lineage composite FKs to target/source; source and target differ; canonical `match_mode IN ('copy', 'date', 'explicit_anchor')` with `target_start_index`/`target_end_index_exclusive` (`#129` / `PF-02`). |
| recurrence_exclusion_ranges | id UUID | service-normalized ranges | same-lineage source segment; durable scoped permanent deletion, no per-slot rows. |
| occurrence_states | occurrence_id UUID | (origin_segment_id, original_slot_date); (last_segment_id, last_slot_index) | same-owner lineage, origin and last segment; optional category same user. |
| reminders | id UUID | Unique individually on each nullable owner FK | task_id, segment_id, occurrence_id; exactly one; delete with owner. |

Use normal nullable-category composite FK matching: non-null user_id, nullable category_id, enforce both when category is non-null. Keep category owner immutable. Clearing category references (including retained descriptors) uses transactional updates followed by hard deletion; do not cascade category deletion into tasks. Use preventing FKs (NO ACTION/RESTRICT behavior) for category links so bypassing the service cannot remove a referenced category silently. Ownership cascades across activities and reminders may be native or explicit atomic service deletes; verify migration ordering and exact constraints. User deletion may explicitly delete activities and dependent state/reminders, then categories then account. Never expose another user's data even if their UUID is known.

Partial SQL illustrations, **not a complete migration** (target table names may require explicit Django mapping):

```sql
-- Candidates to implement as migration-backed constraints/indexes:
CREATE UNIQUE INDEX users_email_ci_uq ON users (lower(email));
CREATE UNIQUE INDEX categories_user_name_ci_uq
    ON categories (user_id, lower(name));
ALTER TABLE categories ADD CONSTRAINT categories_user_id_uq UNIQUE (user_id, id);
ALTER TABLE recurring_series ADD CONSTRAINT series_user_id_uq UNIQUE (user_id, id);
ALTER TABLE tasks ADD CONSTRAINT tasks_category_same_user_fk
    FOREIGN KEY (user_id, category_id)
    REFERENCES categories(user_id, id);
ALTER TABLE recurrence_segments ADD CONSTRAINT segment_owner_key UNIQUE (user_id, series_id, id);
ALTER TABLE recurrence_segments ADD CONSTRAINT segment_series_fk
    FOREIGN KEY (user_id, series_id) REFERENCES recurring_series(user_id, id);
ALTER TABLE recurrence_segments ADD CONSTRAINT segment_category_same_user_fk
    FOREIGN KEY (user_id, category_id) REFERENCES categories(user_id, id);
CREATE UNIQUE INDEX segments_live_order_uq
    ON recurrence_segments(series_id, active_order) WHERE active_order IS NOT NULL;
-- Analogous composite FKs for source/target, anchor and exclusion-range segment.
ALTER TABLE occurrence_states ADD CONSTRAINT occurrence_origin_fk
    FOREIGN KEY (user_id, series_id, origin_segment_id)
    REFERENCES recurrence_segments(user_id, series_id, id);
ALTER TABLE occurrence_states ADD CONSTRAINT occurrence_last_fk
    FOREIGN KEY (user_id, series_id, last_segment_id)
    REFERENCES recurrence_segments(user_id, series_id, id);
ALTER TABLE occurrence_states ADD CONSTRAINT occurrence_birth_uq
    UNIQUE (origin_segment_id, original_slot_date);
ALTER TABLE occurrence_states ADD CONSTRAINT occurrence_assignment_uq
    UNIQUE (last_segment_id, last_slot_index);
ALTER TABLE occurrence_states ADD CONSTRAINT occurrence_series_same_user_fk
    FOREIGN KEY (user_id, series_id)
    REFERENCES recurring_series(user_id, id);
ALTER TABLE occurrence_states ADD CONSTRAINT occurrence_category_same_user_fk
    FOREIGN KEY (user_id, override_category_id)
    REFERENCES categories(user_id, id);
```

Lowercase normalization is a proposed consistent login and uniqueness policy; regular validation handles invalid addresses and reserved names. Do not use email as PK or expose credential fields.

## 3. Row constraints

SQL CHECK accepts UNKNOWN as well as TRUE, so explicit nullability guards are important. Use NOT NULL on unconditional required fields and test null combinations. Do not rely on a comparison alone to reject missing fields.

### users and categories

- Email required and canonicalized; unique case-insensitively. Django encodes passwords; the raw submission/confirmation never becomes a field. Account/session lifecycle rules live in the security design.
- Category name stored trimmed, 1–50 characters, not reserved "Uncategorized" (case-insensitive), no duplicates for the same user.
- Suggested category expression: `name = btrim(name) AND char_length(name) BETWEEN 1 AND 50 AND lower(name) <> 'uncategorized'`.
- Names are display values; no custom icons or colors. Name uniqueness does not extend across accounts.

### tasks

- Nonblank title ≤200, optional description ≤2000; priority/effort NULL or low/medium/high. Status NOT NULL and in pending/completed.
- Completion timestamp shape: pending ⇒ completed_at NULL; completed ⇒ completed_at NOT NULL. Reopen clears completed_at; schedule remains unchanged unless explicitly edited.
- Version positive; defaults to 1. `reminder_semantic_generation BIGINT NOT NULL DEFAULT 1 CHECK (reminder_semantic_generation >= 1)` bumped ONLY by schedule, reminder-config, or status mutations (never by unrelated title/category/priority edits) so A→B→A mutations invalidate obsolete reminder observations server-side (`#157`). User ID immutable; category same owner or NULL.
- Valid schedule check:

```sql
CHECK (
    (start_at IS NULL AND due_at IS NULL AND all_day_date IS NULL)
 OR (start_at IS NULL AND due_at IS NULL AND all_day_date IS NOT NULL)
 OR (start_at IS NOT NULL AND due_at IS NOT NULL AND all_day_date IS NULL
      AND due_at > start_at
      AND due_at - start_at <= INTERVAL '23 hours 59 minutes')
)
```

All-day and unscheduled differ by date presence; no stored scheduling mode. Overlapping tasks and past dates are legal. No uniqueness constraint that forbids overlapping intervals.

### recurring_series

- User immutable, version positive (initial 1). Root contains identity/ownership plus `reminder_semantic_generation BIGINT NOT NULL DEFAULT 1 CHECK (reminder_semantic_generation >= 1)` (conservative root-scoped reminder continuity generation bumped on schedule/reminder/structural mutations, `#157`), plus `is_stopped BOOLEAN NOT NULL DEFAULT FALSE` and `stopped_at TIMESTAMPTZ NULL` (`CHECK ((is_stopped = FALSE AND stopped_at IS NULL) OR (is_stopped = TRUE AND stopped_at IS NOT NULL))`) enforcing approved **`PD-01` Option A** (a stopped series cannot resume or extend; users create a new series instead). All segment, source, state and reminder changes serialize under root lock (`FOR UPDATE`).

### recurrence_segments

- active_order NULL for retired descriptor, otherwise >=0; unique within lineage. start_index >=0; end_index_exclusive NULL or > start_index. Explicit-anchor lineage provenance is represented canonically in `recurrence_segment_sources` (`match_mode = 'explicit_anchor'` with `target_start_index`/`target_end_index_exclusive`, proven in `#129` and unified in `PF-02`), avoiding duplicate nullable anchor columns on `recurrence_segments`. The service ensures nonempty effective slice, immutable generator/anchor bounds, no current open slice followed by another slice and ordered provenance. Rule termination bounds the slice even if end_index_exclusive is NULL.
- Same activity field rules as tasks, but no status/completed_at. Frequency NOT NULL in daily/weekly/monthly/yearly; interval NOT NULL 1–99. Both anchor and first occurrence dates required.
- Weekly weekdays array must be nonempty, one-dimensional, contain 1–7 distinct integers, all in 1..7; no null elements. Nonweekly rules require NULL. Model canonical ascending order, with no duplicates. A bounded check can enforce membership, dimension and length; distinctness and sort canonicalization are enforced by domain service or a deterministic DB constraint helper. This is not an unbounded child collection.
- Timed fields local_start_time, duration_minutes, origin_timezone all present; duration 1–1439 minutes and local start minute precision. All-day: all three NULL. Backend validates IANA zone, gap and ambiguity rules; no time zone is attached to an all-day DATE. When converting modes, preserve approved date pattern and reconcile reminder type.
- End modes exactly one:

```sql
CHECK (
    (end_type = 'never' AND end_date IS NULL AND end_count IS NULL)
 OR (end_type = 'date' AND end_date IS NOT NULL AND end_count IS NULL
       AND end_date >= first_occurrence_date)
 OR (end_type = 'count' AND end_date IS NULL AND end_count IS NOT NULL
       AND end_count BETWEEN 1 AND 999)
)
```

The backend verifies the first actual slot, clamping, weekly re-anchor, remaining count, original order and allowed editing scope. Rule termination and slice clipping are enforced by service. Retired descriptors cannot become live again or change their generator bounds. Explicit default-only edits may update non-identity properties on live segments. No generic delete or update rewrites original identity.

### recurrence_segment_sources and recurrence_exclusion_ranges

- Sources: same owner and lineage for source/target, source != target; `source_start_index >= 0`; `source_end_index_exclusive` NULL or `> source_start_index`; `target_start_index >= 0`; `target_end_index_exclusive` NULL or `> target_start_index`; `source_order >= 0`, unique within target; `match_mode IN ('copy', 'date', 'explicit_anchor')` (canonical representation reconciled from `#129` / `PF-02`). Edges immutable; ensure acyclic DAG, source slice subset of descriptor, copy same generator coordinates. New descriptor references only older descriptors. No lineage-wide uniqueness by calendar date. Service validates identity mapping and scope.
- Exclusion ranges: source_segment_id same owner/lineage, start_index >=0, end_index_exclusive NULL or > start_index; immutable scoped-deletion slice, within source generator. Union compatible overlapping/adjacent ranges in service or query membership without double counting. Only delete this & following uses this durable range; individual delete/detach uses sparse markers. Stop repeating and invalidated ordinary future slots are not permanent exclusion ranges. Evaluate against source-coordinate provenance; ensure no deleted birth identity revives. Exact ancestry range composition still requires verification.
- All lineage records hard-delete together in a deliberate order (reminders, states, ranges, sources, segments, root); optional self anchor references require constraint-aware deletion sequence or deferred constraints, not generic row deletion. No soft delete feature.

### occurrence_states

- PK = UUIDv5(origin_segment_id, original_slot_date ISO), after canonical provenance resolution. Unique birth and assignment pairs; service verifies canonical UUID and origin date membership. last_slot_index >=0. Active row must map to a live slice and canonical identity; excluded/detached may be assigned to retired slice.
- Original slot date is distinct from effective schedule. Do not use current date/ordinal as identity. No uniqueness by root and date; overlapping different segments are valid.
- Disposition active/excluded/detached; active status pending/completed; tombstone status/completed_at/reminder_mode NULL, empty mask, all override and historical snapshot fields NULL. Service removes any custom reminder row. Marker is never an active task and survives standalone detached-task deletion.
- Active pending ⇒ completed_at NULL and snapshot schedule NULL; active completed ⇒ completed_at NOT NULL and a valid scheduled snapshot (timed pair or all-day date, never unscheduled).
- Completed snapshot is system data, not a user override; retain historical schedule mode/date/times where required by series edits (no `snapshot_category_id` column per approved **`PD-02` Option A**: deleting a category makes completed tasks and occurrences Uncategorized). Explicit individual schedule edits update snapshot; both series scopes protect it. On reopen preserve effective schedule via grouped override if needed and clear snapshot/completed_at.
- Mask NOT NULL, 1-dimensional nonempty canonical set or empty array, distinct permitted names only: title, description, category, priority, effort, schedule. No NULL entries. If not flagged, associated override columns must be NULL; if flagged, title nonblank and other nullable properties may be explicitly NULL. When schedule is flagged, it must be all-day or timed, using the tasks schedule check without the unscheduled branch. A move to Inbox must detach.
- Example: absent category flag + NULL category = inherit; present category flag + NULL = explicit Uncategorized; present flag + UUID = explicit assignment. Deleting a category used by an explicit override clears the UUID but retains its category flag; it must not fall back to the series category.
- Reminder_mode active values inherit/off/custom. Custom requires exactly one owned reminder row. Inherit/off require no such row. Validate these cross-table conditions atomically; override no active delivery on an excluded or completed occurrence (completed may retain configuration for reopen when appropriate).

### reminders

Two different XOR contracts: only one owner; only one timing mode.

```sql
CHECK (num_nonnulls(task_id, segment_id, occurrence_id) = 1)
CHECK (
    (offset_minutes IS NOT NULL AND local_reminder_time IS NULL
        AND offset_minutes IN (0, 5, 15, 30, 60, 1440))
 OR (offset_minutes IS NULL AND local_reminder_time IS NOT NULL)
)
```

Each FK also has a uniqueness constraint permitting NULL, so at most one configured row per owner, plus same-owner composite FKs `(user_id, task_id)`, `(user_id, segment_id)`, `(user_id, occurrence_id)` verified in `PF-02`. Segment default is inherited by live occurrence; no reminder on retired segment. All-day time uses minute precision. Validate effective schedule compatibility in the service. Reminder mode changes, rescheduling, completion, category deletion where relevant, series edits and owner deletion must reconcile claims and delivery eligibility. No notification history table or multiple independent reminders; browser permission is local. Reminder delivery observations and account-wide claims live in separate technical tables (`reminder_observations`, `reminder_delivery_claims`) unified with the 9 domain tables, 6 security tables, native `django_session`, and `idempotency_ledger` (`19` total tables verified in `PF-02` / `PF-03`).

## 4. Hard deletion and lifecycle

| Operation | Required atomic outcome |
| --- | --- |
| Standalone task hard delete | Remove task, associated reminder and applicable claims; not a recycle bin. |
| Category hard delete | Clear task/segment category_id and override_category_id, preserving explicit override mask; remove category. Task/lineage/state versions are affected as needed. |
| One occurrence deletion | Persist exclusion marker targeting original stable slot; remove active state payload and custom reminder; no later regeneration. |
| Move occurrence to Inbox | Create independent unscheduled task with effective co-edited fields and preserved status; suppress original slot with detached marker; do not carry active reminder. |
| Structural edit | Follow approved preservation matrix: removed completed/overdue/active occurrences can require standalone preservation; removed future pending slots follow explicit confirmed rule replacement; exclusions survive. |
| Scoped series deletion | Apply scopes across lineage in original order. Scoped suffix deletion preserves range exclusions; all hard-deletes lineage, provenance, ranges, states and reminders. Do not erase a detached independent task as a side effect. |
| Stop repeating | Preserve earlier and selected occurrences; remove subsequent pending slots; preserve subsequent completed as independent tasks as approved. |
| Account deletion | Revoke access and erase owned domain records; backup retention/restoration safeguards are a separate security gate. |

No blanket soft-delete column. Recurrence exclusion records are domain state, not a trash feature. All affected changes, identity updates and reminder reconciliation must be transactionally consistent.

## 5. Optimistic concurrency (DB12)

Approved RE08 aggregate-level contract (exact protocol later):
- Use positive BIGINT version counters, initial 1. A mutation must validate expected owner version and increment atomically; do not read/compare/write in separate unprotected steps.
- Tasks and categories have own version. Lineage-level version and short root lock protect series mutations including sparse occurrence state, reminder config and split boundaries; occurrence-state version can additionally protect existing row changes. Virtual occurrences still need a series version precondition, so absence of a state row is not a loophole.
- Reminder config changes bump the corresponding activity/series versions. Category reassignment/deletion must update applicable versions and invalidate relevant summaries.
- Multi-row mutations lock/revalidate affected roots and use one database transaction. Reject stale writes instead of silently overwriting; conflict payload, idempotency records, version token representation and lock ordering are deferred to API/service design. Idempotent mutation result persisted atomically; do not retry stale edits automatically. Coherent multi-query read snapshot or version validation; external effects only after commit.
- Example single task operation, illustrative only:

```sql
UPDATE tasks
SET title = :title, version = version + 1, updated_at = :now
WHERE id = :task_id AND user_id = :authenticated_user_id
  AND version = :expected_version;
```

A zero-row result needs safe authorization/not-found/conflict handling. Never disclose account data to an unauthorized caller. The complete backend transaction policy and API status codes remain to be designed.

## 6. Initial index candidates

Index names/strategies are proposed; benchmark with PostgreSQL EXPLAIN/EXPLAIN ANALYZE on representative test data before adding unnecessary indexes. Primary and unique keys already supply their own access paths; avoid redundant indexes. Additional FK indexes may be needed for deletion and owner/relationship traversal.

| Table | Candidate | Purpose |
| --- | --- | --- |
| users | unique lower(email) | Account login and normalized uniqueness. |
| categories | unique (user_id, lower(name)); unique (user_id, id) | Per-owner name uniqueness and composite reference. |
| tasks | (user_id, due_at) WHERE status = 'pending' AND due_at IS NOT NULL | Timed overdue; now is query parameter, not a partial-index predicate. |
| tasks | (user_id, all_day_date) WHERE all_day_date IS NOT NULL | Floating-day views and range filters; overdue uses display-local date. |
| tasks | (user_id, start_at) WHERE start_at IS NOT NULL | Candidate overlap retrieval; filter actual overlap by both start/due. Consider due_at index/range GiST only if measured. |
| tasks | (user_id, category_id); (user_id, status, completed_at, id) | Grouping/filtering and completed candidates with stable tie-breaker. |
| recurring_series | unique (user_id, id) | Owner and aggregate row. |
| recurrence_segments | partial unique (series_id, active_order); (user_id, category_id); (user_id, series_id, id) unique | Live slices, category clearing, composite source references. |
| recurrence_segment_sources | (target_segment_id, source_order) unique; (source_segment_id) | Provenance traversal and hard deletion. |
| recurrence_exclusion_ranges | (source_segment_id, start_index) | Scoped permanent range suppression; measure end-bound filtering. |
| occurrence_states | (user_id, series_id, original_slot_date); (series_id, disposition, status); unique birth / last assignment pairs | Sparse state and original-slot lookup; root/date lookup not unique across slices. |
| occurrence_states | (user_id, override_category_id) WHERE override_category_id IS NOT NULL | Category reference clearing/query. |
| occurrence_states | (user_id, override_start_at), (user_id, override_due_at), (user_id, override_all_day_date), partial on nonnull | Discover moved-in schedule overrides even if original slot is outside the window. |
| occurrence_states | (user_id, status, completed_at, occurrence_id) WHERE disposition = 'active' | Completed sparse candidates; actual sort/filter use effective properties. Add effective snapshot start/due/date and override due indexes if measured; exact overlap must test both ends. |
| reminders | unique task_id, segment_id, occurrence_id separately | One per owner and fast joins; not delivery coordination. |

Search matches title and description of effective bounded representative collection. For a first implementation choose straightforward case-insensitive matching, preserving filter then grouping then sort then completed pagination. If measurements require substring search optimization, consider pg_trgm GIN indexes on underlying text or indexed derived projection; don't change behavior or add an extension automatically.

## 7. Query invariants and verification

- Range-overlap, not starts-inside-only: timed item overlaps a half-open display window when start_at < window_end AND due_at > window_start; floating all-day item matches date range. Confirm UI rendering boundaries with approved recurrence flow.
- Resolve original candidate slots plus moved-in effective schedule candidates (including retained ended/stopped series), apply exclusions and overrides, then check effective schedule and deduplicate. Historical snapshot schedule is also considered where applicable.
- Workspace-wide overdue count includes all retained pending overdue occurrences—not just dates presently loaded. Pending is bounded by approved representative collection; completed counts all retained completed slots. No persisted overdue flag or infinite future task count.
- Sort/filter on effective properties, then paginate completed occurrences with immutable ID tie-breaker, not before filtering. Original ordering governs recurrence scope even if edited effective dates reorder the UI.

### Test checklist for Phase 06

1. Reject invalid schedule shapes, equal/reversed endpoints and >23h59m duration; allow overlap, cross-midnight and past dates.
2. Reject same-user duplicate category names, reserved names, cross-account category/series references and duplicate/missing reminder owners.
3. Verify cleared category override does not inherit renamed/deleted/default category unintentionally.
4. Verify recurrence mask distinguishes NULL clearing from inheritance; capture protected completed snapshot.
5. Exercise all approved REC-01–REC-17 (identity, split, clamping, timezone, exclusions, preservation, bounded resolution). Include regenerate-after-detach and moved-in/range-overlap regression tests.
6. Verify one effective reminder, legal presets, open-session lifecycle and REM-01–REM-17 once claim architecture defined.
7. Verify stale versions cannot silently overwrite; concurrent detached/split operations preserve identity and do not duplicate rows. Test rollback on partial failure and cross-user access denial.
8. Run DB integration on separate PostgreSQL test instance; inspect actual migrations, constraints, indexes and query plans. No migration execution was performed as part of this design deliverable.

## 8. Outstanding design gates

- **Phase 06.1 Pre-Freeze Verification Status (`PF-01`–`PF-04` + `#157`):** All 19 unified candidate tables (9 domain + 6 security + native `django_session` + `idempotency_ledger` + `reminder_observations` + `reminder_delivery_claims`), Rank 0 separation + Ranks 1–6 lock ordering, `PD-01` Option A, `PD-02` Option A, persisted `reminder_semantic_generation`, canonical virtual-occurrence resolution, and FR04 bounded IANA/DST retention have disposable PostgreSQL 18.3 verification evidence documented in [phase-06-1-evidence-reconciliation.md](../review/phase-06-1-evidence-reconciliation.md) and [phase-06-1-v24-gate-review.md](../review/phase-06-1-v24-gate-review.md).
- **Gates G1–G4 remain OPEN** until independent V24 gate review and explicit schema freeze decision. Do not declare the physical database schema implementation-ready, create production migrations, or close issues `#3`, `#4`, or `#5` before V24 approval.
