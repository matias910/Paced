# Paced — Verification gates and required evidence

All gates below remain open. Approval of a policy is not proof of its implementation. Use versioned fixture inputs, executable commands, expected/actual results, test environment versions, artifacts/logs without secrets, and a review verdict for each. A failure or unsupported boundary keeps the relevant gate open; record counterexamples and revise candidate designs before approval.

| Gate | Verification evidence | Exit requirement |
| --- | --- | --- |
| G1 | Pure tests of same-date/source-slice collisions, explicit anchor collisions, survivor-order conflicts, differing segment defaults, stale preview and unchanged-state rejection; compare accepted preview with mutation result | FR01 UX/policy approved; ambiguity detector demonstrated with positive and negative cases; preview/commit parity and atomic rejection proven |
| G2 | Finite reference oracle against composed source/ancestry ranges, nested split boundaries, clipping, moved overrides, completed snapshots, indefinite extension after deletion; stop-repeating versus permanent delete | Correct range composition invariant and tests; no resurrected deletions or infinite tombstones |
| G3 | Stable identity/order specification, bounded symbolic rule-intersection and mapping proof for supported recurrence combinations, finite/property tests, long multi-segment histories, disposable PostgreSQL effective-overlap/ancestor queries including moved-in activities, compaction/depth analysis and measured query plans | Bijective survivor mapping/order where applicable, proof or safe rejection for unprovable mappings, bounded generation and queryable persistence; no infinite materialization |
| G4 | Disposable PostgreSQL/Django transaction and concurrency harness: conflicting versions, duplicate/retried idempotent requests, rollback, cursor invalidation, category/recurrence and account deletion races, session rotation/revocation/delayed writes, recovery consumption and atomic rate buckets | Verified lock/protocol ordering and isolation; actual database evidence, reconciled persistence and contract details; security invariants upheld |

G1–G3 must be verified and recurrence explicitly cleared before Django application models or migrations. G4 pre-freeze persistence/protocol verification is also required before schema approval; actual product implementation repeats relevant tests. Finite examples are not sufficient proof for unbounded recurrence. Scope pure code and raw SQL in a disposable harness; do not create application migrations as a shortcut. If new product behavior is necessary, request targeted approval, not a blanket relaxation.

## Other verification work (staged, not all pre-freeze)

| Area | Required evidence | Timing |
| --- | --- | --- |
| API | FR02 complete/reopen conversion tests, FR03 overlap/sort and grouping tests, plan/locator expiry, error and retry contract, cursor consistency, OpenAPI validation | Reconcile pre-freeze commitments; actual DRF tests as features land |
| Auth | Native session/proxy ordering, account ownership, CSRF, reset-only access, rate buckets, deletion and revocation | G4 protocols pre-freeze; real middleware/browser and deployment validation before release |
| Frontend | Route/history/origin restoration, cancellation and stale cache isolation, cross-tab session, DST/origin-zone editor, theme initialization | Feature implementation and manual review, FT01–FT40 |
| Reminders | FR04 two-zone arbitration and travel, DST gap/fold, canonical trigger generation, cleanup/claim retention across all permitted zones, query completeness, continuity/permission/channel races | Reconcile persistence before related schema approval; actual browser/DB tests before delivery release, RT01–RT44 |
| Operations | Proxy trust and provider configuration, worker and cleanup leases, costs/limits, real restore and post-restore deletion/revocation reconciliation, privacy/retention review, secret handling and monitoring | Before any relevant public deployment; OP01–OP40 |
| UX | Original vector asset decision, keyboard/focus/touch, device sizes, theme, data states, overlap and cross-midnight/recurrence interaction | Phase 06 feature acceptance and manual testing; #3 remains open |

A proposed backup reconciliation mechanism is not authorization to retain deleted task/account history. Resolve retention and privacy implications before adopting any technical ledger. Exact provider prices/settings must be checked against official sources when provisioning.

## Explicit sign-off

For each gate record owner, source/test revision, evidence paths, environment, passed/failed scenarios, remaining limitations, verdict and reviewer. Issue #4 remains open until the verified DB candidate and schema freeze are accepted; #5 remains open until the required architecture/protocol evidence is accepted. No gate should be closed merely because a diagram, fixture, or prototype compiles.

See [Phase 06.1 verification evidence reconciliation (V23)](phase-06-1-evidence-reconciliation.md) and [Phase 06.1 final gate review & schema freeze candidate (V24)](phase-06-1-v24-gate-review.md) for the consolidated `V01–V24` / `PF-01–PF-04` gate evidence and the 2026-12-25 product-owner **GO** sign-off for `G1–G4`, the 19-table schema freeze (pending green CI), and staged verification `DF-01`–`DF-04` (Issue `#3` remains open for UX/feature acceptance).
