# Paced V1 — Frontend architecture
**Phase 05.8 | FE01–FE08 Option B approved | Documentation, not production implementation**

Baseline: merged [Phase 05.7 PR #52](https://github.com/matias910/Paced/pull/52), main commit bd6a9b3ad38e7fdd48cd258fd901d40bd01ddd89. The 41-operation [OpenAPI](../api/openapi.yaml), [backend architecture](../backend/backend-architecture.md), [security architecture](../security/security-architecture.md), [recurrence architecture](../database/recurrence-architecture.md), [Figma handoff](../../design/handoff.md) and [recurrence requirements](../../requirements/recurrence-v1.md) remain the design authorities. No change to D06 backend app ownership. See [decision register](frontend-decision-register.md).

## 1. Structure
One React JavaScript SPA built with Vite; independently hosted, same-origin browser API proxy to Django as approved AUTH02. Existing Cloudflare Pages initial/Vercel planned production and DigitalOcean App Platform backend unchanged. No Next.js, TypeScript migration, Redux requirement, WebSocket infrastructure, mobile-native framework, offline mutation queue or service worker private caching. Public landing uses illustrative data only.

- app: bootstrap, providers, route/layout composition, session reset boundary.
- features: landing, auth/account, timeline, tasks/shared task editor, categories (within Tasks UI), recurrence (UI controls only), reminders (configuration and later delivery interface), settings. Feature adapters orchestrate approved UI operations.
- components: shared accessible UI primitives and layout; no domain-specific data fetching in primitives.
- services: transport, query keys and domain API wrappers; hooks owned by feature unless truly reusable.
- styles: Figma tokens and global foundations; CSS Modules for components.
- utils: explicit date/serialization/validation helpers. Avoid catch-all business logic or repeating backend recurrence rules.

Use local state for ephemeral controls, React Hook Form for editor state, Context for small shared client lifecycle concerns, TanStack Query for server state. No mirroring query data into global Context, no second client-side task database. Dependencies go from route/feature to shared primitives/services, not vice versa; cross-feature orchestration belongs at route/workspace composition boundary. Backend authoritative for task/occurrence identity, effective schedules, scope eligibility, status, counts, sorting membership, authorization and mutation effects.

## 2. State flow
React Router selects public/protected layouts; auth bootstrap resolves current account before private rendering. Query provider isolated by owner and client auth generation; domain API wrappers consume transport and validated contract context. Server replies are projections, not PostgreSQL entities. Views render query data or explicitly labeled loading/stale/unavailable/error states. User intent flows to mutation/plan hooks and API; successful server result triggers affected-query invalidation. Never calculate permanent changes to recurring activities client-side.

The task editor is shared across create/edit/duplicate and occurrence edit. Keep UI drafts separate from committed query data, preserve drafts on recoverable failure, reset only when opening a different intent or completing/discarding that intent. Responsive presentation changes do not change mutation semantics.

## 3. Proposed project layout
```text
frontend/
  public/
  src/
    app/
      providers/
      router/
      bootstrap/
    assets/
    components/
      ui/
      layout/
    features/
      landing/
      auth/
      timeline/
      tasks/
        editor/
      categories/
      recurrence/
      reminders/
      settings/
    services/
      api/
      queries/
    hooks/
    styles/
    utils/
      dates/
    main.jsx
  tests/
    unit/
    integration/
    contract/
  package.json
  vite.config.js
```

Illustrative; no directories or code generated in this phase. Each feature may contain its own UI, query/mutation hooks, form mappings and tests. Account screens may live in auth or settings as a module boundary choice. Domain service names should align with OpenAPI operation IDs without duplicating endpoints. Do not create a separate route merely because a feature directory exists. Use small vertical slices rather than scaffold unused files.

## 4. Verification and scope
[Routing and state](frontend-routing-state.md), [API integration](frontend-api-integration.md), [41-operation client inventory](frontend-operation-catalog.md), [forms and dates](frontend-forms-and-dates.md), [UI architecture](frontend-design-system.md), [test scenarios](frontend-test-scenarios.md) and [dependency diagram](frontend-dependency-diagram.png) specify the frontend candidate. Vitest + React Testing Library, Playwright, actual browser/device/usability checks remain required. Reminder delivery coordination remains Phase 05.9, proxy/hosting behavior Phase 05.10. G1–G4 remain open and neither schema nor API is production-ready. GO for 05.9 design, NO-GO for production code generation, schema freeze or deployment. No application code, dependencies, migrations or infrastructure changed.
