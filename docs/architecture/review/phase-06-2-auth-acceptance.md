# Phase 06.2 — Auth Vertical-Slice Acceptance & Phase 06.2 Exit (A10)

- **Issue:** [#181](https://github.com/matias910/Paced/issues/181) (A10)
- **Branch:** `test/181-auth-acceptance`
- **Date:** 2026-12-30
- **Related V1 Tracking Stories:** `#6` (Register), `#7` (Login), `#8` (Logout), `#9` (Change Password), `#10` (Account Deletion — remains **OPEN** for cross-domain deletion cascade in Phase 06.3–06.5), `#11` (Password Recovery — real email provider delivery remains **OPEN** in `DF-04`)
- **Scoped Gate Verdict:** **GO — Phase 06.2 Exit Approved for Phase 06.3 (`T01`) Entry.** This verdict covers the local/disposable-PostgreSQL authentication and account vertical slice only; it is **NOT** a production deployment sign-off and does **NOT** close cross-domain deletion (`#10`) or live provider/proxy/CDN release checks (`DF-04`).

---

## 1. Reconciliation of All 11 Auth & Account Operations

All 11 operations defined under `/auth/*` and `/account/*` in [openapi.yaml](../api/openapi.yaml) are mounted in [urls.py](../../../backend/apps/accounts/api/urls.py), implemented in [views.py](../../../backend/apps/accounts/api/views.py), and verified end-to-end in [test_auth_vertical_slice_acceptance.py](../../../backend/tests/api/test_auth_vertical_slice_acceptance.py):

| # | Method & Path | `operationId` | Auth / CSRF Boundary | Wire Status & Headers | Status |
| ---: | --- | --- | --- | --- | --- |
| 1 | `GET /api/v1/auth/csrf/` | `getCsrf` | Public (`AllowAny`); sets `__Host-paced_csrf` (`Secure`, `HttpOnly`, `Lax`, `Path=/`, no `Domain`), creates no session | `200`, `Cache-Control: no-store` | **PASS** |
| 2 | `POST /api/v1/auth/register/` | `register` | Public + `EnforcePublicCsrfMixin`; Rank 0 rate limit before Argon2id; atomic User + AccountSecurity + native session | `201`, `Cache-Control: no-store`, rotated CSRF + session cookie | **PASS** |
| 3 | `POST /api/v1/auth/login/` | `login` | Public + `EnforcePublicCsrfMixin`; Rank 0 rate limit before Argon2id; generic `403 INVALID_CREDENTIALS` | `200`, `Cache-Control: no-store`, rotated CSRF + session cookie | **PASS** |
| 4 | `POST /api/v1/auth/logout/` | `logout` | `PacedSessionAuthentication` + `IsAuthenticated` + CSRF; revokes current session only | `204`, `Cache-Control: no-store`, expired session cookie | **PASS** |
| 5 | `POST /api/v1/auth/recovery/request/` | `requestRecovery` | Public + `EnforcePublicCsrfMixin`; Rank 0 rate limit; neutral real/decoy challenge + AES-256-GCM outbox | `202`, `Cache-Control: no-store` | **PASS** |
| 6 | `POST /api/v1/auth/recovery/verify/` | `verifyRecovery` | Public + `EnforcePublicCsrfMixin`; atomic 5-attempt limit; single-use reset-only grant | `200`, `Cache-Control: no-store` | **PASS** |
| 7 | `POST /api/v1/auth/recovery/reset/` | `resetPassword` | Public + `EnforcePublicCsrfMixin` + `X-Reset-Grant` header (query params rejected); revokes all sessions/grants | `204`, `Cache-Control: no-store`, expired session cookie | **PASS** |
| 8 | `POST /api/v1/auth/recovery/cancel/` | `cancelRecovery` | Public + `EnforcePublicCsrfMixin`; neutral revoke of challenge + grant + outbox ciphertext scrub | `204`, `Cache-Control: no-store` | **PASS** |
| 9 | `GET /api/v1/account/` | `getAccount` | `PacedSessionAuthentication` + `IsAuthenticated`; Rank 1/2 shared fence + activity renewal | `200`, `Cache-Control: no-store` | **PASS** |
| 10 | `POST /api/v1/account/change-password/` | `changePassword` | `PacedSessionAuthentication` + `IsAuthenticated` + CSRF; Rank 0 rate limit; revokes all sessions & recovery state | `204`, `Cache-Control: no-store`, expired session cookie | **PASS** |
| 11 | `POST /api/v1/account/delete/` | `deleteAccount` | `PacedSessionAuthentication` + `IsAuthenticated` + CSRF; Rank 0 rate limit; strict `confirm_irreversible: true`; atomic hard delete | `204`, `Cache-Control: no-store`, expired session cookie | **PASS (auth tables; domain tables staged in Phase 06.3+)** |

---

## 2. `DF-01` Closure & Local Argon2id Benchmark

### `DF-01` Verification Checklist
- **`argon2-cffi` (`Argon2PasswordHasher`):** Installed (`argon2-cffi==25.1.0`, `argon2-cffi-bindings==26.2.0`) and configured as the sole entry in `PASSWORD_HASHERS` in [base.py](../../../backend/config/settings/base.py).
- **Vetted AEAD (`cryptography==51.0.1`):** Production `AESGCM` (AES-256-GCM with 96-bit CSPRNG nonces and `(challenge_id, expires_at, key_id)` AAD) implemented in [recovery_crypto.py](../../../backend/apps/accounts/recovery_crypto.py) with independent external keys and rotation keyrings. Zero imports of `verification.*` prototypes exist under `backend/apps/` (asserted in `test_auth_vertical_slice_acceptance.py`).
- **Cookie & Security Flags:** [base.py](../../../backend/config/settings/base.py) enforces `__Host-paced_session` and `__Host-paced_csrf` (`Secure=True`, `HttpOnly=True`, `SameSite="Lax"`, `Domain=None`, `Path="/"`), `ApiNoStoreMiddleware` attaches `Cache-Control: no-store` to every `/api/` response, and [production.py](../../../backend/config/settings/production.py) remains a deliberately closed boundary (`ImproperlyConfigured`) until deployment authorization.
- **Real DRF CSRF & Hostile Origin/Referer:** Verified with `APIClient(enforce_csrf_checks=True)` and Django `Client(enforce_csrf_checks=True)` across `test_api_security_foundation.py` and all API suites.

### Local Argon2id Benchmark
- **Hardware:** Linux, 12th Gen Intel(R) Core(TM) i5-1235U (10 cores / 12 threads)
- **Django `Argon2PasswordHasher` parameters:** `time_cost=2`, `memory_cost=102400` (100 MiB), `parallelism=8`
- **Measured timings (`n=10` iterations each, 34-char password):**
  - **Encode:** `min=48.11 ms`, `median=50.21 ms`, `mean=50.26 ms`, `max=53.13 ms`
  - **Verify:** `min=46.73 ms`, `median=49.00 ms`, `mean=49.80 ms`, `max=54.78 ms`
- **Target-Environment Follow-Up (Required before Production Deploy / `DF-04`):**
  - `100 MiB` per concurrent hash with `parallelism=8` is comfortable on a multi-core developer laptop, but on smaller production containers (e.g., 0.5–1 vCPU / 512 MiB–1 GiB RAM) concurrent login/registration bursts could induce OOM or worker starvation.
  - Before deployment (Phase 06.6 / `Q03`), re-benchmark `Argon2PasswordHasher` on the target DigitalOcean instance size and size Gunicorn worker count + `memory_cost`/`parallelism` tuning accordingly while keeping Rank 0 rate limiting active before hashing.

---

## 3. Security Acceptance Scenario Review (`SA-01` – `SA-44`)

| Scenario Group | Disposition | Evidence / Deferred Scope |
| --- | --- | --- |
| `SA-01`–`SA-12`, `SA-15` | **PASS (Phase 06.2)** | Real PostgreSQL 18.3 + DRF `enforce_csrf_checks=True` in `test_register_api.py`, `test_auth_lifecycle_api.py`, `test_api_security_foundation.py`, `test_auth_vertical_slice_acceptance.py`. |
| `SA-19`–`SA-32`, `SA-34`, `SA-37`–`SA-40`, `SA-42` | **PASS (Phase 06.2)** | Real PostgreSQL 18.3 + real Argon2id + AES-256-GCM outbox in `test_recovery_api.py`, `test_change_password_api.py`, `test_delete_account_api.py`, `test_auth_vertical_slice_acceptance.py`, and Phase 06.1 concurrency proofs. |
| `SA-35`, `SA-36`, `SA-41`, `SA-43` | **PASS (Auth Scope)** | Verified in `AuthProvider.jsx`, `client.test.js`, `AuthFlow.test.jsx`, `MyAccountPage.test.jsx`, `RecoveryFlow.test.jsx`, and real Chromium cross-tab `BroadcastChannel` logout in `e2e-fullstack/auth-lifecycle.spec.js`. Re-verify with domain query caches in Phase 06.3–06.5. |
| `SA-13`, `SA-14` | **OPEN (Phase 06.3–06.4)** | Cross-user category/task/series/occurrence `404` & idempotency/cursor isolation start in `T01` (`#182`). |
| `SA-33` | **PARTIAL (Auth tables PASS; domain tables OPEN)** | All 7 auth/account/session/recovery/rate tables deleted atomically; future domain tables (`categories`, `tasks`, `idempotency_ledger`, recurrence, reminders) must register in `delete_account_permanently` as each phase ships (`#10` stays OPEN). |
| `SA-16`, `SA-17`, `SA-18`, `SA-44` | **DEFERRED (`DF-04` / Phase 06.6)** | Real HTTPS edge proxy cookie forwarding, `Forwarded`/`Host` spoofing at CDN/reverse proxy, real Resend email delivery, and backup/restore post-deletion reconciliation remain explicitly open until staging/pre-deploy (`Q03`–`Q05`). |

---

## 4. Test Evidence Classification (Real vs Mocked)

| Layer | Suite / Command | Evidence Class | Result |
| --- | --- | --- | --- |
| Backend API & Concurrency | `backend/.venv/bin/python -m pytest -q` (`paced_test`, PG 18.3) | **Real PostgreSQL 18.3 + Real Django 5.2 + Real DRF CSRF/Sessions + Real Argon2id/AES-GCM** | **822 passed** (`0` failures) |
| Backend Static & Migration Gates | `pip check`, `ruff check .`, `ruff format --check .`, `manage.py check`, `makemigrations --check --dry-run` | Real toolchain & Django checks | **PASS** |
| Real Full-Stack Browser E2E | `frontend/e2e-fullstack/auth-lifecycle.spec.js` via `npm run test:e2e:fullstack` against live Django (`127.0.0.1:18000`, `paced_dev` PG 18.3) + live Vite proxy (`127.0.0.1:15173`) | **Real Chromium + Real Django + Real PostgreSQL 18.3 (ZERO API mocks)** — register, cross-tab `BroadcastChannel` logout, protected route guard, wrong/valid login, change password, recovery (decrypting real outbox), account deletion, and `Cache-Control: no-store` on all API responses | **1 passed (17.8s)** |
| Frontend Unit / Component | `cd frontend && npm test` (Vitest + RTL) | **Mocked API / JSDOM** (`client.test.js`, `AuthFlow.test.jsx`, `MyAccountPage.test.jsx`, `RecoveryFlow.test.jsx`, `safeRedirect.test.js`, `App.test.jsx`) | **6 files, 22 passed** |
| Frontend CI Browser Smoke | `cd frontend && npm run test:e2e` (`vite preview` static bundle) | **Mocked API routes in Chromium** (`smoke.spec.js`, `auth-ui.spec.js`) — kept fast and DB-free for `frontend-ci.yml` | **2 passed** |
| Frontend Lint / Format / Build | `npm run lint`, `npm run format:check`, `npm run build` | Real ESLint (`0` warnings), Prettier, Vite build | **PASS** |

---

## 5. Parent Tracking Story Disposition

- `#6` (Register), `#7` (Login), `#8` (Logout), `#9` (Change Password): Implemented and verified in both real PostgreSQL/DRF and real full-stack Chromium.
- `#10` (Account Deletion): **Kept OPEN** — auth-table deletion is verified, but full cross-domain hard deletion (categories, tasks, recurrence, reminders, idempotency) will be completed and verified incrementally through Phase 06.3–06.5.
- `#11` (Password Recovery): **Kept OPEN for live provider delivery** — local encrypted outbox and full browser verify/reset flow are verified, while live email provider (`Resend`) delivery and production proxy checks remain in `DF-04` / Phase 06.6.

---

## 6. Scoped GO / NO-GO Verdict

- **Phase 06.2 Exit → Phase 06.3 (`T01` Category Foundation) Entry:** **GO**
- **Production Deployment / Live Infrastructure:** **NO-GO (Out of Scope)** — `production.py` remains closed; `DF-02`, `DF-03`, and `DF-04` remain open.
