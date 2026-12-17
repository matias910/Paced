# Paced V1 — Deferred Technical & Architecture Decisions

**Status:** Handed off from Phase 03 (UX & User Flow) to Phase 05 (Technical Architecture & Database Design)  
**Purpose:** Track unresolved implementation and infrastructure decisions explicitly kept out of UX flows and Figma wireframes so they are resolved cleanly during backend, database, and frontend architecture design.

---

## Product-Owner Review Before Handoff Sign-Off

These are approved-layout or remaining UX decisions that must not be inferred during implementation:

- **Category grouping presentation:** The recurrence specification requires category grouping in `/tasks`, while the approved Figma shows a flat list with category metadata. Choose the final presentation for category groups without adding a standalone Categories page.
- **Category management entry point:** Decide the in-app category management entry point while preserving category CRUD and confirmation behavior.
- **Registration name field:** The approved authentication rules require email/password/confirmation. The Figma name field is not approved as required; product owner must choose whether it is omitted or optional.
- **Sidebar counter semantics:** Confirm whether each counter is global or view-scoped, which statuses count, and how recurring bounded representatives and overdue occurrences are counted.
- **Settings navigation:** Confirm whether Settings replaces or overlays the originating workspace/drawer context and how return-to-origin behavior should work.

---

## 1. Authentication, Security & Account Lifecycle

- **Exact Rate-Limit Thresholds (`03.2`, `03.9`):** Define concrete window sizes, attempt caps, and backoff policies for Login, Registration, Password Recovery (request & code verification), Change Password, and Permanent Account Deletion.
- **Temporary Reset Authorization Lifetime (`03.2b`):** Define exact expiration duration and storage/token format for the restricted post-verification password-reset authorization.
- **Session Strategy & Cross-Tab/Cross-Device Revocation (`03.2c`, `03.9`):** Choose cookie-based vs. token-based sessions, refresh mechanics, and how atomic password changes and account deletions propagate revocation to other open tabs and devices.
- **Deleted-Account Backup Retention Policy (`03.9b`):** Document how database backups handle permanently deleted user records (retention window and restoration safeguards).
- **Post-Logout & Post-Deletion Cache Isolation (`03.2c`, `03.9b`):** Define client-side request cancellation / epoch-token guards so stale in-flight API responses cannot repopulate private cache after logout, session expiry, password change, or account deletion.
- **Desktop Notification Cleanup on Account Deletion (`03.9b`):** Define how the client tracks and closes active application-controlled desktop notifications and halts queued reminder operations upon deletion.

---

## 2. Synchronization, Concurrency & Retries

- **Idempotency Keys for Safe Manual Retries (`03.3`, `03.4a`, `03.7c`, `03.7d`):** Design client-generated idempotency keys for task creation, single-occurrence Inbox detachment, and series splitting so retrying after a lost network response never creates duplicate tasks or duplicate split series.
- **Multi-Device Concurrent Edit Conflict Policy (`03.4a`, `03.7c`):** Choose conflict resolution strategy (e.g., optimistic concurrency with version/etag checks vs. last-write-wins) when two devices modify the same task or recurring series concurrently.
- **Rapid Navigation Race Conditions (`03.5a`):** Implement request cancellation (`AbortController`) or response-sequence gating so slower responses from an earlier Timeline date range never overwrite a newly selected period.
- **Workspace-Wide Overdue Count Strategy (`03.5a`, `03.5c`):** Decide how the backend exposes the global Overdue count independently of the currently loaded Timeline date range (e.g., lightweight summary endpoint or workspace sync payload).
- **Automatic Sync & Inactivity Check Mechanism (`03.5`, `03.7b`, `03.8b`):** Select client-side mechanism (visibility/focus listeners, polling intervals, or WebSockets/SSE) for returning after inactivity and keeping derived Overdue badges fresh across time boundaries.

---

## 3. Recurrence Engine & Persistence

- **Persistent Occurrence Identity Schema (`03.7b`, `03.7c`):** Design the database representation separating stable original occurrence identity, original slot order, exclusions, and field-level overrides (including how moved overrides are indexed).
- **Range-Overlap Querying (`03.5a`, `03.7b`):** Ensure Timeline queries return tasks and recurring occurrences whose *effective* range overlaps the visible window (capturing cross-midnight tasks starting the prior day and overrides moved into or out of the range).
- **Single Shared Resolution Layer (`03.7b`):** Architect one canonical client/server occurrence-resolution module shared across Timeline, Tasks, Overdue, and Reminders to prevent divergent copies.
- **Post-Filter & Post-Sort Completed Pagination (`03.5b`, `03.7b`):** Design the backend query and cursor/offset pagination strategy for completed recurring occurrences so pagination respects active search, filters, and deterministic sorting (including immutable ID tie-breaking).
- **Server-Side Scope & Structural Re-Validation (`03.7c`, `03.7d`):** Enforce full scope eligibility, anchor/end-condition validation, and atomic structural preservation on the backend so stale frontend state from concurrent multi-device edits cannot corrupt a series.

---

## 4. Reminders & Notification Coordination

- **Cross-Tab Leader Election (`03.8b`):** Choose browser coordination mechanism (`BroadcastChannel`, `Web Locks API`, or `localStorage` heartbeat) to prevent duplicate alerts across open tabs in the same browser.
- **Shared Cross-Device Delivery Claim & TTL (`03.8b`):** Design the server-side delivery claim record keyed by `(stable task/occurrence ID + effective trigger / timing policy)`, including claim expiration/release when a client fails presentation or loses channel availability after claiming.
- **Uncertain Delivery & Failed Delivery-Record Reconciliation (`03.8b`):** Define conservative server/client reconciliation when presentation succeeds locally but the confirmation write fails, ensuring no duplicate alert storm occurs.
- **Account-Match Verification on Notification Click (`03.8b`):** Embed/verify owning account identity when handling notification click events so clicking a stale desktop notification after switching accounts never leaks or loads another user's task.
- **Reminder Lifecycle Test Suite (`REM-01` – `REM-17`):** Incorporate all 17 approved reminder scenarios from the `03.8` review into Phase 06 automated testing.

---

## 5. Routing & Frontend Foundations

- **Unknown Route (`404`) Policy (`03.1`):** Define exact fallback behavior for unrecognized URLs when authenticated vs. unauthenticated (e.g., dedicated 404 screen vs. redirect to `/timeline` or `/auth`).
- **Pre-Paint Theme Initialization (`03.9a`):** Load the device-local `Light / Dark / System` preference synchronously before initial React hydration (including on `/auth`) to prevent flash-of-wrong-theme (FOWT).
