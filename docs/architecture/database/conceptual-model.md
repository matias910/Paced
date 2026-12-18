# Paced V1 — Conceptual database model

**Phase:** 05.2 · Conceptual Database Design  
**Status:** Complete; DB01–DB05 approved and integrated. DB06–DB12 are recorded in the [database decision register](decision-register.md).
**Related issue:** [#4 — Design Paced data model](https://github.com/matias910/Paced/issues/4)

The model describes business concepts and relationships, not a final PostgreSQL schema. The independently hosted React frontend consumes the backend-authoritative Django REST API. No migrations, indexes, storage keys, or physical tables are specified here. See the [conceptual ERD](conceptual-model.png).

The approved conceptual `RecurringSeries` remains one user-facing recurring definition. The Phase 05.4 physical candidate refines its representation into a permanent lineage root and technical recurrence segments that hold rule/default slices across structural edits. Segments and provenance edges are implementation architecture, not additional product concepts or a change to the approved recurrence behavior; see the [recurrence architecture](recurrence-architecture.md).

## Approved decisions

| ID | Decision | Rationale |
| --- | --- | --- |
| DB01 | Separate conceptual Task and RecurringSeries entities. | A standalone activity has an independent lifecycle; a repeating definition generates occurrences. Shared properties may be consolidated later. |
| DB02 | On-demand recurrence resolution with selective persistence. | Indefinite series do not require infinite future database rows; retain the information necessary to preserve identity, history, exceptions and state. |
| DB03 | Combined OccurrenceOverride concept for field overrides and exclusions. | Model both customization and exclusion without introducing another core concept. Excluded slots cannot become active tasks. |
| DB04 | Separate conceptual Reminder configuration entity. | Timing configuration and inheritance deserve explicit modeling. V1 has at most one effective reminder per activity/occurrence, not multiple independent reminders; occurrence-specific timing is an override of the series configuration. |
| DB05 | Keep the conceptual domain ERD clean. | Sessions, password recovery, idempotency records, and delivery claims are supporting technical concerns to design separately. |

## Entities

| Concept | Responsibility and representative properties (not a data dictionary) |
| --- | --- |
| User | Account identity, email, authentication ownership. Registration does not collect first or last name. Credential storage and session handling belong to the security design; never store plaintext passwords. |
| Category | User-owned category name; can exist with no assigned activities. Uncategorized is a view of unassigned items, not a required category record. Custom colors/icons are deferred. |
| Task | Independent standalone activity, including a detached occurrence when applicable. Title, optional description/category, priority/effort, schedule and independent completion state. |
| RecurringSeries | User-owned repeating definition: shared task properties, recurrence rule, original anchor, and origin time zone where applicable. A series has no single completion state for all of its occurrences. Its physical lineage root and technical segment descriptors are described separately in the recurrence architecture. |
| Occurrence | A conceptual original slot associated with one series; stable original identity, original slot order, effective schedule and independent pending/completed state. A slot can exist conceptually without being materialized as a row. Excluded slots are not active task occurrences. |
| OccurrenceOverride | An optional record/concept of field-level changes or an exclusion for one stable original slot. Supports explicit cleared values distinct from inherited values; exclusion is not an active occurrence. |
| Reminder | One effective reminder at most per standalone task or repeating definition. Represents timing configuration, not a notification log, delivery claim or separate scheduled background job. An occurrence inherits, disables, or customizes the series reminder; physical occurrence ownership is an override representation, not an additional reminder slot. |

## Conceptual relationships

| Relationship | Cardinality and interpretation |
| --- | --- |
| User → Category | One user owns zero or many categories; each category has exactly one owner. |
| User → Task | One user owns zero or many standalone tasks; each standalone task has exactly one owner. |
| User → RecurringSeries | One user owns zero or many series; each series has exactly one owner. |
| Category ↔ Task | Each task has zero or one category; a category can organize zero or many tasks. |
| Category ↔ RecurringSeries | Each series has zero or one default category; a category can organize zero or many series. |
| RecurringSeries → Occurrence | Each conceptual slot belongs to one series; a series resolves zero or many visible/effective slots depending on its lifecycle and exclusions. The approved recurrence rule must have a valid first slot; zero visible slots is not permission to create an invalid rule. |
| Occurrence → OccurrenceOverride | Each original slot has zero or one conceptual override/exclusion; every override targets exactly one stable original slot. This does not require a physical occurrence row. |
| Category ↔ OccurrenceOverride | An override may explicitly specify zero or one category; a category can be referenced by zero or many overrides. Inheritance, explicit clearing, and explicit category assignment are distinct. |
| Task / RecurringSeries → Reminder | Each task or series has zero or one configured reminder. Each reminder has exactly one conceptual owner, either Task or RecurringSeries (exclusive OR); never both or neither. Occurrences inherit series configuration unless overridden; a custom occurrence configuration remains the single effective reminder for that occurrence. |

## Business invariants

- Every domain operation is scoped to the authenticated user. Categories and their assigned tasks, series and overrides must share an owner.
- Category deletion preserves tasks and series, clearing category references atomically, including references in overrides. Explicitly cleared occurrence categories must not accidentally re-inherit a deleted category.
- Scheduling modes are Unscheduled, All-Day, and Timed. Unscheduled clears schedule information and disables recurrence/reminders. All-Day uses floating calendar dates. Timed activities have start and due instants, with due strictly after start and duration no more than 23h59m. Recurring timed rules preserve origin time zone and wall-clock start with elapsed duration; approved DST rules apply.
- Only Pending and Completed are stored completion concepts; Overdue and Ongoing are derived from effective scheduling and completion. Inbox, Tasks, Timeline, and Overdue are views, not separate ownership entities.
- Recurrence identity, original ordering, and effective schedule are distinct. Reordering or moving an occurrence cannot transfer status or exclusions to another slot. Deleted/detached slots consume their original count where applicable and never silently regenerate.
- Daily, weekly, monthly and yearly rules use the approved frequency, interval, weekday, clamping and end-condition semantics. Infinite future slots are not eagerly materialized. One canonical backend resolution layer serves all views, counters and reminder eligibility.
- Single occurrence edits preserve series defaults; series scope edits propagate only explicitly changed fields. Structural edits, stop repeating, scoped deletion and detachment obey the approved preservation matrix and original slot ordering. Historical completed scheduling remains protected where required.
- Reminders are open-session only. Timed reminders anchor to the start, all-day reminders use the approved local-time configuration. A standalone unscheduled task cannot have an active reminder. An occurrence may override, disable or inherit its series reminder. Multiple reminders, snooze and history are deferred. Notification permission is device/browser state, not an independent reminder entity.
- Account deletion removes user-owned domain data and revokes access; backup retention/restoration safeguards remain for security design.

## Deferred to subsequent phases

- Technical proof and verification of occurrence identity/lineage across revisions and splits, original ordering, segment boundaries, virtual-to-persisted mapping, and effective-overlap queries remain outstanding; see [G1–G3](recurrence-architecture.md#9-remaining-technical-and-product-review-gates-do-not-hide-them).
- Selective persistence, status/history and structural split implementation, with safe atomic mutation and deterministic resolution.
- Concrete API contracts, concurrency/version checks, idempotency, security/session/recovery mechanisms, reminder delivery claims, and deployment/backup choices.
- Exact priority/effort defaults, technical timestamps and user-facing field limits are to be reconciled with the authoritative requirements in the logical data dictionary.

## Authoritative context

Use the latest reconciled requirements, especially [recurrence-v1.md](../../requirements/recurrence-v1.md), issue #1 (scheduling), #2 (navigation), #3 (design handoff), #4 (database design), #5 (API boundaries), and the approved reminder/account lifecycle flows in [`../../ux/puml/`](../../ux/puml/). Preserve approved REC and REM acceptance scenarios.

The diagram is a review artifact accompanying this document. It is supplied as a PNG; no PlantUML source was provided for the conceptual ERD. Do not infer physical tables solely from the conceptual diagram or close #4 until recurrence architecture is finalized and the database design gate is approved.
