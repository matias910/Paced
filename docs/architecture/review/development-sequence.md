# Paced — Phase 06 implementation plan

FR05 Option B approves a bounded start. This elaborates the approved BE07 sequence; numbering below is an implementation plan, not a change to issue acceptance criteria. Preserve D06: recurrence belongs to Tasks; workspace reads/shared helpers belong to Core. Do not scaffold separate persisted recurrence/workspace Django apps from illustrative layouts.

| Stage | Scope | Exit criteria |
| --- | --- | --- |
| 06.0 | Local monorepo foundations, React/Vite JS and Django/DRF skeleton, Docker/local PostgreSQL, environment separation, test tooling and CI | Clean reproducible setup; no production schema or feature endpoints; baseline test/lint/build/check commands pass |
| 06.1 | Isolated G1–G4 verification, pure recurrence reference/prototype, disposable PostgreSQL/Django protocol harness | Reproducible evidence, reviewed counterexamples and schema/API reconciliation; explicit gate review and freeze authorization |
| 06.2 | Approved DB models/migrations, account functionality vertical slices (#6–11) | DB/auth/DRF tests; final deletion acceptance depends on full domain/technical data integration |
| 06.3 | Categories and independent tasks (#12–22), standalone duplication/completion and scheduling | Real API/UI vertical slices and PostgreSQL tests; cross-domain category deletion/sync acceptance remains until recurrence is integrated |
| 06.4 | Recurrence (#23–25), overlap (#26), workspaces (#42–43), search/filter/sort (#34–36), assess #17 sync | Verified resolver/identity/order and persistence, scopes, counters, pagination and cross-domain rollback; no future unbounded materialization |
| 06.5 | Reminder permission/delivery (#27–28), theme/settings (#38, #41), complete cross-domain integration | Actual browser/DB concurrency and reminder tests; settings and UX restoration; account/category lifecycle and sync acceptance |
| 06.6 | Final acceptance and release readiness | Playwright, manual UX/accessibility/responsive checks, security/operations/restore review and explicit release decision |

Issue IDs describe work areas, not automatic closure. Frontend components, themes and UI for each feature can be developed alongside its backend scope; do not wait for every API before building and testing a real vertical slice. Keep deferred #29–33, #37, #39–40 and #44 outside V1.

## First development work: 06.0

Start only after the final documentation PR is merged; branch from current main. Establish a small foundation PR (or several single-purpose PRs), not an entire app in one change.

- Inspect repository and existing tooling; preserve docs. Use approved React/Vite JS, Django/DRF, PostgreSQL, Docker and GitHub Actions. Choose compatible dependency versions deliberately, pin/lock them and report choices.
- Separate local/test/deployed settings boundaries. Do not provision deployment environments or create actual provider credentials. Supply safe example variables and ignore real secrets. Use disposable local/CI PostgreSQL databases only.
- Minimal React shell, Django project/config skeleton, domain directory boundaries as needed. No product routes/handlers, production tables, custom user model or application migrations yet. Do not run Django built-in migrations into a persistent deployment DB; decide custom-user approach before first application migration. Isolated test fixtures/databases may be destroyed and must never reference real account data.
- Set up Pytest + pytest-django, DRF test utilities, Vitest + React Testing Library and Playwright. Run a minimal pure/unit, database connection, frontend render and browser smoke check where supported; avoid pretending a placeholder test verifies a product feature. If a runner cannot execute, report exactly what is blocked.
- Configure local/CI checks, local setup docs, pinned dependency manifests and a clean rollback path; GitHub Actions CI only, no deployment workflow or live credentials. Commands should work for a fresh clone.
- Use the existing issue workflow; create/label a foundation subissue only with explicit project-owner permission or use an agreed existing tracking issue. Keep #3–5 and feature issues open.

Exit: report branch/PR, changed files, exact commands and results, tool versions, remaining limitations, no production models/migrations, no provider spending. Review CI results before proceeding. Subsequent pure prototypes belong in clearly marked disposable verification paths, not production services.

## Verification work: 06.1

Test first: independent finite oracle, recurrence generation and stable mapping, ancestry/exclusion composition, then symbolic unbounded rule reasoning and PostgreSQL query prototypes. Run lock/idempotency/cursor/session and recovery protocol experiments in disposable fixtures. Compare against approved recurrence and API scenarios, explicitly name every counterexample and unresolved assumption. Document proposed schema or API corrections as a review diff rather than silently modifying the candidate. Request explicit freeze authorization after G1–G4 evidence. See [verification gates](verification-gates.md).
