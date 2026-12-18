# Paced — Frontend API integration contract

FE04 and FE07 approved. The [OpenAPI](../api/openapi.yaml) and [error catalog](../api/api-error-catalog.md) remain provisional machine contract; this document does not alter transport requirements or add endpoints. See [client operation catalog](frontend-operation-catalog.md).

## Transport
Use a single native Fetch client with relative /api/v1/ path and same-origin credentials; preserve trailing slashes, snake_case wire keys and strict method/payload/query fields. Explicit abort signal, request generation context, HTTP status, structured error code and retry metadata. Handle 204 without JSON, invalid/unavailable response without fabricating data. No absolute untrusted URLs, no broad CORS, no client owner ID accepted as authority. Session and CSRF cookies browser-managed; masked CSRF token retrieved with GET /auth/csrf/ and stored memory-only; send X-CSRFToken on all unsafe routes including public auth and read-only POST previews/plans. Never manually read HttpOnly cookies. Reset-only grant used solely in X-Reset-Grant on reset. No auth or response-body logging; no secrets in query keys or URLs; no persistent private HTTP response cache. Hosting proxy preserves cookies, headers, status codes and no-store (05.10).

Feature service functions are explicit method/path wrappers. Only expected parameters use X-Expected-Version, X-Occurrence-Ref and Idempotency-Key. Version is positive decimal string, not JS Number; locators and plan tokens opaque. Request wrappers never infer a recurrence ID or mutate server response shape in place. Payload mapper includes only explicitly mutable fields, including null/omitted differences defined by contract. Timezone required where specified; separate display timezone from origin recurrence zone.

## Mutations and plans
- A Save intent owns one key where required; key must be reused only for exact same operation/path/version/locator/plan/context/payload on uncertain result. A known different new intent requires new key. Server retention and fingerprint details remain candidates. Disable duplicate in-flight submission for same editor; client guard not server idempotency proof.
- Submit standalone create/edit, convert, status change, delete or category operations through matching endpoint. No client-authored completion outcome. Use returned projection/version where safe and invalidate affected query families. If confirmed response lost, verify state or retry identical request with same key as permitted; do not retry after expiry without verification. Unkeyed mutations with unknown outcome fetch current state rather than replay with new version. Read-only POST can be re-evaluated but must discard outdated plan results. No automatic mutation retries by default.
- Recurrence: preview generation only bounded; edit-options fetch allowed scopes; plan validates current matching intent/scope/context and returns impact/token. For ordinary save with no approved additional warning, automatically commit matching plan after explicit Save; destructive/structural impact requires approval per UX. Changed draft/scope/timezone/version invalidates plan; stale plan or locator refresh/review; no automatic new plan+commit after conflict. Detach to Inbox and stop-repeating have dedicated endpoints, not generic scope edit. Duplicate draft remains unsaved; save via create task or explicit recurrence creation when user configures it. Completed conversion and G1 ambiguity policies unresolved; do not guess.
- Confirmed mutation invalidation broad enough for indirect changes: category deletion affects uncategorized grouping/refs and activities; recurrence effects refresh all affected projections, counter and reminder eligibility. No hardcoded all-future occurrence list.

## Error and retry policy
| Situation | Client behavior |
|---|---|
| Field/business validation | Map known server fields to current form; general errors accessible; preserve draft. |
| 403 AUTHENTICATION_REQUIRED | Invalidate private lifecycle; go to Auth; safe known return path only. |
| 403 CSRF_FAILED | Refresh bootstrap token for future request; explicit review/retry as appropriate; never blanket auto-replay sensitive ops. |
| 403 FORBIDDEN / INVALID_CREDENTIALS | Distinct neutral feedback; do not blanket sign out for ordinary forbidden. |
| 404 absent/not owned | Same presentation; refresh relevant list; no ownership leak. |
| Version/locator/plan conflict | Preserve draft, refresh authoritative state, review difference and user reconfirm; never substitute fresh version silently. |
| IDEMPOTENCY_KEY_REUSED | Treat as conflicting request construction, no blind new-key retry. |
| CURSOR_STALE | Discard continuation pages and restart collection with same normalized criteria. |
| 429 | Respect Retry-After when present; neutral throttling, no tight loop. |
| 503/network error | Stale labeled if safe current-owner cache; otherwise unavailable/retry; never empty or fabricated success. |
| Unknown sensitive outcome | Follow security architecture; clear private/sensitive state; no automatic replay. |

Only retry bounded safe reads for transient failures, excluding auth bootstrap denial, validation, permission, cursor conflict and throttling without appropriate delay. Exact read retry counts/backoff and stale timing measure later; no invisible mutation replay even if library defaults change. Cancellation stops client acceptance, not server effects. Explicit confirmation for retry after unknown outcome where API permits. Keep user-facing errors neutral and don't expose raw response or stack traces.

## Collection rendering
Tasks use backend-provided ordering, category grouping with Uncategorized last and decimal-string positions (compare exactly; no unsafe Number conversion). First activities page contains all eligible nonpaginated rows plus first completed recurring slice; subsequent pages only completed recurring slice. Merge by position/identity, not by appending to bottom; same snapshot/query/as_of, reject stale cursor and restart. No client regeneration of recurrence, dedup by stable server identity when valid; timeline slices spanning days are presentation only. Sidebar counts use /overview/ projection independent of visible range/filter/pagination. Unavailable overview never shown as zero. Proposed sort/date policy under API review remains unresolved; use final server contract, no silently invented client policy.
