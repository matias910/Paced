# Paced V1 — Logical & physical data dictionary

**Phase 05.3 | Approved DB01–DB12; reviewed design baseline—not implementation-ready.**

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
| DB07 | Separate physical tasks and recurring_series. |
| DB08 | Typed override columns with explicit override tracking. |
| DB09 | PostgreSQL SMALLINT array for weekly weekdays. |
| DB10 | Dedicated reminders table with exclusive ownership. |
| DB11 | Hard deletion with recurrence-specific exclusion markers. |
| DB12 | Optimistic version checking; exact protocol and transaction policy in later phases. |

## Conventions

- PostgreSQL and Django migrations are the physical implementation target; table/field names shown are target names rather than a claim about automatic Django names.
- PK: primary key. FK: foreign key. UQ: uniqueness. NN: not null. Conditional means the relevant cross-field checks determine whether NULL is allowed.
- UUIDs for normal domain objects are proposed as application-generated UUID4; **occurrence IDs are the exception** and must derive from a canonical stable slot identity or an equivalent mapping, not a fresh random ID on each request.
- Store instants in TIMESTAMPTZ and distinguish floating DATE and local TIME. TIME means time without time zone; timed series persist IANA origin zone separately. User display timezone is not a permanent schedule attribute.
- All timestamps use backend-controlled time; defaults in this document describe intended behavior, not necessarily SQL server defaults. All durations and selected local times use minute resolution in the proposed V1 recurrence/reminder implementation.
- Category and occurrence owner duplication provides composite integrity. Users cannot select a different owner or change owner identifiers. No custom icon/color/name registration fields or persisted overdue/ongoing values.
- User authentication framework/admin fields shown are a **proposed integration**; framework-managed permission joins and technical tables are not enumerated in this domain baseline.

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

Repeating activity defaults and pattern.

| Column | PostgreSQL type | Required | Key / check | Default | Meaning |
| --- | --- | --- | --- | --- | --- |
| `id` | `UUID` | Yes | PK | App-generated UUID | Immutable series segment identifier; split creates new segment. |
| `user_id` | `UUID` | Yes | FK | — | Owner; never trusted from client input. |
| `category_id` | `UUID` | No | FK¹ | NULL | Optional category owned by the same user. |
| `title` | `VARCHAR(200)` | Yes | — | — | Nonblank title; validate after trimming. |
| `description` | `VARCHAR(2000)` | No | — | NULL | Optional description; no independent Notes field. |
| `priority` | `VARCHAR(10)` | No | CHECK | NULL | low, medium, high or unset. |
| `effort` | `VARCHAR(10)` | No | CHECK | NULL | low, medium, high or unset. |
| `frequency` | `VARCHAR(10)` | Yes | CHECK | — | daily, weekly, monthly or yearly. |
| `repeat_interval` | `SMALLINT` | Yes | CHECK | 1 | 1–99 recurrence units. |
| `weekdays` | `SMALLINT[]` | Conditional | CHECK | NULL | Weekly only; distinct ISO weekdays 1=Mon to 7=Sun. |
| `pattern_anchor_date` | `DATE` | Yes | — | — | Preserved recurrence pattern anchor; not necessarily segment first slot. |
| `first_occurrence_date` | `DATE` | Yes | — | — | First original slot in the segment; may differ from anchor. |
| `local_start_time` | `TIME` | Conditional | CHECK | NULL | Timed wall-clock start, minute precision. |
| `duration_minutes` | `SMALLINT` | Conditional | CHECK | NULL | Elapsed duration, 1–1439 minutes. |
| `origin_timezone` | `VARCHAR(100)` | Conditional | CHECK | NULL | Timed series IANA zone; validated by service. All-day floats. |
| `end_type` | `VARCHAR(10)` | Yes | CHECK | never | never, date or count. |
| `end_date` | `DATE` | Conditional | CHECK | NULL | Inclusive calendar end; date type only. |
| `end_count` | `SMALLINT` | Conditional | CHECK | NULL | 1–999 original slots; excluded slots consume count. |
| `created_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Set once by backend. |
| `updated_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Backend updates on meaningful mutation. |
| `version` | `BIGINT` | Yes | — | 1 | Positive optimistic concurrency counter; increment atomically. |

### `occurrence_states`

Sparse state for original occurrence identity.

