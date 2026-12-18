# Paced — Domain and application service catalog

Map of all 41 approved-baseline OpenAPI operations to proposed Python use cases. Names are illustrative, not generated runtime code. Exact status codes, request headers and payloads remain defined in [OpenAPI](../api/openapi.yaml); no endpoints added. Query labels describe no domain writes; CSRF bootstrap/session activity are separate technical concerns. Read-only POST still requires CSRF/auth where specified.

| Method and path | Operation ID | Module / service | Boundary |
|---|---|---|---|
| `POST /tasks/` | `createTask` | `tasks.create_task` | Mutation / task + optional category and reminder |
| `GET /tasks/{task_id}/` | `getTask` | `tasks.get_task` | Query / owned task |
| `PATCH /tasks/{task_id}/` | `editTask` | `tasks.edit_task` | Mutation / task + category and reminder |
| `DELETE /tasks/{task_id}/` | `deleteTask` | `tasks.delete_task` | Mutation / task + dependent configuration |
| `POST /tasks/{task_id}/complete/` | `completeTask` | `tasks.complete_task` | Mutation / task status |
| `POST /tasks/{task_id}/reopen/` | `reopenTask` | `tasks.reopen_task` | Mutation / task status |
| `GET /tasks/{task_id}/duplicate-draft/` | `duplicateTaskDraft` | `tasks.duplicate_task_draft` | Query / unsaved independent draft |
| `POST /tasks/{task_id}/convert-to-series/` | `convertTaskToSeries` | `orchestration.task_recurrence.convert_task_to_series` | Mutation / task + new lineage + reminder |
| `GET /categories/` | `listCategories` | `categories.list_categories` | Query / owned categories |
| `POST /categories/` | `createCategory` | `categories.create_category` | Mutation / category |
| `PATCH /categories/{category_id}/` | `editCategory` | `categories.edit_category` | Mutation / category |
| `DELETE /categories/{category_id}/` | `deleteCategory` | `orchestration.category_lifecycle.delete_category` | Mutation / category + affected aggregates |
| `POST /series/preview/` | `previewSeries` | `tasks.recurrence.preview_series` | Read-only computation / bounded pattern |
| `POST /series/` | `createSeries` | `tasks.recurrence.create_series` | Mutation / new root + first segment + reminder |
| `GET /series/{series_id}/` | `getSeries` | `tasks.recurrence.get_series` | Query / owned root |
| `GET /occurrences/{occurrence_id}/` | `getOccurrence` | `tasks.recurrence.get_occurrence` | Query / canonical resolver |
| `GET /occurrences/{occurrence_id}/duplicate-draft/` | `duplicateOccurrenceDraft` | `tasks.recurrence.duplicate_occurrence_draft` | Query / effective occurrence, unsaved draft |
| `POST /occurrences/{occurrence_id}/complete/` | `completeOccurrence` | `tasks.recurrence.complete_occurrence` | Mutation / root + sparse state + snapshot |
| `POST /occurrences/{occurrence_id}/reopen/` | `reopenOccurrence` | `tasks.recurrence.reopen_occurrence` | Mutation / root + sparse state |
| `POST /occurrences/{occurrence_id}/edit-options/` | `getOccurrenceEditOptions` | `tasks.recurrence.get_occurrence_edit_options` | Read-only computation / resolver and scope |
| `POST /occurrences/{occurrence_id}/plan/` | `planOccurrenceMutation` | `tasks.recurrence.plan_occurrence_mutation` | Read-only computation / current plan |
| `POST /occurrences/{occurrence_id}/edit/` | `commitEdit` | `orchestration.task_recurrence.commit_edit` | Mutation / root + affected independent tasks if permitted |
| `POST /occurrences/{occurrence_id}/delete/` | `commitDelete` | `tasks.recurrence.commit_delete` | Mutation / root + exclusions, states, reminders |
| `POST /occurrences/{occurrence_id}/detach/` | `commitDetach` | `orchestration.task_recurrence.commit_detach` | Mutation / root + independent task |
| `POST /occurrences/{occurrence_id}/stop-repeating/` | `commitStopRepeating` | `orchestration.task_recurrence.commit_stop_repeating` | Mutation / root + detached completed tasks |
| `GET /timeline/` | `getTimeline` | `core.workspace.get_timeline` | Query / effective overlap, Day or Week |
| `GET /inbox/` | `getInbox` | `core.workspace.get_inbox` | Query / independent unscheduled tasks |
| `GET /overdue/` | `getOverdue` | `core.workspace.get_overdue` | Query / effective pending overdue |
| `GET /activities/` | `getActivities` | `core.workspace.get_activities` | Query / ordered bounded activities and cursor |
| `GET /overview/` | `getOverview` | `core.workspace.get_overview` | Query / exact counters |
| `GET /auth/csrf/` | `getCsrf` | `accounts.get_csrf` | Transport / masked CSRF bootstrap |
| `POST /auth/register/` | `register` | `accounts.register` | Mutation / account + session lifecycle |
| `POST /auth/login/` | `login` | `accounts.login` | Mutation / session lifecycle |
| `POST /auth/logout/` | `logout` | `accounts.logout` | Mutation / current session revocation |
| `POST /auth/recovery/request/` | `requestRecovery` | `accounts.request_recovery` | Mutation / challenge + outbox + rate budget |
| `POST /auth/recovery/verify/` | `verifyRecovery` | `accounts.verify_recovery` | Mutation / attempts + reset grant |
| `POST /auth/recovery/reset/` | `resetPassword` | `accounts.reset_password` | Mutation / grant consumption + account-wide revocation |
| `POST /auth/recovery/cancel/` | `cancelRecovery` | `accounts.cancel_recovery` | Mutation / challenge and grant invalidation |
| `GET /account/` | `getAccount` | `accounts.get_account` | Query / current owner |
| `POST /account/change-password/` | `changePassword` | `accounts.change_password` | Mutation / credentials + account-wide revocation |
| `POST /account/delete/` | `deleteAccount` | `orchestration.account_lifecycle.delete_account` | Mutation / exclusive fence + all owned data |

