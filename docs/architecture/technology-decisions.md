# Paced — Technology Decisions

**Status:** Approved direction for Phase 05
**Scope:** Technology choices only; no application implementation, provisioning, or schema design is included.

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
- **Database design status:** DB01–DB12 are approved and documented in the [database decision register](database/decision-register.md). Final recurrence identity/lineage, split boundaries, original ordering, and effective-overlap query design remain a Phase 05.4 gate before Django models or migrations.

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

These choices establish the Phase 05 direction but do not authorize infrastructure provisioning or schema implementation before the Phase 05.4 recurrence architecture gate. Dependency installation, migrations, scaffolding, and application functionality remain separate implementation work.
