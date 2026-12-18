# Paced — Developer handoff
**Phase 04 · Product-owner decisions incorporated · 2026-12-17**

This is an implementation reference, not a new requirements specification. The approved visual design is complete at the four reference viewports. Phase 04.7 (clickable Figma prototype) is intentionally skipped; interaction testing will happen in the running application. This reconciliation records the approved product decisions and the remaining asset/implementation gates for Phase 04.

## 1. Sources of truth

- [Figma: Foundations + Components](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=22-2), [component library](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=26-2). The live variables, styles and component names were inspected for this draft.
- [GitHub repository](https://github.com/matias910/Paced), [scheduling #1](https://github.com/matias910/Paced/issues/1), [navigation #2](https://github.com/matias910/Paced/issues/2), [Figma design #3](https://github.com/matias910/Paced/issues/3), [historical original design brief](https://github.com/matias910/Paced/issues/3#issuecomment-7261950004), [approved recurrence specification](https://github.com/matias910/Paced/blob/main/docs/requirements/recurrence-v1.md).
- Use approved requirements for business rules; use the approved Figma layouts for appearance and latest visual interaction decisions. Where those conflict, record a decision instead of silently choosing one. The Figma file retains its historical URL slug for link stability; the product name throughout is Paced.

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
| Landing | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=57-2446) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=97-8463) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=97-10343) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=97-11920) |
| Login | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=51-1830) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=88-7442) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=88-7541) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=88-7575) |
| Day timeline | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=41-2) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=71-4151) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=71-4351) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=71-4555) |
| Week timeline | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=65-3858) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=79-6611) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=79-6859) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=79-7045) |
| Tasks | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=45-250) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=79-5815) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=79-6125) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=79-6369) |
| Create task | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=45-1564) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=73-5088) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=73-5833) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=73-6384) |
| Settings | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=52-2291) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=90-8041) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=90-8248) | [Figma](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=90-8467) |

