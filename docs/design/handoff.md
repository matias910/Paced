# Paced — Developer handoff
**Phase 04.8 · Review draft 02 · 2026-12-12**

This is an implementation reference, not a new requirements specification. The approved visual design is complete at the four reference viewports. Phase 04.7 (clickable Figma prototype) is intentionally skipped; interaction testing will happen in the running application. This draft starts the handoff; decisions in the reconciliation register must be settled before it is signed off.

## 1. Sources of truth

- [Figma: Foundations + Components](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=22-2), [component library](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=26-2). The live variables, styles and component names were inspected for this draft.
- [GitHub repository](https://github.com/matias910/Paced), [scheduling #1](https://github.com/matias910/Paced/issues/1), [navigation #2](https://github.com/matias910/Paced/issues/2), [Figma design #3](https://github.com/matias910/Paced/issues/3), [historical original design brief](https://github.com/matias910/Paced/issues/3#issuecomment-7261950004), [approved recurrence specification](https://github.com/matias910/Paced/blob/main/docs/requirements/recurrence-v1.md).
- Use approved requirements for business rules; use the approved Figma layouts for appearance and latest visual interaction decisions. Where those conflict, record a decision instead of silently choosing one. Stable repository, issue and Figma URLs may contain the historical name TaskFlow; the product name is Paced.

## 2. Design tokens — ready to review

See `tokens.css`. Snapshot contains 42 primitive colors, 23 semantic color variables with light and dark values, 24 metric variables, 10 text styles and 3 elevation styles. Semantic tokens map onto primitives; implementation should use semantic tokens for UI elements. CSS naming and theme-selector convention are proposed, not yet committed architecture. The file does not load font assets or implement theme persistence.

| Style | Weight | Size / line height |
|---|---:|---:|
| Display/Hero | 700 | 56 / 64 px |
| Display/Section | 600 | 40 / 48 px |
| Heading/Page | 400 | 28 / 36 px |
| Heading/Section | 500 | 20 / 28 px |
| Heading/Card | 600 | 16 / 24 px |
| Body/Task | 500 | 14 / 20 px |
| Body/Default | 400 | 14 / 20 px |
| Body/Large | 400 | 16 / 24 px |
| Caption/Meta | 500 | 12 / 16 px |
| Body/Task completed | 500 | 14 / 20 px + line-through |

Figtree throughout; Phosphor regular icons; preserve the original Paced logo. Export the original vector logo separately during asset handoff. Spacing: 0, 4, 8, 12, 16, 20, 24, 32, 40, 48, 64, 80, 96 px. Motion: 150, 250, 400 ms. Respect reduced-motion preferences. Do not interpret mockup scaling as CSS breakpoints.

## 3. Component translation

See `components.md` for the live Figma inventory and proposed React mapping. Reuse shared primitives, not copies of screens. Variants should become props/state rather than independent React implementations; styles should use semantic CSS tokens. A Figma component's presence does not authorize a deferred feature (especially NotificationPanel).

## 4. Screen references

| Surface | Desktop | Tablet landscape | Tablet portrait | Mobile |
|---|---|---|---|---|
| Landing | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=57-2446) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=97-8463) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=97-10343) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=97-11920) |
| Login | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=51-1830) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=88-7442) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=88-7541) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=88-7575) |
| Day timeline | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=41-2) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=71-4151) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=71-4351) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=71-4555) |
| Week timeline | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=65-3858) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=79-6611) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=79-6859) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=79-7045) |
| Tasks | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=45-250) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=79-5815) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=79-6125) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=79-6369) |
| Create task | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=45-1564) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=73-5088) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=73-5833) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=73-6384) |
| Settings | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=52-2291) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=90-8041) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=90-8248) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=90-8467) |

Other states (dark, recovery, account, drawers, filters, loading/errors and confirmations) are in the existing Desktop, Tablet, Phone page. [Desktop expanded editor](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=63-4265); [mobile expanded editor](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/TaskFlow?node-id=73-6463). These links refer to previously reviewed frames, not freshly rendered in this export.

## 5. Responsive behavior contract

| Reference viewport | Sidebar | Day timeline | Week | Task editor |
|---|---|---|---|---|
| 1440 × 900 | Persistent, 256px | Left start-time gutter | 7 columns | Right, nonmodal |
| 1194 × 834 | Persistent, collapses on editor open | Left gutter | 7 columns | Right, nonmodal |
| 834 × 1194 | Collapsed; open reflows content | Left gutter | 7 columns | Lower/right panel |
| 390 × 844 | Full-screen navigation when open | Start time within compact card | Vertical agenda grouped by day | Full-screen form |

