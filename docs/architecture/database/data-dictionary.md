# Paced V1 — Logical & physical data dictionary

**Phase 05.4 | DB01–DB12 and RE01–RE08 approved; revised nine-table PostgreSQL design candidate, not implementation-ready.**

Related: [Issue #4](https://github.com/matias910/Paced/issues/4), [decision register](decision-register.md), [conceptual model](conceptual-model.md), [logical model source](logical-model.puml), [physical model source](physical-model.puml), and [constraints](database-constraints.md). Requirements and recurrence semantics are authoritative in [`../../requirements/recurrence-v1.md`](../../requirements/recurrence-v1.md); Phase 04 is merged.

## Decision record

| ID | Approved decision |
| --- | --- |
| DB01 | Separate Task and RecurringSeries concepts. |
| DB02 | On-demand slot resolution and selective persistence; no endless future rows. |
| DB03 | Combined state/override/exclusion concept. |
| DB04 | Separate reminder configuration concept; one effective reminder per activity or occurrence. |
| DB05 | Technical entities not in the core conceptual ERD. |
| DB06 | UUID primary keys for domain records. |
| DB07 | Keep standalone `tasks` separate from recurrence lineage. `recurring_series` is the permanent lineage root; immutable `recurrence_segments` hold rule/default slices while refining the conceptual RecurringSeries. |
| DB08 | Typed override columns with explicit override tracking. |
| DB09 | PostgreSQL SMALLINT array for weekly weekdays. |
| DB10 | Dedicated reminders table with one exclusive task, segment, or occurrence owner; segment ownership supports inherited defaults across splits without adding a product reminder. |
| DB11 | Hard deletion; use sparse slot suppression and source-coordinate exclusion ranges for scoped deletion, subject to G2 verification. |
| DB12 | Optimistic version checking; RE08 adds short-lived lineage locking and atomic mutation. The provisional API token/conflict contract is documented in Phase 05.5; service-level concurrency verification remains Phase 05.7. |

## Conventions

- PostgreSQL and Django migrations are the physical implementation target; table/field names shown are target names rather than a claim about automatic Django names.
- PK: primary key. FK: foreign key. UQ: uniqueness. NN: not null. Conditional means the relevant cross-field checks determine whether NULL is allowed.
- UUID4 for normal domain objects; UUIDv5(origin segment UUID, canonical YYYY-MM-DD) for recurring slots, after provenance resolution. Never derive identity from effective date or mutable ordinal.
- Store instants in TIMESTAMPTZ and distinguish floating DATE and local TIME. TIME means time without time zone; timed series persist IANA origin zone separately. User display timezone is not a permanent schedule attribute.
- All timestamps use backend-controlled time; defaults in this document describe intended behavior, not necessarily SQL server defaults. All durations and selected local times use minute resolution in the proposed V1 recurrence/reminder implementation.
- Category, segment, source and occurrence owner duplication provides composite integrity. Users cannot select a different owner or change owner identifiers. No custom icon/color/name registration fields or persisted overdue/ongoing values.
- User authentication framework/admin fields shown are a **proposed integration**; the technical authentication tables are documented separately in [`../security/security-data-model.md`](../security/security-data-model.md) and are not part of this domain ERD.

## Tables

### `users`

Account identity and ownership.

| Column | PostgreSQL type | Required | Key / check | Default | Meaning |
| --- | --- | --- | --- | --- | --- |
| `id` | `UUID` | Yes | PK | App-generated UUID | Immutable domain identifier. |
| `email` | `VARCHAR(254)` | Yes | UQ² | — | Email login identifier; normalize case and whitespace consistently. |
| `password` | `VARCHAR(128)` | Yes | — | — | Django encoded credential hash, never plaintext or confirmation. |
| `is_active` | `BOOLEAN` | Yes | — | TRUE | Account authentication eligibility. |
| `is_staff` | `BOOLEAN` | Yes | — | FALSE | Django administrative access flag. |
| `is_superuser` | `BOOLEAN` | Yes | — | FALSE | Django permissions integration; not a Paced user-facing feature. |
| `created_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Account creation. |
| `last_login` | `TIMESTAMPTZ` | No | — | NULL | Last successful login; framework-managed. |

### `categories`

User-owned grouping.

| Column | PostgreSQL type | Required | Key / check | Default | Meaning |
| --- | --- | --- | --- | --- | --- |
| `id` | `UUID` | Yes | PK | App-generated UUID | Immutable category identifier. |
| `user_id` | `UUID` | Yes | FK | — | References users.id. |
| `name` | `VARCHAR(50)` | Yes | UQ³ | — | Trimmed 1–50 chars; Uncategorized reserved. |
| `created_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Set once by backend. |
| `updated_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Backend updates on meaningful mutation. |
| `version` | `BIGINT` | Yes | — | 1 | Positive optimistic concurrency counter; increment atomically. |

### `tasks`

Independent standalone activity.

| Column | PostgreSQL type | Required | Key / check | Default | Meaning |
| --- | --- | --- | --- | --- | --- |
| `id` | `UUID` | Yes | PK | App-generated UUID | Immutable task identifier, including detached copies. |
| `user_id` | `UUID` | Yes | FK | — | Owner; never trusted from client input. |
| `category_id` | `UUID` | No | FK¹ | NULL | Optional category owned by the same user. |
| `title` | `VARCHAR(200)` | Yes | — | — | Nonblank title; validate after trimming. |
| `description` | `VARCHAR(2000)` | No | — | NULL | Optional description; no independent Notes field. |
| `priority` | `VARCHAR(10)` | No | CHECK | NULL | low, medium, high or unset. |
| `effort` | `VARCHAR(10)` | No | CHECK | NULL | low, medium, high or unset. |
| `status` | `VARCHAR(10)` | Yes | CHECK | pending | pending or completed. |
| `start_at` | `TIMESTAMPTZ` | Conditional | CHECK | NULL | Timed start instant. |
| `due_at` | `TIMESTAMPTZ` | Conditional | CHECK | NULL | Timed deadline, strictly later; duration ≤ 23h59m. |
| `all_day_date` | `DATE` | Conditional | CHECK | NULL | Floating calendar date, no timezone attached. |
| `completed_at` | `TIMESTAMPTZ` | Conditional | CHECK | NULL | Set on completion; cleared on reopen. |
| `created_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Set once by backend. |
| `updated_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Backend updates on meaningful mutation. |
| `version` | `BIGINT` | Yes | — | 1 | Positive optimistic concurrency counter; increment atomically. |

### `recurring_series`

Permanent lineage and lock/version aggregate. No task defaults or recurrence rule on the root.

| Column | PostgreSQL type | Required | Key / check | Default | Meaning |
| --- | --- | --- | --- | --- | --- |
| `id` | `UUID` | Yes | PK | UUID4 | Immutable series lineage ID. |
| `user_id` | `UUID` | Yes | FK | — | Owner; immutable. |
| `created_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Backend controlled. |
| `updated_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Last aggregate mutation. |
| `version` | `BIGINT` | Yes | CHECK | 1 | Positive aggregate version; includes sparse state and segment/reminder mutations. |

### `recurrence_segments`

A current slice or retained immutable scheduling descriptor. Current slices have active_order; retired descriptors have NULL active_order and are not independently expanded. Rule/anchor/bounds immutable once exposed; edits create successors where identity or geometry changes.

| Column | PostgreSQL type | Required | Key / check | Default | Meaning |
| --- | --- | --- | --- | --- | --- |
| `id` | `UUID` | Yes | PK | UUID4 | Segment identity and namespace for newly born slots. |
| `user_id` | `UUID` | Yes | FK¹ | — | Same user as lineage. |
| `series_id` | `UUID` | Yes | FK¹ | — | Permanent lineage. |
| `active_order` | `BIGINT` | No | UQ per series | NULL for retired | Current slice order, nonnegative; may be renumbered atomically, never an identity input. |
| `start_index` | `BIGINT` | Yes | CHECK | 0 | Inclusive index in this descriptor’s nominal generator; zero-based. |
| `end_index_exclusive` | `BIGINT` | No | CHECK | NULL | Exclusive upper index; NULL means open under the rule termination. |
| `anchor_source_segment_id` | `UUID` | No | FK¹ | NULL | Explicit mapped selected anchor source for structural date move; must reference source slice. |
| `anchor_source_index` | `BIGINT` | No | CHECK | NULL | Original nominal index paired with anchor source segment. |
| `category_id` | `UUID` | No | FK¹ | NULL | Optional category owned by the same user. |
| `title` | `VARCHAR(200)` | Yes | — | — | Nonblank title; validate after trimming. |
| `description` | `VARCHAR(2000)` | No | — | NULL | Optional description; no independent Notes field. |
| `priority` | `VARCHAR(10)` | No | CHECK | NULL | low, medium, high or unset. |
| `effort` | `VARCHAR(10)` | No | CHECK | NULL | low, medium, high or unset. |
| `frequency` | `VARCHAR(10)` | Yes | CHECK | — | daily, weekly, monthly or yearly. |
| `repeat_interval` | `SMALLINT` | Yes | CHECK | 1 | 1–99 recurrence units. |
| `weekdays` | `SMALLINT[]` | Conditional | CHECK | NULL | Weekly only; distinct ISO weekdays 1=Mon to 7=Sun. |
| `pattern_anchor_date` | `DATE` | Yes | — | — | Preserved recurrence pattern anchor; not necessarily segment first slot. |
| `first_occurrence_date` | `DATE` | Yes | — | — | First nominal slot of the underlying pattern at index 0; slice start may be later. |
| `local_start_time` | `TIME` | Conditional | CHECK | NULL | Timed wall-clock start, minute precision. |
| `duration_minutes` | `SMALLINT` | Conditional | CHECK | NULL | Elapsed duration, 1–1439 minutes. |
| `origin_timezone` | `VARCHAR(100)` | Conditional | CHECK | NULL | Timed series IANA zone; validated by service. All-day floats. |
| `end_type` | `VARCHAR(10)` | Yes | CHECK | never | never, date or count. |
| `end_date` | `DATE` | Conditional | CHECK | NULL | Inclusive calendar end; date type only. |
| `end_count` | `SMALLINT` | Conditional | CHECK | NULL | 1–999 slots for the configured pattern; an unchanged nonstructural split copies this bound. Structural suffix replacement with unchanged count uses remaining budget. |
| `created_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Set once by backend. |
| `updated_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Backend updates on meaningful mutation. |

### `recurrence_segment_sources`

Technical non-slot provenance. Each edge maps an immutable source slice to a target segment; no row per generated occurrence. See the architecture for ancestry and collision handling.

| Column | PostgreSQL type | Required | Key / check | Default | Meaning |
| --- | --- | --- | --- | --- | --- |
| `id` | `UUID` | Yes | PK | UUID4 | Immutable edge. |
| `user_id` | `UUID` | Yes | FK¹ | — | Same owner as root and both segments. |
| `series_id` | `UUID` | Yes | FK¹ | — | Same lineage as both segments. |
| `target_segment_id` | `UUID` | Yes | FK¹ | — | Successor descriptor. |
| `source_segment_id` | `UUID` | Yes | FK¹ | — | Older descriptor; source graph must be acyclic. |
| `source_start_index` | `BIGINT` | Yes | CHECK | — | Inclusive original generator index in source slice. |
| `source_end_index_exclusive` | `BIGINT` | No | CHECK | NULL | Exclusive index; NULL only for open source slice. |
| `source_order` | `BIGINT` | Yes | UQ per target | — | Original source slice order; not a slot identity or tie-breaker for collisions. |
| `match_mode` | `VARCHAR(10)` | Yes | CHECK | — | copy (same pattern/index) or date (exact nominal local date). |

### `recurrence_exclusion_ranges`

Technical permanent suppression of a scoped-deletion source slice, including an indefinite suffix. Identity trace membership, not effective display date, determines suppression. No per-slot tombstones for infinite ranges. An individual delete/detach still uses occurrence_states. Exact ancestry composition requires G2 verification.

| Column | PostgreSQL type | Required | Key / check | Default | Meaning |
| --- | --- | --- | --- | --- | --- |
| `id` | `UUID` | Yes | PK | UUID4 | Range marker. |
| `user_id` | `UUID` | Yes | FK¹ | — | Same owner as root. |
| `series_id` | `UUID` | Yes | FK¹ | — | Permanent lineage. |
| `source_segment_id` | `UUID` | Yes | FK¹ | — | Immutable source descriptor. |
| `start_index` | `BIGINT` | Yes | CHECK | — | Inclusive deleted nominal index. |
| `end_index_exclusive` | `BIGINT` | No | CHECK | NULL | Exclusive upper index; NULL open within source rule. |
| `created_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Backend controlled. |

### `occurrence_states`

Sparse state for original occurrence identity.

| Column | PostgreSQL type | Required | Key / check | Default | Meaning |
| --- | --- | --- | --- | --- | --- |
| `occurrence_id` | `UUID` | Yes | PK⁴ | Canonical resolver | Canonical UUIDv5 after immutable provenance resolution. |
| `user_id` | `UUID` | Yes | FK | — | Redundant owner for same-user composite integrity; service derives from series. |
| `series_id` | `UUID` | Yes | FK¹ | — | Permanent owning series lineage; immutable. |
| `origin_segment_id` | `UUID` | Yes | FK¹ | — | Immutable birth namespace; retained as provenance. |
| `original_slot_date` | `DATE` | Yes | UQ with origin segment | — | Immutable birth date, not effective date. |
| `last_segment_id` | `UUID` | Yes | FK¹ | — | Most recent assigned descriptor; active state requires current live slice, markers may remain on retired slices. |
| `last_slot_index` | `BIGINT` | Yes | CHECK | — | Nominal index in last segment; reassignment by domain service only. |
| `status` | `VARCHAR(10)` | Conditional | CHECK | pending when active | pending/completed for active rows; NULL for exclusion markers. |
| `disposition` | `VARCHAR(10)` | Yes | CHECK | active | active, excluded or detached; non-active markers suppress regeneration. |
| `completed_at` | `TIMESTAMPTZ` | Conditional | CHECK | NULL | Set for active completed; otherwise NULL. |
| `overridden_fields` | `TEXT[]` | Yes | CHECK | {} (empty array) | Explicit set of title, description, category, priority, effort, schedule; NULL is never a mask member. |
| `override_title` | `VARCHAR(200)` | Conditional | CHECK | NULL | Only populated for explicit title override; nonblank if flagged. |
| `override_description` | `VARCHAR(2000)` | No | CHECK | NULL | Explicit NULL clears description when flagged. |
| `override_category_id` | `UUID` | No | FK¹ | NULL | Explicit NULL clears category when flagged; same-user category only. |
| `override_priority` | `VARCHAR(10)` | No | CHECK | NULL | Explicit NULL means unset when flagged. |
| `override_effort` | `VARCHAR(10)` | No | CHECK | NULL | Explicit NULL means unset when flagged. |
| `override_start_at` | `TIMESTAMPTZ` | Conditional | CHECK | NULL | Explicit schedule group; never independent of due_at. |
| `override_due_at` | `TIMESTAMPTZ` | Conditional | CHECK | NULL | Explicit schedule group; duration ≤ 23h59m. |
| `override_all_day_date` | `DATE` | Conditional | CHECK | NULL | Explicit all-day schedule group. |
| `completed_snapshot_start_at` | `TIMESTAMPTZ` | Conditional | CHECK | NULL | Historical completed timed start; separate from user overrides. |
| `completed_snapshot_due_at` | `TIMESTAMPTZ` | Conditional | CHECK | NULL | Historical completed timed end. |
| `completed_snapshot_all_day_date` | `DATE` | Conditional | CHECK | NULL | Historical completed floating date. |
| `reminder_mode` | `VARCHAR(10)` | Conditional | CHECK | inherit when active | inherit, off, custom for active rows; NULL for exclusion markers. |
| `created_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Set once by backend. |
| `updated_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Backend updates on meaningful mutation. |
| `version` | `BIGINT` | Yes | — | 1 | Positive optimistic concurrency counter; increment atomically. |

### `reminders`

One timing configuration per owner.

| Column | PostgreSQL type | Required | Key / check | Default | Meaning |
| --- | --- | --- | --- | --- | --- |
| `id` | `UUID` | Yes | PK | App-generated UUID | Configuration identity, not delivery history. |
| `task_id` | `UUID` | Conditional | FK/UQ | NULL | Standalone task; one of three exclusive owner references. |
| `segment_id` | `UUID` | Conditional | FK/UQ | NULL | Segment-owned inherited default; absent means off. Retired segments have no active reminder. |
| `occurrence_id` | `UUID` | Conditional | FK/UQ | NULL | Explicit custom timing on active occurrence state. |
| `offset_minutes` | `SMALLINT` | Conditional | CHECK | NULL | Timed preset: 0, 5, 15, 30, 60, 1440 minutes before start. |
| `local_reminder_time` | `TIME` | Conditional | CHECK | NULL | All-day time of day; minute precision. |
| `created_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Configuration creation. |
| `updated_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Configuration modification; owner version also bumps. |

## Relationship and key qualifications

1. Composite FK references `(user_id, id)` for categories and recurring_series; segments additionally expose `(user_id, series_id, id)` for source, anchor-source and occurrence references. Add corresponding unique keys. For a nullable category link use ordinary MATCH SIMPLE semantics with non-null user_id and explicit service-level transactional clearing before category deletion. All mandatory lineage coordinates are non-null; optional anchor pair must be both null or both present. User ownership is independently validated in every API operation.
2. Case-insensitive unique normalized email, using a consistent normalization policy and a unique expression constraint/index. Email verification is not required in V1. Recovery code storage, session and revocation schema are deferred.
3. Category unique index on `(user_id, lower(name))`; stored names trimmed; reserved word checked case-insensitively. No synthetic Uncategorized row.
4. UUID PK identifies the birth slot. Unique (origin_segment_id, original_slot_date) as defensive integrity; unique (last_segment_id, last_slot_index) for persisted assignments. Canonical UUID generation, live membership and one-to-one mapping validated by service. No uniqueness by lineage + date (overlapping slices can share calendar dates).

The reminders table has three individually unique optional foreign keys, with an exclusive-OR exactly-one-owner constraint. An occurrence without state or with inherit mode resolves the effective segment reminder; off has no configuration; custom has exactly one configuration. This physical extension of the conceptual reminder model represents occurrence overrides, not multiple reminders.

## V1 scheduling and recurrence semantics

- Standalone schedule is derived from the three columns. Unscheduled: all NULL; all-day: only date; timed: start + due, no all-day date. A recurring activity can be all-day or timed only; all-day uses the date pattern and no local timed fields. An active occurrence cannot override to unscheduled: detachment creates a standalone task instead.
- Store the pattern anchor independently of the segment's first slot. A nonstructural split retains the original pattern (monthly day clamping, leap-day, multiweek phase), and unchanged finite count follows remaining original slots, including excluded slots.
- Segments and immutable source edges represent live slices, stop/truncate boundaries and retained descriptors. No blanket assumption that an ended series can be discarded; a moved occurrence may remain relevant.
- The occurrence mask separates inherited values from explicit clearing, even if both store NULL. Treat schedule as one atomic override group. The completed snapshot is system-maintained and distinct from the user mask. Snapshot captures the effective completed scheduling state and supports the approved historical protection rules; protect snapshot under both series scopes; individual schedule edit updates snapshot; reopening preserves effective schedule via grouped override if necessary and clears snapshot. Other inherited fields are not frozen.
- Excluded and detached rows are suppression markers, not deleted standalone tasks. They never enter views or count as pending/completed; retain immutable slot identity, clear user-editable payload and reminder configuration when no longer active. Detachment retains the effective state in an independent task transactionally. No durable reference to that detached task is required for suppressing the original slot, even when the standalone task is subsequently deleted.
- Status is pending/completed only for active activities. Overdue, ongoing, Inbox and Timeline are derived; do not store counters on user rows. Evaluate a pending all-day task at the start of the next display-local day; timed tasks use now > due_at. Completed is never overdue.
- One backend resolver applies original dates + moved-in override candidates, exclusions, inheritance and snapshots, effective range filtering and stable deduplication. All retained series contribute according to the approved bounded Tasks collection; overdue and completed count semantics remain workspace-wide.
- Timed reminders default to 30 minutes before start when configured by the creation flow; all-day Off by default (suggest 09:00 when enabled). Missing default reminder row means Off; explicit Off is tracked in the editor and occurrence override state. Timing changes reconcile eligibility according to 03.8. Browser permission is device-local and separate from reminder data.

## Phase gates

**05.4:** RE01–RE08 approved; mapping contract and nine-table schema candidate described in [recurrence-architecture.md](recurrence-architecture.md). G1–G3 exceptional mapping, ancestry/range-exclusion composition, and symbolic identity/order proof remain technical review and verification gates. REC-01–REC-17 and RA-01–RA-30 are design-level scenarios, not executed tests. No migration authorization.

**05.5–05.9:** API serialization/validation, optimistic expected-version protocol and conflict behavior, session/recovery, idempotency keys, reminder delivery claims, cross-tab coordination and technical data lifecycle. No passwords or raw secrets in logs; exact security controls are outside this document.

**05.10–05.11:** actual PostgreSQL major version, hosting, backup retention, query plans and CI PostgreSQL testing. Library deliverables contain no application code or executed schema.

## Sources and precedence

- [Issue #1: scheduling and overdue](https://github.com/matias910/Paced/issues/1)
- [Issue #4: data model](https://github.com/matias910/Paced/issues/4)
- [Issue #6: account registration](https://github.com/matias910/Paced/issues/6)
- [Issues #18–20: categories](https://github.com/matias910/Paced/issues/18)
- [Issue #27: reminders](https://github.com/matias910/Paced/issues/27)
- [Issue #28: browser permission](https://github.com/matias910/Paced/issues/28)
- [Recurrence V1 specification](../../requirements/recurrence-v1.md)
- Approved flow sources: [task creation](../../ux/puml/03.3-create-task-flow.puml), [recurrence configuration](../../ux/puml/03.7a-configure-recurrence-flow.puml), [occurrence lifecycle](../../ux/puml/03.7b-occurrence-lifecycle-flow.puml), [recurring edits](../../ux/puml/03.7c-edit-recurring-task-flow.puml), [recurrence deletion](../../ux/puml/03.7d-delete-stop-recurrence-flow.puml), and [reminder delivery](../../ux/puml/03.8b-reminder-delivery-flow.puml).

If these sources conflict, flag and reconcile instead of changing behavior. The diagram and dictionary are an approved design baseline; the physical schema remains a design candidate pending exceptional-case review, later technical decisions and implementation verification.
