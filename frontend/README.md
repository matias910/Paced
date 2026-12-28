# Paced frontend — Phase 06.2 A06b Figma authentication UI

React + Vite (JavaScript) application wired to Paced's real Django
authentication backend through a same-origin development proxy, styled to match
the approved Paced Figma authentication screens in both Light and Dark themes.

## Implemented in A06a + A06b

- **API transport & CSRF (A06a):** Centralized native `fetch` client ([`src/services/api/client.js`](src/services/api/client.js)) with relative `/api/v1/` paths, `credentials: "same-origin"`, `cache: "no-store"`, `AbortSignal`, 204-safe parsing, memory-only masked CSRF token rotation, and no automatic replay on `403 CSRF_FAILED`.
- **Auth lifecycle (A06a):** [`AuthProvider`](src/app/providers/AuthProvider.jsx) + TanStack Query with `initializing` / `authenticated` / `signed_out` / `unavailable` states, monotonic generation stale-response guards, private cache clearing on logout/account switch, and safe allowlisted return navigation.
- **Figma Auth UI & Theme system (A06b):**
  - Styling uses **Tailwind CSS v4** (`@tailwindcss/vite`) bound to Paced's semantic design tokens in [`src/styles/tokens.css`](src/styles/tokens.css) + [`src/styles/global.css`](src/styles/global.css) _(product-owner-approved deviation from FE06 CSS Modules, preserving all semantic light/dark tokens and Figtree + Phosphor icons)_.
  - Synchronous pre-paint theme bootstrap ([`public/theme-init.js`](public/theme-init.js)) + [`ThemeProvider`](src/app/providers/ThemeProvider.jsx) (`System` default, `Light` / `Dark` / `System`, device-local persistence in `localStorage` under `paced-theme`, preserved across logout).
  - Responsive split brand panel (desktop & tablet landscape) with the original Paced vector SVG logo and interactive **"Your day"** preview card (`AuthPreviewCard`), plus centered single-column layout on tablet portrait & mobile.
  - Login (`Welcome back.`, `Show`/`Hide` password toggle, honest `Forgot password?` A08 notice) and 2-step Sign Up (`Find your pace.` → `Make it yours.`, email/password/confirmation only per H07).

## Local full-stack development

Use Node.js 24.15.0 (see `.nvmrc`), npm 11, Python 3.13, and the disposable
PostgreSQL container from `docker-compose.yml`.

### 1. Start disposable PostgreSQL and migrate `paced_dev`

```sh
docker compose up -d --wait postgres
cd backend
source .venv/bin/activate
set -a && source .env && set +a
export DJANGO_SETTINGS_MODULE=config.settings.development
export PACED_DB_NAME=paced_dev
export PACED_RATE_LIMIT_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
python manage.py migrate
python manage.py runserver 127.0.0.1:8000
```

Local development (`config.settings.development`) uses local-only HTTP cookies
(`paced_dev_sessionid` and `paced_dev_csrftoken`, `HttpOnly` session cookie,
`SameSite=Lax`, `Secure=False` for loopback HTTP only) and requires a random
`PACED_RATE_LIMIT_KEY`. Production settings remain fail-closed (`__Host-`
cookies, `Secure=True`).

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

`npm run test:e2e` runs deterministic Playwright tests (`e2e/smoke.spec.js` and
`e2e/auth-ui.spec.js`) against the built Vite preview bundle with mocked API
responses for isolated CI. For full-stack browser verification, run the local
Django + disposable PostgreSQL + Vite stack above and test against
`http://127.0.0.1:5173`.

## Boundaries

- Never store credentials, session keys, or CSRF tokens in `localStorage`,
  `sessionStorage`, URLs, or frontend environment variables (only the
  non-sensitive `paced-theme` preference is stored locally).
- Never introduce broad CORS policies to bypass same-origin cookie and CSRF
  protection.
- For backend setup and full verification commands, see
  [backend/README.md](../backend/README.md).
