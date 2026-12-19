# Paced — Implementation sequence and exit gates

The BE07 incremental approach remains approved. Phase 05 architecture decision work is complete, and FR05 authorizes the bounded Phase 06.0 and Phase 06.1 work below after the final review baseline is integrated. Issues #4 and #5 and all implementation issues remain open; existing acceptance criteria are preserved. This sequence does not authorize production schema freeze, production features, provisioning, or deployment.

| Stage | Deliverable | Exit gate |
|---|---|---|
| 0 | Complete the Phase 05 architecture decision baseline and reconcile approved FR01–FR05 behavior | Final review baseline integrated; no runtime or implementation verification is implied. |
| 1 — Phase 06.0 | Local/CI foundations: monorepo tooling, project skeleton, settings separation, approved test harness, PostgreSQL test environment and CI checks | Foundation checks pass. No production schema, models/migrations, features, provider provisioning or deployment. Confirm custom-user strategy before any separately authorized first migration. |
| 2 — Phase 06.1 | Isolated disposable verification prototypes: recurrence oracle/property tests, symbolic identity/order/range composition, native-session, lock/throttle and cross-domain concurrency proofs | G1–G4 evidence reviewed; reconcile candidate DB/API/technical schemas; explicit schema-freeze approval remains a separate gate. Prototypes do not become production migrations. |
| 3 | After explicit schema freeze, implement accounts foundation/security, then categories and independent task use cases with database and DRF contract tests | Verify CSRF, sessions, isolation, reset/revocation/deletion, migration safety, actual PostgreSQL constraints and independent scheduling/use cases. |
| 4 | Implement recurrence resolver and lineage mutations incrementally; integrate reminder configuration, workspace reads and version/idempotency behavior | G1–G3 proof evidence remains valid against actual ORM/SQL; no infinite materialization; cross-domain rollback/concurrency tests pass. |
| 5 | Frontend integration and approved reminder delivery; cross-tab/auth/proxy, accessibility, responsive/theme, performance, UX and end-to-end acceptance | Playwright, manual usability and device testing, deployment checks, backup/restore and operations validation; explicit production go decision. |

Phases 06.0 and 06.1 are authorized only within the stated boundaries; stage 2 prototypes are disposable and must not become production migrations. Existing pending decisions prohibit Django models and migrations until G1–G3 are verified and the design is explicitly cleared; this document does not weaken that gate. Prioritize a thin vertical slice after freeze instead of implementing all 41 API handlers before testing anything. Write pure tests before complex recurrence logic; build the simplest independent activity flow first, then cross-domain operations. Keep PRs small, single responsibility, CI green and acceptance criteria explicit; avoid closing implementation issues with documentation commits.

## Gate ownership
- G1: FR01 Option C approves fail-closed product behavior. Verify ambiguity detection, preview/commit parity and atomic rejection preserving draft and persisted state; obtain further product approval only if verification exposes behavior outside FR01.
- G2: ancestry clipping and permanent exclusion-range composition; design and reference tests.
- G3: bijective identity/order, finite symbolic rule coverage, query-executable ancestry and bounded query performance.
- G4: category/aggregate/session lock order, version/idempotency persistence, cursor and error protocol, delivery coordination (05.9).
- Security: actual middleware and native session rotation/revocation/delayed writes, recovery transaction/attempt semantics, rate-limit concurrency, same-origin Cookie/Set-Cookie proxy behavior; deploying requires verification.
- Deployment/operations: provider/runner, secret management, backup and restore, observability and runtime configuration remain unverified; follow OPS01–OPS10 and the current Phase 05.10 decisions.
- UX: original Figma handoff plus manual usability and accessibility validation; automated tests are not UX feedback.

**Verdict:** GO for Phase 06.0 local/CI foundations and Phase 06.1 isolated disposable verification prototypes after the final review baseline is integrated. NO-GO for schema freeze, production models/migrations, production API/auth or feature generation, provider provisioning, live deployment or issue closure. The work left is primarily verification, not another round of abstract decisions for their own sake.
