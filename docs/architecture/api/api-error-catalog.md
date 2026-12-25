# Paced V1 — Structured errors
All errors use JSON object code (stable), message (human-readable safe text), optional details object. Field validation details keyed by field or dot path, each value array of user-facing messages. Other error details are code-specific and optional. Never parse message to implement app logic. No internal SQL, stack traces, secrets, reset-code existence or another owner's record data. HTTP status is authoritative.

| HTTP | Code | Condition / client action |
| --- | --- | --- |
| 400 | VALIDATION_ERROR | Invalid payload, query, dates, shape or semantic rule, including FR02 rejection of direct conversion of a completed standalone task before explicit reopen; preserve draft and show field messages. |
| 400 | EXPECTED_VERSION_REQUIRED | Required version header missing/invalid; reload trusted resource. |
| 400 | IDEMPOTENCY_KEY_REQUIRED | Required key absent/invalid; create a key only for a new intended operation. |
| 400 | OCCURRENCE_REF_REQUIRED | Missing/malformed locator; refresh view; no unbounded UUID lookup. |
| 400 | RECURRENCE_SCOPE_INVALID | Scope restrictions or invalid post-scope rule; return to selection or editor. |
| 400 | REMINDER_INCOMPATIBLE | Schedule and timing mode incompatible; preserve draft. |
| 403 | AUTHENTICATION_REQUIRED | Missing/expired session; clear private state and redirect to Auth. |
| 403 | CSRF_FAILED | Missing/invalid token or disallowed origin; refresh CSRF, show error; do not blindly replay sensitive mutation. |
| 403 | INVALID_CREDENTIALS | Generic invalid email/password/inactive account response. |
| 400 | REGISTRATION_REJECTED | Generic server rejection; suggest login or recovery; do not reveal email availability in rejection. |
| 400 | RECOVERY_CODE_INVALID | Invalid, expired or exhausted challenge; generic response, start new request if no longer usable. |
| 400 | RESET_GRANT_INVALID | Expired, used, canceled or invalid grant; restart recovery; no authenticated session issued. |
| 403 | CURRENT_PASSWORD_INVALID | Current password failed for own authenticated account; preserve no secret after unknown outcome. |
| 403 | FORBIDDEN | Authorized identity cannot perform permitted-resource operation; security details later. |
| 404 | RESOURCE_NOT_FOUND | Missing or cross-owner resource; never confirm existence of another user's data. |
| 409 | VERSION_CONFLICT | Expected aggregate version stale; refresh, review, do not automatically resubmit edit. |
| 409 | OCCURRENCE_REF_STALE | Cached locator no longer valid under current rule; refresh view. |
| 409 | RECURRENCE_MAPPING_AMBIGUOUS | FR01-approved fail-closed behavior: preserve draft and persisted state, return a safe conflict, and perform no mutation. Verified in V03/V08/V11/V13/PF-01 prototypes; G1 remains open pending V24. |
| 409 | SERIES_STOPPED | Approved `PD-01` Option A: a stopped recurring series cannot be resumed or extended; user must create a new series instead. Verified in `PF-02`. |
| 409 | PLAN_STALE | Plan expired, mismatches operation or material time-dependent impact changed under root lock (`PF-01`); generate new plan and review. |
| 409 | IDEMPOTENCY_KEY_REUSED | Same `Idempotency-Key` (1–128 chars) reused with different request/context (`PF-02`); stop retry, investigate. |
| 409 | IDEMPOTENCY_IN_PROGRESS | Identical request running; verify or retry exact request with same key. |
| 409 | CURSOR_STALE | Signed `next_cursor` (15-min TTL) expired, mismatched query/owner, or projection revision changed (`V17`); discard pages and restart from first page. |
| 429 | RATE_LIMIT_EXCEEDED | Respect `Retry-After` when supplied; Rank 0 atomic PostgreSQL rate reservation verified in `V22`/`PF-02`. |
| 500 | INTERNAL_ERROR | Unknown server failure; generic message, preserve draft, mutation outcome may be unknown. |
| 503 | DATA_UNAVAILABLE | Authoritative state unavailable; stale UI if present, never represent as empty. No reminder delivery. |

Example: `{"code":"VALIDATION_ERROR","message":"The task contains invalid fields.","details":{"schedule.due_at":["End time must be after start time."]}}`

Version conflict may return a current decimal version only when caller still authorized; client refreshes instead of blindly adopting it. A 409 is not success. Known validation failure permits correction and new logical request; uncertain result requires idempotent replay of exact request where supported or explicit verification. Authentication/recovery errors follow the dedicated Phase 05.6 contract; registration success auto-authenticates according to approved issue #6, so full indistinguishability of successful signup vs rejection is not claimed.
