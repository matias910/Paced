# Phase 06.3 — Standalone Categories, Tasks & Workspace Shell Acceptance (T07)

**Assignment:** Issue #188 (Phase 06.3 Integration Gate)  
**Scope:** Standalone Categories (`T01`–`T02`), Standalone Tasks (`T03`–`T06`), and Responsive Authenticated Workspace Shell (`T07`)  
**Verdict:** **SCOPED GO** for Phase 06.3 standalone task management. Parent stories with cross-domain recurrence/reminder-delivery/full-workspace dependencies remain open until Phases 06.4–06.6 complete.

---

## 1. Parent Requirements Audit (#12–#22)

| Parent Story | Standalone Phase 06.3 Status | Remaining Cross-Domain Gate |
|---|---|---|
| **#12** Create & list standalone tasks / Inbox | **Satisfied** (T03, T07) | Recurrence creation in Phase 06.4 |
| **#13** Edit task properties & scheduling (timed, all-day, unscheduled, DST/timezone) | **Satisfied** (T04) | Recurring series/occurrence edits in Phase 06.4 |
| **#14** Hard task deletion & confirmation | **Satisfied** (T05) | Recurring occurrence/series deletion in Phase 06.4 |
| **#15** Complete & reopen tasks preserving schedule | **Satisfied** (T06) | Recurring occurrence completion in Phase 06.4 |
| **#16** Duplicate tasks (read-only draft -> save via create) | **Satisfied** (T06) | Occurrence duplicate-draft in Phase 06.4 |
| **#17** Standalone reminder configuration persistence | **Satisfied** (T04) | Reminder delivery/notifications in Phase 06.5 |
| **#18** Category creation & alphabetical listing | **Satisfied** (T01) | None (complete) |
| **#19** Category rename with version checks | **Satisfied** (T02) | None (complete) |
| **#20** Category deletion & atomic detachment | **Partial (Standalone Done)** (T05) | **Keep open:** Recurrence segment/occurrence detachment in Phase 06.4 (R10/R11) |
| **#21** Concurrency, locking (Rank 1→5), idempotency ledger | **Satisfied** (T01–T06) | Recurrence locking ranks in Phase 06.4 |
| **#22** Responsive workspace shell & real API integration | **Partial (Standalone Baseline Done)** (T07) | Full timeline/calendar & recurrence workspace views in Phase 06.4–06.6 |

---

## 2. Verification Evidence (Real vs Mocked)

### A. Real PostgreSQL 18.3 + DRF CSRF Backend Tests (No SQLite, No Auth Mocks)
- Command: `cd backend && .venv/bin/ruff check . && .venv/bin/ruff format --check . && PACED_DB_HOST=127.0.0.1 PACED_DB_PORT=55432 PACED_DB_NAME=paced_test PACED_DB_USER=paced_local PACED_DB_PASSWORD=paced-local-only .venv/bin/pytest -q`
- Coverage:
  - `T01`–`T02`: Owner-scoped categories, case-insensitive uniqueness, shared `idempotency_ledger` (24h expiry, digest/fingerprint mismatch, replay, rollback), rename `X-Expected-Version`, preliminary delete.
  - `T03`: Independent task persistence, foreign-owner category rejection, Inbox listing.
  - `T04`: `PATCH /api/v1/tasks/{id}/`, timed/all-day/unscheduled invariants, DST spring-forward/fall-back & cross-day timezone `is_overdue`, standalone `Reminder` persistence, concurrent PATCH race.
  - `T05`: `DELETE /api/v1/tasks/{id}/` (replay, rollback, stale version 409, foreign owner 404, reminder cascade), atomic Rank 4→5 category deletion detaching pending & completed tasks with exact `+1` version increments, 2-thread delete-vs-assign race.
  - `T06`: `POST /complete/`, `POST /reopen/` (`FOR UPDATE OF tasks`, schedule/reminder preservation), strictly read-only `GET /duplicate-draft/` saving via normal idempotent `POST /tasks/`.
- Result: **844 passed** on disposable PostgreSQL 18.3; `ruff check` and `ruff format --check` clean.

### B. Real Full-Stack Chromium E2E Tests (Live Django + PostgreSQL 18.3 + Vite)
- Command: `PACED_FULLSTACK_BASE_URL=http://127.0.0.1:<port> npx playwright test --config playwright.fullstack.config.js e2e-fullstack/categories-t01.spec.js e2e-fullstack/categories-t02.spec.js e2e-fullstack/tasks-t03.spec.js e2e-fullstack/tasks-t04.spec.js e2e-fullstack/tasks-t05.spec.js e2e-fullstack/tasks-t06.spec.js e2e-fullstack/tasks-t07-acceptance.spec.js`
- Coverage: Full unmocked browser flows across Categories (`T01`–`T02`), Task Create/Edit/Schedule (`T03`–`T04`), Task & Category Deletion (`T05`), Complete/Reopen/Duplicate (`T06`), and Responsive Desktop (`1440×900`) / Tablet (`768×1024`) / Mobile (`390×844`) + Keyboard `Escape` & Focus (`T07`).

### C. Mocked Unit & CI Shell Tests (Clearly Distinguished from Real E2E)
- Command: `cd frontend && npm run lint && npm run format:check && npm test && npm run build && npm run test:e2e`
- Result: ESLint (0 warnings), Prettier clean, Vitest (`9/9` files, `29/29` mocked unit/component tests), Vite production bundle clean, Playwright mocked UI shell (`2/2` passed).

---

## 3. Explicit Limitations & Deferred Scope
- **Recurrence (Phase 06.4):** No speculative recurrence schema or conversion endpoints are included; parent `#20` remains open until recurrence category detachment is implemented.
- **Reminder Delivery (Phase 06.5):** Reminder configuration is persisted and displayed, but browser/push notification delivery is out of scope.
- **Production Infrastructure / Cross-Domain Deploy Checks:** Not executed in local acceptance; remains gated on target deployment environment.
