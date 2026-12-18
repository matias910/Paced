# Paced — Pending Architecture Decisions

**Status:** Phase 05 is in progress. This register contains unresolved technical decisions only; approved product, architecture, technology, and DB01–DB12 decisions are recorded in their respective documents and must not be reopened here.

## Phase 05.4 — Recurrence architecture gate

The approved recurrence specification and the [database design baseline](database/decision-register.md) are authoritative. Finalize and validate these before designing recurrence migrations:

- Canonical occurrence identity and lineage across revisions, splits, detachment, and persistence; one stable identity must never transfer to a different original slot.
- Original slot order, recurrence anchors, series segment boundaries, split/stop rules, and finite-count handling across edits.
- How unchanged slots are matched and how completed state, exclusions, overrides, and historical schedule snapshots are preserved or detached when rules change.
- When virtual slots become persisted, how sparse state is associated with revisions, and how ended/stopped series remain resolvable.
- Efficient effective-overlap queries for moved occurrences, including cross-midnight and range-boundary cases, with deterministic deduplication and the approved bounded representative collection.
- Proof against the approved recurrence lifecycle and acceptance scenarios before the physical schema is considered implementation-ready.

One canonical backend recurrence-resolution service remains the approved architecture; these decisions define its persistence and query contract, not a second resolver.

## Remaining technical choices

- **API and security:** API resource/endpoint contracts; authentication/session and revocation mechanism; rate-limit thresholds; reset authorization lifetime and storage; account-deletion backup retention and restoration safeguards.
- **Mutation and synchronization:** idempotency key protocol; optimistic-version token and conflict response; transaction/locking policy; request cancellation and stale-response/cache isolation; synchronization and inactive-tab refresh mechanism.
- **Reminder delivery:** delivery-claim storage, TTL/reconciliation, and same-browser cross-tab coordination. Open-session reminders, start-time anchoring, no history, and no snooze are approved product requirements and are not open decisions.
- **Frontend routing and initialization:** unknown-route behavior and synchronous theme preference initialization. The approved themes are Light, Dark, and System, with System default and device-local persistence.
- **Operations:** database hosting provider, email delivery, production observability, and concrete infrastructure configuration.

## Approved baselines — not pending decisions

- Modular monolith with an independently hosted React frontend and a single internally modular Django backend; monorepo; JavaScript (TypeScript is not selected for V1).
- PostgreSQL; DB01–DB12 and the conceptual/logical/physical database design baseline are approved, but recurrence architecture gates implementation readiness.
- React + Vite, Django REST Framework, OpenAPI, Docker, GitHub Actions, the approved hosting direction, and the testing stack are documented in [technology decisions](technology-decisions.md).
- Product and UX decisions, approved scheduling/recurrence behavior, and Phase 06 visual, accessibility, responsive, and edge-case acceptance criteria remain authoritative; see the [developer handoff](../design/handoff.md), [recurrence specification](../requirements/recurrence-v1.md), and [UX flow sources](../ux/puml/).

Keep issues [#4](https://github.com/matias910/Paced/issues/4) and [#5](https://github.com/matias910/Paced/issues/5) open for their remaining Phase 05 work. Do not generate Django models or migrations until the recurrence architecture gate is approved.
