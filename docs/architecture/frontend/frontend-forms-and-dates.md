# Paced — Forms, task editor and time handling

FE05, FE08 and FE07 approved. [Figma handoff](../../design/handoff.md), [recurrence requirements](../../requirements/recurrence-v1.md) and [API](../api/api-architecture.md) remain authoritative.

## 1. Forms and editor
React Hook Form manages input state, dirty/touched state, conditional fields and local validation, not business authority. Shared field primitives present accessible labels, help and errors. Explicit normalizers convert editor draft to appropriate create/patch/plan payload; never blindly send a fetched Activity object with read-only fields. Disable repeated submission in flight and announce progress without trapping focus. Server field paths map to present fields or summary; preserve valid inputs on recoverable errors, focus first invalid field when appropriate.

One reusable task editor receives an explicit mode and initial snapshot:
| Intent | Initial data | Commit |
|---|---|---|
| Create | Approved task defaults and current context as appropriate | createTask or createSeries for deliberately enabled recurrence |
| Edit independent | Fresh owned task and expected version | editTask or convertTaskToSeries where allowed |
| Duplicate | Unsaved duplicate-draft projection, reset status/recurrence per API | createTask (or explicit new recurrence configuration) |
| Edit occurrence | Fresh occurrence data, locator and lineage version | edit-options, plan, matching commit action |

More Properties collapsed/expanded, compact and phone editor variants reuse form state. Show only fields relevant to schedule type, recurrence and reminder choice. On type changes reconcile incompatible values deliberately; clear fields according to API, not merely hide them and submit old values. Unscheduled cannot have enabled reminders; reminder mode inherit/off/custom for occurrence, off/custom for task/series. Detach and stop-repeating use dedicated operations; preview and plan are read-only, create no fake activity. Keep drafts separate from query projections. On reopening after conflict do not overwrite user inputs automatically; show current version and require review. Scope warning/confirmation follows existing approved Figma UX, no new dialogs for ordinary Save. Delete, completion, reopen and duplicate follow approved details actions. Unknown outcomes follow [API integration](frontend-api-integration.md).

Auth forms: registration only email/password/confirmation; password 15–128 characters, spaces/symbols allowed, no forced classes or unwanted normalization. Login generic rejection; recovery six-digit code as string (leading zero valid), server-authoritative expiry and resend/attempt state, reset grant memory-only. No password values in cache, local storage, logs, URL or query/mutation dev tools; clear on transition. Server failure must not be treated as verified deletion/recovery success. Change-password and account deletion forms use approved credential/irreversible confirmation workflow.

## 2. Time representation
Use Luxon through centralized date utilities. Separate wire representations from display/editor formats, explicit display timezone, and origin recurrence timezone.
| Concept | Example | Handling |
|---|---|---|
| UTC instant | 2026-12-18T15:00:00Z | Timed boundaries; display in chosen/current IANA zone. |
| Floating date | 2026-12-18 | Calendar date, never reinterpret as UTC midnight to display. |
| Origin-local recurrence time | 09:00 with America/Bogota | Local rule in origin zone, distinct from display zone. |
| Display timezone | America/Bogota | Context for API reads and time-sensitive mutations where required. |

Keep exact date-only string on form and wire. Derive calendar window by local dates: Day or Monday–Sunday Week, exclusive end per API. Do not assume day equals 24 elapsed hours across DST. Timed layout clips rendering to visible day window while retaining authoritative interval; all-day display uses date-only values; cross-midnight overlaps may render visually on multiple days but do not duplicate activity identity/counts. No client computation of authoritative overdue, recurrence IDs or future slots. Backend projections/as_of and resolver own effective semantics.

Luxon utilities parse explicit instant/zone, format display, convert actual instants between zones, build valid local windows and validate date-only strings. Distinguish invalid timezone or invalid/ambiguous DST wall time; do not silently normalize nonexistent time or pick arbitrary offset. Exact ambiguity UX/normalization policy requires review against backend supported rules; use validation/preview and obtain user decision for uncovered product behavior. Never silently convert recurrence pattern_patch.local_start_time through display timezone as if it were origin-local. When display and origin zones differ, proposed editor labels origin timezone explicitly, previews resulting display-time impact, preserves original recurrence anchor unless user explicitly changes it through valid plan. This exact interaction remains derived and requires targeted validation before implementation. Zone change invalidates timezone-dependent queries and active preview/plan; preserve user intent and require review before commit.

Reminder configuration uses approved timed presets anchored to start, all-day local time, off/inherit/custom scope, not client-scheduled persistent alarms. Actual claims, 60s grace, eligibility, permission and notification delivery Phase 05.9. No history, snooze or background/closed-app behavior.