These are reference sizes, not final breakpoints. Pick breakpoints based on actual fit in React; test 320px through desktop, intermediate widths and landscape/portrait changes. Use scrolling areas, not cropped fixed-height content. The persistent desktop sidebar exposes Home, Tasks, Inbox, task counters, Settings and My Account. Home maps to the Timeline workspace. Inbox/Overdue/filters use right-side drawers on larger widths and bottom sheets on phones. Auth uses split illustration/form on desktop and tablet landscape, and a single centered form on portrait/mobile. There is no standalone Categories page.

## 6. Key interaction contracts

### Workspace and tasks
- Public landing, `/auth`, `/timeline`, `/tasks`; Home label maps to `/timeline`. Day/Week only until scope is confirmed. Preserve selected date when switching as a proposed behavior; Monday–Sunday week is approved in #2.
- Selecting a task opens nonmodal right-side details, not edit. Details actions: Edit, Complete (or Reopen), Duplicate and Delete. Delete needs confirmation. Duplicate opens an independent unsaved draft that copies effective saved properties and compatible reminder settings, resets status to Pending and recurrence to Off, and is not persisted until saved. Shared editor is reused for create/edit/duplicate.
- Desktop: details and compact create/edit/duplicate editors sit below a full-width weekday strip when More Properties is collapsed. Expanding More Properties narrows the weekday strip and lifts the editor. Task deletion uses the approved nonmodal confirmation treatment. There is no background blur for task creation, editing, duplication or deletion. Preserve the visible timeline and exact originating workspace/drawer context; use a scrollable form when content exceeds height. Tablet landscape follows the desktop layout with collapsed navigation; tablet portrait places the panel lower; phone uses bottom sheets for details/deletion and a full-screen editor. Larger screens show a seven-column Week agenda; mobile stacks the weekly agenda by day.
- Do not store overdue/ongoing as independent completion states. #1: persisted status pending/completed; derive overdue only when pending and now > dueAt (all-day after end of local date). Unscheduled never overdue. Timed start and due required, UTC, due strictly later, duration ≤23h59m. All-day uses floating date; Inbox clears scheduling fields. Completion preserves schedule; reopen reevaluates. Overlap and cross-midnight are allowed. Elapsed icon fill is a derived, clamped time-progress indicator, not completion percentage.
- Search title and description; combine filters by category, priority, effort, status, date; sort name/due/priority/effort in both directions (#34–36). Category deletion preserves tasks as Uncategorized. Grouping and category CRUD entry points require reconciliation below.
- Keep unsaved drafts after failed saves. Inline field errors; explicit submitting/saving status; retry after a known failure, verify uncertain outcomes. Distinguish unavailable/stale data from an empty list. No implied offline persistence.

### Authentication and themes
- Follow #6–11: neutral registration/recovery errors; no account enumeration. Password 15–128 characters, spaces/symbols allowed, no forced classes. Recovery code 6 digits, 10-minute expiry, 60-second resend cooldown, five invalid attempts invalidate code; reset authorization is temporary and reset-only. Successful reset returns to Login; successful change password invalidates all sessions and returns to Auth. Account deletion requires current password and irreversible acknowledgement; no automatic replay after unknown outcome. Clear private cache/session on sign-out and unknown sensitive-operation outcomes as specified. Backend mechanisms belong to Phase 05.
- #38: Light, Dark, System (default); immediate application, local device persistence even after logout, apply before first paint on every route. CSS snapshot contains two resolved palettes, not a third palette. Resolve System at runtime. Do not cloud-sync theme preference in V1.

### Landing
- The public landing page uses desktop scroll-driven demonstrations and responsive carousels. Desktop hero demo tabs switch timeline/tasks/inbox-overdue sample data. Everything in its place uses a sticky demo controlled by scroll progress (not autoplay). Tablet/mobile use swipeable carousels with arrows and dots; feature cards show four desktop, two landscape, one portrait/mobile. Ensure keyboard access and reduced-motion fallback; real scroll behavior to be tested in React. Use actual demo layouts with illustrative data; no user data or live auth required for the public preview. FAQ accordion and footer/marketing copy must be finalized before release.

## 7. Reconciliation register — do not silently resolve

| ID | Evidence / mismatch | Proposed resolution (not yet approved) |
|---|---|---|
| H01 | #2, #3 and approved recurrence spec require category grouping; approved Figma Tasks is a flat list with a category column/filter. Category CRUD lacks a designed entry point. | Keep list design, group rows by category (A–Z, Uncategorized last); add Manage categories action inside Tasks with existing category editor/confirmation. Confirm grouping before editing design. |
| H02 | #27 and #28 explicitly anchor timed reminders to start and require browser permission UI; Figma reminder labels refer to due time, and includes a notification center/snooze. | Change wording to before start; add permission state/actions; remove bell/center/snooze from V1 unless explicit scope change. Implement open-session delivery as specified, not background/closed-app notifications. |
| H03 | #12, #13, #15 and older #3 comment defer recurrence/reminders, but approved recurrence-v1.md and #23–25, #27–28 explicitly include them in V1. | Keep approved authoritative recurrence and reminder scope, update stale tickets after approval. Duplicate recurrence/reminder copying must follow the full approved rules, not assumptions. |
| H04 | #2 confirms Day/Week; #44 describes unresolved 3-Day/Month. | Defer #44 beyond V1 unless user explicitly changes scope. |
| H05 | #38 requires System default and local persistence; Figma settings shows Light/Dark examples. | Add System option; theme init before first paint; no cloud sync. This is an existing requirement, not a new feature. |
| H06 | #2 describes Account & Settings as an overlay returning to the origin; Figma uses full workspace pages. | Keep approved visual settings/account layout but retain origin view/drawer and restore on exit; confirm navigation behavior. |
| H07 | #6 requires email/password/confirmation; Figma registration includes name field. | Decide if name is optional or remove it; do not require an extra field without approval. |
| H08 | #1/#26 and #3 require timed overlap, all-day and cross-midnight handling; current high-fidelity examples don't demonstrate all. | Use requirements and validate real React layouts with representative test data; add targeted Figma state only if necessary to clarify behavior. |
| H09 | User approved sidebar counts, but their exact semantics were assistant proposals; recurrence spec bounds Tasks results and counts overdue globally across retained series. | Confirm global vs selected date, whether Pending includes overdue, and how recurring representative counts work. Never count infinitely many future occurrences. |
| H10 | #3 comment contains older centered modal, header, and scope decisions that differ from later approved design. | Update issue #3 and navigation documentation to reflect agreed sidebar, nonmodal editors and responsive layouts. Keep unresolved business rules open. |

## 8. Handoff completion gates

- [x] Live Figma token export and proposed React component inventory.
- [x] Reference viewport and interaction rules recorded; Figma prototype intentionally skipped.
- [x] Live GitHub discrepancies identified.
- [ ] Resolve H01–H10 and update relevant requirements/issues; check the complete approved recurrence/lifecycle documentation when implementing.
- [ ] Export original logo asset and confirm font/icon integration approach.
- [ ] Finalize edge-case acceptance tests and component/state coverage; retain implementation tickets for keyboard navigation, focus, touch, long titles, overflow, loading/stale/error and both themes.
- [ ] Review handoff with product owner; place approved docs in repository (proposed `docs/design/`); close design issue #3 only after its design acceptance criteria are reconciled. Do not close implementation issues yet.
- [ ] Move to Phase 05 (data model and API/auth architecture); do not design database schema from visual variants.

The original export did not alter Figma. This review draft is staged in GitHub; see the reconciliation addendum. CSS is a reference, not a compiled application stylesheet; the mapping and outstanding choices remain subject to review.
## 9. Reconciliation addendum (2026-12-12)

- Product is **Paced** (formerly TaskFlow). Historical URLs still point to the existing repository and Figma file; do not create a second repository or replace issue IDs.
- Confirmed scope follows the newer approved requirements and Phase 03 flows, not the outdated initial issue #3 comment. Day/Week, category CRUD, recurrence and open-session reminders remain in V1; 3-day/month, notification history/snooze, custom colors/icons and advanced personalization are deferred. Duplication copies effective saved properties and a compatible reminder, resets status to Pending and recurrence to Off (03.4c).
- The final Figma sidebar, responsive nonmodal editors, mobile full-screen editor and landing layout supersede the earlier visual layout. Preserve exact origin context when returning from task editing or account screens. Category grouping remains required by the recurrence spec; use grouped task rows as a proposed implementation of the approved list design, not a separate Categories route.
- Do not require a registration display name; omit it or treat it as optional pending explicit product decision. Global overdue is approved; proposed completed/pending counts use the bounded Tasks collection, pending excluding overdue and including ongoing. Confirm final counter scope before implementation.
- Add System theme (default), correct reminder copy to start, expose browser permission separately from in-app reminders, and do not implement the illustrated notification history panel. Retain all approved account/security and recurrence lifecycle semantics.
- Outstanding visual coverage: category management/grouping, reminder settings/permission, recurrence scopes, all-day/overlap/cross-midnight, stale data and edge states. These are implementation/targeted design checkpoints, not a reason to produce a full clickable prototype. Issue #3 stays open until review of these gates and original logo asset export; do not close implementation issues.
