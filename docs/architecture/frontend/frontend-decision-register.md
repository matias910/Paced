# Paced — Frontend architecture decision register
Phase 05.8 | Approved 2026-12-18

| ID | Option | Approved decision | Consequence |
|---|---|---|---|
| FE01 | B | Feature-based hybrid | Feature-owned UI and hooks, shared reusable primitives and infrastructure. |
| FE02 | B | React + Context + TanStack Query | Separate component, shared client and server state. |
| FE03 | B | React Router | Nested layouts, explicit public/protected routes and navigation restoration. |
| FE04 | B | Centralized Fetch API client | Domain services share transport, error, security and request context handling. |
| FE05 | B | React Hook Form + validation functions | Reusable task editor and local feedback; backend validation authoritative. |
| FE06 | B | CSS Modules + design tokens | Preserve Figma visual language, semantic tokens and responsive states. |
| FE07 | B | Server-confirmed mutations + invalidation | No fabricated recurrence results, cache isolation and targeted synchronization. |
| FE08 | B | Luxon + centralized utilities | Explicit instant, floating date and timezone representations. |

React/Vite/JavaScript, modular Django backend, PostgreSQL, existing testing and hosting decisions remain approved. React Router, TanStack Query, React Hook Form and Luxon are selected, not yet installed; versions and package pinning belong to implementation. Existing Figma and product acceptance criteria remain authoritative.

Derived candidates: exact package/file names, Settings/Account route paths, URL versus memory placement of workspace controls, initialization and cache timing strategy, request/error handling mechanics, search debounce, date conversion presentation and DST ambiguity handling. No new user behavior silently approved. See [architecture](frontend-architecture.md), [routing](frontend-routing-state.md), [API integration](frontend-api-integration.md), [forms/date handling](frontend-forms-and-dates.md) and [design system](frontend-design-system.md). G1–G4 and security/deployment gates remain unverified.
