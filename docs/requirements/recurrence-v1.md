# Paced V1 — Recurring Tasks Specification

**Status:** Approved (Authoritative Reference for Phase 03–05)  
**Related UX Diagrams:** `03.7a-configure-recurrence-flow.puml`, `03.7b-occurrence-lifecycle-flow.puml`, `03.7c-edit-recurring-task-flow.puml`, `03.7d-delete-stop-recurrence-flow.puml`  
**Aligned With:** Paced Requirements Specification v1.0 (`FR-04.6`, `FR-04.7`, `US-SCHRCE-02`, `US-SCHRCE-04`, `US-SCHRCE-05`)

---

## 1. Conceptual Model

Recurrence separates three distinct entities:

- **Series:** Defines shared task properties, scheduling anchor, origin time zone, and repetition rule.
- **Occurrence:** An individual scheduled instance generated from a series, carrying its own independent completion status and derived overdue state.
- **Override:** A field-level customization on a single occurrence, or an exclusion marking a permanently deleted or detached slot.

### Separation of Identity, Ordering, and Effective Schedule

Paced strictly separates three concepts for every occurrence:

1. **Stable Original Identity:** Identifies *which* original occurrence this is. Never tied to a mutable ordinal index; structural edits must never transfer completion states, overrides, or exclusions to unrelated occurrences.
2. **Original Slot Order:** Determines *where* the occurrence belongs in the series sequence. All scope boundaries (*This occurrence*, *This & following*, splitting, truncation, scoped deletion, *Stop repeating*, and `After N occurrences` counting) evaluate strictly by original slot order—never by overridden effective date.
3. **Effective Schedule:** Determines *when* the occurrence actually happens after applying any field-level overrides.

---

## 2. Recurrence Configuration

| Property | V1 Specification |
| :--- | :--- |
| **Supported Frequencies** | **Daily**, **Weekly**, **Monthly** (same day of month), **Yearly** (same month & day). **Minute and hourly recurrence are excluded from V1.** |
| **Interval** | Positive integer **1–99**. |
| **Weekly Weekdays** | Select **1 or more weekdays** (Mon–Sun); defaults to the task's scheduled weekday. Weeks run **Monday–Sunday**. |
| **Weekly Re-Anchoring** | If the selected weekday(s) exclude the initial start date, the series re-anchors to the **earliest matching date on or after** that start date. Multi-week intervals (`interval > 1`) step by `interval` weeks from that **anchor occurrence's Monday–Sunday week**. |
| **Monthly / Yearly Clamping** | Invalid calendar dates clamp to the **last valid day of the month** while preserving the anchor day for future valid months (e.g., Monthly on the 31st -> Jan 31, Feb 28/29, Mar 31, Apr 30; Yearly on Feb 29 -> Feb 28 in non-leap years, Feb 29 in leap years). Nth-weekday rules are deferred beyond V1. |
| **End Conditions** | Mutually exclusive: **Never**, **On a specific date** (inclusive, validated `>= actualFirstOccurrenceDate` to prevent zero-occurrence rules), or **After N occurrences** (`1–999`). |
| **Occurrence Counting** | The initial occurrence counts as `#1`. Completed, overridden, individually deleted, and detached slots all consume their slot in `N`. |
| **Scheduling Compatibility** | **Unscheduled** tasks cannot recur (switching to Unscheduled clears and disables recurrence). Switching **All-Day <-> Timed** preserves date-based recurrence rules. Past start dates and overlapping occurrences are allowed. Timed duration cap (`<= 23h 59m`, cross-midnight allowed) applies to every generated occurrence. |
| **Draft Persistence & Preview** | Recurrence configuration modifies only the unsaved Shared Task Editor draft (persisted on Save). Live preview displays the **first few actual occurrence dates** (highlighting clamped or re-anchored dates). Toggling recurrence Off and back On before saving clears any pending *Stop repeating* flag. |

---

## 3. Time Zones & Daylight Saving Time (DST)

| Rule Area | Timed Series | All-Day Series |
| :--- | :--- | :--- |
| **Anchor Time Zone** | Retains the **original series time zone** captured at creation. Changing device time zone never rewrites series definitions. | Uses **floating calendar dates** (`YYYY-MM-DD`) with no time zone offset. |
| **DST Transitions** | Preserves **local wall-clock start time** and **actual elapsed duration** (local wall-clock end time may shift by +/- 1 hour on transition days). Nonexistent spring-forward start times shift forward to the first valid local instant after the gap; ambiguous fall-back start times use the first occurrence. | Not affected by sub-day DST shifts. |
| **Timeline Display** | Converts resolved UTC instants into the user's current display time zone. | Displays on the exact floating calendar date. |
| **Overdue Evaluation** | Evaluates universally against the resolved UTC deadline (`now > dueAt`). | Evaluates once the floating calendar day ends in the user's current local time zone. |

---

## 4. Occurrence Resolution & Bounded Views

### Core Resolution Policy
Applied consistently across Timeline, Tasks, Overdue, and Reminders (driven from one shared resolution layer so views never maintain conflicting copies):

