# Paced — Operations acceptance scenarios
Design-level checklist; no executed application, deployment, security, backup or provider tests. Use actual staging proxy/worker/managed DB configuration and Playwright plus backend/concurrency tests; synthetic data, no production secrets in CI.

| ID | Scenario | Expected |
|---|---|---|
| OP01 | Local/CI/staging/prod separation | Independent secrets, DB and origins; no production data in previews. |
| OP02 | Build locked dependencies | Reproducible compatible backend/frontend artifacts, nonroot runtime. |
| OP03 | PR check failure | No merge/promotion bypass, secrets inaccessible to untrusted PR. |
| OP04 | Concurrent production promotions | Single authorized deployment, no duplicate migration job. |
| OP05 | Fresh and upgraded PostgreSQL schema | Constraints, migrations and real transaction tests after freeze. |
| OP06 | Pre-deploy migration failure | Block release, diagnose state, no blind retry. |
| OP07 | Rollback with changed schema | Prior artifact only if compatible; forward-fix/restore otherwise. |
| OP08 | API route vs SPA fallback | API methods/errors stay API, no index.html on failure. |
| OP09 | Upstream TLS, effective Host/origin | Correct trusted scheme and origin; cert checked. |
| OP10 | Spoof forwarding headers/direct origin bypass | Reject untrusted ingress/scheme/IP, no broad CORS. |
| OP11 | CSRF/session cookie headers through gateway | Multiple Set-Cookie preserved; host-only Secure HttpOnly Lax; no third-party requirement. |
| OP12 | Login/register/reset/logout rotation | Verified actual native session and browser behavior, no post-revocation auth. |
| OP13 | Private/auth/API errors through CDN | No-store, no cross-owner/auth cache. |
| OP14 | Query/body/header/status forwarding | Exact contract, no secrets logged or arbitrary proxy target. |
| OP15 | Pre-paint theme with CSP | Correct theme on all routes without broad CSP bypass. |
| OP16 | Runtime secret isolation and image/build audit | No frontend/PR/artifact secrets; scoped roles and deployment tokens. |
| OP17 | Key rotation/revocation | Old credentials/epochs/grants fail or expire safely, no key purpose mixing. |
| OP18 | DB TLS, trusted sources and least privilege | No public unrestricted DB access; correct roles, certificate verified. |
| OP19 | Real/decoy recovery requests | Neutral timing/response, no email for decoy. |
| OP20 | Outbox transaction rollback | No delivery for uncommitted challenge. |
| OP21 | Worker lease overlap/restart | Bounded durable processing; no provider call under DB lock. |
| OP22 | Expired/superseded/revoked challenge | Skip, ciphertext scrubbed; stale email unusable. |
| OP23 | Provider 429/network loss/unknown send | Bounded expiry-aware retry/dedup policy; neutral outcome. |
| OP24 | Cron delayed/missed | Session/challenge/claim authority expires regardless of cleanup. |
| OP25 | Cleanup vs claim/recovery/account deletion | Lock-safe bounded purge, no early claim expiry or resurrection. |
| OP26 | Scheduled job overlap / worker crash | Idempotent safe rerun/lease expiry; no unbounded backlog. |
| OP27 | Account deletion after backup then restore | Trusted reconciliation prevents resurrecting deleted account; fail closed if absent. |
| OP28 | Restore old password/session/grant/outbox | Invalidate stale credentials and queued email; no private public routing prematurely. |
| OP29 | Restore reminder claim/idempotency state | No retrospective or duplicate replay; safe recovery gate. |
| OP30 | Full isolated recovery drill | Measured target recovery time/data loss, verified schema/data/ownership and safe cutover. |
| OP31 | Backup expiry and access | Policy and actual retention verified, no false instant backup erasure. |
| OP32 | Load/Argon2 memory, recurrence and DB connections | Measure against 1 GB target; scale based on evidence. |
| OP33 | Poll volume and proxy quota | Budget and load caps; no silent stale reminder delivery. |
| OP34 | Error/uptime/alert injection | Sanitized events, actionable alerts, no secret/PII leak. |
| OP35 | Deployment smoke and incident rollback | Verify auth/API/proxy/worker and recovery readiness; halt unsafe rollout. |
| OP36 | Cost alarm and ephemeral environment teardown | Track recurring/extra fees, authorized cleanup, no unintended charge. |
| OP37 | Real DNS/sender authentication and mail delivery | Verified sender, no actual user mail from test/staging. |
| OP38 | Cross-browser device reminders and auth revocation | Claims atomic admission only, no exact-once display promises. |
| OP39 | Region/network failure and database reconnect | Safe unavailable/stale, no false successful writes or unguarded retry. |
| OP40 | Launch checklist | All G1–G4 and security/runtime/UX evidence reviewed; explicit release authorization. |

This plan supplements existing SA, FT, RT and recurrence scenarios; it cannot replace actual proof. Unresolved deletion reconciliation mechanism, proxy trust and exact provider configuration are production blockers.
