# Paced — Technology Decisions

**Status:** Approved direction for Phase 05
**Scope:** Approved technology and architecture direction; no application implementation, infrastructure provisioning, or schema implementation is included.

## Approved application stack

- **Frontend:** React with Vite
- **Backend:** Django with Django REST Framework
- **Database engine:** PostgreSQL
- **API description:** OpenAPI
- **Containerization:** Docker
- **Automation:** GitHub Actions

## Approved architecture direction

- **Architecture pattern:** Modular monolith. The React frontend is independently hosted; one deployable Django backend contains internally modular `accounts`, `tasks`, `categories`, `reminders`, and `core` apps.
- **Business logic:** Backend-authoritative persistence and centralized business rules. The Tasks domain owns recurrence; one canonical backend recurrence-resolution service serves Timeline, Tasks, Overdue, counters, previews, and Reminders. Synchronization is cross-cutting, not a standalone service.
- **Repository and language:** Monorepo for frontend, backend, documentation, and GitHub Actions workflows. Frontend uses JavaScript; TypeScript is not selected for V1.
- **Database design status:** DB01–DB12 and recurrence decisions RE01–RE08 (Option C) are approved and documented in the [database decision register](database/decision-register.md) and [recurrence register](database/recurrence-decision-register.md). The nine-table design is a technical candidate; G1–G3 mapping, ancestry/exclusion composition, symbolic identity/order proof, and queryability verification remain before schema freeze or migrations.
- **API design status:** API01–API08 and AUTH01–AUTH08 (Option B) are approved. The [reconciled API contract](api/api-architecture.md) and 41-operation OpenAPI 3.1 document are provisional design artifacts, not production code-generation inputs. The [authentication architecture](security/security-architecture.md) records the approved session, CSRF, authorization, password, recovery, and revocation direction; it does not establish runtime or production security. Reminder delivery is documented separately under RD01–RD08; its three proposed routes remain outside the approved 41-operation OpenAPI contract. Detailed locator/plan encoding, cursor consistency, session/revocation ordering, and other derived technical proposals remain for review.

## Hosting

- **Initial frontend hosting:** Cloudflare Pages
- **Planned production frontend hosting:** Vercel
- **Backend hosting platform:** DigitalOcean App Platform
- **Managed database hosting:** DigitalOcean Managed PostgreSQL for hosted persistent environments; local and CI environments use isolated PostgreSQL.
- **Transactional email:** Resend for password-recovery messages only, not task reminders.

## Approved testing stack

- **Backend:** Pytest and pytest-django
- **Database integration:** Separate PostgreSQL test database
- **API:** Django REST Framework testing utilities
- **Frontend:** Vitest and React Testing Library
- **End-to-end:** Playwright
- **Automation:** GitHub Actions
- **Manual validation:** Exploratory, usability, and responsive testing remain mandatory.

## Authentication and authorization status

AUTH01–AUTH08 are approved and documented in the [security decision register](security/security-decision-register.md). The [technical authentication data model](security/security-data-model.md) proposes six Paced security tables plus Django's native session table; these are separate technical candidates and are intentionally not added to the existing nine-table conceptual/domain ERD. No Django models, migrations, authentication implementation, email-service configuration or sending, or infrastructure are authorized by these documents. Session/revocation concurrency, CSRF and proxy behavior, rate enforcement, recovery delivery, and deployment controls still require verification. The [security scenarios](security/security-test-scenarios.md) are acceptance plans, not executed tests or evidence of production readiness.

## Backend service architecture status

BE01–BE07 Option B are approved and documented in the [backend decision register](backend/backend-decision-register.md). The [service architecture](backend/backend-architecture.md), [domain service catalog](backend/domain-service-catalog.md), [proposed project structure](backend/backend-project-structure.md), [transaction strategy](backend/backend-transaction-strategy.md), [implementation sequence](backend/backend-implementation-sequence.md), and [dependency diagram](backend/backend-dependency-diagram.png) describe a design baseline, not a runnable backend. The existing D06 Django app boundary remains `accounts`, `tasks`, `categories`, `reminders`, and `core`: recurrence is inside the Tasks domain, while workspace reads and shared helpers belong to Core. Proposed service names, lock ordering, idempotency storage/retention, cursor snapshots, and service sequencing are derived candidates, not additional approvals or verified runtime behavior.

## Frontend architecture status