1. Respect the shared **Loaded / Stale / Unavailable** data-state policy—never derive authoritative occurrences or empty states from unavailable data.
2. Evaluate across **all retained series** (indefinite, active finite, ended, and manually stopped). Only permanently deleted series are excluded. *(An ended series with an overridden occurrence moved into the future must still surface that occurrence.)*
3. Resolve original candidate slots for the requested period **plus** any overridden occurrences whose **effective schedules** fall inside that period regardless of original slot date.
4. Apply deleted/detached exclusions, inherit series defaults, and layer field-level overrides.
5. Check final view membership strictly by **effective schedule** (excluding slots moved out of the period, including slots moved in).
6. Deduplicate by **stable original identity**.

### View-Specific Representation

- **Timeline (Day / Week):** Expands occurrences on demand for the visible date range (indefinite series are never infinitely materialized).
- **Overdue Drawer & Global Badge:** Collects every pending past-due occurrence individually across all retained series. Paced never silently drops or auto-completes missed occurrences.
- **Inbox Drawer:** Excludes all active recurring occurrences (shows only standalone tasks and detached Inbox tasks).
- **Tasks View (`/tasks`) Bounded Pipeline:**
  1. Collect eligible occurrences across all retained series:
     - All **overdue** pending occurrences
     - All **currently active** pending occurrences (Timed: `start <= now <= due`; All-Day: today)
     - **One next upcoming** pending occurrence per series with remaining future slots
     - Any **explicitly overridden** future pending occurrences
     - **Completed** occurrences from all retained series (subject to status filter)
  2. Deduplicate by stable identity and combine with standalone tasks.
  3. Apply real-time search and combined filters against **effective properties**. *(Documented V1 limitation: Tasks search/filtering is intentionally scoped to this bounded representative collection rather than searching infinitely into unmaterialized future occurrences.)*
  4. Group by Category (alphabetical A–Z, `Uncategorized` last).
  5. Apply deterministic sorting within each category group.
  6. Paginate completed recurring results **after** filtering and sorting, preserving sort order.
  7. Render Tasks view with recurrence indicators.

### Workspace-Wide Sidebar Counters

Sidebar counts are workspace-wide and do not change with the selected Timeline date, Tasks filters, or pagination:

- **Overdue:** Count every pending overdue standalone task and recurring occurrence across all retained series. Overdue is derived from the approved scheduling rules and is never a stored completion status.
- **Pending:** Count pending tasks that are not overdue, including ongoing and unscheduled standalone tasks. For recurring series, use the authoritative bounded representative collection above; do not expand indefinite future series infinitely.
- **Completed:** Count all retained completed standalone tasks and occurrences, including completed occurrences from ended or manually stopped series that remain retained.

Use stable task/occurrence identity to deduplicate items across views and representations. Counter calculation and API delivery must preserve these semantics; implementation strategy is a Phase 05 architecture decision.

### Shared Lifecycle Reevaluation
Any event affecting occurrence eligibility—completing an occurrence, reopening an earlier future slot, deleting, detaching, time crossing a schedule boundary, synced updates, or series edits—triggers a shared lifecycle reevaluation to recalculate the next upcoming representative, view membership, and global Overdue badge.

---

## 5. Editing Semantics, Scopes & Overrides

### Special-Operation Precedence
Detected **before** entering the standard 3-option scope dialog:
- **Move to Inbox (Scheduled -> Unscheduled):** Routes directly to single-occurrence detachment (`03.7d`), carrying any co-edited non-schedule properties onto the detached task.
- **Turn Recurrence Off (while staying scheduled):** Routes directly to *Stop repeating* (`03.7d`), applying any co-edited properties to the retained selected occurrence.

### Combined Scope Restrictions (Intersection Rule)
An edit scope is enabled **only if it satisfies every restriction** introduced by all explicitly modified fields:
- **Recurrence rule changed** (frequency, interval, weekdays, end condition) -> disables **This occurrence**.
- **Calendar date changed on a non-first original slot** -> disables **All occurrences**.
- *Example:* Changing both the recurrence rule and calendar date on a non-first occurrence leaves only **This and following** enabled.

### Field-Level Propagation & Override Precedence
1. Separate **series defaults**, **existing occurrence overrides**, and **explicitly modified fields** (computed relative to the original effective occurrence).
2. Series-level edits (*This & following* and *All occurrences*) propagate **only explicitly modified fields**—never promoting unrelated occurrence overrides into series defaults.
3. **Conflicting override on selected occurrence:** If the user explicitly edits a field that already had an override on the selected occurrence and saves to a series scope, the selected occurrence updates to reflect the explicit edit (unless protected by historical completed scheduling), while other occurrences retain their own field-level overrides.
4. **Post-scope validation:** After scope selection, validate the resulting series anchor, end date (`>= actualFirstOccurrenceDate`), and remaining count before saving.
5. **Non-structural splits (*This & following*):** Changing non-structural properties (e.g., Title, Category, Priority) preserves the original recurrence pattern (monthly 31st-day clamping, multi-week anchor week, leap-day) and inherits remaining count if `After N` is unchanged.
6. **Historical completed scheduling protection:** Under *All occurrences*, completed occurrences keep their Completed status and historical **date, time, and scheduling mode** (e.g., changing Timed -> All-Day never rewrites completed historical Timed tasks).

