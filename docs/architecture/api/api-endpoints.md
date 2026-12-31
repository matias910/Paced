# Paced V1 — Endpoint inventory

Phase 05.6 design candidate; all paths below are relative to `/api/v1`. The OpenAPI file is the machine-readable counterpart.

Headers: V = X-Expected-Version; I = Idempotency-Key; O = X-Occurrence-Ref. Domain routes require authenticated owner and CSRF on unsafe methods; authentication/account routes are listed below. Query timezone required when shown in the spec.

| Method | Path | Operation ID | Success | Request | Response | Headers | Purpose |
| --- | --- | --- | --- | --- | --- | --- | --- |
| POST | /tasks/ | createTask | 201 | TaskCreate | TaskActivity | I | Create independent task |
| GET | /tasks/{task_id}/ | getTask | 200 | — | TaskActivity | — | Read independent task |
| PATCH | /tasks/{task_id}/ | editTask | 200 | TaskPatch | TaskActivity | V | Edit independent task |
| DELETE | /tasks/{task_id}/ | deleteTask | 204 | — | — | V I | Permanently delete independent task |
| POST | /tasks/{task_id}/complete/ | completeTask | 200 | — | TaskActivity | V | Complete independent task |
| POST | /tasks/{task_id}/reopen/ | reopenTask | 200 | — | TaskActivity | V | Reopen independent task |
| GET | /tasks/{task_id}/duplicate-draft/ | duplicateTaskDraft | 200 | — | DuplicateDraft | — | Read unsaved independent duplicate draft |
| POST | /tasks/{task_id}/convert-to-series/ | convertTaskToSeries | 200 | ConvertToSeries | OccurrenceActivity | V I | Convert independent task to recurrence; completed task must first be explicitly reopened |
| GET | /categories/ | listCategories | 200 | — | CategoryCollection | — | List owned categories |
| POST | /categories/ | createCategory | 201 | CategoryWrite | Category | I | Create category |
| PATCH | /categories/{category_id}/ | editCategory | 200 | CategoryWrite | Category | V | Rename category |
| DELETE | /categories/{category_id}/ | deleteCategory | 204 | — | — | V I | Delete category, retain tasks Uncategorized |
| POST | /series/preview/ | previewSeries | 200 | RecurrencePreviewRequest | RecurrencePreview | — | Preview unsaved recurrence pattern |
| POST | /series/ | createSeries | 201 | SeriesCreate | OccurrenceActivity | I | Save new recurring series |
| GET | /series/{series_id}/ | getSeries | 200 | — | SeriesSummary | — | Read lineage identity and aggregate version |
| GET | /occurrences/{occurrence_id}/ | getOccurrence | 200 | — | OccurrenceActivity | O | Read resolved occurrence |
| GET | /occurrences/{occurrence_id}/duplicate-draft/ | duplicateOccurrenceDraft | 200 | — | DuplicateDraft | O | Read unsaved independent duplicate draft |
| POST | /occurrences/{occurrence_id}/complete/ | completeOccurrence | 200 | — | OccurrenceActivity | V O | Complete selected occurrence only |
| POST | /occurrences/{occurrence_id}/reopen/ | reopenOccurrence | 200 | — | OccurrenceActivity | V O | Reopen selected occurrence only |
| POST | /occurrences/{occurrence_id}/edit-options/ | getOccurrenceEditOptions | 200 | EditOptionsRequest | EditOptions | V O | Evaluate allowed scopes for editor changes |
| POST | /occurrences/{occurrence_id}/plan/ | planOccurrenceMutation | 200 | OccurrencePlanRequest | OccurrencePlan | V O | Validate intended scope and preview impact |
| POST | /occurrences/{occurrence_id}/edit/ | commitEdit | 200 | ConfirmPlan | MutationResult | V I O | Commit confirmed edit plan |
| POST | /occurrences/{occurrence_id}/delete/ | commitDelete | 200 | ConfirmPlan | MutationResult | V I O | Commit confirmed delete plan |
| POST | /occurrences/{occurrence_id}/detach/ | commitDetach | 200 | ConfirmPlan | MutationResult | V I O | Commit confirmed detach plan |
| POST | /occurrences/{occurrence_id}/stop-repeating/ | commitStopRepeating | 200 | ConfirmPlan | MutationResult | V I O | Commit confirmed stop repeating plan |
| GET | /timeline/ | getTimeline | 200 | — | ActivityCollection | — | Resolve one Day or Week calendar range |
| GET | /inbox/ | getInbox | 200 | — | ActivityCollection | — | List independent unscheduled tasks |
| GET | /overdue/ | getOverdue | 200 | — | ActivityCollection | — | List all eligible overdue activities |
| GET | /activities/ | getActivities | 200 | — | ActivitiesPage | — | Resolve bounded Tasks view |
| GET | /overview/ | getOverview | 200 | — | Counters | — | Return exact workspace-wide counters |

