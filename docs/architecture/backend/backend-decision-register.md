# Paced — Backend architecture decisions
Phase 05.7 | Approved by product owner | 2026-12-18

| ID | Approved | Decision | Consequence |
|---|---|---|---|
| BE01 | B | Domain-based Django modules | One deployable modular monolith; explicit dependencies and ownership. |
| BE02 | B | Dedicated domain and application services | Pure rules separated from orchestration; thin HTTP adapters. |
| BE03 | B | Django ORM with dedicated selectors | Scoped, reusable queries; no generic repository abstraction. |
| BE04 | B | Layered validation and domain exceptions | Transport, authorization, business rules and database checks remain distinct. |
| BE05 | B | Explicit service orchestration | Visible calls across domain boundaries; no hidden business workflows in signals. |
| BE06 | B | Explicit mutation-service transactions | Own transactions at top-level mutation services; atomic writes, version checks and deterministic lock acquisition. |
| BE07 | B | Incremental implementation with verification gates | Foundation before features; prove recurrence and security before freezing affected schema or exposing functionality. |

The decisions above are approved architecture. The concrete module names, service names, locking protocol, idempotency storage/lifetime, cursor mechanism and sequencing in this package are derived design candidates, not additional product approvals or evidence of runtime correctness.

Related baselines: [DB decisions](../database/decision-register.md), [recurrence decisions](../database/recurrence-decision-register.md), [API decisions](../api/api-decision-register.md), [AUTH decisions](../security/security-decision-register.md).
