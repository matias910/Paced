# Paced — Database Design Decision Register

**Status:** DB01–DB12 and RE01–RE08 (Option C) are approved. The revised nine-table Phase 05.4 design is a technical candidate; G1–G3 remain review and verification gates. It is not implementation-ready.

| ID | Approved decision | Applied in |
|---|---|---|
| DB01 | Model `Task` and `RecurringSeries` as separate domain concepts. | [Conceptual model](conceptual-model.md), [logical model](logical-model.png) |
| DB02 | Resolve recurrence on demand and persist only necessary state; never materialize an infinite future series. | Conceptual and logical models, [data dictionary](data-dictionary.md) |
| DB03 | Use one occurrence-state/override concept for explicit field changes and exclusions. | Logical/physical models, dictionary, [constraints](database-constraints.md) |
| DB04 | Represent reminder configuration separately, with at most one effective configuration per supported owner; occurrences inherit or override series configuration. | Conceptual/logical/physical models, dictionary, constraints |
| DB05 | Keep sessions, password recovery, idempotency, and delivery claims outside the core conceptual domain ERD. | [Conceptual model](conceptual-model.md); proposed authentication tables are separately documented in the [security technical data model](../security/security-data-model.md), not added to the domain ERD |
| DB06 | Use UUID primary keys for domain records. Occurrence identity must be stable and canonical, not randomly generated per resolution. | Logical/physical models, dictionary, constraints |
| DB07 | Keep standalone `tasks` separate from the recurring domain. The conceptual `RecurringSeries` remains the user-facing recurring definition; physically, `recurring_series` is its permanent lineage root and `recurrence_segments` hold immutable rule/default slices. | Conceptual and logical/physical models, dictionary, [recurrence architecture](recurrence-architecture.md) |
| DB08 | Represent occurrence overrides with typed values and an explicit field mask so inheritance is distinguishable from explicit clearing. | Logical/physical models, dictionary, constraints |
| DB09 | Represent weekly weekdays as a PostgreSQL `SMALLINT[]`, with distinct ISO weekday values 1–7. | Logical/physical models, dictionary, constraints |
| DB10 | Use a dedicated `reminders` relation with exclusive owner references and at most one configuration per owner. The technical owner may be a task, live recurrence segment, or occurrence override; this refines inheritance across split segments, not the product's one-effective-reminder behavior. | Conceptual and logical/physical models, dictionary, constraints |
| DB11 | Use hard deletion for domain records. Individual slot suppression uses sparse occurrence state; scoped permanent deletion uses source-coordinate exclusion ranges, subject to G2 verification. | Dictionary and constraints |
| DB12 | Use optimistic version checking for concurrent mutation. RE08 adds lineage locking and atomic transactions. The provisional API token/conflict contract is documented in Phase 05.5; service-level concurrency verification remains Phase 05.7. | Logical/physical models, dictionary, constraints |

## Phase 05.4 implementation gate

See the [recurrence decision register](recurrence-decision-register.md), [architecture](recurrence-architecture.md), and [verification scenarios](recurrence-test-scenarios.md). The nine-table candidate refines the conceptual Series as a lineage root and technical segments. G1–G3 cover ambiguous identity/default mapping, ancestry/range-exclusion composition, and proof of one-to-one symbolic identity/order mapping. No Django models or migrations are authorized; do not close #4 or call the schema implementation-ready.

Related artifacts: [conceptual model](conceptual-model.md), [conceptual ERD](conceptual-model.png), [logical ERD source](logical-model.puml) and [export](logical-model.png), [physical ERD source](physical-model.puml) and [export](physical-model.png), [data dictionary](data-dictionary.md), [constraints and indexes](database-constraints.md), [recurrence resolution flow](recurrence-resolution-flow.puml), and [test scenarios](recurrence-test-scenarios.md).
