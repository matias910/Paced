# Paced V1 — Deployment and operations architecture
**Phase 05.10 | OPS01–OPS10 Option B approved | Design only**

Source baseline: [Phase 05.9 PR #54](https://github.com/matias910/Paced/pull/54) merged as 1ca70e1e5ab6c9c6f6ab56b6afab94e350c31a16. [Architecture decisions](../technology-decisions.md), [backend](../backend/backend-architecture.md), [frontend](../frontend/frontend-architecture.md), [security](../security/security-architecture.md), [reminders](../reminders/reminder-architecture.md) remain authoritative. [Decision register](operations-decision-register.md).

## 1. Topology
React/Vite JavaScript static build hosted on Cloudflare Pages initially; planned Vercel deployment later. Same-origin /api/v1 proxy over TLS to Django REST Framework on DigitalOcean App Platform. Single internally modular deployable Django codebase with distinct web and recovery-email worker runtime components, plus deploy-time migration and scheduled maintenance jobs using compatible code. PostgreSQL authoritative, hosted via DigitalOcean Managed PostgreSQL once hosted persistent environment required. No Redis, Celery, Kubernetes, object storage or background task-reminder delivery requirement. Recovery email is separate from open-session task reminders. No provider account creation, infrastructure resource or payment now.

| Component | Initial target |
|---|---|
| Frontend | Cloudflare Pages static + API-only Functions; Vercel later with tested proxy. |
| Django API | Docker, Gunicorn WSGI, 1 GB shared fixed single container candidate. |
| Recovery outbox | Same Django image/compatible revision, separate lightweight continuously running worker, proposed 512 MiB pending memory benchmark. |
| DB | Managed PostgreSQL Standard starter single node, 1 GiB minimum candidate, not HA. |
| CI/local | Real isolated PostgreSQL, same supported major as deployment, Docker Compose local. |
| Maintenance | App Platform deployment job for controlled migrations; scheduled cleanup jobs. |
| Email | Resend transactional verified sender. |
| Observability | Provider metrics/logs, external uptime/error monitoring with redaction. |

Region: choose supported DigitalOcean region where app and DB co-locate; verify latency from Colombia/target user base, availability, price and trusted networking before provisioning. No exact region, domain, certificate or runtime major locked. App/DB connectivity through private/trusted sources where supported, TLS certificate validation and least privilege. App Platform prepares a container image from pinned dependencies and compatible runtime; deploy with nonroot user, production WSGI server, bounded resources/timeout and graceful shutdown; no dev server. Static frontend compiled separately; no private env or task data in build. Persistent data solely DB; container filesystem ephemeral, don't store durable backups or credentials there. Management jobs and worker share release artifact/config as appropriate; distinct least-privilege access. Single-node availability is a deliberate initial cost trade-off, not public launch SLA.

## 2. Environment isolation
| Environment | Target | Data and access |
|---|---|---|
| Local | Docker Compose PostgreSQL/backend with Vite dev server/proxy | Synthetic data, loopback-only settings, local secrets ignored; developer can rebuild. |
| CI | Ephemeral PostgreSQL service and isolated backend/frontend tooling | Test fixtures only, no deployed credentials or real email. |
| Staging | Temporary dedicated DO app/managed PG and dedicated frontend hostname | Synthetic/test accounts, independent keys and DB, Resend restricted test sender/recipients. Destroy only after confirming no needed evidence. |
| Production | Dedicated app, DB, frontend domain, outbox and maintenance | Real users only after explicit release; separate secrets/backups/log access. |

Preview builds public illustrative-only or point to separate explicitly authorized staging, never production API; default fail closed. Separate database credentials, namespaces, keys, origins, provider deploy tokens, sender identities and budget scopes as available. Don't share staging/prod clusters for cost savings or clone production private datasets into test. Local Docker/CI can be initialized only under implementation authorization, not this doc. No persistent paid staging required while local work is sufficient. Production plan choice and commercial terms verified before release.

## 3. Dependencies and configuration
Pin Python, Django/DRF, PostgreSQL major, Node and JS dependencies at implementation using supported releases and lockfiles; verify Argon2 memory and concurrent requests against 1 GB budget. Use same PostgreSQL extensions/locale/timezone in CI as deployment where supported; no SQLite as concurrency proof. Define resource/timeouts and health checks after measuring. Set UTC server/DB, explicit IANA zones in app. Separate migration and runtime DB privileges; grant only needed DML/service constraints, use authorized DDL job, credentials never frontend. No direct public database ingress. Admin access controlled with MFA/least privilege; DNS and certificate handling documented in release checklist.

See [gateway/secrets](deployment-security.md), [CI/CD](cicd-release-strategy.md), [worker and cleanup](operations-jobs.md), [recovery](backup-restore-runbook.md), [monitoring](observability-costs.md), [scenarios](operations-test-scenarios.md), [diagram](deployment-topology.png). GO for 05.11 review; NO-GO for production code, schema freeze, provider provisioning or release while G1–G4 and runtime gates open.