## Approved behavior to reconcile before implementation

FR02 approves the completed-task conversion guard: conversion of a completed standalone task is rejected until the user explicitly reopens it. Reopening preserves its schedule; conversion must not implicitly reopen or otherwise alter completion state. The endpoint remains the existing operation; reconcile the exact request and error mapping with the provisional OpenAPI contract before implementation.

FR03 approves Tasks collection semantics: case-insensitive title/description substring search as the user types (debounced); category, priority, effort, persisted status and paired date filters combine with AND. An active date filter uses effective-schedule overlap and excludes unscheduled tasks. Sort by task name, due date, priority or effort; default name ascending; missing values last in both directions; low/medium/high priority and effort ascending; timed due dates use deadline instants, all-day dates use the next display-local midnight boundary. Category groups sort alphabetically, Uncategorized last, with the selected ordering within each group; ties use stable UUID. Restore the originating filter/sort state. Exact collation and debounce duration remain engineering details.

These are approved semantic behaviors, not additions to the wire contract. Keep `openapi.yaml` unchanged in this review; production implementation and schema/contract review must reconcile these behaviors before code generation or release.

## Authentication and account endpoints

| Method | Path | Operation ID | Success | Request | Response | Purpose |
| --- | --- | --- | --- | --- | --- | --- |
| GET | /auth/csrf/ | getCsrf | 200 | — | CsrfBootstrap | Bootstrap masked CSRF token |
| POST | /auth/register/ | register | 201 | RegisterRequest | AuthSession | Register and authenticate new account |
| POST | /auth/login/ | login | 200 | LoginRequest | AuthSession | Authenticate with email/password |
| POST | /auth/logout/ | logout | 204 | — | — | Invalidate current session |
| POST | /auth/recovery/request/ | requestRecovery | 202 | RecoveryRequest | RecoveryAccepted | Request or resend a recovery code |
| POST | /auth/recovery/verify/ | verifyRecovery | 200 | RecoveryVerify | RecoveryGrant | Verify six-digit recovery challenge |
| POST | /auth/recovery/reset/ | resetPassword | 204 | RecoveryReset | — | Set password using reset-only grant |
| POST | /auth/recovery/cancel/ | cancelRecovery | 204 | RecoveryCancel | — | Cancel recovery challenge and associated grant |
| GET | /account/ | getAccount | 200 | — | Account | Read current account identity |
| POST | /account/change-password/ | changePassword | 204 | ChangePasswordRequest | — | Replace password and revoke all sessions |
| POST | /account/delete/ | deleteAccount | 204 | DeleteAccountRequest | — | Irreversibly delete own account |

## Open-session reminder delivery endpoints (Phase 06.5 M02 — 44 total operations)

| Method | Path | Operation ID | Success | Request | Response | Headers | Purpose |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GET | /reminder-delivery/upcoming/ | listUpcomingReminders | 200 | — | UpcomingRemindersResponse | — | Bounded 5-minute discovery of strictly future eligible pending reminders |
| POST | /reminder-delivery/observe/ | observeReminders | 200 | ObserveRemindersRequest | ObserveRemindersResponse | — | Record or renew pre-trigger observation evidence (max 50 items/request, 30s max gap) |
| POST | /reminder-delivery/claim/ | claimReminderDelivery | 200 | ClaimReminderRequest | ClaimReminderGrant | — | Atomically claim FR04 account-wide unique delivery admission within 60s grace |

SessionCookie is required for current account read, logout/change-password/delete, and all reminder delivery endpoints; all unsafe calls require CsrfCookie + CsrfHeader, including pre-authentication. Recovery reset additionally requires ResetGrant (no authenticated session required). Bootstrap GET is public. All reminder delivery responses return `Cache-Control: no-store`. Denial responses on `claim` return HTTP 409 with structured subcodes (`REMINDER_ALREADY_CLAIMED`, `OBSERVATION_CONTINUITY_BROKEN`, `OUTSIDE_GRACE_WINDOW`, `ACTIVITY_NOT_ELIGIBLE`). No reminder history UI, snooze, read/unread center, cloud theme, or closed-app delivery.