## Internal domain operations (not HTTP endpoints)
- Tasks: validate schedule variant; create independent task from normalized draft; apply independent completion rules; project task; private cleanup by owner.
- Tasks/recurrence: generate bounded nominal slots; resolve canonical occurrence identity and provenance; compute effective schedule/category/reminder/status; evaluate scope intersection; validate split boundaries and plan; compose ancestry and exclusions; preserve completed snapshots; persist sparse state and descriptor changes; project effective overlap/moved-in states. Recurrence remains within the approved Tasks Django app boundary. G1–G3 block freeze; these names are responsibilities, not proof.
- Categories: owned category lookup, determine reference impact, ordered cleanup of category references; application coordinator calls task/recurrence private domain services to retain Uncategorized tasks and bump appropriate versions.
- Reminders: normalize configuration, validate anchor eligibility, replace/remove for exclusive task/segment/state owner; resolve override vs inherited config. Delegated within owning aggregate mutation; no independent endpoint or delivery responsibility yet.
- Workspace: compose bounded selectors, search/filter/sort, exact overview counters, deterministic page/position logic. Do not access raw segment CRUD from API or implement an alternative recurrence resolver.
- Accounts: issue/validate/revoke sessions, manage epoch, credential verification, reserve throttle budgets, manage challenge/grant state and protected outbox. Account deletion coordinates all owned domain and technical data, not a task-level cascaded side effect.

## Service result and error rules
Services consume explicit command/query inputs; return immutable result/projection rather than partially modified models or lazy queries. Domain validation raises typed errors, mapped centrally to [catalog](../api/api-error-catalog.md); use existing error codes rather than inventing new ones in modules. Invariants that affect scope, ownership, version, idempotency or schedule revalidate under appropriate locks. Preview/plan/duplicate draft have no persistence side effects; signed token candidate may be calculated without storing state. Auth routes use the existing restricted public/auth contexts and reset-only authorization, no user-supplied owner IDs. Tests assert endpoint-to-service dispatch and the externally visible contract, not unnecessary mocking of private helper calls.