| Column | PostgreSQL type | Required | Key / check | Default | Meaning |
| --- | --- | --- | --- | --- | --- |
| `occurrence_id` | `UUID` | Yes | PK⁴ | Canonical resolver | Stable identity, not random per resolution; algorithm pending Phase 05.4. |
| `user_id` | `UUID` | Yes | FK | — | Redundant owner for same-user composite integrity; service derives from series. |
| `series_id` | `UUID` | Yes | FK¹ | — | Owning series segment; reassociation only by recurrence service. |
| `original_slot_date` | `DATE` | Yes | — | — | Original slot coordinate, not effective moved date; not identity or unique key by itself. |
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
| `series_id` | `UUID` | Conditional | FK/UQ | NULL | Recurring series default. |
| `occurrence_id` | `UUID` | Conditional | FK/UQ | NULL | Explicit custom timing on active occurrence state. |
| `offset_minutes` | `SMALLINT` | Conditional | CHECK | NULL | Timed preset: 0, 5, 15, 30, 60, 1440 minutes before start. |
| `local_reminder_time` | `TIME` | Conditional | CHECK | NULL | All-day time of day; minute precision. |
| `created_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Configuration creation. |
| `updated_at` | `TIMESTAMPTZ` | Yes | — | Creation instant | Configuration modification; owner version also bumps. |

## Relationship and key qualifications

1. Composite FK references `(user_id, id)` for categories and recurring_series; add corresponding unique keys on those target pairs. For a nullable category link use ordinary MATCH SIMPLE semantics with non-null user_id and explicit service-level transactional clearing before category deletion. For the occurrence's series link both columns are mandatory. User ownership is independently validated in every API operation.
2. Case-insensitive unique normalized email, using a consistent normalization policy and a unique expression constraint/index. Email verification is not required in V1. Recovery code storage, session and revocation schema are deferred.
3. Category unique index on `(user_id, lower(name))`; stored names trimmed; reserved word checked case-insensitively. No synthetic Uncategorized row.
4. UUID PK identifies the original slot independently of its current series segment, its effective date and its ordinal. **Do not add a uniqueness constraint on (series_id, original_slot_date) until revision/lineage rules are finalized.** Enforce the one-state-per-original-slot invariant once canonical ID resolution is specified. A prospective virtual occurrence does not require a state row; mutation, exclusion, completion or custom reminder can require one.

The reminders table has three individually unique optional foreign keys, with an exclusive-OR exactly-one-owner constraint. An occurrence without state or with inherit mode resolves the effective series reminder; off has no configuration; custom has exactly one configuration. This physical extension of the conceptual reminder model represents occurrence overrides, not multiple reminders.

## V1 scheduling and recurrence semantics

- Standalone schedule is derived from the three columns. Unscheduled: all NULL; all-day: only date; timed: start + due, no all-day date. A recurring activity can be all-day or timed only; all-day uses the date pattern and no local timed fields. An active occurrence cannot override to unscheduled: detachment creates a standalone task instead.
- Store the pattern anchor independently of the segment's first slot. A nonstructural split retains the original pattern (monthly day clamping, leap-day, multiweek phase), and unchanged finite count follows remaining original slots, including excluded slots.
- Recurring series need a representation for segments, stop/truncate boundaries and retained rule revisions. That representation is deliberately not finalized here. No blanket assumption that an ended series can be discarded; a moved occurrence may remain relevant.
- The occurrence mask separates inherited values from explicit clearing, even if both store NULL. Treat schedule as one atomic override group. The completed snapshot is system-maintained and distinct from the user mask. Snapshot captures the effective completed scheduling state and supports the approved historical protection rules; explicit edit/reopen behavior must follow Phase 05.4, rather than freezing every completed field forever.
- Excluded and detached rows are suppression markers, not deleted standalone tasks. They never enter views or count as pending/completed; retain immutable slot identity, clear user-editable payload and reminder configuration when no longer active. Detachment retains the effective state in an independent task transactionally. No durable reference to that detached task is required for suppressing the original slot, even when the standalone task is subsequently deleted.
- Status is pending/completed only for active activities. Overdue, ongoing, Inbox and Timeline are derived; do not store counters on user rows. Evaluate a pending all-day task at the start of the next display-local day; timed tasks use now > due_at. Completed is never overdue.
- One backend resolver applies original dates + moved-in override candidates, exclusions, inheritance and snapshots, effective range filtering and stable deduplication. All retained series contribute according to the approved bounded Tasks collection; overdue and completed count semantics remain workspace-wide.
- Timed reminders default to 30 minutes before start when configured by the creation flow; all-day Off by default (suggest 09:00 when enabled). Missing default reminder row means Off; explicit Off is tracked in the editor and occurrence override state. Timing changes reconcile eligibility according to 03.8. Browser permission is device-local and separate from reminder data.

## Phase gates

**05.4 mandatory before occurrence/series migrations:** canonical identity/namespace, original sequence ordering, revision and segment bounds, preservation of exclusions across structural edits, surviving-slot matching, historical schedule snapshots and efficient effective-overlap queries. Prove REC-01–REC-17 before closing this design gate; design does not authorize migrations.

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

If these sources conflict, flag and reconcile instead of changing behavior. The diagram and dictionary are an approved design baseline; the physical schema is not implementation-ready until the Phase 05.4 recurrence architecture gate and later technical decisions are resolved.
