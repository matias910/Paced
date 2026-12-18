# Paced V1 — Open-session reminder delivery
**Phase 05.9 | RD01–RD08 Option B approved | Design candidate only**

Baseline: [Phase 05.8 PR #53](https://github.com/matias910/Paced/pull/53) merged as b89c4b42d84bb8f4f837f845ac9fe8e1164bc20f. Source precedence: approved [#27](https://github.com/matias910/Paced/issues/27), [#28](https://github.com/matias910/Paced/issues/28), [recurrence requirements](../../requirements/recurrence-v1.md), [Figma handoff](../../design/handoff.md), [recurrence architecture](../database/recurrence-architecture.md), [API](../api/openapi.yaml), [security](../security/security-architecture.md), [backend transactions](../backend/backend-transaction-strategy.md), [frontend routing/state](../frontend/frontend-routing-state.md).

## 1. Boundaries
Django Reminders module owns reminder configuration and delivery services, using the canonical Tasks/recurrence resolver for effective schedule, state, identity and inheritance. DB10 dedicated configuration table unchanged: one exclusively task, segment or occurrence-owned setting; effective occurrence inherits or overrides, not additive. No materialization of future instances, per-trigger background job, Redis, Celery, browser push/service-worker notification scheduler or closed-app permission. React coordinates live browser context; transport within existing protected same-origin API. Browser cannot authorize delivery from its cache or fabricate trigger times/recurrence IDs. Backend has no desktop display capability.

| Responsibility | Owner |
|---|---|
| Effective trigger discovery, validity, account-scoped admission | Backend reminder service and canonical resolver |
| Temporary observation and unique admission | PostgreSQL |
| Timer, visibility/focus, permission, display channel | Auth-scoped React coordinator |
| Same-origin live-tab signaling | BroadcastChannel (best effort) |
| Cleanup, limits, operational metrics | Phase 05.10 operations; not required for correctness |

## 2. Eligible triggers
Only existing owned pending scheduled activities with valid enabled effective reminder. Timed trigger = UTC start instant minus approved elapsed offset (0, 5, 15, 30, 60, 1440 minutes; enabled timed default 30 min). All-day remains floating date plus approved local HH:mm (off by default, suggested 09:00 when enabled); use explicit timezone to resolve as specified, never parse floating date as UTC. Cross-zone account-wide claims and all-day timezone interpretation need explicit review (see [protocol](reminder-delivery-protocol.md)); don't silently use multiple device zones as separate entitlements. Unscheduled, completed, excluded, suppressed, retired-only or removed activity never eligible. DST semantics use authoritative approved recurrence rules (gap first valid instant, fold earlier occurrence for supported rule), while all-day reminder zone/DST policy must be confirmed rather than guessed.

Discovery is bounded by trigger interval, NOT visible calendar window or Tasks representative list. Include starts outside window whose offset brings trigger inside; timed candidate start search expanded by max offset, then exact effective-trigger membership. All-day candidates from local date interval; include moved-in schedule overrides, effective inherited config and scoped exclusions using same resolver. Never enumerate indefinite history/future. Proposed window five minutes from server clock; returned triggers strictly future at initial observation. Discovery cap/batching/continuation and index/query plan remain G3/G4 gates; no silently dropping triggers beyond a cap. If incomplete, stale or unavailable, cannot authorize missed or unseen triggers. No scheduling past triggers after reopen, config changes, reconnection or completion/reopen.

## 3. Delivery flow
1. After verified session, create new document-scoped observation context (memory only; not reused across refresh). Start bounded discovery and periodic synchronization.
2. Record eligible future trigger observation on server while still strictly before trigger; maintain contiguous evidence via renewal and client live-document monitoring. Clock from server; local monotonic timers are hints.
3. At trigger, or delayed callback strictly inside grace, check live observation, current trusted auth generation and available channel. Request atomic claim. Server re-resolves authoritative pending/current effective trigger and ownership, verifies continuous evidence and grace under locks; only one grant per account logical trigger.
4. After committed grant, display immediately only in still-valid context/channel within grant deadline. No retries of uncertain grants, no after-grace display. A committed admission is not proof OS notification was shown. Focused tab uses in-app regardless of permission; inactive tab only permitted supported desktop delivery. Never claim when no usable channel known.
5. Reconcile after confirmed mutations, lifecycle/visibility changes and focus/reconnect; refresh upcoming projections but don't restore interrupted observation for already-due trigger. Cleanup short-lived technical records separately; no history UI or endpoints.

See [protocol](reminder-delivery-protocol.md), [technical data model](reminder-technical-model.md), [API proposal](reminder-api-proposal.md), [reconciliation](reminder-reconciliation.md), [test scenarios](reminder-test-scenarios.md), [diagram](reminder-delivery-flow.png), [decision register](reminder-decision-register.md).

## 4. Limits and outstanding gates
Background timers may be throttled, frozen or stopped; exact delivery time and continuously open evidence cannot be guaranteed by client timers, heartbeat, page lifecycle event or server token alone. Browser closure, suspension and short unobserved interruption can be indistinguishable; implement conservative best-effort evidence and skip whenever continuity is uncertain, validate actual browser behavior; no claim of mathematically perfect closed-app detection. Account-wide atomic admission does not establish exactly-once display or recall an already displayed alert. Race with mutation/logout after grant commit is unavoidable across network/browser; client checks context and expiry and suppresses known invalidation, server linearizes admission with domain mutations, no long-held locks across display.

G1–G4, canonical trigger identity, cross-zone policy, observation threshold, finite query completeness/performance, lock safety, account/session ordering, cleanup and real browser behavior remain gates. No production schema freeze or API generation; Phase 05.10 design may proceed.