FE01–FE08 Option B are approved in the [frontend decision register](frontend/frontend-decision-register.md). The documented baseline selects a feature-based React architecture with Context and TanStack Query, React Router, a centralized Fetch client, React Hook Form, CSS Modules/design tokens, server-confirmed mutations, and Luxon utilities. See the [architecture](frontend/frontend-architecture.md), [API integration](frontend/frontend-api-integration.md), [routing and state](frontend/frontend-routing-state.md), [forms and dates](frontend/frontend-forms-and-dates.md), [design system](frontend/frontend-design-system.md), [41-operation catalog](frontend/frontend-operation-catalog.md), [FT01–FT40 scenarios](frontend/frontend-test-scenarios.md), and [dependency diagram](frontend/frontend-dependency-diagram.png). These are design choices, not generated application code or executed tests. Selected libraries are not installed; versions/package pinning, route names, history/query-state placement, cache/retry/cross-tab mechanics and DST editor details remain derived implementation proposals. D06 backend app boundaries and approved product/Figma behavior are unchanged.

## Reminder delivery architecture status

RD01–RD08 Option B are approved in the [reminder decision register](reminders/reminder-decision-register.md). The [reminder architecture](reminders/reminder-architecture.md), [delivery protocol](reminders/reminder-delivery-protocol.md), [lifecycle reconciliation](reminders/reminder-reconciliation.md), [technical-model candidates](reminders/reminder-technical-model.md), [API proposals](reminders/reminder-api-proposal.md), [RT01–RT44 scenarios](reminders/reminder-test-scenarios.md), and [delivery-flow diagram](reminders/reminder-delivery-flow.png) document design, not verified delivery behavior. The Reminders module uses the canonical Tasks recurrence resolver; issue #27–28 behavior remains authoritative, while #29–33 remain deferred.

The approved nine-table domain ERD and 41-operation OpenAPI contract are unchanged. Two temporary PostgreSQL relations and three reminder-delivery routes are derived technical candidates, not an approved schema or additions to the machine API contract. Browser continuity, display, permission and cross-tab coordination; trigger identity and cross-zone policy; bounded-query completeness; transaction/lock ordering; claim retention and cleanup; and API wire/error details remain unverified. G1–G4 remain open, and RT01–RT44 are design scenarios, not executed tests. No browser, concurrency, database, or runtime delivery tests were run; this package does not claim exactly-once display or production readiness.

## Deployment and operations architecture status

OPS01–OPS10 Option B are approved in the [operations decision register](operations/operations-decision-register.md). The [deployment architecture](operations/deployment-architecture.md), [security checklist](operations/deployment-security.md), [CI/CD release strategy](operations/cicd-release-strategy.md), [backup/restore runbook](operations/backup-restore-runbook.md), [worker and maintenance jobs](operations/operations-jobs.md), [observability and cost estimates](operations/observability-costs.md), [OP01–OP40 scenarios](operations/operations-test-scenarios.md), and [deployment topology](operations/deployment-topology.png) are design artifacts, not configured or tested infrastructure.

The selected hosted direction is DigitalOcean App Platform with DigitalOcean Managed PostgreSQL, Cloudflare Pages initially and Vercel planned for production, and Resend for transactional password recovery only. OPS02's 1 GB web capacity and worker/database sizes are benchmark candidates. The package's $30 hosted-beta and $50 Vercel examples, $17 alternative, and 96,000-request illustration have internally consistent arithmetic but are not provider quotes or measured usage. No provider account, cost, deployment, workflow, Dockerfile, environment file, or infrastructure was created.

Exact regions/runtime versions and sizing, proxy adapter and ingress trust, secret names and rotation operations, worker leases/retry/overlap, cleanup cadence, deployment gates, monitoring provider/thresholds, actual plan limits/prices, backup restoration, and post-restore deletion/revocation reconciliation remain unverified. G1–G4 and OP01–OP40 remain review/verification work; OP01–OP40 are design scenarios, not executed tests. In particular, backup restoration, deployment security, operational protocols, and recovery targets have not been tested or established.

## Decisions remaining for Phase 05

- Exact provider regions, runtime versions, web/worker/database sizing, HA plan, networking, and deployment configuration
- Proxy adapter, ingress authentication/trust mechanism, effective origin handling, and actual cookie/CSRF behavior
- Environment-variable names, secret rotation procedure, worker lease/retry policy, and cleanup/maintenance cadence
- Backup and restore targets, isolated restore evidence, post-restore deletion/revocation reconciliation, and privacy/retention policy
- Observability provider, redaction/retention policy, alert thresholds, quota limits, and cost alarms
- Current provider pricing, plan limits, taxes/usage charges, and validated cost/performance evidence

These decisions establish direction but do not authorize infrastructure provisioning, schema implementation, deployment, or production release before G1–G4 and relevant runtime/security/restore gates are reviewed and verified. Session/revocation sequencing, lock safety, rate-limit enforcement, idempotency persistence, cursor consistency, frontend integration, reminder delivery, and operational protocols remain unverified. The API, security, frontend, reminder, and operations documents are not production-ready or approved for code generation. Dependency installation, workflow configuration, migrations, scaffolding, authentication code, and application functionality remain separate implementation work.
