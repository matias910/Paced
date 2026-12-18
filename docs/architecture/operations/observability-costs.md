# Paced — Operability and planning costs
OPS10 approved, amounts are planning estimates from provider list prices reviewed 2026-12-18, not subscribed services or guaranteed bills.

## 1. Observability
Start with App Platform and DB built-in metrics/logs, structured backend logs, external HTTPS availability check and sanitized error monitoring (provider selection remains pending). Separate staging/prod and public status/health endpoint returns only minimal status, no private details. Monitor CPU/memory, restart/OOM, DB connections/storage/locks and latency, request errors and p95, recovery outbox lag/failures/quota, cleanup duration/backlog, auth/throttle anomaly counts, reminder claim conflict/expiry aggregate rates (not delivery history), gateway status/no-store, deploy/migration failures, uptime and costs. Do not imply OS notification display from admission counts. Never record task content, bodies, code, tokens, cookies, passwords, private URL/query data, grant/locator refs, recipient addresses, raw SQL parameter values or private account identifiers in external telemetry. Use redacted correlation IDs, minimal aggregate event metadata, limited access and retention; exact policy/provider approval pending. No browser error collector capturing form values/DOM replay.

Candidate alerts: consecutive failed availability checks, sustained resource saturation, DB storage headroom, abnormal error increase, recovery lag approaching code deadline, cleanup backlog, outbox failures/quota, security weirdness, spending thresholds. Measure baselines before fixing thresholds (e.g. 80% resource warning, not an SLA); classify transient vs incident and avoid alert spam. Operator investigates via provider console, checks recent releases and DB state, may halt rollout/unsafe worker, rollback only compatible artifacts, restore per runbook. Record sanitized incident decisions and follow-up. External uptime monitoring does not prove auth or recurrence correctness. Budget for restore drills and provider usage.

## 2. Base monthly estimate (USD)
| Component | Initial hosted beta | Commercial Vercel example |
|---|---:|---:|
| DigitalOcean web 1 GiB shared fixed | 10 | 10 |
| Managed PostgreSQL single-node starter | 15 | 15 |
| Outbox worker 512 MiB candidate | 5 | 5 |
| Frontend | 0 (Cloudflare Pages) | 20 (Vercel Pro) |
| Resend free allowance | 0 | 0 |
| Base total | 30 | 50 |

Local/CI-first: no hosted app/db/worker until approved provisioning, local resources and possible CI limits still apply. Previously discussed $17 development example ($5 web + $7 dev DB + $5 worker) is a disposable alternative, not approved OPS01/OPS02 hosted target; no persistent real-user data there. Staging independent, may be temporary, billed separately. HA DB starter documented at least $60/mo primary+standby, not selected. Single-node plan not HA, confirm actual region/SKU charges and taxes before purchase. Estimate excludes domain/DNS costs, scheduled job runtime, restore clones, staging, data transfer, monitoring, paid e-mail, taxes/FX, usage overage. No costs incurred by writing design.

Cloudflare Pages Functions free quota currently 100k requests/day shared with Workers; static requests excluded when routed appropriately. 15s poll ~= 240/hour per active browser for one request stream, multiply by discovery/observe and other routes/tabs; e.g. two requests per poll and 200 browsers active one hour ~=96k requests, before normal API usage. Candidate batching/sync intervals and focus coordination are essential; measure actual use, avoid quotas preventing legitimate service, adjust plan/timing only consistent with reminder requirements. Vercel Hobby personal non-commercial only; Pro $20/mo starting, confirm terms, seat and metering before monetization. Resend free 3k/mo and 100/day; recovery throttling and neutral user experience when quota/rate limit reached. App Platform jobs billed while running; worker continuous. Backup restore cluster billed while exists. GitHub Actions standard hosted public runners free per current docs; check repo visibility, actual plan allowances, artifact storage and budgets before enabling.

## 3. Provider source references (reviewed 2026-12-18)
- DigitalOcean App Platform: https://www.digitalocean.com/pricing/app-platform
- PostgreSQL plans: https://docs.digitalocean.com/products/databases/postgresql/details/pricing/
- DB types/trusted sources: https://docs.digitalocean.com/products/app-platform/how-to/manage-databases/
- Jobs and minimum 15-minute cron: https://docs.digitalocean.com/products/app-platform/how-to/manage-jobs/
- Workers: https://docs.digitalocean.com/products/app-platform/how-to/manage-workers/
- Backups: https://docs.digitalocean.com/products/databases/postgresql/how-to/restore-from-backups/
- Cloudflare Pages Functions pricing/routing: https://developers.cloudflare.com/pages/functions/pricing/ and https://developers.cloudflare.com/pages/functions/routing/
- Vercel plan and proxy: https://vercel.com/pricing ; https://vercel.com/docs/plans/hobby ; https://vercel.com/docs/routing/rewrites
- Resend pricing: https://resend.com/pricing
- GitHub Actions billing: https://docs.github.com/en/actions/concepts/billing-and-usage

Use these provider docs to verify current price/features again before implementation/provisioning. None of these sources proves Paced's configuration or runtime performance.
