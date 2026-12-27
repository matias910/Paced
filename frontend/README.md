# Paced frontend — Phase 06.2 A06a authentication foundation

React + Vite (JavaScript) application shell wired to Paced's real Django
authentication backend through a same-origin development proxy.

## Implemented in A06a

- Centralized native `fetch` transport ([`src/services/api/client.js`](src/services/api/client.js)) using relative `/api/v1/` paths, `credentials: "same-origin"`, `cache: "no-store"`, `AbortSignal`, 204-safe parsing, structured backend error preservation, and `Retry-After` parsing.
- In-memory masked CSRF token handling ([`src/services/api/csrfStore.js`](src/services/api/csrfStore.js)) with rotation on register/login and no automatic replay on `403 CSRF_FAILED`.
- Authentication lifecycle provider ([`src/app/providers/AuthProvider.jsx`](src/app/providers/AuthProvider.jsx)) backed by TanStack Query with four explicit states (`initializing`, `authenticated`, `signed_out`, `unavailable`), monotonic generation stale-response guards, and private cache clearing on logout or account switch.
- React Router routes (`/` public entry, `/auth` login and registration, `/timeline` protected temporary shell) with allowlisted safe return navigation.

Visual Figma styling, design tokens, and responsive polish follow in A06b (`#175`).

## Local full-stack development

Use Node.js 24.15.0 (see `.nvmrc`), npm 11, Python 3.13, and the disposable
PostgreSQL container from `docker-compose.yml`.

### 1. Start disposable PostgreSQL and migrate `paced_dev`

```sh
docker compose up -d --wait postgres
cd backend
source .venv/bin/activate
export DJANGO_SETTINGS_MODULE=config.settings.development
export PACED_DB_NAME=paced_dev
export PACED_RATE_LIMIT_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
python manage.py migrate
python manage.py runserver 127.0.0.1:8000
```

Local development (`config.settings.development`) uses local-only HTTP cookies
(`paced_dev_sessionid` and `paced_dev_csrftoken`, `HttpOnly` session cookie,
`SameSite=Lax`, `Secure=False` for loopback HTTP only) and requires a random
`PACED_RATE_LIMIT_KEY` (never commit secrets). Production settings remain
fail-closed (`__Host-` cookies, `Secure=True`).

### 2. Start Vite with the same-origin `/api/v1` proxy

In a second terminal:

```sh
cd frontend
npm ci
npm run dev
```

Open `http://127.0.0.1:5173`. Vite proxies `/api/v1` to `http://127.0.0.1:8000`
with `changeOrigin: false` so Django receives the browser's true loopback
`Host` and `Origin` headers without introducing broad CORS rules.

## Validate

```sh
cd frontend
npm run lint
npm run format:check
npm test
npm run build
npm run e2e:install
npm run test:e2e
```

Playwright needs a Chromium download; on Linux, use
`npm run e2e:install -- --with-deps` if browser system packages are missing.
The smoke test in `e2e/smoke.spec.js` starts and stops its own loopback Vite
preview server against the built output.

## Boundaries

- Never store secrets, session keys, or CSRF tokens in `localStorage`,
  `sessionStorage`, URLs, or frontend environment variables.
- Never introduce broad CORS policies to bypass same-origin cookie and CSRF
  protection.
- For backend setup and full verification commands, see
  [backend/README.md](../backend/README.md).
