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
- Application architecture pattern

These choices establish the Phase 05 direction without selecting a schema or infrastructure configuration. Provisioning, dependency installation, migrations, scaffolding, and application functionality remain separate implementation work.
