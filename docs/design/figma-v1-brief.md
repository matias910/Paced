# Paced V1 — Updated Figma Design Brief (Phase 04)

> Historical Phase 04 planning brief. For the latest approved visual layouts, responsive behavior and documented discrepancies, see [developer handoff](handoff.md). Business and security rules remain authoritative; unresolved differences must be reconciled before sign-off. The visual layout descriptions below are historical, not instructions to rebuild the approved Figma screens.

**Authoritative Baseline:** Paced Requirements Specification v1.0 & 20 Approved Phase 03 UX Diagrams (`03.1` – `03.9b`)  
**Visual Foundation:** Figtree typography (10 Text Styles, tabular numerals for `Caption / Time`) · `#07895d` Brand Accent · Warm Paper Light / Deep Forest-Charcoal Dark Figma Color Variables · Calm, airy, Structured-inspired geometry

---

## 1. Visual Foundations & Component Library

### Tokens & Variables
- **Themes:** `Light`, `Dark`, and `System` (built with Light/Dark Figma Color Variables; initialized before first paint including `/auth`).
- **Breakpoints:** Desktop (`>= 1024px`), Tablet (`768px–1023px`), Mobile (`< 768px`).
- **Task Visual Differentiation (V1):** No per-task or per-category custom colors/icons (deferred to V2). Use soft semantic Priority pills (`High` rose, `Medium` ochre, `Low` slate-blue), neutral Effort & Category pills, subtle recurrence/reminder micro-icons, and a 3px left accent strip for Overdue items.

### Required Reusable Components
1. **Task Card**
   - Variants: `Pending`, `Completed` (filled `#07895d` checkbox, strikethrough, muted pills), `Overdue` (3px muted-rose strip + `Overdue` pill), `Compact` (for side-by-side Timeline overlaps).
   - Micro-indicators: Recurrence icon/summary badge and active Reminder bell icon where applicable.
   - Quick actions: Inline Complete/Reopen (no confirmation) + `...` menu (`Edit`, `Duplicate`, `Move to Inbox`, `Stop repeating` [recurring], `Delete`).
2. **Category Big Card (Tasks View)**
   - Variants: `Populated`, `Empty` (`No tasks in this category` + `+ Add task`), `Uncategorized` (permanent system card, no `...` Edit/Delete menu).
   - Ordering: Custom categories alphabetical A–Z, `Uncategorized` permanently last.
3. **Shared Task Modal (Create & Edit)**
   - Properties: Title (required, max 200), Description (optional, max 2,000; no separate Notes field), Category, Priority, Effort, Independent Status toggle (Edit mode), Scheduling mode (`Unscheduled` | `All-Day` | `Timed` with start & due), **Recurrence sub-section**, and **Reminder sub-section**.
   - **Recurrence Sub-Section (`03.7a`):** Disabled hint when Unscheduled; Frequency (`Daily`, `Weekly`, `Monthly`, `Yearly`), Interval (`1–99`), Weekday selector (`Mon–Sun`), End condition (`Never`, `On date`, `After N`), and **live upcoming-dates preview** showing clamped/re-anchored dates.
   - **Reminder Sub-Section (`03.8a`):** Disabled hint when Unscheduled; Timed presets (`At start`, `5m`, `15m`, `30m [default]`, `1h`, `1d` before start); All-Day toggle (`Off` by default, optional `HH:MM` local time); live trigger preview (with calm past-trigger notice); decoupled **Browser Desktop Permission** status banner (`Enable desktop notifications` CTA when not requested; calm in-app fallback notice if denied/unsupported; open-app disclosure).
4. **Modals & Confirmation Dialogs**
   - **Category editor:** Create / Rename (Name only, 1–50 chars) within the Tasks workspace. No standalone Categories page.
   - **Recurrence Scope Dialog (`03.7c` / `03.7d`):** `This occurrence`, `This and following`, `All occurrences` with disabled-state tooltips explaining combined restrictions, plus structural-edit warning step.
   - **Stop Repeating Confirmation (`03.7d`):** Explicitly discloses removal of subsequent pending/overdue tasks and preservation of earlier, selected, and detached subsequent completed tasks.
   - **Single-Occurrence Inbox Detachment Disclosure (`03.7d`):** Explains only this occurrence detaches while the series continues.
   - **Destructive & Safety Dialogs:** Discard unsaved changes, Permanent Delete Task (with Back-to-scope for recurring), Permanent Delete Category (even when empty, showing task count), and Permanent Account Deletion (acknowledgment checkbox + current password).
5. **System Feedback & Alerts**
   - **In-App Reminder Alert:** Focused-tab alert displaying task title + start time; clicking opens Shared Task Modal (no snooze or notification history panel).
   - **Data-State Banners:** `Loading`, `Stale` (cached data + non-blocking refresh warning + Retry), and `Unavailable` (error state + Retry — never an empty state).
   - **Contextual Toasts:** Task saved to Inbox / another date / hidden by active filters (with `Clear filters` action), failed-save unknown-outcome notice (`Refresh to verify`), and confirmation notices.

---

## 2. Core Screens & Responsive States

| Screen / Overlay | Desktop (`>= 1024px`) & Tablet (`768px–1023px`) | Mobile (`< 768px`) | Mandatory States to Design |
| :--- | :--- | :--- | :--- |
| **Auth / Welcome (`/auth`)** | Login, Register, and full 3-step Password Recovery (`Email` -> `6-Digit Code` -> `Set New Password` -> `Login`) + app preview below the fold | Single-column responsive auth card | Default, inline validation (15–128 char password policy, code expiry/resend cooldown), rate-limit error, submitting |
| **Timeline (`/timeline`)** | Day (default, Today) & 7-column Week (Mon–Sun) with single `selectedDate` model, Prev/Today/Next, direct Date Picker, Overdue count badge, Inbox button | Defaults to Day view; **compare horizontally scrollable 7-day grid vs. stacked week overview** | Populated (timed, all-day, side-by-side overlaps, cross-midnight split segments, completed, overdue), confirmed empty period, Stale & Unavailable states |
| **Tasks (`/tasks`)** | 2–3 column Category Big Cards grid + persistent Search, Filter chips, Sort toolbar (`+ Create task`, `+ New category`) | Single-column stack; pinned Search + Filter/Sort bottom sheet | Populated (with bounded recurring tasks & completed pagination), **25–30 task stress-test card**, onboarding empty state, empty categories with 0 tasks, `No matches` (toolbar & filter chips stay visible!), Stale & Unavailable |
| **Inbox & Overdue Drawers** | Mutually exclusive slide-over drawers accessible from both Timeline & Tasks (unaffected by Tasks filters) | Full-screen sheets or bottom drawers | Populated, fresh empty (`No unscheduled tasks` / `All caught up`), stale empty (`No tasks in last synchronized data`), Unavailable |
| **Account & Settings Overlay** | Shared overlay restoring exact originating view: Registered Email, `Light / Dark / System` segmented control, Notification permission status, Change Password (with `Forgot current password?`), Logout, Danger Zone (`Delete account`) | Full-screen sheet | Light & Dark previews, Change Password validation/errors, Delete Account confirmation |

---

## 3. Explicitly Out of Scope for V1 Figma
- **Post-V1 / V1.5:** 3-Day and Month Timeline views, drag-and-drop rescheduling/resizing, notification history center (bell/panel, read/unread, snooze, quick actions from panel), custom reminder offsets, multiple reminders per task, trash/recycle bin.
- **V2:** Custom app accent color pickers, custom task/category colors and icons, multi-language switcher, cloud-synced personalization / reset-to-defaults, Change Email, profile picture / display name editing.
