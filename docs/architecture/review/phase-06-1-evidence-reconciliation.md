# Phase 06.1 — Verification Evidence Reconciliation & Pre-Freeze Candidate (V23)

- **Issue:** [#147](https://github.com/matias910/Paced/issues/147) (V23)
- **Scope:** Auditable consolidation of Phase 06.1 verification evidence (`V01–V22`, merged corrections `#111`, `#117`, `#129`, `#141`, and pre-freeze follow-ups `PF-01` `#149`, `PF-02` `#151`, `PF-03` `#152`, `PF-04` `#153`) against Phase 05 approved architecture and `G1–G4` exit criteria.
- **Audited baseline revision:** `c13929a` (`main`, post-PR [#146](https://github.com/matias910/Paced/pull/146)); updated with `PF-01` (`5e86dac`), `PF-02` (`410ac77`), `PF-03` (`b5bc6a0`), `PF-04` (`d8de3d0`), and final V24 reminder-authority correction ([#157](https://github.com/matias910/Paced/issues/157), branch `test/157-final-verification-gate`). See [phase-06-1-v24-gate-review.md](phase-06-1-v24-gate-review.md) for the formal V24 gate sign-off package.
- **Date:** 2026-12-25
- **Owner:** Matías Zapata Rojas (reconciliation authored with AI assistance; independent review required in V24)
- **Gate disposition:** **G1, G2, G3, and G4 REMAIN OPEN.** This document is **NOT** a gate approval, **NOT** a schema freeze, and **NOT** authorization to create production Django models, migrations, endpoints, or live infrastructure. Separate independent V24 gate review is required to approve gates, confirm staged later-phase deferrals (`DF-01`–`DF-04`), and authorize schema freeze.

---

## 1. Audited Test Environment & Reproducible Commands

### Verified Runtime Environment (`c13929a`)
- **OS:** Linux
- **Python:** `3.13.18`
- **Django:** `5.2.19` (`config.settings.test`, `apps.get_models() == []`, `get_resolver().url_patterns == []`)
- **psycopg:** `3.3.10`
- **PostgreSQL:** `18.3 (Debian 18.3-1.pgdg13+1)` (`server_version_num = 180003`, disposable `paced_test` DB, ephemeral `verify_<16-hex>` schemas, `public` schema verified at `0` tables)
- **Pytest:** `8.4.2` (`pytest-django 4.11.1`)
- **Ruff:** `0.17.7`
- **OpenAPI Parser:** `PyYAML` on `docs/architecture/api/openapi.yaml` (`3.1.0`, 37 paths, 41 operations)

### Reproducible Verification Commands
```bash
# 1. Code quality & formatting (from backend/)
.venv/bin/ruff check .
.venv/bin/ruff format --check .

# 2. Django configuration sanity check (from backend/)
DJANGO_SETTINGS_MODULE=config.settings.test \
  PACED_DB_NAME=paced_test PACED_DB_HOST=127.0.0.1 PACED_DB_PORT=55432 \
  PACED_DB_USER=paced_local PACED_DB_PASSWORD=paced-local-only \
  PACED_SECRET_KEY=test-only-key \
  .venv/bin/python manage.py check

# 3. Full suite against real PostgreSQL 18.3 (from backend/)
DJANGO_SETTINGS_MODULE=config.settings.test \
  PACED_DB_NAME=paced_test PACED_DB_HOST=127.0.0.1 PACED_DB_PORT=55432 \
  PACED_DB_USER=paced_local PACED_DB_PASSWORD=paced-local-only \
  PACED_SECRET_KEY=test-only-key \
  .venv/bin/python -m pytest -q

# 4. Isolated pure Python verification subset (no DB required)
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD" .venv/bin/python -m pytest \
  -c /dev/null -p no:django -p no:cacheprovider \
  --ignore=tests/verification/test_postgres_verification_harness.py \
  --ignore=tests/verification/test_postgres_provenance_queries.py \
  --ignore=tests/verification/test_postgres_effective_workspace_queries.py \
  --ignore=tests/verification/test_postgres_workspace_provenance_integration.py \
  --ignore=tests/verification/test_postgres_version_lock_rollback.py \
  --ignore=tests/verification/test_postgres_preview_lock_recomputation.py \
  --ignore=tests/verification/test_postgres_idempotency.py \
  --ignore=tests/verification/test_postgres_cursor_consistency.py \
  --ignore=tests/verification/test_postgres_category_races.py \
  --ignore=tests/verification/test_django_session_fences.py \
  --ignore=tests/verification/test_postgres_account_revocation_races.py \
  --ignore=tests/verification/test_postgres_recovery_consumption.py \
  --ignore=tests/verification/test_postgres_auth_rate_buckets.py \
  --ignore=tests/verification/test_postgres_integrated_persistence.py \
  --ignore=tests/verification/test_postgres_reminder_delivery_persistence.py \
  tests/verification/ -q

# 5. Targeted PF-01 (#149), PF-02 (#151) & PF-03 (#152) suites (from backend/)
DJANGO_SETTINGS_MODULE=config.settings.test \
  PACED_DB_NAME=paced_test PACED_DB_HOST=127.0.0.1 PACED_DB_PORT=55432 \
  PACED_DB_USER=paced_local PACED_DB_PASSWORD=paced-local-only \
  PACED_SECRET_KEY=test-only-key \
  .venv/bin/python -m pytest -v \
    tests/verification/test_postgres_preview_lock_recomputation.py \
    tests/verification/test_postgres_integrated_persistence.py \
    tests/verification/test_postgres_reminder_delivery_persistence.py
```

### Exact Test Inventory (Baseline `c13929a` + `PF-01` + `PF-02` + `PF-03`)
| Category | Test Files | Tests Collected | Result (`410ac77` + `PF-03`) | Evidence Class |
| --- | ---: | ---: | --- | --- |
| Foundation & safety guards (`tests/test_foundation.py`) | 1 | 8 | 8 passed | Django settings + disposable PG `public` schema = 0 tables |
| Pure Python recurrence/symbolic oracles (`V01–V11`) | 22 | 676 | 676 passed | Deterministic & differential pure Python (no DB) |
| Disposable PostgreSQL 18.3 + Django 5.2 tests (`V12–V22`, `#129`, `#141`, `PF-01`–`PF-03`, `#157`) | 15 | 58 | 58 passed | Real PostgreSQL 18.3 multi-connection + real Django `SessionStore`/`SessionMiddleware`/`CsrfViewMiddleware` |
| **Total** | **38** | **742** | **742 passed** | Local PostgreSQL 18.3 verified (`d8de3d0` = 741 passed in local PG + GitHub Actions CI) |

---

## 2. Complete V01–V22 Assignment & Correction Inventory

| Assignment | Commit | Primary Verification Artifacts | Tests | Evidence Class | Status |
| --- | --- | --- | ---: | --- | --- |
| V01 — Finite calendar & rank/select oracles | `1088ddf`..`b75b145` | `test_calendar_oracle.py` (100), `test_rank_select_oracle.py` (158), `test_monthly_rank_select_oracle.py` (88), `test_yearly_rank_select_oracle.py` (88), `test_identity_oracle.py` (12) | 446 | Pure Python | PASS (isolated finite/rank oracle) |
| V02 — Segment splits & copy lineage | `5aea775`, `3bf8f95` | `test_segment_oracle.py` (36), `test_segment_lineage_oracle.py` (14) | 50 | Pure Python | PASS |
| V03 — Structural mapping, anchors, multi-source & dormant clipping | `7a1c760`..`bd14e59` | `test_structural_mapping_oracle.py` (22), `test_multi_source_mapping_oracle.py` (8), `test_multi_source_anchor_mapping_oracle.py` (9), `test_dormant_ancestry_oracle.py` (11), `test_dormant_clipping_oracle.py` (13), `test_child_restoration_oracle.py` (9), `test_nested_clipping_oracle.py` (8), `test_multipath_restoration_oracle.py` (10) | 90 | Pure Python | PASS |
| V04 — Default transitions & logical edit scopes | `bd73875` | `test_default_transition_oracle.py` | 23 | Pure Python | PASS |
| V05 — Sparse recurrence exclusion ranges | `fa6fb6f` | `test_exclusion_range_oracle.py` | 11 | Pure Python | PASS |
| V06 — Scoped deletion, stop repeating & extension | `11f5d1c` | `test_scoped_deletion_oracle.py` | 12 | Pure Python | PASS with open policy `PD-01` (`G2-STOP-EXTENSION`) |
| V07 — Effective state & completion snapshots | `476bd60` | `test_effective_state_oracle.py` | 9 | Pure Python | PASS |
| V08 — Preview & mutation parity | `2bc58eb` | `test_preview_parity_oracle.py` | 16 | Pure Python | PASS (PG lock-time recomputation closed in `PF-01` `#149`) |
| Fix `#111` — Structural provenance persistence | `bdab76b` | `scoped_deletion_oracle.py`, `preview_parity_oracle.py` + regression tests | (in V06/V08) | Pure Python | PASS |
| V09 — Symbolic daily/weekly intersection | `3d34a44` | `test_symbolic_daily_weekly_intersection.py` | 7 | Pure Python (modular/GCD/CRT) | PASS |
| V10 — Symbolic monthly/yearly intersection | `7a7ecd3` | `test_symbolic_monthly_yearly_intersection.py` | 6 | Pure Python (400-yr Gregorian cycle) | PASS |
| Fix `#117` — Dormant exclusion provenance | `cbb1ec6` | `scoped_deletion_oracle.py` + regression test | (in V06) | Pure Python | PASS |
| V11 — Symbolic survivor mapping proof | `6e9ba0a` | `test_symbolic_survivor_oracle.py` | 6 | Pure Python | PASS (bounded by fail-closed horizon `9999-12-31` / residue cap) |
| V12 — PostgreSQL verification harness | `1b6aeec` | `test_postgres_verification_harness.py` | 5 | Real PostgreSQL 18.3 | PASS (`#141` fixed `pg_stat_activity` snapshot refresh) |
| V13 — PostgreSQL provenance & exclusion queries | `37e1d71` | `test_postgres_provenance_queries.py` | 4 | Real PostgreSQL 18.3 | PASS (upgraded in `#129` for shifted explicit anchors & batching) |
| V14 — PostgreSQL effective workspace queries | `62efd84` | `test_postgres_effective_workspace_queries.py` | 3 | Real PostgreSQL 18.3 | PASS (integrated with provenance in `#129`) |
| Fix `#129` — Canonical provenance in workspace queries | `07e1ce5` | `test_postgres_workspace_provenance_integration.py` | 4 | Real PostgreSQL 18.3 | PASS (O(1) batch query count proven; shifted anchors & ancestor exclusions verified) |
| V15 — PostgreSQL versions, locking & rollback | `1729932` | `test_postgres_version_lock_rollback.py` | 6 | Real PostgreSQL 18.3 | PASS for version/lock/rollback (lock-time preview recomputation closed in `PF-01` `#149`) |
| V16 — PostgreSQL idempotency & replay | `e251009` | `test_postgres_idempotency.py` | 4 | Real PostgreSQL 18.3 | PASS (isolated prototype; key max length 255 vs OpenAPI 128 in `PF-02`) |
| V17 — Read consistency & cursor invalidation | `2037493` | `test_postgres_cursor_consistency.py` | 3 | Real PostgreSQL 18.3 | PASS (`REPEATABLE READ READ ONLY` + signed cursor validation) |
| V18 — Category lifecycle & concurrent mutations | `b823153` | `test_postgres_category_races.py` | 3 | Real PostgreSQL 18.3 | PASS (see `PD-02` for completed category snapshot decision) |
| V19 — Django sessions & account security | `19f7bca` | `test_django_session_fences.py` | 4 | Real Django 5.2 + PG 18.3 | Remediated by `#141` |
| Fix `#141` — Atomic native session issuance & revocation | `77d8868` | `test_django_session_fences.py` (+2 tests), `harness.py` | +2 (6 total) | Real Django 5.2 + PG 18.3 | PASS |
| V20 — Account destruction & password revocation | `97fbc7b` | `test_postgres_account_revocation_races.py` | 3 | Real PostgreSQL 18.3 + Django hashers | PASS (isolated 17-table prototype; reminder tables not yet included → `PF-02`/`PF-03`) |
| V21 — Password recovery & encrypted outbox | `2c17a11` | `test_postgres_recovery_consumption.py` | 3 | Real PostgreSQL 18.3 | PASS (stdlib AEAD verification fixture only — production crypto required) |
| V22 — Atomic authentication rate limiting | `c13929a` | `test_postgres_auth_rate_buckets.py` | 3 | Real PostgreSQL 18.3 + Django CSRF | PASS (10-connection barrier race; code naming `RATE_LIMIT_EXCEEDED` in `PF-02`) |
| `PF-01` (`#149`) — Lock-time preview recomputation under root lock | `5e86dac` | `test_postgres_preview_lock_recomputation.py`, `preview_lock_recomputation.py` | 2 | Real PostgreSQL 18.3 + V08 oracle | PASS (merged PR `#150`, pending V24; T1→T2 future→active & future→overdue drift rejects `PLAN_STALE` under `FOR UPDATE` with same version, 0 writes/effects) |
| `PF-02` (`#151`) — Unified 17-table candidate schema, Rank 0–6 lock order & `PD-01`/`PD-02` | `410ac77` | `test_postgres_integrated_persistence.py`, `integrated_persistence.py` | 4 | Real PostgreSQL 18.3 + Django 5.2 `SessionStore` | PASS (merged PR `#154`, pending V24; single 17-table schema with ISO 1..7 weekdays, 3-way `end_type`, dual-XOR `reminders`, `1..128` idempotency key, `RATE_LIMIT_EXCEEDED`, Rank 0 separation, `PD-01=A`/`PD-02=A`, `clearsessions`, and 17-table destruction) |
| `PF-03` (`#152`) — Reminder observations, FR04 account-wide claims & bounded IANA/DST retention | `b5bc6a0` | `test_postgres_reminder_delivery_persistence.py`, `reminder_delivery_persistence.py` | 4 | Real PostgreSQL 18.3 + Django 5.2 + exhaustive IANA tzdata | PASS (merged PR `#155`, pending V24; extends PF-02 unified schema to 19 tables; 2-zone FR04 unique claim race, virtual occurrence claim, A->B->A semantic gen, 26h UTC+14..UTC-12 + DST gap/fold bound + 24h post-last-eligibility retention, `SKIP LOCKED` cleanup vs renewal, claim vs domain mutation/revocation, and 19-table account purge; browser/OS delivery remains staged in `DF-03`) |
| `PF-04` (`#153`) — Pre-freeze persistence, OpenAPI & contract reconciliation | `d8de3d0` | `openapi.yaml`, `api-error-catalog.md`, `database-constraints.md`, `final-decision-register.md`, `reminder-api-proposal.md`, `phase-06-1-evidence-reconciliation.md` | — | OpenAPI 3.1.0 + JSON Schema Draft 2020-12 fixture validation + link audit | PASS (merged PR `#156`, pending V24; all 41 operations, error examples, FR02/PD-01/PD-02, canonical `#129` schema, `next_cursor` vs `snapshot`, and reminder route staging reconciled) |
| `V24` (`#157`) — Reminder authority correction & final G1–G4 sign-off package | `test/157-final-verification-gate` | `integrated_persistence.py`, `reminder_delivery_persistence.py`, `test_postgres_reminder_delivery_persistence.py` (+1 regression test), `phase-06-1-v24-gate-review.md` | +1 (5 in PF-03) | Real PostgreSQL 18.3 + V01/V02 oracles | PASS (pending independent review; removed caller-supplied generation, added persisted `reminder_semantic_generation` on `tasks`/`recurring_series` with real DB A→B→A invalidation + rollback/unrelated-edit/fresh-claim controls, added full canonical `copy`/`date`/`explicit_anchor` multi-path provenance resolver rejecting ambiguity, depth exhaustion, fabricated, excluded, out-of-slice, stale, and disabled slots, and prepared V24 sign-off doc) |

---

## 3. Gate-by-Gate Evidence Matrix (`G1–G4`)

All four gates remain **OPEN** pending V24 review and resolution of mandatory pre-freeze items (`PF-01`–`PF-04`, `PD-01`–`PD-02`).

### Gate G1 — Ambiguity Detection, Default Transitions & Preview/Commit Parity
| Exit Criterion | Evidence Artifacts (`c13929a`) | Evidence Class | Status | Known Limitations / Gaps |
| --- | --- | --- | --- | --- |
| FR01 UX/policy approved | `docs/architecture/review/final-decision-register.md` (`FR01` Option C approved 2026-12-18) | Approved policy | PASS | Policy approved; production DRF error surface (`409 RECURRENCE_MAPPING_AMBIGUOUS`) still candidate. |
| Same-date/source-slice collisions & explicit anchor collisions detected fail-closed | `test_multi_source_mapping_oracle.py` (8), `test_multi_source_anchor_mapping_oracle.py` (9), `test_multipath_restoration_oracle.py` (10), `test_symbolic_survivor_oracle.py` (6), `test_postgres_provenance_queries.py` (`test_pg_rejects_ambiguous_multi_origin_provenance`), `test_postgres_workspace_provenance_integration.py` | Pure Python + Real PG 18.3 | PASS | SQL ambiguity detection covers stored segment source graphs; symbolic guard runs in Python prior to write. |
| Survivor-order conflicts & differing segment defaults | `test_default_transition_oracle.py` (23), `test_symbolic_survivor_oracle.py` (6), `#111` provenance persistence fix | Pure Python | PASS | Requires integration into real production mutation service during Phase 06.4. |
| Stale preview rejection, unchanged-state rollback & preview/commit parity | `test_preview_parity_oracle.py` (16), `test_postgres_preview_lock_recomputation.py` (2, `PF-01` `#149`) | Pure Python + Real PG 18.3 | **PASS (`PF-01`, pending V24)** | Lock-time time-dependent preview recomputation (future → active and future → overdue while root version stays unchanged) verified under real PostgreSQL `recurring_series FOR UPDATE` contention with `PLAN_STALE` rejection, 0 writes/effects, control commit, and pre-commit rollback. Gate G1 remains OPEN pending V24 review. |

### Gate G2 — Ancestry Composition, Clipping, Exclusions & Stop vs Delete Semantics
| Exit Criterion | Evidence Artifacts (`c13929a`) | Evidence Class | Status | Known Limitations / Gaps |
| --- | --- | --- | --- | --- |
| Composed source/ancestry ranges, nested split boundaries & clipping | `test_dormant_ancestry_oracle.py` (11), `test_dormant_clipping_oracle.py` (13), `test_child_restoration_oracle.py` (9), `test_nested_clipping_oracle.py` (8), `test_postgres_provenance_queries.py` (4) | Pure Python + Real PG 18.3 | PASS | Proven against finite reference oracles in both Python and PostgreSQL `WITH RECURSIVE`. |
| Moved overrides, completed snapshots & reopen override preservation | `test_effective_state_oracle.py` (9), `test_postgres_effective_workspace_queries.py` (3), `test_postgres_workspace_provenance_integration.py` (4) | Pure Python + Real PG 18.3 | PASS | Shifted explicit anchors + historical snapshots + overrides verified end-to-end in PostgreSQL (`#129`). |
| Indefinite extension after permanent deletion (no resurrected deletions, no infinite tombstones) | `test_exclusion_range_oracle.py` (11), `test_scoped_deletion_oracle.py` (12, incl. `#117` dormant exclusion fix), `test_postgres_provenance_queries.py`, `test_postgres_workspace_provenance_integration.py` | Pure Python + Real PG 18.3 | PASS | Compact half-open `[start_index, end_index_exclusive)` ranges verified with zero per-slot tombstones. |
| Stop-repeating versus permanent scoped deletion | `test_scoped_deletion_oracle.py`, `test_postgres_integrated_persistence.py` (`PD-01 = Option A` approved 2026-12-25) | Pure Python + Real PG 18.3 | **PASS (`PD-01 = A`, pending V24)** | Product owner approved Option A on 2026-12-25 (stopped series cannot resume/extend; create a new series instead). Enforced in unified schema (`is_stopped`/`stopped_at`, `SERIES_STOPPED`). Gate G2 remains OPEN pending V24. |

### Gate G3 — Identity/Order, Symbolic Unbounded Proof & Queryable PostgreSQL Persistence
| Exit Criterion | Evidence Artifacts (`c13929a`) | Evidence Class | Status | Known Limitations / Gaps |
| --- | --- | --- | --- | --- |
| Stable UUIDv5 identity & original-slot order specification | `test_identity_oracle.py` (12), `test_segment_oracle.py` (36), `test_segment_lineage_oracle.py` (14), `test_postgres_workspace_provenance_integration.py` | Pure Python + Real PG 18.3 | PASS | Verified independent UUIDv5 derivation across splits, moves, structural edits, and shifted anchors. |
| Bounded symbolic rule-intersection & survivor mapping proof for supported combinations | `test_symbolic_daily_weekly_intersection.py` (7), `test_symbolic_monthly_yearly_intersection.py` (6), `test_symbolic_survivor_oracle.py` (6) | Pure Python | PASS | Complexity `O(S^2 * C)`, `O(1)` in recurrence horizon (`C <= 49` daily/weekly CRT, `C <= 4,800` 400-year Gregorian cycle). Fails closed (`UNSUPPORTED`) beyond `9999-12-31` or residue cap. |
| Disposable PostgreSQL effective-overlap, ancestor & moved-in queries with zero infinite materialization | `test_postgres_provenance_queries.py` (4), `test_postgres_effective_workspace_queries.py` (3), `test_postgres_workspace_provenance_integration.py` (4) | Real PG 18.3 | PASS | `O(1)` query count (`<= 6` Timeline, `<= 5` Tasks/Counters) proven across 5 vs 40 multi-hop series. |
| Long multi-segment histories, compaction/depth analysis & measured query plans | `test_postgres_provenance_queries.py` (50-deep + 30-wide `EXPLAIN`), `test_postgres_effective_workspace_queries.py` (10/40/120 series `EXPLAIN`), `test_postgres_integrated_persistence.py` (`PF-02` unified ISO 1..7 / `end_type` / `#129` schema) | Real PG 18.3 | **PASS (deferred stress in `DF-02`)** | Real plans measured (Section 6); unified schema constraints verified in `PF-02`. Stress-tier (500+ series, 10k+ states) and compaction trigger deferred to Phase 06.4 (`DF-02`, requires V24 sign-off). |

### Gate G4 — Disposable PostgreSQL/Django Transaction, Concurrency & Security Protocols
| Exit Criterion | Evidence Artifacts (`c13929a`) | Evidence Class | Status | Known Limitations / Gaps |
| --- | --- | --- | --- | --- |
| Conflicting optimistic versions, independent aggregates, deterministic lock order & atomic rollback | `test_postgres_version_lock_rollback.py` (6), `test_postgres_preview_lock_recomputation.py` (2, `PF-01` `#149`) | Real PG 18.3 | **PASS (`PF-01`, pending V24)** | Version `5 -> 6` race, lock ordering, rollback, post-commit effects, and lock-time time-dependent preview recomputation (`PLAN_STALE` under `recurring_series FOR UPDATE`) verified. Gate G4 remains OPEN pending `PF-02`, `PF-03`, `PD-02`, and V24 review. |
| Duplicate/retried idempotent requests, payload mismatch, concurrency, expiry & hygiene | `test_postgres_idempotency.py` (4) | Real PG 18.3 | PASS (prototype) | Key max length (`255` vs OpenAPI `128`) and integrated Rank 1→3→5 lock order tracked in `PF-02`. |
| Coherent reads (`REPEATABLE READ`) & signed cursor invalidation | `test_postgres_cursor_consistency.py` (3) | Real PG 18.3 | PASS | Tested on `workspace_queries.py` schema; `snapshot` vs `cursor` wire reconciliation in `PF-04`. |
| Category deletion vs assignment, recurrence edits & detachment races | `test_postgres_category_races.py` (3) | Real PG 18.3 | PASS (with `PD-02`) | Category-before-aggregate lock order & inherited/explicit-null verified; confirm completed category snapshot policy (`PD-02`). |
| Native Django sessions, rotation, scoped logout, expiry, delayed middleware & atomic issuance/revocation | `test_django_session_fences.py` (6, incl. `#141`) | Real Django 5.2 + PG 18.3 | PASS | Native `django_session` + `SessionStore` + `SessionMiddleware` verified; proxy/cookie flags/DRF middleware deferred to Phase 06.2/06.5. |
| Account destruction & password revocation races | `test_postgres_account_revocation_races.py` (3), `test_postgres_integrated_persistence.py` (4), `test_postgres_reminder_delivery_persistence.py` (4) | Real PG 18.3 + Django hashers | **PASS (`PF-02`/`PF-03`, pending V24)** | Verified across all 19 unified tables including `reminder_observations`, `reminder_delivery_claims`, and native `django_session` with 0 orphan rows and full rollback on failure. |
| Password recovery codes/grants & encrypted outbox suppression | `test_postgres_recovery_consumption.py` (3) | Real PG 18.3 | PASS (prototype) | Uses verification-only stdlib Encrypt-then-MAC & PBKDF2; production must use vetted AEAD (`cryptography`) & `argon2-cffi`. |
| Atomic PostgreSQL auth rate buckets & CSRF/auth boundaries | `test_postgres_auth_rate_buckets.py` (3) | Real PG 18.3 + Django CSRF | PASS (prototype) | 10-connection barrier race proven; align error code `RATE_LIMIT_EXCEEDED` in `PF-02`. |
| Reminder trigger observations, FR04 account-wide claims, retention bounds & cleanup races | `test_postgres_reminder_delivery_persistence.py` (4, `PF-03` `#152`, extending `PF-02` unified schema to 19 tables) | Real PG 18.3 + exhaustive IANA tzdata | **PASS (`PF-03`, pending V24)** | Verified 2-zone FR04 single-grant race, virtual occurrences, A→B→A semantic gen, 26h UTC+14..UTC-12 + DST gap/fold bound + 24h post-last-eligibility retention, `SKIP LOCKED` cleanup vs renewal, claim vs domain mutation/revocation, and 19-table account purge. Browser UI/Notification API delivery remains staged (`DF-03`). |
| Cross-subsystem integrated schema & Rank 0–6 lock-order composition | `test_postgres_integrated_persistence.py` (`PF-02` `#151`) + `test_postgres_reminder_delivery_persistence.py` (`PF-03` `#152`): 19 unified tables | Real PG 18.3 + Django 5.2 | **PASS (`PF-02`/`PF-03`, pending V24)** | Unified 19-table schema & representative Rank 0–6 compositions verified (finite tests do not claim exhaustive deadlock freedom; Gate G4 remains OPEN pending `PF-04` and V24). |

---

## 4. Scenario Traceability (`REC`, `RA`, `FR`, `SA`)

### 4.1 Approved Recurrence Requirements (`REC-01` – `REC-17`)
| ID | Verification Artifact(s) | Evidence Class | Status | Notes |
| --- | --- | --- | --- | --- |
| `REC-01` | `test_calendar_oracle.py`, `test_monthly_rank_select_oracle.py` | Pure Python | PASS | Jan 31 clamping across Feb 28/29, Mar 31, Apr 30. |
| `REC-02` | `test_calendar_oracle.py`, `test_yearly_rank_select_oracle.py` | Pure Python | PASS | Feb 29 leap & century non-leap/leap restoration. |
| `REC-03` | `test_calendar_oracle.py`, `test_rank_select_oracle.py` | Pure Python | PASS | Weekly partial-week re-anchoring & interval phase. |
| `REC-04` | `test_calendar_oracle.py`, `test_rank_select_oracle.py` | Pure Python | PASS | End date before first actual slot rejected. |
| `REC-05` | `test_exclusion_range_oracle.py`, `test_scoped_deletion_oracle.py` | Pure Python | PASS | Deleted slot consumes finite count; no 6th slot generated. |
| `REC-06` | `test_scoped_deletion_oracle.py`, `test_effective_state_oracle.py` | Pure Python | PASS | Original slot order governs scope boundary, not moved effective date. |
| `REC-07` | `test_default_transition_oracle.py` | Pure Python | PASS | Structural rule + non-first calendar date restricts scope to This & following. |
| `REC-08` | `test_scoped_deletion_oracle.py`, `test_effective_state_oracle.py` | Pure Python | PASS | Removed overdue occurrence detached as pending standalone. |
| `REC-09` | `test_scoped_deletion_oracle.py`, `test_effective_state_oracle.py` | Pure Python | PASS | Removed completed occurrence detached as completed standalone with snapshot. |
| `REC-10` | `test_scoped_deletion_oracle.py` | Pure Python | PASS | Stop repeating detaches later completed, removes later pending (`PD-01` tracks re-extension). |
| `REC-11` | `test_scoped_deletion_oracle.py`, `test_effective_state_oracle.py` | Pure Python | PASS | Move to Inbox detaches unscheduled standalone, suppresses original, clears reminder. |
| `REC-12` | `test_postgres_category_races.py` | Real PG 18.3 | PASS | Segment & explicit category overrides cleared; explicit null preserved atomically. |
| `REC-13` | `test_postgres_effective_workspace_queries.py`, `test_postgres_workspace_provenance_integration.py` | Real PG 18.3 | PASS | Representative collection immediately exposes earliest eligible upcoming slot. |
| `REC-14` | `test_segment_lineage_oracle.py`, `test_monthly_rank_select_oracle.py` | Pure Python | PASS | Monthly 31st split at Feb 28 preserves Mar 31/Apr 30 & original UUIDs. |
| `REC-15` | `test_effective_state_oracle.py`, `test_postgres_effective_workspace_queries.py` | Pure Python + Real PG 18.3 | PASS | DST spring-forward gap & fall-back fold + display timezone conversion verified. |
| `REC-16` | `test_postgres_effective_workspace_queries.py` | Real PG 18.3 | PASS | Effective substring search surfaces customized future occurrence title. |
| `REC-17` | `test_scoped_deletion_oracle.py`, `test_effective_state_oracle.py` | Pure Python | PASS | Currently active pending occurrence detached intact when structurally removed. |

### 4.2 Architecture Regression Suite (`RA-01` – `RA-30`)
| ID | Verification Artifact(s) | Evidence Class | Status | Notes |
| --- | --- | --- | --- | --- |
| `RA-01` | `test_identity_oracle.py`, `test_postgres_workspace_provenance_integration.py` | Pure Python + PG 18.3 | PASS | Deterministic UUIDv5 fixture verified independently. |
| `RA-02` | `test_effective_state_oracle.py`, `test_postgres_effective_workspace_queries.py` | Pure Python + PG 18.3 | PASS | Zero virtual state materialization; floating all-day TZ-independent. |
| `RA-03` | `test_segment_oracle.py`, `test_segment_lineage_oracle.py` | Pure Python | PASS | Finite split slice bounds & copy identity verified. |
| `RA-04` | `test_default_transition_oracle.py` | Pure Python | PASS | Multi-split edit All applies only explicit changed fields. |
| `RA-05` | `test_effective_state_oracle.py`, `test_scoped_deletion_oracle.py` | Pure Python | PASS | Moved effective date does not alter logical slot order. |
| `RA-06` | `test_scoped_deletion_oracle.py`, `test_postgres_workspace_provenance_integration.py` | Pure Python + PG 18.3 | PASS | Daily → MWF survivor UUIDs, snapshots, overrides & exclusions verified. |
| `RA-07` | `test_dormant_clipping_oracle.py`, `test_scoped_deletion_oracle.py` (`#117`), `test_postgres_provenance_queries.py` | Pure Python + PG 18.3 | PASS | Excluded Tuesday never revives on removal + reintroduction. |
| `RA-08` | `test_scoped_deletion_oracle.py` | Pure Python | PASS | Deleting detached standalone task does not restore original slot. |
| `RA-09` | `test_multi_source_anchor_mapping_oracle.py`, `test_postgres_workspace_provenance_integration.py` (`#129`) | Pure Python + PG 18.3 | PASS | Shifted explicit anchor preserves original birth identity in both Python & PostgreSQL. |
| `RA-10` | `test_multi_source_mapping_oracle.py`, `test_symbolic_survivor_oracle.py`, `test_postgres_provenance_queries.py` | Pure Python + PG 18.3 | PASS | Ambiguous multi-origin & anchor collisions fail closed. |
| `RA-11` | `test_default_transition_oracle.py`, `test_preview_parity_oracle.py` (`#111`) | Pure Python | PASS | Conflicting segment defaults rejected rather than flattened. |
| `RA-12` | `test_nested_clipping_oracle.py`, `test_symbolic_survivor_oracle.py`, `test_postgres_provenance_queries.py` | Pure Python + PG 18.3 | PASS | Clipped scope isolation enforced in Python & PostgreSQL. |
| `RA-13` | `test_exclusion_range_oracle.py`, `test_scoped_deletion_oracle.py`, `test_postgres_provenance_queries.py` | Pure Python + PG 18.3 | PASS | Open-ended exclusion ranges prevent resurrection after extension. |
| `RA-14` | `test_effective_state_oracle.py`, `test_postgres_effective_workspace_queries.py` | Pure Python + PG 18.3 | PASS | 08:00 completion snapshot preserved across 10:00 edit & reopen. |
| `RA-15` | `test_effective_state_oracle.py` | Pure Python | PASS | Explicit edit of completed schedule updates snapshot & override together. |
| `RA-16` | `test_effective_state_oracle.py`, `test_postgres_integrated_persistence.py` (`PF-02`) | Pure Python + Real PG 18.3 | PASS | Pure resolver + PostgreSQL `reminders` dual-XOR & same-owner FKs verified. |
| `RA-17` | `test_postgres_effective_workspace_queries.py` | Real PG 18.3 | PASS | Ended-segment occurrence moved far forward surfaces in effective window only. |
| `RA-18` | `test_postgres_effective_workspace_queries.py` | Real PG 18.3 | PASS | Cross-midnight overlaps both days, deduplicated in Week, `due == window_start` excluded. |
| `RA-19` | `test_postgres_effective_workspace_queries.py`, `test_postgres_cursor_consistency.py` | Real PG 18.3 | PASS | Exact workspace counters independent of view/filters/pagination. |
| `RA-20` | `test_postgres_effective_workspace_queries.py`, `test_postgres_cursor_consistency.py` | Real PG 18.3 | PASS | Filter/group/sort before pagination with UUID tie-breaks, 0 dupes/gaps. |
| `RA-21` | `test_postgres_version_lock_rollback.py` | Real PG 18.3 | PASS | Dual-connection version `5 -> 6` race; stale rejected. |
| `RA-22` | `test_postgres_version_lock_rollback.py`, `test_postgres_preview_lock_recomputation.py` (`PF-01`) | Real PG 18.3 | PASS | Full multi-table rollback, post-commit effects, and lock-time time-dependent preview recomputation (`PLAN_STALE`) proven under real `recurring_series FOR UPDATE`. |
| `RA-23` | `test_postgres_idempotency.py` | Real PG 18.3 | PASS | Retried detached task with same idempotency key replays 201 and creates 1 task. |
| `RA-24` | `test_postgres_provenance_queries.py`, `test_postgres_version_lock_rollback.py`, `test_postgres_category_races.py`, `test_postgres_integrated_persistence.py` (`PF-02`) | Real PG 18.3 | PASS | Cross-user composite FKs & `reminders` dual-XOR same-owner FKs verified in unified PG schema. |
| `RA-25` | `test_postgres_category_races.py`, `test_postgres_version_lock_rollback.py` | Real PG 18.3 | PASS | Category deletion vs assignment/edits/detachment lock order verified. |
| `RA-26` | `test_rank_select_oracle.py`, `test_monthly_rank_select_oracle.py`, `test_yearly_rank_select_oracle.py`, `test_symbolic_*` | Pure Python | PASS | Exhaustive + differential comparisons against finite calendar oracle. |
| `RA-27` | `test_symbolic_daily_weekly_intersection.py`, `test_symbolic_monthly_yearly_intersection.py`, `test_symbolic_survivor_oracle.py` | Pure Python | PASS | Proves noncollision/order or fails closed without enumerating infinity. |
| `RA-28` | `test_scoped_deletion_oracle.py` | Pure Python | PASS | Detached independent task survives hard-delete of former lineage. |
| `RA-29` | `test_postgres_cursor_consistency.py` | Real PG 18.3 | PASS | `REPEATABLE READ READ ONLY` snapshot prevents torn reads across concurrent writes. |
| `RA-30` | `test_postgres_account_revocation_races.py`, `test_postgres_integrated_persistence.py`, `test_postgres_reminder_delivery_persistence.py` | Real PG 18.3 | PASS | All 19 unified tables (including reminder observations/claims & native `django_session`) cleared atomically with 0 orphans. |

### 4.3 Final Decisions (`FR01` – `FR05`)
| ID | Decision | Pre-Freeze Verification Status | Follow-Up |
| --- | --- | --- | --- |
| `FR01` | Fail-closed ambiguous recurrence edits | PASS in pure Python + PG provenance + PG lock-time preview recomputation (`PF-01` `#149`) | V24 gate review |
| `FR02` | Reject direct conversion of completed standalone task; require explicit reopen first | **RECONCILED in `openapi.yaml` & `api-error-catalog.md` (`PF-04`)** | Phase 06.4 DRF conversion tests (`DF-02`, pending V24) |
| `FR03` | Authoritative backend search, filter, grouping, sort & completed pagination | PASS in PostgreSQL (`V14`, `V17`) + reconciled in `openapi.yaml` (`PF-04`) | Phase 06.4 DRF tests (`DF-02`, pending V24) |
| `FR04` | First valid account-wide all-day reminder claim across eligible device zones | **PASS in PostgreSQL (`PF-03` `#152`) + route staging recorded (`PF-04`)** | V24 schema freeze decision + Phase 06.5 browser tests (`DF-03`) |
| `FR05` | Bounded transition: verification prototypes only, no models/migrations/freeze | **ENFORCED** (`apps.get_models() == []`, 0 `public` tables, G1–G4 open) | Separate V24 gate decision |

### 4.4 Security Scenarios (`SA-01` – `SA-44`)
| Group | Scenarios | Status | Evidence / Timing |
| --- | --- | --- | --- |
| Pre-freeze G4 PostgreSQL/Django protocol proofs | `SA-08`, `SA-09`, `SA-10`, `SA-11`, `SA-12`, `SA-14`, `SA-19`, `SA-20`, `SA-21`, `SA-22`, `SA-23`, `SA-24`, `SA-25`, `SA-26`, `SA-27`, `SA-28`, `SA-29`, `SA-30`, `SA-31`, `SA-32`, `SA-33` (minus reminder tables), `SA-34`, `SA-37`, `SA-38`, `SA-39`, `SA-40` (prototype scope), `SA-42` | **PASS (verification prototypes)** | Verified in `test_django_session_fences.py`, `test_postgres_account_revocation_races.py`, `test_postgres_recovery_consumption.py`, `test_postgres_auth_rate_buckets.py`, `test_postgres_idempotency.py`, `test_postgres_cursor_consistency.py`, `test_postgres_category_races.py`. Subject to `PF-02`/`PF-03` unified schema composition and production crypto replacement. |
| Partial pre-freeze CSRF/auth boundary checks | `SA-06`, `SA-07`, `SA-15`, `SA-43` (server status/codes) | **PARTIAL (middleware prototype)** | Real Django `CsrfViewMiddleware` + structured `403 CSRF_FAILED` / `AUTHENTICATION_REQUIRED` tested in `test_postgres_auth_rate_buckets.py`; full DRF `enforce_csrf_checks=True` & hostile `Origin`/`Referer` tests **DEFERRED to Phase 06.2**. |
| Deferred to Phase 06.2–06.4 (real DRF auth/user endpoints & Argon2id) | `SA-01`, `SA-02`, `SA-03`, `SA-04` (timing/dummy hash), `SA-05` (CSRF rotation), `SA-13` (404 wire parity across all routes) | **DEFERRED (Phase 06.2)** | Requires real custom User model, `argon2-cffi`, and DRF endpoints after schema freeze. |
| Deferred to Phase 06.4–06.5 (Frontend/Playwright/Proxy/Operations) | `SA-16`, `SA-17`, `SA-18`, `SA-35`, `SA-36`, `SA-41`, `SA-44` | **DEFERRED (Phase 06.5 / Pre-Deploy)** | Same-origin proxy cookie flags, CDN `no-store`, React abort/generation guard & cross-tab invalidation, backup restore post-deletion reconciliation (`OP01–OP40`). |

---

## 5. Candidate Schema, Constraints, Locks, TTLs & OpenAPI Reconciliation

### 5.1 Schema & Constraint Discrepancies — Reconciled (`PF-02` / `PF-03` / `PF-04`)
All discrepancies identified across the 12 isolated `V12–V22` prototypes have been reconciled inside ONE unified 19-table PostgreSQL 18.3 candidate schema (`PF-02` + `PF-03`) and aligned with [database-constraints.md](../database/database-constraints.md) (`PF-04`):

| Area | Reconciled Candidate Contract (`PF-02`–`PF-04`) | Verification Evidence | Status |
| --- | --- | --- | --- |
| Weekly `weekdays` encoding | ISO `1..7` (`1=Mon..7=Sun`), 1D, non-empty, distinct, ascending via immutable SQL check | `test_postgres_integrated_persistence.py` (`PF-02`) | **RECONCILED** |
| Explicit anchor representation | Canonical `recurrence_segment_sources` with `match_mode IN ('copy','date','explicit_anchor')` + `target_start_index`/`target_end_index_exclusive` (`database-constraints.md` updated in `PF-04`) | `#129` + `PF-02` | **RECONCILED** |
| Segment termination columns | 3-way `end_type IN ('never','date','count')`, `first_occurrence_date`, `end_date >= first_occurrence_date`, `end_count BETWEEN 1 AND 999` | `PF-02` | **RECONCILED** |
| Stopped series policy (`PD-01 = A`) | `recurring_series.(is_stopped, stopped_at)` guard; extending/resuming rejected with `409 SERIES_STOPPED` | `PF-02` + `final-decision-register.md` | **RECONCILED** |
| Completed category delete (`PD-02 = A`) | Schedule-only snapshots on `occurrence_states` (no `snapshot_category_id`); category delete clears to `NULL` (Uncategorized), keeps `'category'` mask | `PF-02` + `final-decision-register.md` | **RECONCILED** |
| `reminders` dual-XOR & `reminder_mode` | `num_nonnulls(task_id, segment_id, occurrence_id)=1`, timing XOR, same-owner composite FKs, `reminder_mode IN ('inherit','off','custom')` | `PF-02` | **RECONCILED** |
| `Idempotency-Key` max length | Strictly `1..128` chars matching `openapi.yaml` | `PF-02` | **RECONCILED** |
| Rate-limit error code | `429 RATE_LIMIT_EXCEEDED` matching `api-error-catalog.md` & `openapi.yaml` | `PF-02` + `PF-04` | **RECONCILED** |
| Reminder technical tables | `reminder_observations` + `reminder_delivery_claims` integrated into unified 19-table schema (FR04 26h + 60s + 24h bound, 19-table purge, persisted `reminder_semantic_generation`, and canonical virtual-occurrence resolution; production MUST capture fresh server UTC clock under root lock) | `PF-03` + `#157` | **RECONCILED** |

### 5.2 Global Lock-Order Reconciliation (`backend-transaction-strategy.md` §2)
| Rank | Resource | Lock Mode | Verified Pairwise In | Unverified Composition Gap |
| ---: | --- | --- | --- | --- |
| 0 | `auth_rate_buckets` | `FOR UPDATE` (separate short committed tx, sorted keys) | V22 (`test_postgres_auth_rate_buckets.py`) | Verify separation from Ranks 1–6 in integrated login/recovery flow (`PF-02`). |
| 1 | `account_security` | `FOR SHARE` (normal writes), `FOR UPDATE` (login/revocation/change/reset/delete) | V19/`#141`, V20, V21 | Verify under unified schema with Ranks 2–6 (`PF-02`). |
| 2 | `authenticated_sessions` + `django_session` | `FOR SHARE` (normal writes), `FOR UPDATE` (logout/revocation) | V19/`#141`, V20 | Native `django_session` lock ordering during concurrent `clearsessions` vs logout/mutation (`PF-02`). |
| 3 | `idempotency_ledger` | Unique index reservation (`INSERT ... ON CONFLICT DO NOTHING`) inside mutation tx | V16 (`test_postgres_idempotency.py`) | Verify Rank 1 → Rank 2 → Rank 3 → Rank 4 → Rank 5 composition (`PF-02`). |
| 4 | `categories` | `FOR SHARE` (assign/edit/detach), `FOR UPDATE` (delete), sorted UUID ASC | V15, V18 (`test_postgres_category_races.py`) | Verified cleanly across task assign, segment edit, and detach races. |
| 5 | `recurring_series` / `tasks` | `FOR UPDATE`, sorted UUID ASC | V15, V18, V20, `PF-01` (`#149`) | Lock-time preview recomputation verified in `PF-01`; unified Rank 0–6 composition remains in `PF-02`. |
| 6 | Dependent rows (`occurrence_states`, `reminders`, `reminder_observations`, `reminder_delivery_claims`) | Deterministic child order under Rank 5 root lock | V15, V18, V20, `PF-02`, `PF-03` | `reminder_observations` & `reminder_delivery_claims` lock/claim/`SKIP LOCKED` cleanup order verified in `PF-03`. |

### 5.3 Expiration, Retention & Cleanup Policy Matrix
| Technical Artifact | Candidate TTL / Deadline | Enforcement | Cleanup Strategy | Status |
| --- | --- | --- | --- | --- |
| Authenticated session (idle) | `7 days` (`min(last_activity + 7d, issued + 30d)`) | Server-side fence (`V19`/`#141`) independent of cleanup | `clearsessions` + scheduled metadata purge | Verified |
| Authenticated session (absolute) | `30 days` from `issued_at` | Server-side fence + `django_session.expire_date` (`#141`) | Same as above | Verified |
| Idempotency ledger | `24 hours` (`DEFAULT_IDEMPOTENCY_TTL`) | Fail-closed `IdempotencyKeyExpiredError` after TTL (`V16`) | Batched `FOR UPDATE SKIP LOCKED` purge | Verified (retention length still subject to V24 review) |
| Pagination cursor | `15 minutes` (`DEFAULT_CURSOR_TTL`) + full projection revision | Fail-closed `CursorExpiredError` / `CursorStaleError` (`V17`) | Stateless signed token (no DB storage) | Verified (TTL & `snapshot` field alignment in `PF-04`) |
| Recovery challenge code | `10 minutes` TTL, `60s` resend cooldown, `5` invalid attempts | Server-side row lock (`V21`) | Operational TTL purge | Verified |
| Reset grant | `10 minutes` TTL, single-use, epoch-bound | Server-side Rank 1 fence (`V21`) | Operational TTL purge | Verified |
| Recovery mail outbox | `<= challenge.expires_at` | Suppressed & ciphertext scrubbed on expiry/cancel/send (`V21`) | Terminal row purge | Verified |
| Auth rate buckets | `15m` / `1h` fixed window, bounded temporary `blocked_until` (`<= 15m`) | Rank 0 atomic check; automatic next-window recovery (`V22`) | Batched `SKIP LOCKED` purge | Verified |
| Reminder observations & claims | `60s` grace; `24h` post-last-possible-eligibility retention (`FR04`: up to `26h` global IANA span + `60s` grace + `24h`) | Server-side DB CHECK + exhaustive IANA tzdata bound (`PF-03`) | Batched `SKIP LOCKED` cleanup after `last_possible_eligibility_utc + 24h` | **Verified (`PF-03`)** |

### 5.4 OpenAPI 3.1.0 & Documentation Validation Results (`PF-04`)
Validated `docs/architecture/api/openapi.yaml` (`0.6.1-candidate`) via PyYAML + JSON Schema Draft 2020-12 (`Draft202012Validator`, `FormatChecker`) against all `$ref` targets, error examples, and `docs/architecture/api/api-example-fixtures.json`:
- **Structure & operation count:** PASS (`openapi: 3.1.0`, `37` paths, `41` unique operations preserved, `0` broken `$ref` pointers, all `api-example-fixtures.json` request/response/parameter cases valid). Note: `openapi-spec-validator` is not installed in the local foundation image, so validation ran via PyYAML + `jsonschema` Draft 2020-12 structural/reference/fixture checks.
- **Auth status code consistency (`API07`/`AUTH`):** PASS — `0` operations define `401`; all protected/auth error responses use `403`.
- **Reconciled in `PF-04` (`#153`):**
  1. `POST /tasks/{task_id}/convert-to-series/` now explicitly enforces approved **`FR02`** (`400 VALIDATION_ERROR` on completed standalone task; explicit reopen first; stale `x-review-gate` removed).
  2. `Error400`, `Error409`, and `Error429` now carry concrete schema-validated examples for `VALIDATION_ERROR` (incl. FR02), `VERSION_CONFLICT`, `PLAN_STALE`, `CURSOR_STALE`, `IDEMPOTENCY_KEY_REUSED`, `SERIES_STOPPED` (`PD-01`), `RECURRENCE_MAPPING_AMBIGUOUS` (`FR01`), and `RATE_LIMIT_EXCEEDED`.
  3. `GET /activities/` & `ActivitiesPage` define ONE authoritative continuation/revision token: signed `next_cursor` (`?cursor=...`, 15-min TTL, `409 CURSOR_STALE` on drift/expiry); `snapshot` is explicitly read-only correlation metadata; `category=uncategorized` confirmed.
  4. The 3 proposed reminder routes ([reminder-api-proposal.md](../reminders/reminder-api-proposal.md)) remain explicitly staged outside the 41-operation V1 baseline with a documented V24 recommendation: freeze the 19-table schema (including `reminder_observations` & `reminder_delivery_claims`) in V24 and integrate the 3 HTTP routes in Phase 06.5 once client/wire details are finalized.

---

## 6. Measured PostgreSQL 18.3 Query Plans, Performance & Scaling Limits

All plans below were measured live on `c13929a` against **PostgreSQL 18.3** (`paced_test`, `ANALYZE` executed before measurement):

### 6.1 V13 Provenance & Exclusion Recursive Query (`test_postgres_provenance_queries.py`)
- **Dataset:** 1 series, **50-deep** linear copy chain + **30** wide sibling branches + **31** exclusion ranges (1 anchored at depth 25), querying **30** leaf candidates in 1 query.
- **Measured plan (`EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`):**
  - Planning time: `1.941 ms`
  - Execution time: **`31.040 ms`**
  - Shared buffer hits: **`10,443`** (`0` disk reads)
  - Plan nodes: `Recursive Union`, `WorkTable Scan`, `Index Scan`, `Hash Join`, `Merge Join`, `Nested Loop`, `CTE Scan`, `Aggregate`, `Sort`, `Unique`
- **Engineering observation & limit:** `31.04 ms` and `10,443` shared buffer hits at depth 50 are acceptable for typical edit histories (depth 1–10), **but demonstrate non-trivial work scaling on deeply chained lineages**. Production MUST keep a fail-closed depth bound (`max_depth=128`), evaluate index tuning on `(user_id, series_id, target_segment_id)`, and track ancestry compaction thresholds during Phase 06.4 stress benchmarking.

### 6.2 V14 / `#129` Effective Workspace Queries (`test_postgres_effective_workspace_queries.py` & `test_postgres_workspace_provenance_integration.py`)
| Fixture | `tasks` query | `occurrence_states` query | `recurrence_segments` query | Total Shared Hits / Reads |
| --- | ---: | ---: | ---: | ---: |
| `small_10` (10 series, 10 standalone, 20 states) | `0.026 ms` | `0.034 ms` | `0.018 ms` | `3` hits / `0` reads |
| `medium_40` (40 series, 40 standalone, 80 states) | `0.040 ms` | `0.048 ms` | `0.022 ms` | `4` hits / `0` reads |
| `large_120` (120 series, 120 standalone, 240 states) | `0.040 ms` | `0.083 ms` | `0.034 ms` | `10` hits / `0` reads |

- **N+1 elimination proof (`#129`):** Scaling from **5** to **40** multi-hop series keeps exact PostgreSQL query count strictly constant **`O(1)`** (`<= 6` queries for Timeline, `<= 5` for Tasks & workspace counters).
- **Explicit performance limit:** Stress-tier fixtures (500+ series, 10,000+ completed `occurrence_states`), combined Timeline + batch recursive provenance end-to-end latency, and `pg_trgm` substring search indexing remain unmeasured and are tracked for Phase 06.4 performance benchmarking.

---

## 7. Verification-Only Cryptographic & Prototype Prohibitions

The following verification fixtures in `backend/verification/` are **strictly non-production** and **MUST NOT** be imported or reused by production Django applications:

1. **Hardcoded test HMAC secrets:** `_TEST_KEY_HMAC_SECRET` (`idempotency_replay.py`), `_TEST_CURSOR_HMAC_SECRET` (`cursor_consistency.py`), `_TARGET_HMAC_KEY` (`account_revocation_races.py`, `recovery_outbox.py`), `_CODE_HMAC_KEY` (`recovery_outbox.py`), `_OUTBOX_AEAD_KEY` (`recovery_outbox.py`), `_RATE_HMAC_KEY` (`auth_rate_buckets.py`). Production MUST load domain-separated secrets from managed environment/KMS configuration with key-ID rotation support.
2. **Stdlib Encrypt-then-MAC outbox fixture (`recovery_outbox.py`):** Written with stdlib `hmac`/`hashlib` only because `cryptography` is not installed in the foundation `.venv`. Production MUST use a vetted AEAD primitive (e.g., `cryptography` `AESGCM` or `ChaCha20Poly1305`) with external key management.
3. **Password hashing in V19/V20/V21 (`PBKDF2PasswordHasher`):** Used Django's default hasher only because `argon2-cffi` is not yet installed. Production MUST configure `Argon2PasswordHasher` (`argon2-cffi`, OWASP >= 19 MiB / 2 iterations / 1 parallelism per `security-architecture.md` §3) and benchmark it on target hosting hardware.
4. **Module boundary rule:** `backend/verification/` MUST remain isolated from production Django apps (`config`, future domain apps); production code implements reviewed services/models cleanly after schema freeze.

---

## 8. Actionable Follow-Up Register

### 8.1 Mandatory Pre-Freeze Technical Follow-Ups (Blocking V24 Gate Approval & Schema Freeze)
| ID | Gate | Summary | Owner | Reviewer | Reproducible Acceptance Criteria |
| --- | --- | --- | --- | --- | --- |
| `PF-01` (`#149`) | G1, G4 | **PostgreSQL time-dependent preview recomputation under root lock** — **VERIFIED (pending review & V24)** | Backend / AI | Matías | Verified on branch `test/149-preview-lock-recomputation` (base `b8b021a`) via `backend/tests/verification/test_postgres_preview_lock_recomputation.py` (`2/2` passed, `5/5` repeat stress runs, full suite `733/733` passed on PostgreSQL `18.3`). Reuses V08 oracle under real `recurring_series FOR UPDATE` contention (`pg_stat_activity`), rejecting future→active & future→overdue drift at unchanged version `5` with `PLAN_STALE`, 0 writes/effects; control commits (`5 -> 6` once + detached active task), concurrent `VERSION_CONFLICT`, and pre-commit rollback all pass. |
| `PF-02` (`#151`) | G3, G4 | **Unified integrated PostgreSQL candidate schema & Rank 0–6 lock-order proof** — **VERIFIED (pending V24)** | Backend / AI | Matías | Verified on branch `test/151-integrated-persistence-protocols` (base `5e86dac`) via `backend/tests/verification/test_postgres_integrated_persistence.py` (`4/4` passed, `3/3` repeat stress runs, full suite `737/737` passed on PostgreSQL `18.3`). Single 17-table schema with ISO `1..7` weekdays, 3-way `end_type`, dual-XOR `reminders`, `1..128` idempotency key, `RATE_LIMIT_EXCEEDED`, `PD-01=A`/`PD-02=A`, Rank 0 separation (`pg_locks`), Rank 1–6 races, `clearsessions` cascade, rollback, and 17-table account destruction. `PF-03` extends this schema with reminder technical tables. |
| `PF-03` (`#152`) | G4, FR04 | **PostgreSQL reminder observation, FR04 multi-zone all-day claim & retention proof** — **VERIFIED (pending V24)** | Backend / AI | Matías | Verified on branch `test/152-reminder-delivery-persistence` (base `410ac77`) via `backend/tests/verification/test_postgres_reminder_delivery_persistence.py` (`4/4` passed, `3/3` repeat stress runs, full suite `741/741` passed on PostgreSQL `18.3`). Extends PF-02 unified schema to 19 tables; proves 2-zone FR04 single-grant race, virtual occurrences, A→B→A semantic generation invalidation, exhaustive IANA tzdata (`>400` zones) + DST gap/fold 26h bound + 24h post-last-eligibility retention, `SKIP LOCKED` cleanup vs renewal, claim vs domain mutation/revocation, and 19-table account purge. Browser UI/Notification API delivery remains staged in `DF-03`. |
| `PF-04` (`#153`) | API, DB | **Pre-freeze OpenAPI & contract reconciliation** — **VERIFIED (pending V24)** | Backend / AI | Matías | Reconciled `openapi.yaml` (`0.6.1-candidate`, 41 operations preserved), `api-error-catalog.md`, `database-constraints.md`, `final-decision-register.md`, `reminder-api-proposal.md`, and this evidence matrix on branch `docs/153-prefreeze-contract-reconciliation` (base `b5bc6a0`). Validated OpenAPI 3.1.0 structure, `$ref` integrity, error examples, all `api-example-fixtures.json` cases via `jsonschema` Draft 2020-12, and relative Markdown links. |

### 8.2 Product-Owner Decisions (Approved 2026-12-25)
| ID | Gate | Question | Owner | Decision & Verification Status |
| --- | --- | --- | --- | --- |
| `PD-01` | G2 | **`G2-STOP-EXTENSION` policy:** Extending/re-enabling a stopped series across formerly removed pending slots. | Product Owner (Matías) | **APPROVED: Option A (2026-12-25)** — Stopped recurring series cannot resume or extend; create a new series instead. Verified in `PF-02` (`test_postgres_integrated_persistence.py`, `SERIES_STOPPED`). Reconciled in docs in `PF-04`. |
| `PD-02` | G2, G4 | **Completed occurrence/task category retention on category deletion:** Behavior when a category referenced by a completed task or completed occurrence is hard-deleted. | Product Owner (Matías) | **APPROVED: Option A (2026-12-25)** — Task/occurrence becomes Uncategorized (`category_id`/`override_category_id = NULL`, explicit `'category'` mask preserved, zero dangling FKs, no historical text column). Verified in `PF-02` (`test_postgres_integrated_persistence.py`). Reconciled in docs in `PF-04`. |

### 8.3 Staged Later-Phase Deferrals (Proposed — Require Explicit V24 Approval, NOT Assumed Approved)
| ID | Target Phase | Scope | Acceptance Reference |
| --- | --- | --- | --- |
| `DF-01` | Phase 06.2 (Auth & Security Implementation) | Install & benchmark `argon2-cffi` (`Argon2PasswordHasher`), install vetted AEAD (`cryptography`), wire external secret management & key rotation, and run full DRF `enforce_csrf_checks=True` auth/registration/timing tests (`SA-01`–`SA-07`, `SA-13`, `SA-15`). | `security-test-scenarios.md` |
| `DF-02` | Phase 06.3–06.4 (Tasks, Recurrence & Workspaces) | Full DRF endpoint contract tests (`FR02` completed-conversion guard, `FR03` collation/debounce/filtering), stress-tier PostgreSQL benchmarks (500+ series, 10k+ completed states, combined Timeline+provenance `EXPLAIN`, `pg_trgm` evaluation), and ancestry depth-compaction triggers. | `api-architecture.md`, `recurrence-test-scenarios.md` |
| `DF-03` | Phase 06.5 (Frontend & Reminder Delivery) | React/Vitest + Playwright E2E tests for client auth-generation abort/cache isolation (`SA-35`, `SA-36`, `SA-41`, `SA-43`), cross-tab `BroadcastChannel`, Notification API / live-document continuity (`RT01–RT44`, `FT01–FT40`), and UX/vector asset sign-off (`#3`). | `reminder-test-scenarios.md`, `handoff.md` |
| `DF-04` | Phase 05.10 / Pre-Deployment Operations | Same-origin reverse-proxy cookie/Host/Origin/CDN `no-store` validation (`SA-16`–`SA-18`), real email provider (`Resend`) outbox runner & cleanup leases, backup restore post-deletion reconciliation (`SA-44`), and operational runbooks (`OP01–OP40`). | `deployment-architecture.md` |

---

## 9. V23 Verdict & Next Step

- **V23 + PF-01–PF-04 + `#157` Deliverable Verdict:** Evidence from `V01–V22` (`731`), `PF-01` (`+2`), `PF-02` (`+4`), `PF-03` (`+4`), `#157` (`+1` canonical provenance/ambiguity/depth regression), and `PF-04` (contract & OpenAPI reconciliation) totals **`742` passing tests** on PostgreSQL `18.3` / Django `5.2.19`, with `PD-01 = Option A` and `PD-02 = Option A` explicitly approved by the product owner on 2026-12-25 and zero remaining mandatory pre-freeze technical blockers.
- **Gate Status:** **G1, G2, G3, and G4 REMAIN OPEN.** Issues `#3`, `#4`, and `#5` remain open. No production models, migrations, endpoints, or schema freeze are authorized yet. Later-phase deferrals `DF-01`–`DF-04` remain staged pending explicit V24 approval.
- **Next Action:** Complete independent review of `#157` and record formal GO/NO-GO verdicts in [phase-06-1-v24-gate-review.md](phase-06-1-v24-gate-review.md) to approve or amend `G1–G4`, `DF-01`–`DF-04`, and the 19-table schema freeze decision.
