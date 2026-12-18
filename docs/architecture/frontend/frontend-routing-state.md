# Paced — Routing, state ownership and session lifecycle

FE02, FE03, FE07 approved. Specific route naming, search parameter choices and lifecycle tuning below are derived candidates; approved [Figma handoff](../../design/handoff.md), [API](../api/api-architecture.md) and [security](../security/security-architecture.md) take precedence.

## 1. Routing
| Route | Access | Behavior |
|---|---|---|
| / | Public | Marketing/demo using isolated illustrative data. |
| /auth | Public | Login/register/recovery screen states; authenticated redirect only after verified session, except recovery transition requiring signed-out flow. |
| /timeline | Protected | Default authenticated workspace; Day/Week only. |
| /tasks | Protected | Independent workspace; category grouping and management, search/filter/sort. |
| /settings | Protected | Proposed path; approved Settings visual screen. |
| /account | Protected | Proposed path; approved My Account visual screen. |
| Unrecognized | Public safe fallback | Proposed not-found UI; no private content, links to valid routes. |

Nest protected routes within a persistent authenticated layout. Inbox, Overdue, filters, task details and create/edit/duplicate are workspace panels/sheets, not new standalone routes. No Categories route. Do not promise direct occurrence links: occurrence UUID alone may not recover opaque locator. Deep links to known protected workspace can be remembered only after safe recognized relative-path validation; reject external/unknown redirects. Direct URL/reload fallback configured at deployment, excluding /api/v1. No user-identifying data, reset grants, locator tokens or secrets in URLs.

Use an in-memory workspace snapshot when navigating to Settings/My Account, including origin route, displayed date, timeline mode, active filters/sort/search, relevant drawer and selection state, scroll/focus restoration when possible. Only restore if same owner/generation and selection still valid; else return to nearest valid workspace context with status feedback. No fake restoration across auth changes or hard refresh; on direct Settings entry fallback /timeline. Exact history/back and refresh handling test with approved handoff. Keep private search text and selection in memory; proposed non-sensitive date/view query params optional after review. Browser back/forward and explicit close should not destroy a valid editor draft without appropriate confirmation; prevent unnecessary extra confirmation dialogs.

## 2. Ownership
| Data | Owner | Lifetime |
|---|---|---|
| Account projection, timeline, tasks, categories, counters | TanStack Query | Memory only, scoped to session generation and owner. |
| Authentication lifecycle, CSRF and reset grant | Auth boundary + memory-only transport | Clear on relevant transitions; secrets never serialized, no auth query retry loop. |
| Shared workspace navigation and drawer context | React Context / reducer | Current owner and route session only. |
| Form draft, dirty/touched/errors | React Hook Form | Current editor intent. |
| Temporary controls | useState/useReducer | Component or nearest feature owner. |
| Theme preference | Theme context + local device storage | Across refresh/logout; only Light/Dark/System value. |
| Browser notification permission | Browser permission state | Delivery/claims Phase 05.9. |

Query key candidates: include owner ID, local generation and canonical query family/params (display timezone, range or normalized filters/sort as relevant); overview independent of active workspace filters/date. Cursor pages tied to one query revision/as_of; never merge different snapshot results. Do not place credentials, reset grant, occurrence ref or plan token in keys, dev tools or logs; retain opaque locators in scoped memory response/selection and invalidate detail data on locator conflict. No cache persistence, service worker caching, IndexedDB private storage or offline mutation backlog. Dev tooling must not expose sensitive inputs in production.

## 3. Auth boundary lifecycle
- Start unknown/initializing; validate GET /account/ before showing protected content. 403 AUTHENTICATION_REQUIRED => signed out, while network/service error => auth unavailable with retry, not assumed logged out. Bootstrap masked CSRF via GET /auth/csrf/ for unsafe flows; new token on login/register per contract.
- Login/register success binds new verified identity; rotate local generation, replace/clear old private cache and pending work, store current masked token in memory. No JWT or localStorage credentials. Login/register never auto-retried.
- On logout, confirmed auth expiry, account switch, password change/reset or deletion, and unknown sensitive outcomes: advance generation immediately, abort/private-query cancellation and clear old cache, pending mutations, draft/selection, remembered private context, CSRF and reset grant as specified. New generation gets new client or strict cache isolation. Do not let an old request or callback repopulate new owner data: compare captured generation AND owner before accepting result/side effects, even when abort fails. A cancel is not rollback of server mutation.
- Distinguish known rejection from unknown completion. Unknown logout: local private view cleared; server session may remain. Unknown change/delete/reset: clear secrets, route to Auth and explain how to check; never claim success. Do not infer deletion from generic login failure. No automatic replay of sensitive operations.
- Broadcast auth invalidation across same-origin tabs (proposed BroadcastChannel with nonsecret signal only; fallback focus revalidation); receiving tab clears private state and verifies actual current session. Broadcast does not authorize or carry tokens/owner data. Account-wide revocation still backend authoritative. Privacy-critical auth bootstrap, screens, and proxy require real browser tests.

## 4. Sync and display
Query cancellation and generation checks apply to requests, previews, callbacks and mutation results. TanStack Query invalidates affected query families on confirmed commit, with explicit retry/freshness settings rather than defaults. Active queries refetch after confirmed writes, focus, reconnect and meaningful time boundaries (local day change, effective deadline transitions, display timezone change). Inactive workspaces refresh when reopened; no interval promised until measured; no unbounded prefetch. For recurrence edits/structural changes refresh all affected timeline/tasks/inbox/overdue/overview and reminder-related projections; do not patch speculative future slots. A refresh failure after confirmed commit is stale/unavailable, not a failed mutation. Display an accessible stale label and retry; stale is not empty and not evidence of current eligibility or permission to mutate. If detail no longer resolvable, refresh origin; if user draft exists, preserve it for reconciliation, not automatic reapply. Cross-device synchronization uses backend refresh, not WebSockets. Reminder delivery freshness and cross-tab claims separately designed in 05.9.
