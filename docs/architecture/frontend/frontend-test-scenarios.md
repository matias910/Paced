# Paced — Frontend design verification scenarios
Design-level scenarios only, not executable or executed tests. Vitest/RTL for components and hooks; Playwright for real browser/proxy/navigation; manual Figma/responsive/usability/accessibility verification. Use actual backend and PostgreSQL where authoritative behavior required. Do not assert security from mocked browser data.

| ID | Scenario | Expected |
|---|---|---|
| FT01 | Initial protected route with auth unknown | No private rendering before verified identity. |
| FT02 | Auth bootstrap network failure vs 403 | Unavailable retry vs signed-out redirect, not same state. |
| FT03 | Login/register, CSRF rotation | New generation and account, current masked token, safe destination. |
| FT04 | All unsafe calls incl read-only POST | Exact required CSRF, context and route headers. |
| FT05 | Logout/account switch with delayed request | Old owner/generation never populates current cache. |
| FT06 | Sibling tab auth invalidation | Clear/recheck actual session; no secret broadcast. |
| FT07 | Unknown logout/change/delete/reset outcome | Private/secret cleanup and honest uncertainty; no sensitive replay. |
| FT08 | Invalid/hostile return URL | Reject, safe internal fallback. |
| FT09 | GET account forbidden/auth/CSRF distinctions | Handle catalog codes; no blanket logout. |
| FT10 | Settings/Account from Timeline or Tasks | Same valid origin date/filter/drawer/focus restored; direct entry fallback. |
| FT11 | Browser history/reload/unknown route | Safe routes, proper fallback, no unauthorized screen or lost draft silently. |
| FT12 | Open create/edit/duplicate across breakpoints | Shared form, unchanged intent, unsaved duplicate until commit. |
| FT13 | Conditional scheduling/reminder fields | Valid payload, hidden incompatible fields removed intentionally. |
| FT14 | Server validation/409 with dirty editor | Preserve draft, explicit feedback and review, no silent retry. |
| FT15 | Rapid submit/unknown keyed result | One logical intent; exact key replay only per contract. |
| FT16 | Unkeyed unknown mutation | Refresh and verify; no blind replay. |
| FT17 | Recurrence preview/options/plan with edited draft | Stale response discarded, matching plan required to commit. |
| FT18 | Scope/structural impact warning | Confirm approved warning, no extra ordinary Save dialog. |
| FT19 | Detach/stop-repeating | Matching operation route, no generic scope edit and no client side effects. |
| FT20 | Stale locator/version/plan | Refresh/review; no fabricated occurrence or auto reconfirm. |
| FT21 | Successful mutation then refetch fails | Confirmed commit shown truthfully, stale label and retry. |
| FT22 | Category deletion & recurring mutation | Invalidate relevant projections/counters; backend results authoritative. |
| FT23 | Query range/filter changes while response delayed | Old response cannot replace current query/view. |
| FT24 | Unavailable collection/counter vs genuine empty | Distinct states, no fabricated zero or empty. |
| FT25 | Cursor continuation and global positions | Merge exactly with decimal strings, never duplicate nonpaginated rows. |
| FT26 | CURSOR_STALE/changed query | Drop old pages, restart, no mixed snapshots. |
| FT27 | Focus/reconnect/local day/zone change | Refresh affected projections; no stale delivery or mutation. |
| FT28 | All-day date across timezone conversion | Same floating day preserved. |
| FT29 | DST gap/fold, 23h/25h day | Explicit ambiguity, correct calendar boundaries, no silent anchor rewrite. |
| FT30 | Different display and origin zones | Show correct zone and preview effect; origin-local rule preserved unless explicit edit. |
| FT31 | Cross-midnight/all-day/overlap | Accurate visual clipping, shared stable identity, counters not duplicated. |
| FT32 | System/Light/Dark before paint on every route | No wrong-theme flash, follows OS only in System, persistence across logout. |
| FT33 | Disabled/full local storage/invalid preference | Safe System fallback; no private persistence. |
| FT34 | Keyboard, focus, contrast, reduced motion | Operable shared elements, correct modal/nonmodal semantics and feedback. |
| FT35 | 320px through desktop and orientation change | Approved layout fit, scrolling, no clipping, relevant editor state preserved. |
| FT36 | Public landing demo | Illustrative data only, sticky/scroll and carousel accessible. |
| FT37 | Password/recovery/delete form errors and leading-zero OTP | No secrets persisted/logged, server controls attempt/expiry and outcomes. |
| FT38 | 41 operation contract fixtures | Exact method/path/headers/query/payload, response parsing incl 204, no new endpoints. |
| FT39 | Rate limit, malformed response, abort and error mapping | Retry policies bounded, correct codes/status and no false success. |
| FT40 | Browser proxy/session cookies/CSRF | Real deployed-like same-origin behavior and no private shared caching. |

Phase 06 implementation and browser checks remain open. G1–G4, AUTH concurrency/session ordering, cursor/idempotency mechanisms, final date/sort policies, DST/zone editor behavior, reminder claims and hosting controls are not established by these scenarios. Do not use mocked fixture success to certify them.