### Structural Edit Preservation Matrix
When a structural edit (frequency, interval, weekdays, start date, or shortened end condition) modifies a series:

| Occurrence State Affected | V1 Behavior |
| :--- | :--- |
| **Completed slot removed** (historical or future) | Preserved as a **detached completed task** (`Recurrence = Off`), retaining effective schedule, mode, and overrides. |
| **Overdue pending slot removed** | Preserved as a **detached pending task** (`Recurrence = Off`), retaining effective schedule, mode, overrides, and overdue state. |
| **Currently active pending slot removed** | Preserved as a **detached pending task** (`Recurrence = Off`), retaining effective schedule, mode, and overrides. |
| **Future pending slot invalidated** | Removed or replaced per new rule with explicit confirmation warning (invalidated overrides removed; reminders canceled). |
| **Surviving slot** | Existing field-level overrides preserved; uncustomized fields inherit new defaults. |
| **Previously deleted or detached slot** | Remains excluded; **never silently regenerated**. |

---

## 6. Deletion, Stop Repeating & Inbox Detachment

| Operation | Earlier Slots | Selected Slot | Subsequent Pending Slots | Subsequent Completed Slots |
| :--- | :--- | :--- | :--- | :--- |
| **Delete this occurrence** | Preserved | Permanently excluded (consumes `After N` slot) | Preserved | Preserved |
| **Delete this & following** | Preserved | Permanently deleted | Permanently deleted | Permanently deleted |
| **Delete all occurrences** | Permanently deleted | Permanently deleted | Permanently deleted | Permanently deleted |
| **Stop repeating** | Preserved | Preserved (co-edited properties applied atomically) | Permanently removed (**explicitly discloses removal of subsequent missed/overdue tasks**) | **Preserved as detached completed tasks** (`Recurrence = Off`) |
| **Move to Inbox** *(single occurrence only)* | Preserved | Detached as independent unscheduled task (co-edited non-schedule properties preserved; original slot excluded) | Preserved | Preserved |

All operations execute atomically, require explicit confirmation (with Back-to-scope on Scoped Delete), verify full intended scope on uncertain outcomes, reconcile reminders (`03.8b`), and recalculate the global Overdue count.

---

## 7. Cross-System Alignment & Implementation Order

- **Categories (`03.6`):** Renaming or deleting a category never triggers recurrence scope. Deleting a category atomically clears references from both **series definitions** and **occurrence-specific overrides**.
- **Reminders (`03.8`):** One configurable reminder per series/occurrence (inherited, overridable per occurrence); evaluated via effective schedule and reconciled across all lifecycle operations.
- **Recommended Incremental Implementation Order (Phase 06):**
  1. Basic Daily & Weekly recurrence
  2. Monthly & Yearly calendar rules
  3. Occurrence display and independent status
  4. Single-occurrence overrides
  5. Scoped deletion and Inbox detachment
  6. Series splitting (*This & following*)
  7. Structural edits and history preservation
  8. Time zones, DST, and reminder reconciliation

---

## 8. Reference Test Scenarios (`REC-01` – `REC-17`)

| ID | Scenario | Expected Result |
| :--- | :--- | :--- |
| `REC-01` | Monthly recurrence starting Jan 31 | Feb 28/29, Mar 31, Apr 30 (anchor preserved) |
| `REC-02` | Yearly recurrence starting Feb 29 | Feb 28 in non-leap years, Feb 29 in leap years |
| `REC-03` | Every 2 weeks, initial weekday excluded | Re-anchor to first matching weekday; 2-week step from anchor week |
| `REC-04` | End date before actual first occurrence | Validation rejection |
| `REC-05` | Delete occurrence #3 of a 5-occurrence series | 4 visible occurrences; no 6th slot generated |
| `REC-06` | Reschedule occurrence #2 past occurrence #3 | Original slot ordering preserved for all scope operations |
| `REC-07` | Change recurrence rule and non-first calendar date | Only *This and following* enabled |
| `REC-08` | Structural edit invalidates overdue occurrence | Preserved as detached independent pending task |
| `REC-09` | Structural edit invalidates completed occurrence | Preserved as detached independent completed task |
| `REC-10` | Stop repeating before a future completed occurrence | Future completed occurrence preserved as detached completed task |
| `REC-11` | Move recurring occurrence to Inbox | Independent unscheduled task; original slot excluded; series continues |
| `REC-12` | Delete category used by recurring series & overrides | All series and override category references cleared atomically |
| `REC-13` | Complete the next upcoming occurrence in Tasks | Following pending occurrence immediately surfaces |
| `REC-14` | Rename a split monthly series from Feb 28 | Original 31st-day recurrence pattern preserved |
| `REC-15` | DST transition during a Timed occurrence | Local start time and actual elapsed duration preserved |
| `REC-16` | Search customized future occurrence title in Tasks | Matching overridden occurrence appears in results |
| `REC-17` | Structural edit invalidates currently active task | Preserved as detached independent pending task |
