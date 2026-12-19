# Paced V1 — API architecture decision register

All eight choices explicitly approved by product owner. This register records architecture direction, not runtime behavior verification.

| ID | Option | Approved contract |
| --- | --- | --- |
| API01 | A | Versioned REST API with domain actions where CRUD insufficient. |
| API02 | B | Public resource endpoints and domain operations, no raw technical entity CRUD. |
| API03 | B | Unified Activity read shape; standalone/recurring discriminator; separate mutation endpoints. |
| API04 | B | Direct resource responses and structured collections; HTTP status codes. |
| API05 | B | Backend-authoritative effective filtering/sorting/queries and pagination within approved view semantics. |
| API06 | B | Structured machine-readable error code/message/details. |
| API07 | B | Version precondition and idempotency request headers; conflict and safe retries. |
| API08 | B | UTC instants, floating dates and explicit IANA recurrence/display timezones. |

Derived proposals for review (not new product approvals): nested schedule/pattern discriminators; X-Occurrence-Ref opaque locator; read-only duplicate draft, recurrence and scope previews; operation-specific confirmation token for recurrence actions; cursor page position and snapshot invalidation; exact collation, debounce duration and bounded page size; version as decimal strings; auth/account route family reconciled in Phase 05.6; reminder delivery remains provisional. FR02 approves explicit reopen before converting a completed standalone task; FR03 approves Tasks search/filter/sort semantics. Reconcile both with the provisional OpenAPI and implementation before shipping. See [API architecture](api-architecture.md), [OpenAPI](openapi.yaml), [examples](api-examples.md), [errors](api-error-catalog.md), [endpoint inventory](api-endpoints.md).

DB01–DB12 and RE01–RE08 remain approved. G1–G3 remain review/verification gates. Phase 05.6 approves session/CSRF security contract (including HTTP 403 AUTHENTICATION_REQUIRED), documented separately; Phase 05.9 defines eligible reminder delivery. No implementation, schema freeze or issue closure.
