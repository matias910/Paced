# Paced V1 — security configuration baseline (design only)

No actual Django settings file, secrets, env or infrastructure provisioned. Exact pinned Django/DRF version chosen at implementation; confirm supported settings and browser behavior then. See [architecture](security-architecture.md).

## Django/DRF target settings
| Setting area | Proposed production policy |
| --- | --- |
| AUTH_USER_MODEL | Custom email-based UUID user before first migration; no username/display name |
| PASSWORD_HASHERS | Argon2PasswordHasher first; other supported legacy hashers if required for migration; benchmark memory/time under peak login |
| SESSION_ENGINE | django.contrib.sessions.backends.db |
| SESSION_COOKIE_NAME | __Host-paced_session |
| SESSION_COOKIE_SECURE / HTTPONLY | True / True |
| SESSION_COOKIE_SAMESITE | Lax |
| SESSION_COOKIE_DOMAIN / PATH | None / / |
| SESSION_COOKIE_AGE | Effective expiry managed by service, absolute max 30 days; idle 7 days |
| SESSION_EXPIRE_AT_BROWSER_CLOSE | False (persistent login until server deadline; not reminder eligibility) |
| CSRF_COOKIE_NAME | __Host-paced_csrf |
| CSRF_COOKIE_SECURE / HTTPONLY | True / True |
| CSRF_COOKIE_SAMESITE / DOMAIN / PATH | Lax / None / / |
| CSRF header | X-CSRFToken (Django HTTP_X_CSRFTOKEN) |
| CSRF bootstrap | Django masked token JSON; no-store; rotate at auth state changes |
| CSRF_FAILURE_VIEW | Structured 403 CSRF_FAILED, no HTML leakage |
| Middleware | Security, session before authentication and CSRF; verify deployed order, no global exemptions |
| DRF default authentication | SessionAuthentication, owner guard including epoch/session metadata |
| DRF default permission | IsAuthenticated + owner scoped query/service; explicit isolated public auth routes |
| DRF exception mapping | structured code/message/details; session absent 403 not 401 |
| ALLOWED_HOSTS | Explicit production browser/proxy/backend hosts; no wildcard |
| CSRF_TRUSTED_ORIGINS | Exact approved HTTPS origins if necessary; preserve same-origin routing; none broad |
| CORS | No cross-origin credentials in normal deployment; if unavoidable explicit reviewed allowlist only |
| SECURE_PROXY_SSL_HEADER | Set only if infrastructure strips untrusted forwarding and supplies canonical scheme; verify end-to-end |
| HTTPS and HSTS | HTTPS everywhere deployed; enforce redirect at trusted edge; HSTS enable after verified HTTPS, no unreviewed preload/all-subdomain |
| DEBUG | False deployed; sanitized structured errors |
| Headers | Cache-Control: no-store API, CSP validated with actual React assets, frame-ancestors none, X-Content-Type-Options nosniff, Referrer-Policy suitable to prevent credential leakage |
| Logs | Redact Cookie, Set-Cookie, Authorization, X-CSRFToken, X-Reset-Grant, code, password, body, private task data; do not echo secrets |

Cookie prefix requires Secure, Path=/, no Domain; local development same-origin via Vite proxy, prefer HTTPS; explicit isolated loopback config may need different cookie names, never production. No SameSite=None shortcut. No hardcoded SECRET_KEY or keys in repository. Secret store/env for Django secret, database, email provider, recovery HMAC, rate key, AEAD key and key IDs; separate purposes, rotation/revocation runbook; no keys in frontend build. Use app-level provider auth and restricted DB role with backup/security settings later. Ensure password input max length before expensive hash, body size limit, rate gate before expensive work, no unbounded logging. Minimize raw PII in security events and TTL cleanup. Production API proxy must preserve separate Set-Cookie headers and disable caching private/auth responses, forwarded header spoofing tested.

## Proposed throttles and deadlines
Session inactivity 7d, absolute 30d, code 10m, resend 60s, max 5 invalid attempts, grant 10m. See architecture table for proposed target/IP rate limits. Configurable env settings with secure defaults reviewed before deployment; no claim exact throughput or attack resistance. Schedule expired Django session, mapping, challenges, grant, outbox and rate-bucket cleanup; cleanup cannot be relied on for expiry enforcement.

## Deployment checks still required
- Cloudflare Pages then Vercel browser origin proxy to DigitalOcean backend; exact platform routing and email worker/email provider Phase 05.10, no infrastructure purchases. Browser verify cookie flags, CSRF bootstrap after rotation, no third-party-cookie dependence, forwarding and upstream TLS. Backend direct ingress restrict/validate; CDN never cache private content. Do not trust user-supplied X-Forwarded-*.
- Secret rotation plan including invalidation of credentials if compromise; backups/restoration must not resurrect deleted account/session/grant; define retention, notify product owner of limitations before deployment.
- Credential enumeration timing and shared-IP throttles, Argon2 resource budget, cleanup jobs, data leak logs and real browsers. No untested production defaults treated as proven.
