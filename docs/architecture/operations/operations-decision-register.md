# Paced — Deployment and operations decisions
Phase 05.10 | Approved 2026-12-18

| ID | Option | Approved decision | Consequence |
|---|---|---|---|
| OPS01 | B | DigitalOcean Managed PostgreSQL | Hosted environments with durable data use managed PostgreSQL; local/CI isolated PostgreSQL. |
| OPS02 | B | 1 GB App Platform container | Initial Django web-service capacity candidate to benchmark. |
| OPS03 | B | Local, CI, staging and production isolation | No production data/credentials in local, CI or previews. |
| OPS04 | B | Same-origin API proxy | Cloudflare Pages initially, Vercel planned; preserve AUTH02. |
| OPS05 | B | Resend | Transactional password recovery email, not reminder delivery. |
| OPS06 | B | Outbox worker + scheduled cleanup | Same monolith code, distinct runtime process and cleanup jobs. |
| OPS07 | B | GitHub Actions + controlled deployment | Verified PRs, isolated integration, explicit production promotion. |
| OPS08 | B | Provider-managed secrets and environment variables | Separate environments and key purposes; no secrets in browser/commits. |
| OPS09 | B | Managed backups + restoration verification | Isolated restore tests and safe account/session recovery gate. |
| OPS10 | B | Lightweight managed observability | Provider metrics/logs, availability and error monitoring, cost alarms. |

Existing stack and DB/RE/API/AUTH/BE/FE/RD approvals remain unchanged. Choices below are candidates, not provisioning approval: exact region, runtime versions, worker size, proxy adapter and ingress trust mechanism, environmental variable names, cleanup intervals, recovery/restore targets and deletion reconciliation, monitoring provider/thresholds, plan limits and cost estimates. No new product feature or runtime evidence. G1–G4 remain open.
