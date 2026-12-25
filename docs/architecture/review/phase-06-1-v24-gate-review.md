# Phase 06.1 — Final Verification Gate Review & Schema Freeze Candidate (V24)

- **Issue:** [#157](https://github.com/matias910/Paced/issues/157) (V24 + final reminder authority correction)
- **Audited Baseline:** `d8de3d0` (`main`, post-PF-04 PR [#156](https://github.com/matias910/Paced/pull/156)) + `#157` correction (`23a2d2a`, `8ba1634`) on branch `test/157-final-verification-gate`
- **Date:** 2026-12-25
- **Author / Implementation Lead:** AI Engineering Assistant (under Matías Zapata Rojas)
- **Independent Reviewer & Approver:** Matías Zapata Rojas (Product Owner / Architect)
- **Current Gate Status:** **G1, G2, G3, and G4 APPROVED (GO) — 2026-12-25 (subject to green GitHub Actions CI on PR merge).** 19-table schema freeze and staged deferrals `DF-01`–`DF-04` are **APPROVED** (covering verified architecture and candidate persistence model, not production readiness). Issues `#157`, `#4`, and `#5` close upon green CI merge; Issue `#3` (UX) remains **OPEN** for feature acceptance. Phase 06.2 authentication and security implementation is authorized upon merge.

---

## 1. Final Pre-Freeze Authority Correction Closed in `#157`

Independent code review of PF-03 (`#152` / PR `#155`) surfaced two verification authority gaps in [reminder_delivery_persistence.py](../../../backend/verification/postgres/reminder_delivery_persistence.py). Both are closed on branch `test/157-final-verification-gate`:

1. **Server-Authoritative Persisted `reminder_semantic_generation` (Real DB A→B→A Invalidation):**
   - **Previous gap:** `TriggerSpec` accepted a caller-supplied `semantic_generation` integer, allowing tests to simulate A→B→A drift without mutating PostgreSQL rows.
   - **Correction:** Removed `semantic_generation` from `TriggerSpec` completely. Added `reminder_semantic_generation BIGINT NOT NULL DEFAULT 1 CHECK (reminder_semantic_generation >= 1)` to both `tasks` and `recurring_series` in [integrated_persistence.py](../../../backend/verification/postgres/integrated_persistence.py) and [database-constraints.md](../database/database-constraints.md). Under Rank 5 row locks (`FOR SHARE`), both `observe_reminder_trigger_pg` and `claim_reminder_delivery_pg` read `reminder_semantic_generation` strictly from PostgreSQL.
   - **Verified behaviors (`test_timed_claim_continuity_semantic_generation_and_rollback`):**
     - Real committed PostgreSQL schedule mutations `A (19:00, gen=1) → B (20:00, gen=2) → A (19:00, gen=3)` invalidate **both renewal AND claim** of the original observation using the identical original `TriggerSpec` (`ObservationContinuityError`, 0 claims inserted).
     - **Mutation rollback control:** Failed `A → B` (`fail_before_commit=True`) rolls back `reminder_semantic_generation` (`gen` stays `1`), preserving live observation continuity.
     - **Unrelated edit control:** Committed title rename bumps `tasks.version` (`1 → 2`) **without** bumping `reminder_semantic_generation`, avoiding unnecessary over-invalidation and never re-arming consumed claims.
     - **Positive fresh control:** Fresh pre-trigger observation at `gen = 3` supersedes obsolete evidence strictly before `trigger_at` and commits a valid claim cleanly (after claim-rollback control).
   - **Explicit over-invalidation note:** `recurring_series.reminder_semantic_generation` is intentionally root-scoped (conservative fail-closed granularity: a schedule/reminder mutation on a series requires fresh pre-trigger re-observation across pending slots of that series rather than risking stale continuity; unrelated title/category/priority edits do NOT bump it).
2. **Canonical Bounded Virtual-Occurrence Resolver Under Root Lock:**
   - **Previous gap:** `_lock_and_verify_live_activity_rank5` previously accepted an absent `occurrence_states` row whenever the parent `recurring_series` existed.
   - **Correction:** `_resolve_virtual_occurrence_under_root_lock` (via `_resolve_canonical_provenance`) now resolves occurrences authoritatively under Rank 5 `recurring_series FOR SHARE` without infinite materialization using bounded `(series_id, slot_index)` locators, live `recurrence_segments` slices, O(1) `RecurrenceRule.nominal_date_at` & V01 `rank_select_oracle` exact date lookups, full multi-path `recurrence_segment_sources` traversal (`copy`, `date`, and `explicit_anchor`), canonical `UUIDv5` (`derive_occurrence_identity`), `recurrence_exclusion_ranges` across every visited ancestry coordinate, optional `occurrence_states`, and effective `reminders` (occurrence custom vs segment default).
   - **Verified cases (`test_fr04_two_zone_all_day_race_and_virtual_occurrence_claim` & `test_virtual_occurrence_date_provenance_ambiguity_and_depth_fail_closed`):**
     - Genuine virtual occurrences (including `date`-provenance structural edits and convergent multi-path deduplication to the same canonical birth origin) observe and claim cleanly.
     - Rejects fail-closed: **fabricated/random or current-segment UUID** (`ACTIVITY_NOT_ELIGIBLE`), **direct & ancestor range-excluded virtual slots** (`ACTIVITY_NOT_ELIGIBLE`), **out-of-slice / past-`end_count` slots** (`ACTIVITY_NOT_ELIGIBLE`), **stale reminder time** (`TRIGGER_CONTEXT_STALE`), **disabled/missing segment reminder** (`ACTIVITY_NOT_ELIGIBLE`), **ambiguous multi-origin provenance** (`AMBIGUOUS_PROVENANCE`), **unknown provenance match modes** (`UNSUPPORTED_PROVENANCE`), and **depth-limit exhaustion** (`PROVENANCE_DEPTH_EXCEEDED`).

---

## 2. Gate-by-Gate Verification & Proposed Sign-Off Matrix (`G1–G4`)

### Runtime Verification Environment
- **OS:** Linux
- **Python:** `3.13.18`
- **Django:** `5.2.19` (`config.settings.test`, `apps.get_models() == []`, `get_resolver().url_patterns == []`)
- **psycopg:** `3.3.10`
- **PostgreSQL:** `18.3 (Debian 18.3-1.pgdg13+1)` (`server_version_num = 180003`, disposable `paced_test`, ephemeral `verify_<hex>` schemas, `public` schema = `0` tables)
- **Pytest:** `8.4.2` (`pytest-django 4.11.1`) | **Ruff:** `0.17.7` | **OpenAPI Validator:** PyYAML + `jsonschema` (`Draft202012Validator`, `FormatChecker`)

| Gate | Owner / Reviewer | Audited Revision | Primary Evidence Artifacts | Passed / Failed | Known Limits & Mandatory Implementation Notes | Proposed Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| **G1** — Ambiguity detection, default transitions & preview/commit parity | Backend/AI → Matías | `d8de3d0` + `8ba1634` | `V03` (`test_multi_source_*`, `test_multipath_*`), `V04` (`test_default_transition_oracle.py`), `V08` (`test_preview_parity_oracle.py`), `#111`, `V11`, `V13`, `PF-01` (`test_postgres_preview_lock_recomputation.py`) | All G1 pure + PG 18.3 tests **PASS** (`0` failures) | Production commit handler MUST capture fresh server UTC time under `recurring_series FOR UPDATE` (not caller clock); DRF `409 RECURRENCE_MAPPING_AMBIGUOUS` / `PLAN_STALE` wire tests staged in `DF-02`. | **GO (Approved 2026-12-25)** |
| **G2** — Ancestry composition, clipping, exclusions, snapshots & `PD-01`/`PD-02` | Backend/AI → Matías | `d8de3d0` + `8ba1634` | `V03` (`test_dormant_*`, `test_nested_clipping_*`), `V05` (`test_exclusion_range_oracle.py`), `V06` (`test_scoped_deletion_oracle.py`, `#117`), `V07` (`test_effective_state_oracle.py`), `V13`, `V14`, `#129`, `V18`, `PF-02` (`test_postgres_integrated_persistence.py`) | All G2 pure + PG 18.3 tests **PASS** (`0` failures); `PD-01 = Option A` & `PD-02 = Option A` approved 2026-12-25 | Production services must enforce `is_stopped` (`409 SERIES_STOPPED`) and hard-delete category clearing without cascading deletes into tasks (`ON DELETE RESTRICT`). | **GO (Approved 2026-12-25)** |
| **G3** — Identity/order, symbolic unbounded proof & queryable PG persistence | Backend/AI → Matías | `d8de3d0` + `8ba1634` | `V01` (446), `V02` (50), `V09` (7), `V10` (6), `V11` (6), `V13` (4 + depth-50 `EXPLAIN`), `V14` (3 + 10/40/120 `EXPLAIN`), `#129` (4, `O(1)` batch query count), `PF-02` (unified ISO `1..7` / `end_type` / `#129` schema) | All G3 pure + PG 18.3 tests **PASS** (`0` failures) | Symbolic proofs fail closed (`UNSUPPORTED`) past year `9999` or residue cap. Depth-50 recursive query measured `31.04 ms` / `10,443` shared hits: keep `max_depth = 128` fail-closed bound and run stress-tier 500+/10k+ benchmarks & compaction thresholds in `DF-02`. | **GO (Approved 2026-12-25)** |
| **G4** — PG/Django transactions, concurrency, security & FR04 reminder persistence | Backend/AI → Matías | `d8de3d0` + `8ba1634` | `V12`, `V15`, `V16`, `V17`, `V18`, `V19`/`#141`, `V20`, `V21`, `V22`, `PF-01`, `PF-02`, `PF-03` + `#157` authority correction (`test_postgres_reminder_delivery_persistence.py`, 5 tests), `PF-04` | All **58** PG 18.3 + Django 5.2 tests **PASS** (`0` failures, `3/3`–`5/5` stress runs) | Finite lock-contention tests do not claim exhaustive mathematical deadlock freedom. Verification-only stdlib crypto/secrets/PBKDF2 MUST NOT be imported in production (`DF-01`: `argon2-cffi`, `cryptography` AEAD, KMS). FR04 retention proof relies on current IANA tzdata (`>400` zones, `UTC+14..UTC-12` 26h span + 2h analytical margin) and fails closed on invalid IANA zones; production MUST capture fresh server UTC time under root lock. Browser/OS delivery remains staged (`DF-03`). | **GO (Approved 2026-12-25)** |

### Pre-Freeze Follow-Up & Product Decision Disposition
- **`PF-01` (`#149`, merged `5e86dac`):** Closed — lock-time preview recomputation under `recurring_series FOR UPDATE` (`PLAN_STALE`).
- **`PF-02` (`#151`, merged `410ac77`):** Closed — unified 17-table schema, Rank 0 separation + Ranks 1–6 races, `clearsessions`, rollback, 17-table purge, and `PD-01 = A` / `PD-02 = A`.
- **`PF-03` (`#152`, merged `b5bc6a0`) + `#157` correction:** Closed — extended unified schema to 19 tables, FR04 two-zone single-claim race, exhaustive IANA/DST bound + 24h post-last-eligibility retention, `SKIP LOCKED` cleanup, 19-table purge, persisted `reminder_semantic_generation` A→B→A invalidation, and canonical bounded virtual-occurrence resolver.
- **`PF-04` (`#153`, merged `d8de3d0`):** Closed — OpenAPI `0.6.1-candidate` (41 operations), `api-error-catalog.md`, `database-constraints.md`, `final-decision-register.md`, `reminder-api-proposal.md`, and V23 reconciliation aligned and validated.
- **`PD-01 = Option A` & `PD-02 = Option A`:** Explicitly approved by product owner on 2026-12-25 and recorded in [final-decision-register.md](final-decision-register.md).

---

## 3. Reviewed 19-Table Frozen-Schema Candidate (For V24 Freeze Decision)

If Matías approves V24, Phase 06.2+ Django migrations will implement this exact **19-table** candidate schema (see [database-constraints.md](../database/database-constraints.md), [security-data-model.md](../security/security-data-model.md), [reminder-technical-model.md](../reminders/reminder-technical-model.md)):

| Group | Tables (19 Total) | Key Reconciled Contracts |
| --- | --- | --- |
| **Domain (9)** | `users`, `categories`, `tasks`, `recurring_series`, `recurrence_segments`, `recurrence_segment_sources`, `recurrence_exclusion_ranges`, `occurrence_states`, `reminders` | ISO `1..7` sorted distinct weekdays; 3-way `end_type` + `first_occurrence_date`; `#129` canonical `recurrence_segment_sources` (`copy`/`date`/`explicit_anchor` + `target_*` bounds); `recurring_series.(is_stopped, stopped_at)` (`PD-01 = A`); `tasks.reminder_semantic_generation` & `recurring_series.reminder_semantic_generation` (`#157`); schedule-only `occurrence_states` snapshots (`PD-02 = A`, `ON DELETE RESTRICT` category FKs); full dual-XOR + same-owner FK `reminders`. |
| **Security (6)** | `account_security`, `authenticated_sessions`, `recovery_challenges`, `reset_grants`, `recovery_mail_outbox`, `auth_rate_buckets` | Single-tx Rank 1 → native `SessionStore` → Rank 2 issuance (`#141`); 7d idle / 30d absolute expiry; 10m challenge/grant TTL, 60s resend cooldown, 5 attempts; scrubbed terminal outbox ciphertext; Rank 0 separate committed tx returning `429 RATE_LIMIT_EXCEEDED`. |
| **Framework (1)** | `django_session` | Native Django DB session table; `authenticated_sessions.session_key` FK `ON DELETE CASCADE` for clean `clearsessions` interaction; explicit native deletion on logout/revocation/account destruction. |
| **Idempotency (1)** | `idempotency_ledger` | `UNIQUE(user_id, key_digest)`; `Idempotency-Key` strictly `1..128` chars; 24h TTL; `409 IDEMPOTENCY_KEY_REUSED` on fingerprint mismatch; purged on account deletion. |
| **Reminder Technical (2)** | `reminder_observations`, `reminder_delivery_claims` | `reminder_observations` cascades with `authenticated_sessions`; `first_observed_at < trigger_at`, `<= 30s` renewal gap, `<= trigger_at + 60s` expiry; `reminder_delivery_claims` has NO task/occurrence FK (survives delete/complete/logout) and enforces `UNIQUE(owner_id, trigger_digest)` with `24h` retention strictly AFTER last global IANA eligibility (`<= 26h` spread + `60s` grace + `24h`). Both purged atomically on account deletion. |

### Verified Global Lock-Order & TTL Commitments
- **Rank 0 (Separate committed tx):** `auth_rate_buckets` (sorted keys; proven via `pg_locks` NEVER held into Ranks 1–6).
- **Ranks 1 → 6 (Single atomic mutation tx):** `1: account_security` → `2: authenticated_sessions` + `django_session` → `3: idempotency_ledger` → `4: categories` (sorted UUID ASC) → `5: tasks` / `recurring_series` (sorted kind/UUID ASC) → `6: occurrence_states` / `reminders` / `reminder_observations` / `reminder_delivery_claims`.
- **Production clock requirement:** All production lock-time checks (`PF-01` preview recomputation, session/grant/cursor expiry, `PF-03` observation/claim grace & retention) MUST capture fresh server UTC time under the relevant lock (never trusting client clocks or pre-lock timestamps).

---

## 4. API Contract Candidate Summary

- **Baseline preserved:** [openapi.yaml](../api/openapi.yaml) (`0.6.1-candidate`, OpenAPI `3.1.0`, **37 paths**, **41 unique operations**, `0` `401` responses, all auth errors `403`).
- **Reconciled:** `FR02` completed standalone conversion rejected with `400 VALIDATION_ERROR`; `PD-01` (`409 SERIES_STOPPED`); `PD-02` Uncategorized category deletion; concrete examples for `VALIDATION_ERROR`, `VERSION_CONFLICT`, `PLAN_STALE`, `CURSOR_STALE`, `IDEMPOTENCY_KEY_REUSED`, `SERIES_STOPPED`, `RECURRENCE_MAPPING_AMBIGUOUS`, and `RATE_LIMIT_EXCEEDED`; single authoritative signed `next_cursor` (15-min TTL) vs read-only `ActivitiesPage.snapshot`.
- **Reminder HTTP routes recommendation:** Freeze `reminder_observations` and `reminder_delivery_claims` storage tables in V24, while keeping the 3 candidate HTTP routes (`GET /reminder-delivery/upcoming/`, `POST /reminder-delivery/observe/`, `POST /reminder-delivery/claim/`) staged outside the 41-operation OpenAPI baseline for Phase 06.5 integration (see [reminder-api-proposal.md](../reminders/reminder-api-proposal.md)).

---

## 5. Staged Later-Phase Deferrals (Require Explicit V24 Approval)

The following items are **NOT** pre-freeze blockers, are **NOT** assumed approved, and require explicit reviewer approval during V24 sign-off:

| ID | Target Phase | Mandatory Later-Phase Verification Scope |
| --- | --- | --- |
| **`DF-01`** | Phase 06.2 (Auth & Security) | Install & benchmark `argon2-cffi` (`Argon2PasswordHasher`), install vetted AEAD (`cryptography`), wire external secret/KMS key rotation, replace all verification-only HMAC fixtures, and execute full DRF `enforce_csrf_checks=True`, hostile `Origin`/`Referer`, registration timing, and `SA-01`–`SA-07`/`SA-13`/`SA-15` tests. |
| **`DF-02`** | Phase 06.3–06.4 (Tasks, Recurrence & Workspaces) | Implement production Django models/migrations/DRF views; enforce fresh server UTC clock under root lock; execute DRF `FR02`/`FR03` contract tests, stress-tier PostgreSQL benchmarks (500+ series, 10k+ completed `occurrence_states`, combined Timeline+provenance `EXPLAIN`, `pg_trgm` evaluation), and ancestry depth-compaction triggers. |
| **`DF-03`** | Phase 06.5 (Frontend & Reminder Delivery) | Finalize 3 reminder delivery HTTP routes in OpenAPI v1.1; execute Vitest/RTL + Playwright E2E tests for client auth-generation abort/cache isolation (`SA-35`, `SA-36`, `SA-41`, `SA-43`), cross-tab `BroadcastChannel`, Notification API / live-document continuity (`RT01–RT44`, `FT01–FT40`), and UX/vector asset sign-off (`#3`). |
| **`DF-04`** | Phase 05.10 / Pre-Deploy Ops | Validate reverse-proxy `Host`/`Origin`/cookie flags/`Cache-Control: no-store` (`SA-16`–`SA-18`), real email provider (`Resend`) outbox worker & `SKIP LOCKED` cleanup scheduler, backup restore post-deletion reconciliation (`SA-44`), and operational runbooks (`OP01–OP40`). |

---

## 6. Reproducible Verification Commands & Actual Results (`#157`)

```bash
# 1. Ruff lint & formatting (from backend/)
.venv/bin/ruff check . && .venv/bin/ruff format --check .

# 2. Django sanity check (from backend/)
DJANGO_SETTINGS_MODULE=config.settings.test PACED_DB_NAME=paced_test \
  PACED_DB_HOST=127.0.0.1 PACED_DB_PORT=55432 PACED_DB_USER=paced_local \
  PACED_DB_PASSWORD=paced-local-only PACED_SECRET_KEY=test-only-key \
  .venv/bin/python manage.py check

# 3. Full verification suite on real PostgreSQL 18.3 (from backend/)
DJANGO_SETTINGS_MODULE=config.settings.test PACED_DB_NAME=paced_test \
  PACED_DB_HOST=127.0.0.1 PACED_DB_PORT=55432 PACED_DB_USER=paced_local \
  PACED_DB_PASSWORD=paced-local-only PACED_SECRET_KEY=test-only-key \
  .venv/bin/python -m pytest -q

# 4. Targeted reminder authority & virtual-occurrence stress runs (3x, from backend/)
for i in 1 2 3; do
  DJANGO_SETTINGS_MODULE=config.settings.test PACED_DB_NAME=paced_test \
    PACED_DB_HOST=127.0.0.1 PACED_DB_PORT=55432 PACED_DB_USER=paced_local \
    PACED_DB_PASSWORD=paced-local-only PACED_SECRET_KEY=test-only-key \
    .venv/bin/python -m pytest -q \
      tests/verification/test_postgres_integrated_persistence.py \
      tests/verification/test_postgres_reminder_delivery_persistence.py || exit 1
done
```

- **Ruff (`backend/`):** `All checks passed!`, `86 files already formatted`
- **Django check:** `System check identified no issues (0 silenced).` (`apps.get_models() == []`, `public` schema = `0` tables)
- **Targeted `#157` stress loop (`PF-02` + `PF-03`):** `3/3` consecutive runs passed (`9 passed` each)
- **Full PostgreSQL 18.3 suite:** **`742 passed`** (`8` foundation + `676` pure Python + `58` real PostgreSQL 18.3 / Django 5.2 tests)
- **OpenAPI 3.1.0 + JSON Schema Draft 2020-12 + Links:** `37` paths, `41` unique operations, `0` broken `$ref`s, `8` error example codes validated, `29/29` `api-example-fixtures.json` cases passed, relative Markdown links verified.

---

## 7. Independent Reviewer Sign-Off (Approved 2026-12-25)

These approvals cover the verified architecture and candidate persistence model, **not** production readiness. Merge and Phase 06.2 authorization are subject to green GitHub Actions CI (PostgreSQL 18.3 + frontend) on this PR.

- [x] **Correction `#157` verified (`8ba1634`):** Server-authoritative persisted `reminder_semantic_generation` A→B→A invalidation and canonical bounded virtual-occurrence resolver (`copy`/`date`/`explicit_anchor`, ambiguity detection, convergent deduplication, cycle detection, and fail-closed depth exhaustion) reviewed and accepted. Independent reviewer ran 676 pure Python tests and Ruff checks locally (passed); 742-test PostgreSQL 18.3 suite verified in CI.
- [x] **Gate G1 verdict:** `[x] GO` / `[ ] NO-GO` — Recurrence validation and preview parity
- [x] **Gate G2 verdict:** `[x] GO` / `[ ] NO-GO` — Ancestry, exclusions and recurrence semantics
- [x] **Gate G3 verdict:** `[x] GO` / `[ ] NO-GO` — Identity, symbolic algorithms and persistence
- [x] **Gate G4 verdict:** `[x] GO` / `[ ] NO-GO` — Transactions, concurrency and security
- [x] **Schema freeze authorization:** 19-table PostgreSQL candidate schema freeze **APPROVED pending green CI**; authorizes advancing to Phase 06.2 authentication and security implementation and closing `#157`, `#4`, and `#5` (`#3` remains open for UX/feature acceptance).
- [x] **Staged deferrals confirmation:** Explicitly **APPROVED** `DF-01`, `DF-02`, `DF-03`, and `DF-04` (including staging the 3 reminder HTTP routes for Phase 06.5).
- **Product-Owner & Independent Reviewer Sign-Off:** Matías Zapata Rojas — **2026-12-25** (`8ba1634`, 28/28 assignments completed)
