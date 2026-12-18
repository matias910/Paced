# Paced

Paced is a full-stack personal task planner with scheduling, categories, recurrence and cloud synchronization.

## Project status

- Phase 01 — Complete.
- Phase 02 — Complete.
- Phase 03 — Complete.
- Phase 04.1–04.6 — Visually approved.
- Phase 04.7 — Interactive Figma prototype intentionally skipped; interactions are tested in the working application.
- Phase 04 — Product decisions reconciled and handoff merged; the original Paced vector-logo export remains a separate asset follow-up. Phase 06 edge-case and accessibility validation is documented as implementation acceptance criteria.
- Phase 05 — API01–API08, AUTH01–AUTH08, BE01–BE07, FE01–FE08, RD01–RD08, and OPS01–OPS10 Option B are approved. Phase 05.5–05.10 architecture is documented, not runtime-verified; Phase 05.11 final architecture review is next. G1–G4 remain verification gates, and no production-security readiness is claimed.

## Documentation

- [Developer handoff](docs/design/handoff.md)
- [Component inventory](docs/design/components.md)
- [Design tokens](docs/design/tokens.css)
- [V1 design brief](docs/design/figma-v1-brief.md)
- [Approved recurrence specification](docs/requirements/recurrence-v1.md)
- [Pending architecture decisions](docs/architecture/pending-decisions.md)
- [Approved technology decisions](docs/architecture/technology-decisions.md)
- [Database design package](docs/architecture/database/)
- [Database decision register](docs/architecture/database/decision-register.md)
- [Conceptual ERD](docs/architecture/database/conceptual-model.png)
- [Logical ERD](docs/architecture/database/logical-model.png)
- [Physical ERD](docs/architecture/database/physical-model.png)
- [Database data dictionary](docs/architecture/database/data-dictionary.md)
- [Database constraints and indexes](docs/architecture/database/database-constraints.md)
- [Recurrence architecture candidate](docs/architecture/database/recurrence-architecture.md)
- [Recurrence decision register (RE01–RE08)](docs/architecture/database/recurrence-decision-register.md)
- [Recurrence resolution flow](docs/architecture/database/recurrence-resolution-flow.png)
- [Recurrence verification scenarios](docs/architecture/database/recurrence-test-scenarios.md)
- [API architecture candidate](docs/architecture/api/api-architecture.md)
- [API endpoint inventory](docs/architecture/api/api-endpoints.md)
- [OpenAPI 3.1 candidate](docs/architecture/api/openapi.yaml)
- [API error catalog](docs/architecture/api/api-error-catalog.md)
- [API examples](docs/architecture/api/api-examples.md)
- [API request/response fixtures](docs/architecture/api/api-example-fixtures.json)
- [API documentation validator](docs/architecture/api/validate-examples.py)
- [API decision register](docs/architecture/api/api-decision-register.md)
- [Authentication and authorization architecture](docs/architecture/security/security-architecture.md)
- [Authentication decision register](docs/architecture/security/security-decision-register.md)
- [Authentication technical data model](docs/architecture/security/security-data-model.md)
- [Security configuration baseline](docs/architecture/security/security-configuration.md)
- [Security acceptance and regression scenarios](docs/architecture/security/security-test-scenarios.md)
- [Backend service architecture](docs/architecture/backend/backend-architecture.md)
- [Backend decision register (BE01–BE07)](docs/architecture/backend/backend-decision-register.md)
- [Domain service catalog](docs/architecture/backend/domain-service-catalog.md)
- [Backend project structure](docs/architecture/backend/backend-project-structure.md)
- [Backend transaction strategy](docs/architecture/backend/backend-transaction-strategy.md)
- [Backend implementation sequence and gates](docs/architecture/backend/backend-implementation-sequence.md)
- [Backend dependency diagram source](docs/architecture/backend/backend-dependency-diagram.puml) and [export](docs/architecture/backend/backend-dependency-diagram.png)
- [Frontend architecture](docs/architecture/frontend/frontend-architecture.md)
- [Frontend decision register (FE01–FE08)](docs/architecture/frontend/frontend-decision-register.md)
- [Frontend API integration contract](docs/architecture/frontend/frontend-api-integration.md)
- [Frontend routing and state](docs/architecture/frontend/frontend-routing-state.md)
- [Frontend forms and date handling](docs/architecture/frontend/frontend-forms-and-dates.md)
- [Frontend design system and responsive behavior](docs/architecture/frontend/frontend-design-system.md)
- [41-operation frontend catalog](docs/architecture/frontend/frontend-operation-catalog.md)
- [Frontend acceptance scenarios (FT01–FT40)](docs/architecture/frontend/frontend-test-scenarios.md)
- [Frontend dependency diagram source](docs/architecture/frontend/frontend-dependency-diagram.dot) and [export](docs/architecture/frontend/frontend-dependency-diagram.png)
- [Reminder delivery architecture](docs/architecture/reminders/reminder-architecture.md)
- [Reminder decision register (RD01–RD08)](docs/architecture/reminders/reminder-decision-register.md)
- [Reminder delivery protocol](docs/architecture/reminders/reminder-delivery-protocol.md)
- [Reminder lifecycle reconciliation](docs/architecture/reminders/reminder-reconciliation.md)
- [Reminder technical-model candidates](docs/architecture/reminders/reminder-technical-model.md)
- [Reminder API proposals](docs/architecture/reminders/reminder-api-proposal.md)
- [Reminder design scenarios (RT01–RT44)](docs/architecture/reminders/reminder-test-scenarios.md)
- [Reminder delivery-flow source](docs/architecture/reminders/reminder-delivery-flow.dot) and [export](docs/architecture/reminders/reminder-delivery-flow.png)
- [Deployment and operations architecture](docs/architecture/operations/deployment-architecture.md)
- [Operations decision register (OPS01–OPS10)](docs/architecture/operations/operations-decision-register.md)
- [Deployment security checklist](docs/architecture/operations/deployment-security.md)
- [CI/CD and release strategy](docs/architecture/operations/cicd-release-strategy.md)
- [Backup and restore runbook](docs/architecture/operations/backup-restore-runbook.md)
- [Observability and cost estimates](docs/architecture/operations/observability-costs.md)
- [Recovery worker and maintenance jobs](docs/architecture/operations/operations-jobs.md)
- [Operations design scenarios (OP01–OP40)](docs/architecture/operations/operations-test-scenarios.md)
- [Deployment topology source](docs/architecture/operations/deployment-topology.dot) and [export](docs/architecture/operations/deployment-topology.png)
- [UX flows](docs/ux/puml/)
- [Figma design](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced)

Next: Phase 05.11 final architecture review. OPS01–OPS10 and the Phase 05.10 package record approved direction, not configured or verified services. DigitalOcean Managed PostgreSQL and Resend (password recovery only) are selected; exact hosting configuration remains open. Hosted beta and Vercel cost arithmetic was checked, but the figures are planning examples, not current-price verification or quotes. No provider accounts, workflows, deployment files, infrastructure, or costs were created. Preserve D06, the nine-table domain ERD, 41-operation OpenAPI contract, and existing implementation acceptance criteria. Keep issues #4 and #5 open; preserve #27–28 and keep #29–33 deferred. G1–G4, deployment security, backup restoration, operational protocols, and runtime behavior remain unverified. OP01–OP40 are design scenarios, not executed tests. Do not infer production readiness.
