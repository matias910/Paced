# Paced — Implementation sequence and exit gates

The BE07 incremental approach is approved; this is a proposed dependency order for Phase 06, not new approval to start coding now. Issues #4 and #5 remain open. Existing implementation issues retain their acceptance criteria.

| Stage | Deliverable | Exit gate |
|---|---|---|
| 0 | Finish frontend architecture, reminder delivery, deployment/operations and architecture closure; decide remaining protocol proposals | Approved Phase 05 roadmap and explicit scope/go decision. |
| 1 | Foundation: monorepo tooling, project skeleton, settings separation, test harness, PostgreSQL test environment, CI checks; isolated pure recurrence prototype | No production schema, provider or deployment unless authorized. Test harness works; required custom-user strategy confirmed before first migration. |
| 2 | Verify G1–G3 via finite oracle/property tests, symbolic order/identity and range composition; verify native-session/lock/throttle protocol in isolated disposable prototypes | Approved ambiguity policy; verified recurrence invariants, queryability and security ordering; reconcile candidate DB/API/technical schemas; explicit schema freeze. |
| 3 | Implement accounts foundation and security, then categories and independent task use cases with DB tests and DRF contract tests | Verify CSRF, sessions, isolation, reset/revocation/deletion; migration safety and actual PostgreSQL constraints. Independent scheduling/use cases verified. |
| 4 | Implement recurrence resolver and lineage mutations incrementally; integrate reminders configuration, workspace reads and version/idempotency behavior | G1–G3 proof evidence remains valid against actual ORM/SQL, no infinite materialization, all cross-domain rollback/concurrency tests pass. |
| 5 | Frontend integration and approved reminder delivery; cross-tab/auth/proxy, accessibility, responsive/theme, performance, UX and end-to-end acceptance | Playwright, manual usability and device testing, deployment checks, backup/restore and operations validation; explicit production go decision. |

Stage 1 is separable from risky production features; stage 2 may include disposable proofs that do not become production migrations. Existing pending decisions prohibit Django models and migrations until G1–G3 are verified and design is cleared; this document does not weaken that gate. Prioritize a thin vertical slice after freeze instead of implementing all 41 API handlers before testing anything. Write pure tests before complex recurrence logic; build the simplest independent activity flow first, then cross-domain operations. Keep PRs small, single responsibility, CI green and acceptance criteria explicit; avoid closing implementation issues with documentation commits.

## Gate ownership
- G1: policy/identity-default ambiguity; product owner approves any new behavior before encoding.
- G2: ancestry clipping and permanent exclusion-range composition; design and reference tests.
- G3: bijective identity/order, finite symbolic rule coverage, query-executable ancestry and bounded query performance.
- G4: category/aggregate/session lock order, version/idempotency persistence, cursor and error protocol, delivery coordination (05.9).
- Security: actual middleware and native session rotation/revocation/delayed writes, recovery transaction/attempt semantics, rate-limit concurrency, same-origin Cookie/Set-Cookie proxy behavior; deploying requires verification.
- Deployment/operations: provider/runner, secret management, backup and restore, observability and runtime config Phase 05.10.
- UX: original Figma handoff plus manual usability and accessibility validation; automated tests are not UX feedback.

**Verdict:** GO for Phase 05.8 frontend architecture design and eventual bounded prototypes with explicit approval. NO-GO for schema freeze, production API/auth generation, live deployment or issue closure. The work left is primarily verification, not another round of abstract decisions for their own sake.
