# Paced — Pending Architecture Decisions

**Status:** Phase 05 is in progress. This register contains unresolved technical decisions only; approved product, architecture, technology, and DB01–DB12 decisions are recorded in their respective documents and must not be reopened here.

## Phase 05.4 — Recurrence design verification gates

RE01–RE08 are approved (Option C) and documented in the [recurrence decision register](database/recurrence-decision-register.md). The supplied nine-table schema is a detailed design candidate, not an implementation contract. Keep these technical review and verification gates open:

- **G1 — Ambiguous mapping and default transitions:** Review same-date collisions across source slices, explicit anchor collisions, survivor-order conflicts, and default transitions when replacement rules span differently configured segments. Fail-closed preview is proposed; approve its UX/policy or an explicit mapping policy. Do not silently choose.
- **G2 — Ancestry and range exclusions:** Verify dormant ancestry clipping and source-coordinate range exclusions, especially permanent deletion in an indefinite series followed by extension. Preserve the distinction between stop-repeating and permanent deletion; no infinite tombstones.
- **G3 — Identity/order proof and queryability:** Prove one-to-one identity and order mapping for supported rules, finite symbolic validation of unbounded pattern combinations, query-executable ancestry composition, safe compaction, and acceptable graph depth. Validate with finite reference/property tests and long histories; UML alone is not proof.

These are technical review gates, not reopened product decisions. If resolving a gate requires behavior not covered by approved requirements, request explicit product-owner approval before encoding it. Do not freeze schema or generate migrations until gates are verified.

One canonical backend recurrence-resolution service remains the approved architecture; these decisions define its persistence and query contract, not a second resolver.

## Remaining technical choices

- **Phase 05.5 API contract:** API01–API08 are approved and documented in the [41-operation API candidate](api/api-architecture.md). Review completed-task conversion semantics, locator/plan token encoding and expiry, cursor snapshot consistency, date-filter/sort policy, and detailed error/retry behavior before implementation. Do not generate production API code.
- **Phase 05.6 authentication and security:** AUTH01–AUTH08 (Option B) are approved and documented in the [security architecture](security/security-architecture.md). Phase 05.7 must verify session creation/revocation ordering, native Django session cleanup and delayed writes, account-security lock ordering, reset/recovery transaction boundaries, and atomic rate-bucket enforcement. The proposed six-table technical authentication model remains separate from the domain ERD and is not an implementation schema.
- **Phase 05.7 backend services and transactions:** BE01–BE07 Option B are approved and documented in the [backend architecture](backend/backend-architecture.md). Service boundaries, module layout, dependency diagram, catalog and incremental sequence are design artifacts, not implementation authorization. D06 app boundaries remain unchanged: recurrence belongs to Tasks; workspace reads and shared helpers belong to Core. Proposed lock order, idempotency ledger and 24-hour retention, cursor snapshot mechanism, transaction strategy and service names remain unverified technical candidates. **G4 remains open** for lock ordering, idempotency/conflict persistence, cursor consistency, category/recurrence coordination, and auth/session/recovery integration; prove with real PostgreSQL/Django before schema freeze or production behavior.
- **Phase 05.8 frontend architecture:** FE01–FE08 Option B are approved and documented in the [frontend architecture package](frontend/frontend-architecture.md). The 41-operation catalog and FT01–FT40 scenarios are mappings/plans, not application code or executed tests. Derived candidates remain unverified: exact Settings/Account paths and URL/history placement, query lifetime/retry/cancellation and cross-tab coordination, auth/CSRF lifecycle mechanics, timezone/origin-zone and DST editor behavior, and specific cache/proxy integration. No frontend dependencies are installed or application behavior implemented.
- **Phase 05.9 reminder delivery:** delivery-claim storage, TTL/reconciliation, permission/eligibility and same-browser cross-tab coordination remain to be designed against the approved reminder requirements; do not add history, snooze or closed-app delivery.
- **Mutation and synchronization:** request cancellation and stale-response/cache isolation; synchronization and inactive-tab refresh mechanism.
- **Phase 05.9 reminder delivery:** delivery-claim storage, TTL/reconciliation, and same-browser cross-tab coordination. Open-session reminders, start-time anchoring, no history, and no snooze are approved product requirements and are not open decisions; reminder delivery routes remain outside the API machine contract.
- **Frontend routing and initialization:** unknown-route behavior and synchronous theme preference initialization. The approved themes are Light, Dark, and System, with System default and device-local persistence.
- **Phase 05.10 operations/security deployment:** same-origin proxy and cookie forwarding, secret management/rotation, email provider and recovery outbox runner, cleanup, backup retention/restoration, production observability, and concrete infrastructure configuration.

## Approved baselines — not pending decisions

- Modular monolith with an independently hosted React frontend and a single internally modular Django backend; monorepo; JavaScript (TypeScript is not selected for V1).
- PostgreSQL; DB01–DB12 and RE01–RE08 are approved. The revised nine-table recurrence candidate does not become implementation-ready until G1–G3 are verified.
- React + Vite, Django REST Framework, OpenAPI, Docker, GitHub Actions, AUTH01–AUTH08, BE01–BE07, FE01–FE08, the approved hosting direction, and the testing stack are documented in [technology decisions](technology-decisions.md).
- Product and UX decisions, approved scheduling/recurrence behavior, and Phase 06 visual, accessibility, responsive, and edge-case acceptance criteria remain authoritative; see the [developer handoff](../design/handoff.md), [recurrence specification](../requirements/recurrence-v1.md), and [UX flow sources](../ux/puml/).

Keep issues [#4](https://github.com/matias910/Paced/issues/4) and [#5](https://github.com/matias910/Paced/issues/5) open. Do not generate Django models or migrations until G1–G3 are verified and the recurrence design is explicitly cleared for implementation.

The provisional API package is under [`api/`](api/), with API01–API08 in its decision register; authentication decisions and technical proposals are under [`security/`](security/), BE01–BE07 under [`backend/`](backend/), and FE01–FE08 under [`frontend/`](frontend/). Phase 05.9 reminder delivery remains next. Neither the OpenAPI candidate nor the backend/security/frontend documentation is production-ready; no production code generation or security-readiness claim is authorized.
