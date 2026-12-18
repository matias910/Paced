# Paced — security architecture decision register

All AUTH01–AUTH08 approved Option B. DB01–DB12, RE01–RE08 and API01–API08 remain approved.

| ID | Approved | Contract |
| --- | --- | --- |
| AUTH01 | B | Django database-backed sessions; no JWT or refresh tokens for V1 web app. |
| AUTH02 | B | Same-origin browser API access through proxy, separate physical frontend/backend deployment. |
| AUTH03 | B | Argon2id via Django, existing email/password policy retained. |
| AUTH04 | B | Server-side idle and absolute expiration, revocation. Proposed 7-day idle/30-day absolute accepted with architecture. |
| AUTH05 | B | Six-digit recovery code, temporary reset-only authorization. Existing 10m, 60s, five failures retained; proposed 10m grant. |
| AUTH06 | B | Owner-based authorization, no customer-facing RBAC. |
| AUTH07 | B | Layered CSRF/origin/cookie security, distinct 403 error codes for missing session/CSRF/forbidden; updates API contract. |
| AUTH08 | B | Targeted throttling, transactional hard deletion and revocation. |

Derived technical proposals for review: account epoch and session mapping, CSRF bootstrap/masked token, host-prefix cookie names, HMAC recovery challenge digests and keyed rate buckets, encrypted short-lived email outbox, reset-only opaque credential header, shared/exclusive account fence, POST account delete action, exact initial throttles and client auth-generation invalidation. See [architecture](security-architecture.md), [storage](security-data-model.md), [configuration](security-configuration.md), [tests](security-test-scenarios.md), [updated API](../api/openapi.yaml).
Existing issue #6 requires registration auto-login; neutral rejection does not imply success/rejection indistinguishability. No email verification approved in V1; review before public launch. No new user feature authorized. Deployment and real implementation verification remain later phases, G1–G3 open.
