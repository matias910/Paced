# Paced — Phase 05.11 final decision register

Approved by the product owner on 2026-12-18. These decisions supplement, not replace, the approved V1 requirements and DB01–DB12, RE01–RE08, API01–API08, AUTH01–AUTH08, BE01–BE07, FE01–FE08, RD01–RD08 and OPS01–OPS10. D06 remains authoritative.

| ID | Approved option | Decision | Boundary |
| --- | --- | --- | --- |
| FR01 | C | Fail-closed ambiguous recurrence edits | Read-only preview rejects mappings that are ambiguous or cannot be established safely; preserve draft and existing persisted state, explain conflict and allow revised rule or narrower scope. Valid edits proceed. No silent mapping. |
| FR02 | B | Reopen completed standalone task before converting to recurring | Reject direct completed-standalone conversion; explicitly reopen first, then save a valid conversion. Existing completed recurring occurrences and preservation/detachment rules unchanged. |
| FR03 | Proposed package | Search, filter and sort semantics | Backend authoritative, case-insensitive title/description substring search as user types (debounced); AND filters; effective schedule overlap, exclude unscheduled with active date filter; default name ascending; missing values last both directions; low/medium/high ascending; alphabetic category groups, Uncategorized last; stable UUID tie-break; restore origin filter/sort state. |
| FR04 | C | First valid account-wide all-day reminder claim | Floating date + local reminder time defines one logical entitlement, not separate entitlements per device zone. Server evaluates eligible device zone; first valid atomic account-wide claim wins. No relaxation of pre-trigger continuity, freshness, permission/channel or 60-second grace rules. |
| FR05 | B | Bounded transition into development | Authorize foundation work and isolated disposable verification prototypes after final documentation baseline integration. No production schema, application models/migrations, production feature API/auth generation or live infrastructure until applicable gates and explicit clearance. |

## Interpretation

- FR01 settles G1's product-policy portion only. Engineering must validate ambiguity detection, preview/commit parity and no partial write, including anchor collisions, survivor ordering and differing defaults across source slices. A shorter preview horizon is not proof of unambiguous unbounded recurrence.
- FR02 requires an explicit user action, not an implicit reopen inside conversion. No new route is requested; existing operation/error contract must be reconciled before implementation.
- FR03 applies to the Tasks representative collection with existing scope, counter and completed-recurring pagination semantics. Sort within category groups; due-date comparison uses existing effective schedule policy (timed deadline instant, all-day next display-local midnight boundary). Unset values remain last in both directions; ties use stable UUID ascending. Exact collation, debounce duration, cursor implementation and request cancellation are engineering candidates. Do not filter or sort only the fetched page in the client.
- FR04 consumes an entitlement only on a valid claim with an available eligible delivery channel. Different resolved instants or devices must not create different claims for the same logical entitlement. Canonical trigger generations, timezone/DST evaluation, arbitration, expiry and retention bounds still need tests and review. An atomic claim is not proof of exactly-once UI display; no closed-app delivery, snooze or history added.
- FR05 is authorization for local/CI foundations and disposable proofs only, not schema freeze or deployment approval. Hosted costs remain estimates until reviewed at provisioning time.
