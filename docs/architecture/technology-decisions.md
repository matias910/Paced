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
- **API design status:** API01–API08 are approved. The [Phase 05.5 domain API contract](api/api-architecture.md), endpoint inventory and OpenAPI 3.1 document are provisional design artifacts, not production code-generation inputs. Authentication/security is Phase 05.6; reminder delivery is Phase 05.9. Detailed locator/plan encoding, cursor consistency and other derived protocol proposals remain for review.

## Hosting

- **Initial frontend hosting:** Cloudflare Pages
- **Planned production frontend hosting:** Vercel
- **Backend hosting platform:** DigitalOcean App Platform

## Approved testing stack

- **Backend:** Pytest and pytest-django
- **Database integration:** Separate PostgreSQL test database
- **API:** Django REST Framework testing utilities
- **Frontend:** Vitest and React Testing Library
- **End-to-end:** Playwright
- **Automation:** GitHub Actions
- **Manual validation:** Exploratory, usability, and responsive testing remain mandatory.

## Decisions remaining for Phase 05

- Database hosting provider
- Email delivery provider
- Production observability
- Specific infrastructure configuration

These choices establish the Phase 05 direction but do not authorize infrastructure provisioning or schema implementation before G1–G3 are reviewed and verified. The API contract is not production-ready or approved for code generation. Dependency installation, migrations, scaffolding, and application functionality remain separate implementation work.
