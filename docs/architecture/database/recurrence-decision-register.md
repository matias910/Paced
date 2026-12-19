# Paced — Phase 05.4 recurrence architecture decision register

All eight product-owner decisions approved (Option C). DB01–DB12 remain approved. This register records decisions, not implementation progress.

| ID | Approved | Contract |
| --- | --- | --- |
| RE01 | C | Deterministic UUID from immutable original slot identity; no random virtual IDs or identity based on effective date. |
| RE02 | C | Permanent recurring series lineage with multiple recurrence segments. |
| RE03 | C | Match surviving original recurrence slots, not position or effective date; preserve state by approved matrix; suppress excluded/detached slots. |
| RE04 | C | Lineage-wide original-order scopes; inclusive lower, exclusive upper split; explicit fields only; preserve original anchor and remaining count on nonstructural split. |
| RE05 | C | Centralized backend on-demand resolver and feature-specific query policies. No materialized infinite future. |
| RE06 | C | Sparse state + selective completed schedule snapshot, preserve schedule on reopen; protect completed schedules across both series scopes. |
| RE07 | C | Hybrid PostgreSQL/Django, bounded generation, exact counts, measured indexing; no initial dedicated caching infrastructure. |
| RE08 | C | Version checking, short-lived root/aggregate locks, atomic mutations, idempotency on relevant retries, coherent reads and concurrency verification. |

## Derived implementation proposals (not separate product approvals)
- Root lineage owns version; segment owns shared defaults and reminder config. Immutable generator slices, technical source-edge and exclusion-range relations, UUIDv5 birth coordinate, explicit anchor mapping, sparse last-coordinate assignment.
- Retain old generator descriptors and source edges for identity resolution; no general history/audit feature. Source DAG validation and identity mapping are service invariants.
- FR01 Option C approves fail-closed handling of ambiguous cross-segment structural matching rather than losing state; G1 detection, preview/commit parity, and atomic no-write behavior remain technical verification. Dormant ancestry/range-deletion mechanics and symbolic validation remain G2–G3 gates in [architecture](recurrence-architecture.md).
- Proposed API conflict 409, key format and durable outcome storage later. No implementation benchmark or migration run.

Related [data dictionary](data-dictionary.md), [constraints](database-constraints.md), [resolution flow](recurrence-resolution-flow.puml), [architecture tests](recurrence-test-scenarios.md).

Status: RE01–RE08 and FR01 policy approved; technical candidate remains unverified and is not migration-ready; issue #4 remains open.
