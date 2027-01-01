# Phase 06.5 — M08 Cross-Domain Lifecycle & Browser Integration Exit Gate

**Status:** SCOPED GO FOR PHASE 06.6
**Assignments Completed & Merged:** M05 (#205 / PR #248), M06 (#206 / PR #249), M07 (#207 / PR #250), M08 (#208)

## 1. Automated Verification Summary

### Backend (Real Disposable PostgreSQL 18.3)
- `PACED_DB_NAME=paced_test .venv/bin/pytest tests/integration/test_m08_integration_gate.py tests/integration/test_reminder_config_m01.py tests/integration/test_reminder_contract_m02.py tests/integration/test_reminder_discovery_m03.py tests/integration/test_reminder_claims_m04.py tests/api/test_delete_account_api.py -q`
  - **Result:** 19 passed (real PostgreSQL 18.3).
  - Verified all 19 schema-owned tables (`users`, `account_security`, `authenticated_sessions`, `django_session`, `recovery_challenges`, `recovery_mail_outbox`, `reset_grants`, `auth_rate_buckets`, `idempotency_ledger`, `categories`, `tasks`, `recurring_series`, `recurrence_segments`, `recurrence_segment_sources`, `recurrence_exclusion_ranges`, `occurrence_states`, `reminders`, `reminder_observations`, `reminder_delivery_claims`).
  - Verified hard account deletion removes every row owned by the deleted account across all owned tables while leaving sibling accounts intact.
  - Verified category deletion in use reconciles task references to Uncategorized (`category_id = NULL`).
  - Verified `cleanup_expired_reminder_rows` preserves unexpired claims and purges expired rows without orphaned claims.
- `.venv/bin/ruff check tests/integration/test_m08_integration_gate.py` -> **All checks passed.**

### Frontend Unit, Lint, Build & Mocked Browser CI Suite
- `npm run lint` -> **0 errors, 0 warnings.**
- `npm test` (Vitest) -> **16 test files, 50/50 tests passed.**
- `npm run build` (Vite) -> **Clean production bundle.**
- `npm run test:e2e` (Playwright Chromium) -> **10/10 tests passed** (`auth-ui.spec.js`, `smoke.spec.js`, `reminders-m05.spec.js`, `theme-settings-m06.spec.js`, `landing-m07.spec.js`).

### Real Full-Stack Chromium + Django + PostgreSQL 18.3 E2E Suite
- `npx playwright test -c playwright.fullstack.config.js e2e-fullstack/reminders-m05.spec.js` -> **2/2 passed** (live discovery/observation/claim, two-tab single delivery, denied desktop permission in-app fallback, schedule-change suppression, logout suppression).
- `npx playwright test -c playwright.fullstack.config.js e2e-fullstack/integration-gate-m08.spec.js` -> **1/1 passed** (two-tab state consistency, cross-tab logout invalidation, category deletion reconciliation, network failure & reconnect refresh, hard account deletion & blocked re-access, SA client privacy check on `localStorage`/`sessionStorage` and `Cache-Control: no-store`).

### Portfolio Screenshots Captured (M07)
- `docs/verification/screenshots/m07/landing-desktop-light.png` (1440×900 Light)
- `docs/verification/screenshots/m07/landing-desktop-dark.png` (1440×900 Dark)
- `docs/verification/screenshots/m07/landing-tablet-dark.png` (834×1194 Tablet)
- `docs/verification/screenshots/m07/landing-mobile-light.png` (390×844 Mobile)

---

## 2. Phase 06.5 Manual / Browser Test Record (28/28 Passed)

### M05 — Reminder delivery (7/7)
- [x] Future reminder appears at the correct time (`e2e-fullstack/reminders-m05.spec.js`, `e2e/reminders-m05.spec.js`).
- [x] Two tabs do not deliver duplicate notifications (`e2e-fullstack/reminders-m05.spec.js`, `e2e/reminders-m05.spec.js`).
- [x] Tab switching doesn't duplicate claims (`e2e-fullstack/reminders-m05.spec.js`, `reminderCoordinator.test.js`).
- [x] Denied notification permission is handled correctly (`e2e-fullstack/reminders-m05.spec.js`, `SettingsPage.test.jsx`).
- [x] Logout suppresses pending delivery (`e2e-fullstack/reminders-m05.spec.js`, `e2e/reminders-m05.spec.js`).
- [x] Schedule changes invalidate old reminders (`e2e-fullstack/reminders-m05.spec.js`).
- [x] Closed-app delivery is not falsely claimed (Settings copy, FAQ copy, no service worker registered).

### M06 — Settings and themes (7/7)
- [x] Light theme works and persists (`e2e/theme-settings-m06.spec.js`, `ThemeProvider.test.jsx`).
- [x] Dark theme works and persists (`e2e/theme-settings-m06.spec.js`, `ThemeProvider.test.jsx`).
- [x] System theme follows OS preference (`e2e/theme-settings-m06.spec.js`, `ThemeProvider.test.jsx`).
- [x] No theme flash on refresh (`public/theme-init.js` + `e2e/theme-settings-m06.spec.js`).
- [x] Logout/login does not leak context (`e2e/theme-settings-m06.spec.js`, `WorkspaceContextProvider.test.jsx`).
- [x] Navigation restores valid workspace context (`e2e/theme-settings-m06.spec.js`).
- [x] Keyboard focus is visible and logical (`e2e/theme-settings-m06.spec.js`).

### M07 — Landing page (7/7)
- [x] Public landing works while logged out (`e2e/landing-m07.spec.js`, `LandingPage.test.jsx`).
- [x] Desktop layout matches approved Figma (`e2e/landing-m07.spec.js`, `landing-desktop-light.png`, `landing-desktop-dark.png`).
- [x] Tablet layout works (`e2e/landing-m07.spec.js`, `landing-tablet-dark.png`).
- [x] Mobile layout has no horizontal overflow (`e2e/landing-m07.spec.js`, `landing-mobile-light.png`).
- [x] Both palettes work (`e2e/landing-m07.spec.js`).
- [x] Authentication routing works (`e2e/landing-m07.spec.js`).
- [x] Demo contains no private account data (`e2e/landing-m07.spec.js`, `LandingPage.test.jsx`).

### M08 — Integration (7/7)
- [x] Cross-tab logout invalidates other sessions (`e2e-fullstack/integration-gate-m08.spec.js`).
- [x] Category deletion reconciles task references (`e2e-fullstack/integration-gate-m08.spec.js`, `test_m08_integration_gate.py`).
- [x] Account deletion removes owned records (`test_m08_integration_gate.py`, `e2e-fullstack/integration-gate-m08.spec.js`).
- [x] Deleted account cannot regain access (`test_m08_integration_gate.py`, `e2e-fullstack/integration-gate-m08.spec.js`).
- [x] Network failures do not show false success (`e2e-fullstack/integration-gate-m08.spec.js`).
- [x] Reconnect refreshes authoritative data (`e2e-fullstack/integration-gate-m08.spec.js`).
- [x] Reminder cleanup leaves no orphaned claims (`test_m08_integration_gate.py`).

## 3. Explicit Limitations & Remaining Notes
- Real OS-level desktop notification popups depend on host OS notification daemon permissions and cannot be asserted inside headless Chromium; browser `Notification` API invocation, permission transitions, and pre-display guards are verified in unit and Playwright tests.
- Parent design issue #3 remains open until explicit owner sign-off on any final original vector logo export.
