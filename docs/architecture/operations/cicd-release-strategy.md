# Paced — CI/CD, migrations and release controls
OPS03/OPS07 approved. Docs changes do not implement code or configure workflows.

## 1. CI and promotion
Branch from current main, small focused PR with issue acceptance criteria. Require review/owner authorization and green appropriate checks before merge. Restrict main deployment secrets; PR builds untrusted, no production credentials or privileged code from fork. Pin dependencies and workflow actions to reviewed versions; minimal token permissions, deterministic lockfile installs. Protect deploy environment and ensure single in-flight promotion per environment, avoid native provider auto-deploy bypassing release gates. No automatic production on arbitrary push.

| Stage | Required outcome |
|---|---|
| PR checks | Formatting/lint, dependency/install reproducibility, code/build checks, docs/contract mappings as relevant. |
| Backend | pytest pure rule tests, pytest-django actual isolated PostgreSQL constraints and independent-connection concurrency tests, DRF API/security fixtures, no live email. |
| Frontend | Vitest/RTL query/error/form/auth/theme behavior; Vite build; Playwright relevant integration flows. |
| Merge approval | Scope, review, acceptance criteria and all required checks green; unresolved gates not waived. |
| Staging | Build compatible release artifacts from exact commit, deploy isolated backend/frontend, migrations as authorized, proxy/CSRF and health smoke/realistic E2E. |
| Production | Explicit promotion approval, validated restore/rollback and deployment checks, exact compatible artifact/revision, post-release smoke and monitoring. |

Use immutable image digest/revision or provably identical pinned build for promotion. Monorepo paths for frontend/backend, shared dependencies and workflow changes considered in trigger filters. No deployment until gate-specific approval in Phase 05.11/06. No CI tests currently implemented/executed. Test data never production, CI database disposable. Manual Figma usability/responsive/a11y checks and real browser/proxy testing mandatory, not replaced by unit tests.

## 2. Migration strategy
No Django models or migrations until recurrence schema freeze authorized. Custom UUID/email user strategy defined before first migration. At implementation use consistent PostgreSQL schema/extension support, verify migration plan, fresh build and upgrade path with test DB. Production release preflight: check G1–G4 and relevant security/restore proof; backups/restoration, DB free space and locks, compatibility across old/new frontend/API and worker; release plan and rollback approved. Run migrations once through a controlled App Platform deployment job or explicit single authorized release job with DDL credential, not in every web startup or every worker. Confirm provider pre-deploy failure blocks promotion. Serialization/lock timeouts, non-destructive expand/contract where necessary, avoid old code accessing incompatible schema during rolling deploy; if incompatible use maintenance window, stop workers/writes, execute plan then verify. Data migrations reviewed and bounded; no unapproved destructive reset or automatic fake migration. Keep release notes/DB revision metadata and smoke results.

## 3. Rollback
If build or migration fails, block promotion; inspect exact schema/transaction outcome and logs, never blindly retry partial/manual changes. If release fails after migration, route to prior artifact only if schema compatible, otherwise isolate/maintenance and forward-fix or verified restore (data loss decision explicit). Application rollback does not reverse DB migration. Restore never point old/new service directly at unsanitized backup. Coordinate frontend/backend/worker compatibility; preserve API versions and cookie security. Health check requires app readiness; do not expose credentials or detailed dependency errors. Stop rollout/worker if sensitive behavior inconsistent; after rollback verify login/logout, key DB/read path, worker safety, frontend no-store and error rates. Cost and temporary resources cleanup checked post-release. See [restore runbook](backup-restore-runbook.md) and [scenarios](operations-test-scenarios.md).
