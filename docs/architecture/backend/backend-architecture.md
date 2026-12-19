# Paced V1 — Backend service architecture
**Phase 05.7 | BE01–BE07 approved | Design baseline, not implementation authorization**

Baseline: Phase 05.6 commit `e738229cc464519eaaea2b9f45ad1278e8bc3e7e`, merged into `main` by `22ccedd052a7dc62dbda83805261c1db5f219268` (41-operation API). [API](../api/openapi.yaml) · [Security](../security/security-architecture.md) · [Recurrence](../database/recurrence-architecture.md) · [Decisions](backend-decision-register.md).

D06 remains authoritative for Django app boundaries: `accounts`, `tasks`, `categories`, `reminders`, and `core`. Recurrence is an internal Tasks-domain module, not a separate Django app; workspace query composition and common helpers are Core-owned modules. The module diagram below shows logical dependencies, not additional app registrations.

## 1. System boundaries
Single Django/DRF deployment on the planned DigitalOcean App Platform, PostgreSQL authoritative, React + Vite JavaScript frontend independently hosted, same-origin API proxy as approved AUTH02. Monorepo; no microservices, event bus, generic repository, CQRS infrastructure, Redis requirement, or second recurrence implementation. No frontend calculation is authoritative for stored schedules, scopes, completion, counts, authorization or conflicts.

| Module | Owns | Does not own |
|---|---|---|
| accounts | User, account/security/session lifecycle, recovery, throttling | Task and recurrence rules; deletion coordinates domain-owned cleanup. |
| categories | Owner-scoped category CRUD and category reference lifecycle | Scheduling and recurrence interpretation. |
| tasks | Independent task CRUD, scheduling, status, duplication | Recurring identities or segment resolution. |
| tasks.recurrence | Lineage, descriptors, edges, exclusions, sparse occurrence state, resolution and scoped operations | Independent task storage; reminder persistence. |
| reminders | Exclusive-owner reminder configuration; effective configuration resolution | Calendar generation, auth or delivery policy not yet approved. |
| core.workspace | Cross-domain timeline, inbox, overdue, activity list and overview queries | Persistent models or duplicate task rules. |
| core.common | Clock, request/version/ID/token primitives, HTTP error mapping and technical persistence helpers | Domain rules, catch-all business services. |

One application use case is the top-level transaction owner. Cross-domain calls use explicit application services or selectors, not HTTP, model signals or importing another module's private implementation. A coordinating service may use lower-level write helpers within its existing transaction; it must not invoke a second independently committing use case. The application orchestration layer may depend on multiple domain modules. Avoid circular imports by locating cross-module use cases in a dedicated orchestration package, not making low-level modules depend on one another. Django ORM foreign-key declarations are persistence relationships, not permission to call arbitrary foreign domain write methods.

## 2. Request processing
1. Django middleware: request ID, trusted transport, CSRF/session handling as applicable; API no-store. Auth pre-session routes explicitly CSRF-protected; deny by default elsewhere.
2. DRF view/serializer: parse strict fields, shape, types, headers and query parameters; normalize only contract-defined semantics. Reject unknown fields; do not trust client owner IDs. Auth JSON adapters may use Django views consistent with the security contract.
3. Application command/query: explicit authenticated principal (or restricted reset/public context), use-case input, request clock, version/key where required. On writes acquire/revalidate fences, ownership, references and versions inside transaction; on reads use owner-scoped selectors and coherent snapshots.
4. Domain rules: pure computations, e.g. normalized schedule, recurrence scope, effective config and completion semantics. Service uses ORM selectors and private persistence operations; PostgreSQL constraints are final integrity protection.
5. Return typed result DTO; commit before HTTP success response or external effects. HTTP adapter translates typed domain exceptions to the existing structured error catalog; known constraint violations mapped only where semantics are established. Unexpected exceptions => generic error, sanitized logs and correlation ID; do not expose SQL/tracebacks.
6. Client invalidates affected collections and account state per API/security contract; backend response is authoritative.

Transport validation is not ownership checking, and serializer validation is not a concurrency guarantee. A version check outside the lock is advisory only. Use a bounded query range for virtual occurrences; never populate endless future tasks, never scan recurrence slots from inception on each query. Use the same resolver for preview, mutation, reads and reminder eligibility. Domain functions accept explicit inputs (clock/timezone/range) for reproducibility. Date vs UTC instant semantics follow API08.

## 3. Read/write and cross-domain patterns
- Selectors: named, owner-filtered Django ORM reads, projections and batched lookups; do not return lazy querysets across the transaction boundary for responses. Deliberate indexing and query-plan review; avoid N+1 per occurrence. Workspace uses a bounded effective-overlap query including moved-in overrides and snapshots; G3 remains a gate.
- Application services: command methods with explicit input/result; domain operations enforce invariant checks, avoid a generic CRUD service. Category deletion keeps activities Uncategorized, updates affected aggregate versions and respects snapshot/override rules. Conversion, detach and stop-repeating coordinate independent tasks and recurrence atomically. Duplicate draft and recurrence preview/options/plan are read-only and create no task.
- Recurrence: all changes through one lineage root lock; sparse states only where needed; preserve identity/ancestry, completed snapshots and source exclusions under the approved RE decisions. Preview computes allowed scopes and plan; commit validates current version, locator/context and plan; never apply stale scope. FR01 approves fail-closed rejection for ambiguous mappings; G1 detection, preview/commit parity and atomic no-write behavior remain unverified.
- Reminder configuration: task, segment or occurrence owner exclusively; occurrence configuration overrides inherited config, not additive. Schedule/status rules and recurrence operations can clear, retain or remap config under the approved scope. No background delivery, provider, snooze, history or per-occurrence job creation assumed here; delivery claims and cross-tab behavior Phase 05.9.
- Accounts: native Django sessions plus distinct security technical candidate; owner-scoped operations, exclusive account fence for revocation/deletion. Durable recovery outbox stores only approved short-lived protected payload; send outside transaction. No raw credentials or private task content in logs.
- No business rule in model save overrides, post-save/delete signals or serializers that silently write. Framework plumbing signals are not forbidden, provided no business side effects rely on them.

## 4. Quality boundaries
Use pytest for pure rule tests; pytest-django with real PostgreSQL for persistence and concurrency; DRF test utilities for the 41 operations and error/header semantics. Actual browser/proxy auth and cross-tab tests use Playwright; frontend uses Vitest + React Testing Library. GitHub Actions executes isolated CI suites later. No test outcome is inferred from diagrams.

Review the [project tree](backend-project-structure.md), [services](domain-service-catalog.md), [transactions](backend-transaction-strategy.md), [implementation sequence](backend-implementation-sequence.md) and [dependency diagram](backend-dependency-diagram.png). Phase 05 architecture decision work is complete, but this design is not cleared for schema freeze. G1–G4 and auth/session/protocol verification remain open; see the [final review gates](../review/verification-gates.md).