Other states (dark, recovery, account, drawers, filters, loading/errors and confirmations) are in the existing Desktop, Tablet, Phone page. [Desktop expanded editor](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=63-4265); [mobile expanded editor](https://www.figma.com/design/cbY6Mfa3B6JTuSBWZ1rULW/Paced?node-id=73-6463). These links refer to previously reviewed frames, not freshly rendered in this export.

## 5. Responsive behavior contract

| Reference viewport | Sidebar | Day timeline | Week | Task editor |
|---|---|---|---|---|
| 1440 × 900 | Persistent, 256px | Left start-time gutter | 7 columns | Right, nonmodal |
| 1194 × 834 | Persistent, collapses on editor open | Left gutter | 7 columns | Right, nonmodal |
| 834 × 1194 | Collapsed; open reflows content | Left gutter | 7 columns | Lower/right panel |
| 390 × 844 | Full-screen navigation when open | Start time within compact card | Vertical agenda grouped by day | Full-screen form |

These are reference sizes, not final breakpoints. Pick breakpoints based on actual fit in React; test 320px through desktop, intermediate widths and landscape/portrait changes. Use scrolling areas, not cropped fixed-height content. The persistent desktop sidebar exposes Home, Tasks, Inbox, workspace-wide task counters, Settings and My Account. Home maps to the Timeline workspace. Inbox/Overdue/filters use right-side drawers on larger widths and bottom sheets on phones. Auth uses split illustration/form on desktop and tablet landscape, and a single centered form on portrait/mobile. There is no standalone Categories page.

## 6. Key interaction contracts

### Workspace and tasks
- Public landing, `/auth`, `/timeline`, `/tasks`; Home label maps to `/timeline`. Day/Week only until scope is confirmed. Preserve selected date when switching as a proposed behavior; Monday–Sunday week is approved in #2.
- Selecting a task opens nonmodal right-side details, not edit. Details actions: Edit, Complete (or Reopen), Duplicate and Delete. Delete needs confirmation. Duplicate opens an independent unsaved draft that copies effective saved properties and compatible reminder settings, resets status to Pending and recurrence to Off, and is not persisted until saved. Shared editor is reused for create/edit/duplicate.
- Desktop: details and compact create/edit/duplicate editors sit below a full-width weekday strip when More Properties is collapsed. Expanding More Properties narrows the weekday strip and lifts the editor. Task deletion uses the approved nonmodal confirmation treatment. There is no background blur for task creation, editing, duplication or deletion. Preserve the visible timeline and exact originating workspace/drawer context; use a scrollable form when content exceeds height. Tablet landscape follows the desktop layout with collapsed navigation; tablet portrait places the panel lower; phone uses bottom sheets for details/deletion and a full-screen editor. Larger screens show a seven-column Week agenda; mobile stacks the weekly agenda by day.
- Do not store overdue/ongoing as independent completion states. #1: persisted status pending/completed; derive overdue only when pending and now > dueAt (all-day after end of local date). Unscheduled never overdue. Timed start and due required, UTC, due strictly later, duration ≤23h59m. All-day uses floating date; Inbox clears scheduling fields. Completion preserves schedule; reopen reevaluates. Overlap and cross-midnight are allowed. Elapsed icon fill is a derived, clamped time-progress indicator, not completion percentage.
- Search title and description; combine filters by category, priority, effort, status, date; sort name/due/priority/effort in both directions (#34–36). Category deletion preserves tasks as Uncategorized. `/tasks` groups tasks alphabetically by category, with Uncategorized last, while retaining the approved Figma task-list visual language. Category CRUD is managed within Tasks; there is no standalone Categories page.
- Keep unsaved drafts after failed saves. Inline field errors; explicit submitting/saving status; retry after a known failure, verify uncertain outcomes. Distinguish unavailable/stale data from an empty list. No implied offline persistence.

### Authentication and themes
- Follow #6–11: registration uses email, password and password confirmation only; there is no display-name field. Use neutral registration/recovery errors; do not enumerate accounts. Password 15–128 characters, spaces/symbols allowed, no forced classes. Recovery code 6 digits, 10-minute expiry, 60-second resend cooldown, five invalid attempts invalidate code; reset authorization is temporary and reset-only. Successful reset returns to Login; successful change password invalidates all sessions and returns to Auth. Account deletion requires current password and irreversible acknowledgement; no automatic replay after unknown outcome. Clear private cache/session on sign-out and unknown sensitive-operation outcomes as specified. Backend mechanisms belong to Phase 05.
- #38: Light, Dark, System (default); immediate application, local device persistence even after logout, apply before first paint on every route. CSS snapshot contains two resolved palettes, not a third palette. Resolve System at runtime. Do not cloud-sync theme preference in V1.

### Landing
- The public landing page uses desktop scroll-driven demonstrations and responsive carousels. Desktop hero demo tabs switch timeline/tasks/inbox-overdue sample data. Everything in its place uses a sticky demo controlled by scroll progress (not autoplay). Tablet/mobile use swipeable carousels with arrows and dots; feature cards show four desktop, two landscape, one portrait/mobile. Ensure keyboard access and reduced-motion fallback; real scroll behavior to be tested in React. Use actual demo layouts with illustrative data; no user data or live auth required for the public preview. FAQ accordion and footer/marketing copy must be finalized before release.

## 7. Reconciliation register — do not silently resolve

| ID | Reconciliation item | Status and resolution |
|---|---|---|
| H01 | Category grouping and management entry point. | **Fully resolved and documented.** Group Tasks alphabetically by category, Uncategorized last, using the approved Figma list visual language. Category CRUD remains inside Tasks; no standalone Categories page. |
| H02 | Reminder start-time wording and browser-permission UI; no notification center/snooze. | **Fully resolved and documented.** Timed offsets anchor to task start; open-session delivery is V1. |
| H03 | Recurrence/reminder scope versus stale task tickets. | **Fully resolved and documented.** V1 recurrence and reminders remain authoritative; duplication follows 03.4c. |
| H04 | 3-Day/Month Timeline scope. | **Explicitly deferred feature.** #44 remains V1.5 and requires explicit product approval for promotion. |
| H05 | Light/Dark/System theme and device-local persistence. | **Fully resolved and documented.** System is default and initializes before first paint. |
| H06 | Settings navigation and return-to-origin behavior. | **Fully resolved and documented.** Use the approved Settings and My Account Figma layouts; restore the exact origin, including selected date, active filters, and relevant drawer state. |
| H07 | Registration name field. | **Fully resolved and documented.** Registration is email, password, and password confirmation only; no display-name field. |
| H08 | All-day, overlap, cross-midnight and edge visual coverage. | **Implementation and targeted-design checkpoint.** Requirements are approved; React stress states validate layouts. |
| H09 | Sidebar counter semantics. | **Fully resolved and documented.** Counters are workspace-wide and independent of date, filters, and pagination; use the approved overdue, pending, completed, and stable occurrence identity rules. |
| H10 | Historical issue/comment versus latest nonmodal/sidebar design. | **Implementation checkpoint and documentation resolved.** Approved Figma layouts and later requirements take precedence; keep issue #3 open until closure is explicitly authorized. |

The register is reconciled against the approved recurrence specification, the latest navigation and scheduling decisions, and the reviewed Phase 03 UX exports. Outdated issue text and historical comments are not authoritative where they conflict with those sources.

## 7.1 Remaining design coverage

| Area | Status |
|---|---|
| Category management and grouping | Approved interaction and CRUD rules are documented. Phase 06 must validate grouped list presentation, category CRUD, confirmation, and delete-to-Uncategorized behavior. |
| Recurrence scope selection | Component and approved 3-option scope behavior documented; Phase 06 must validate restricted and enabled scope states. |
| Reminder configuration and browser permission | V1 behavior and separate permission states documented. Phase 06 must cover denied/unsupported guidance, permission transitions, and in-app fallback. |
| All-day, overlapping and cross-midnight tasks | Requirements are approved. Phase 06 must validate layouts and interactions on desktop and mobile. |
| Loading, empty, stale, unavailable and error states | Phase 06 acceptance criteria: distinguish each state, preserve stale data correctly, provide retry where appropriate, and never represent unavailable data as empty. No new Figma prototype is required. |
| Keyboard navigation, focus and accessibility | Phase 06 acceptance criteria: keyboard-operable controls, visible and restored focus, accessible names/states, reduced motion, and usable reflow. |
| Light, Dark and System themes | Approved; Phase 06 must validate both palettes and pre-paint System resolution on every route. |
| Original Paced logo | [Light preview](assets/paced-logo-light-preview.png), [dark preview](assets/paced-logo-dark-preview.png) and [transparent app icon](assets/paced-app-icon.png) are supplied raster PNGs and are included under `assets/`. The original vector logo export remains outstanding. |

## 8. Handoff completion gates

- [x] Live Figma token export and proposed React component inventory.
- [x] Reference viewport and interaction rules recorded; Figma prototype intentionally skipped.
- [x] Live GitHub discrepancies identified.
- [x] Reconcile and document product decisions H01, H06, H07 and H09.
- [x] Add supplied Paced raster logo previews and transparent app icon; original vector logo export remains an asset gate.
- [ ] Preserve the Phase 06 acceptance criteria in §7.1 for edge cases, recurrence, reminders, themes, accessibility, responsive behavior and data states.
- [ ] Product-owner decisions incorporated. Keep design issue #3 open until final closure is explicitly authorized; do not close implementation issues.
- [ ] Move to Phase 05 (data model and API/auth architecture); do not design database schema from visual variants.

Technology decisions are recorded in [Technology Decisions](../architecture/technology-decisions.md).

CSS is a reference, not a compiled application stylesheet. The approved decision record supersedes older draft notes. Six PlantUML flow sources were updated in this reconciliation; their PNG exports still require regeneration because no PlantUML renderer is available in the current environment.

## 9. Final reconciliation (2026-12-17)

- Product is **Paced**. Existing Figma URL slugs retain their historical name for link stability; do not create a second repository or replace issue IDs.
- Confirmed scope follows the newer approved requirements and Phase 03 flows, not the outdated initial issue #3 comment. Day/Week, category CRUD, recurrence and open-session reminders remain in V1; 3-day/month, notification history/snooze, custom colors/icons and advanced personalization are deferred. Duplication copies effective saved properties and a compatible reminder, resets status to Pending and recurrence to Off (03.4c).
- The final Figma sidebar, responsive nonmodal editors, mobile full-screen editor and landing layout supersede the earlier visual layout. Settings and My Account use the approved Figma page layouts; restore exact originating workspace context, including selected date, active filters and relevant drawer state.
- Tasks are grouped alphabetically by category with Uncategorized last, retaining the approved Figma task-list visual language. Category management and CRUD remain within Tasks, with no standalone Categories page.
- Registration uses email, password and password confirmation only; no display-name field is present.
- All sidebar counters are workspace-wide, independent of selected date, filters and pagination. Overdue counts every pending overdue task and recurring occurrence. Pending excludes overdue and includes ongoing and unscheduled tasks, with recurring tasks following the authoritative bounded representative collection. Completed counts every retained completed task and occurrence. Deduplicate with stable occurrence identity; do not infinitely expand future recurrence; never store overdue as a completion status.
- Add System theme (default), correct reminder copy to start, expose browser permission separately from in-app reminders, and do not implement the illustrated notification history panel. Retain all approved account/security and recurrence lifecycle semantics.
- Phase 06 implementation acceptance criteria remain for category behavior, recurrence scopes, reminder permission states, all-day/overlap/cross-midnight layouts, loading/empty/stale/unavailable/error states, keyboard accessibility, responsive behavior and both themes. These checkpoints do not require a new clickable prototype. Keep issue #3 open until final closure is explicitly authorized; do not close implementation issues.
