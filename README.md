# Paced

Paced is a full-stack personal task planner with scheduling, categories, recurrence and cloud synchronization.

## Project status

- Phase 01 — Complete.
- Phase 02 — Complete.
- Phase 03 — Complete.
- Phase 04.1–04.6 — Visually approved.
- Phase 04.7 — Interactive Figma prototype intentionally skipped; interactions are tested in the working application.
- Phase 04 — Product decisions reconciled and handoff merged; the original Paced vector-logo export remains a separate asset follow-up. Phase 06 edge-case and accessibility validation is documented as implementation acceptance criteria.
- Phase 05 — API01–API08 domain contract documented as a provisional Phase 05.5 candidate. Authentication and reminder delivery remain separate stages; G1–G3 recurrence verification gates remain open.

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
- [UX flows](docs/ux/puml/)
- [Figma design](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced)

Next: Phase 05.6 security and authentication design. The Phase 05.5 API contract remains provisional; detailed protocol proposals require review, authentication and reminder delivery are separate stages, and G1–G3 remain recurrence review/verification gates. Do not generate production API code or implement the recurrence schema from these documents. Phase 06 acceptance criteria remain open until verified.
