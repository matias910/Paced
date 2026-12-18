# Paced — Database Design Decision Register

**Status:** DB01–DB12 approved. Phase 05.3 conceptual, logical, and physical design baseline is documented; physical implementation remains gated by Phase 05.4 recurrence architecture.

| ID | Approved decision | Applied in |
|---|---|---|
| DB01 | Model `Task` and `RecurringSeries` as separate domain concepts. | [Conceptual model](conceptual-model.md), [logical model](logical-model.png) |
| DB02 | Resolve recurrence on demand and persist only necessary state; never materialize an infinite future series. | Conceptual and logical models, [data dictionary](data-dictionary.md) |
| DB03 | Use one occurrence-state/override concept for explicit field changes and exclusions. | Logical/physical models, dictionary, [constraints](database-constraints.md) |
| DB04 | Represent reminder configuration separately, with at most one effective configuration per supported owner; occurrences inherit or override series configuration. | Conceptual/logical/physical models, dictionary, constraints |
| DB05 | Keep sessions, password recovery, idempotency, and delivery claims outside the core conceptual domain ERD. | [Conceptual model](conceptual-model.md); technical mechanisms remain later architecture work |
| DB06 | Use UUID primary keys for domain records. Occurrence identity must be stable and canonical, not randomly generated per resolution. | Logical/physical models, dictionary, constraints |
| DB07 | Keep standalone `tasks` separate from `recurring_series`. | Logical/physical models, dictionary |
| DB08 | Represent occurrence overrides with typed values and an explicit field mask so inheritance is distinguishable from explicit clearing. | Logical/physical models, dictionary, constraints |
| DB09 | Represent weekly weekdays as a PostgreSQL `SMALLINT[]`, with distinct ISO weekday values 1–7. | Logical/physical models, dictionary, constraints |
| DB10 | Use a dedicated `reminders` relation with exclusive owner references and at most one configuration per owner; occurrence-specific custom timing is supported. | Logical/physical models, dictionary, constraints |
| DB11 | Use hard deletion for domain records and retain recurrence-specific exclusion markers where required to prevent slot regeneration. | Dictionary and constraints |
| DB12 | Use optimistic version checking for concurrent mutation. The exact token format, transaction/locking policy, and conflict protocol remain to be designed. | Logical/physical models, dictionary, constraints |

## Phase 05.4 implementation gate

DB01–DB12 approve the design direction, not a final migration contract. Before any recurrence schema implementation, resolve canonical occurrence identity and namespace, original slot ordering across splits, series revisions and segment boundaries, virtual-to-persisted slot mapping, exclusion preservation, surviving-slot matching, historical schedule snapshots, and efficient effective-overlap queries. Validate the design against REC-01–REC-17 and the approved recurrence lifecycle. Do not generate Django models or migrations until this gate is reviewed.

Related artifacts: [conceptual model](conceptual-model.md), [conceptual ERD](conceptual-model.png), [logical ERD source](logical-model.puml) and [export](logical-model.png), [physical ERD source](physical-model.puml) and [export](physical-model.png), [data dictionary](data-dictionary.md), [constraints and indexes](database-constraints.md).
