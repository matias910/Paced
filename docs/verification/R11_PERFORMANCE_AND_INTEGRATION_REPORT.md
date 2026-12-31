# Phase 06.4 — R11 Cross-Domain Integration & Performance Report

## 1. Cross-Domain Atomicity & Data Integrity

### Category Deletion (`delete_owned_category` — PD-02 Option A)
- **Lock ordering**: `Rank 1 (account_security FOR SHARE)` -> `Rank 2 (sessions FOR SHARE)` -> `Rank 3 (idempotency_ledger)` -> `Rank 4 (categories FOR UPDATE)` -> `Rank 5a (tasks ORDER BY id ASC FOR UPDATE)` -> `Rank 5b (affected recurring_series ORDER BY id ASC FOR UPDATE)`.
- **Behavior**:
  - Clears `tasks.category_id = NULL` and increments `tasks.version` on affected standalone tasks.
  - Clears `recurrence_segments.category_id = NULL` and `occurrence_states.override_category_id = NULL`.
  - Preserves `"category"` in `occurrence_states.override_mask` (explicit null semantics) and preserves completed occurrence schedule snapshots (`snapshot_all_day_date` / `snapshot_start_at` / `snapshot_due_at`).
  - Increments `recurring_series.version` on affected series only so stale plans and continuation cursors fail closed (`409 VERSION_CONFLICT` / `409 CURSOR_STALE`); unaffected series remain untouched.
  - Verified rollback via `before_commit_hook`: zero partial writes on failure.

### Account Deletion (`delete_account_permanently`)
- **Lock ordering**: Exclusive `Rank 1 (account_security + users FOR UPDATE)` -> `Rank 2 (django_session + authenticated_sessions FOR UPDATE)`.
- **FK-safe cascade across all domain & recurrence tables**:
  1. `django_session`, `authenticated_sessions`
  2. `recovery_mail_outbox`, `reset_grants`, `recovery_challenges`
  3. `idempotency_ledger`, `reminders`, `occurrence_states`, `recurrence_exclusion_ranges`, `recurrence_segment_sources`, `recurrence_segments`, `recurring_series`, `tasks`, `categories`
  4. `auth_rate_buckets`, `account_security`, `users`
- **Verified**: Zero orphaned rows across all tables, complete isolation from other accounts, and immediate `403 AUTHENTICATION_REQUIRED` rejection on any post-deletion session request.

## 2. Stress Benchmark (500 Recurring Series + 10,000 Occurrence States)

Executed on real PostgreSQL 16 (`test_r11_stress_500_series_10000_states_o1_queries_and_provenance_budget`):

| Workload (500 infinite series + 10,000 completed states) | Latency | Total SQL Statements | Query Complexity |
| --- | ---: | ---: | --- |
| `GET /api/v1/timeline/` (Day view, 500 matching items) | `555.6 ms` | `32` (8 workspace batch SELECTs + auth/tx) | **O(1)** (zero N+1) |
| `GET /api/v1/activities/?search=Series+42&page_size=25` | `694.7 ms` | `32` (8 workspace batch SELECTs + auth/tx) | **O(1)** (zero N+1) |

### `pg_trgm` Evaluation
- Workspace reads load all owner-scoped rows inside a single PostgreSQL `REPEATABLE READ` snapshot using indexed `WHERE user_id = %s` queries (B-tree index scan on `user_id`), and perform case-insensitive substring matching across effective (segment + per-occurrence override) titles/descriptions in memory.
- Because recurring occurrence titles can come from either a live `RecurrenceSegment` or a sparse `OccurrenceState.override_title`, a single-table SQL `ILIKE` / `pg_trgm` GIN index cannot independently satisfy effective-title search without first resolving provenance.
- At 500 series + 10,000 states per user (well above typical personal workspace scale), the O(1) batched `user_id` index scan + in-memory resolution completes in `< 700 ms`. Adding `pg_trgm` GIN indexes is therefore **deferred** (not release-critical for V1); revisit only if per-user state counts exceed ~50,000 rows.

### Provenance Traversal & Fresh Lock-Time Clocks
- Provenance traversal is strictly bounded by `MAX_PROVENANCE_DEPTH = 32` and fails closed with `AmbiguousProvenanceError` (`409 RECURRENCE_MAPPING_AMBIGUOUS`) when exceeded.
- All mutation commits (`edits.py`, `deletions.py`) recompute impact parity under the exclusive series root lock using fresh server UTC (`now_fn()`).

## 3. Tracked Follow-Ups for Phase 06.5
- Background reminder delivery scheduling, firing worker, and notification channels remain scoped to **Phase 06.5**.
- Production security/observability audit and rate-limit tuning remain scoped to **Phase 06.5**.
