# Paced

Paced is a full-stack personal task planner with scheduling, categories, recurrence and cloud synchronization.

## Project status

- Phase 01 — Complete.
- Phase 02 — Complete.
- Phase 03 — Complete.
- Phase 04.1–04.6 — Visually approved.
- Phase 04.7 — Interactive Figma prototype intentionally skipped; interactions are tested in the working application.
- Phase 04 — Product decisions reconciled and handoff merged; the original Paced vector-logo export remains a separate asset follow-up. Phase 06 edge-case and accessibility validation is documented as implementation acceptance criteria.
- Phase 05 — API01–API08 and AUTH01–AUTH08 are approved and documented as provisional Phase 05.5–05.6 contracts. Authentication is not implemented or production-security-verified; reminder delivery remains a later stage, and G1–G3 recurrence verification gates remain open.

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
- [UX flows](docs/ux/puml/)
- [Figma design](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced)

Next: Phase 05.7 backend service and concurrency design. The 41-operation API and authentication contracts are design artifacts, not implementation specifications; session/revocation ordering, recovery delivery, proxy behavior, and security controls still require implementation and deployment verification. Authentication tables are a technical candidate outside the nine-table domain ERD. Do not generate production API code, models, or migrations from these documents. G1–G3 and Phase 06 acceptance criteria remain open; this documentation does not establish production security readiness.
