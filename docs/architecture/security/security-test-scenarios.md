# Paced V1 — security acceptance and regression tests
Design-level plan; no application security tests executed. Pytest + pytest-django (real PostgreSQL), DRF utilities with enforce_csrf_checks=True, Vitest/RTL client state, Playwright browser/proxy, manual risk review. Independent HTTP clients and real DB connections with explicit barriers for races. Validate configured Django/DRF version, transaction boundaries and browser cookie behavior. Do not use default test authentication bypass to prove CSRF/auth.

| ID | Scenario | Required result |
| --- | --- | --- |
| SA-01 | Register valid email/password/confirmation | User+epoch created atomically, auto-login, new session/csrf, safe default route. |
| SA-02 | Invalid email, short/long/mismatching password, whitespace/symbols valid | Inline input errors, no unwanted normalization/truncation; no credential leaks. |
| SA-03 | Two simultaneous normalized duplicate registrations | Unique constraint, generic rejection; exactly one account; no session for rejected request. |
| SA-04 | Login missing/inactive account vs wrong password | Generic identical rejection, comparable timing, rate counters after normalization. |
| SA-05 | Correct credentials | New native session, mapped owner/epoch, rotated session and CSRF; no plaintext/hash returned. |
| SA-06 | Login/register request lacking CSRF, hostile Origin | 403 CSRF_FAILED, no account/session mutation. |
| SA-07 | Recovery request/verify/reset/cancel without CSRF | Reject all unsafe pre-auth operations. |
| SA-08 | Logout valid session | Native session/mapping gone, cookie cleared, another browser session remains active. |
| SA-09 | Session cookie stolen before login rotation | Old key not accepted after new authentication. |
| SA-10 | Missing, expired, invalidated or unmapped native session | 403 AUTHENTICATION_REQUIRED, no domain data. |
| SA-11 | Idle <7d, then >=7d; activity extends idle not absolute | Check deadline server-side, never beyond 30d; cleanup job not necessary for denial. |
| SA-12 | Absolute expiry even with continuous requests | Session denied, no renewal beyond deadline. |
| SA-13 | Authenticated request uses other user task/category/series/occurrence UUID or locator | 404 indistinguishable from absent; no mutation/data leak. |
| SA-14 | Cross-user category assignment or cursor/idempotency replay | Reject, no cross-account data. |
| SA-15 | Missing/invalid CSRF on PATCH/POST/DELETE and read-only POST plan | 403 distinct code; no side effects. |
| SA-16 | Same-origin cookie flags and proxy routing, multiple Set-Cookie headers | Secure, host-only, HttpOnly, Lax; masked token accessible; refresh after rotation; no third-party dependence. |
| SA-17 | Host/origin/forwarded-header spoof, untrusted cross origin | Rejected; trusted proxy settings only, no wildcard credential CORS. |
| SA-18 | Auth/private/error response through CDN | no-store, no shared cache; response not leak to other account. |
| SA-19 | Recovery request real vs absent account | Neutral 202 shape/message/cooldown/timing; no delivery confirmation, decoy never issues grant. |
| SA-20 | Resend before/after 60s | Early throttled; after invalidates previous challenge and grant, restarts expiry. |
| SA-21 | Wrong code four/five attempts, concurrent final attempts | Atomic enforcement, fifth invalidates, no grant. |
| SA-22 | Code expired at boundary or previously consumed | No grant, new challenge needed. |
| SA-23 | Correct code with leading zero | Accepted once; reset-only credential no session; code digest only in DB. |
| SA-24 | Reuse code / race two valid verify calls | At most one grant. |
| SA-25 | Grant used on private endpoint | Denied, never accepted as session. |
| SA-26 | Grant expired/canceled/reused | Password unchanged; reset rejected and login unaffected. |
| SA-27 | Cancel after verify and before reset | Associated grant immediately invalid; cancel response neutral; lost cancel response not rendered confirmed. |
| SA-28 | Valid reset | Password updated, all existing native sessions/mappings/challenges/grants/outbox removed/revoked atomically; login required. |
| SA-29 | Change password incorrect/current same/new invalid | No partial revoke/change; appropriate safe error. |
| SA-30 | Successful change password on device A | Every old session including device B expires; all recovery auth revoked; no retained current session. |
| SA-31 | Password change/reset races with login or recovery verification | Stale epoch/password cannot issue valid session/grant; no orphan, atomic outcome. |
| SA-32 | Account delete incorrect password/unconfirmed | Reject, no deleted data. |
| SA-33 | Successful account delete with multiple roots, states, detached tasks, sessions, recovery, categories | All owned data and auth records removed; unrelated accounts untouched; hard-delete semantics. |
| SA-34 | Failure injected mid-delete/change/reset | Complete DB rollback, no cookie success or external side effect; caller informed. |
| SA-35 | Unknown change/delete/reset outcome, network drop | No automatic replay/success; clear secrets/private state, Auth/check flow. |
| SA-36 | Private fetch in flight at logout or account switch | Abort and generation guard block stale response repopulating caches; sibling tabs invalidated. |
| SA-37 | Normal domain mutation races with account destruction/password revocation/logout | Shared/exclusive fence + session recheck prevent unauthorized post-revocation mutation; ordering verified on PostgreSQL. |
| SA-38 | Concurrent login/registration/recovery throttle attempts | Atomic per-target/IP counters, 429 as applicable, no permanent user lockout, comparable real/decoy budgets. |
| SA-39 | Recovery outbox send after expiration/resend/deletion | Skip revoked/expired; encrypted payload only, scrub terminal payload; no falsely claimed delivery. |
| SA-40 | Verify logs and exception payloads across all flows | No password/hash, OTP, grant, session cookie, CSRF, sensitive task data or raw credential bodies. |
| SA-41 | Authenticated account switches and remembered external URL supplied | Safe recognized relative route only; previous account cache cleared, no open redirect. |
| SA-42 | Native session cleanup delayed, delayed middleware save after revocation | Missing mapping/epoch mismatch still denies access; cleanup removes residual row, no reauthentication. |
| SA-43 | Authenticated mutation 403 CSRF_FAILED vs AUTHENTICATION_REQUIRED vs FORBIDDEN | React handles distinct code; no automatic sensitive replay or blanket logout on ordinary forbidden. |
| SA-44 | Restore backup after account deletion | Deployment/runbook ensures deleted accounts/sessions not silently revived; retention/restore policy reviewed before release. |

Phase 05.7 must verify shared/exclusive fences and lock order; Phase 05.10 verify same-origin hosting/cookie forwarding and outbox/email runner; Phase 06 implement tests. No claim of penetration test or production security audit.
