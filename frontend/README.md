# Paced frontend — Phase 06.0 foundation

Minimal React/Vite JavaScript shell. The heading is a smoke-test target, not a
Figma implementation or a product screen. Routing, API integration,
authentication, application state, and actual components remain for the approved
feature sequence. No backend connection or deployed environment is configured.

## Run locally

Use Node.js 24.15.0 (see `.nvmrc`) and npm 11.

```sh
cd frontend
npm ci
npm run dev
```

Open the loopback URL printed by Vite. Stop the development server with Ctrl+C.

## Validate

```sh
npm run lint
npm run format:check
npm test
npm run build
npm run e2e:install
npm run test:e2e
```

Playwright needs a Chromium download; on Linux, use
`npm run e2e:install -- --with-deps` if browser system packages are missing.
The browser smoke test starts and stops its own loopback Vite preview server
against the built output. Build before running it. The unit test uses Vitest and
React Testing Library; neither test verifies product functionality.

## Boundaries

No secrets belong in frontend environment variables. Once API integration is
authorized, document public configuration and production origins separately.
There is no deployed environment or deployment workflow in Phase 06.0.

For backend setup, see [backend/README.md](../backend/README.md). Both foundation
CI workflows must pass before moving into Phase 06.1. Do not run migrations or
implement production features until the verification gates and explicit schema
freeze approval are satisfied.
