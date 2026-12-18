# Paced — Client API operation catalog
41 operations from merged Phase 05.6 [OpenAPI](../api/openapi.yaml), mapped to proposed frontend feature ownership; no new endpoints. Each wrapper uses the exact method/path and operation ID, relative to /api/v1. Feature ownership is illustrative; shared orchestration allowed. Flags: S session cookie, C CSRF cookie + X-CSRFToken, R reset-only grant, T timezone query, V expected-version header, O occurrence-ref header, I idempotency key. Preview/plan may be read-only POST; still CSRF required. Other path/query/body fields and responses remain in OpenAPI, not duplicated here. Public bootstrap yields masked CSRF token; no private authorization inferred.

| Method and path | Operation ID | Feature consumer | Context flags |
|---|---|---|---|
| `POST /tasks/` | `createTask` | tasks | S, C, T, I |
| `GET /tasks/{task_id}/` | `getTask` | tasks | S, T |
| `PATCH /tasks/{task_id}/` | `editTask` | tasks | S, C, T, V |
| `DELETE /tasks/{task_id}/` | `deleteTask` | tasks | S, C, V, I |
| `POST /tasks/{task_id}/complete/` | `completeTask` | tasks | S, C, T, V |
| `POST /tasks/{task_id}/reopen/` | `reopenTask` | tasks | S, C, T, V |
| `GET /tasks/{task_id}/duplicate-draft/` | `duplicateTaskDraft` | tasks | S, T |
| `POST /tasks/{task_id}/convert-to-series/` | `convertTaskToSeries` | tasks | S, C, T, V, I |
| `GET /categories/` | `listCategories` | categories | S |
| `POST /categories/` | `createCategory` | categories | S, C, I |
| `PATCH /categories/{category_id}/` | `editCategory` | categories | S, C, V |
| `DELETE /categories/{category_id}/` | `deleteCategory` | categories | S, C, V, I |
| `POST /series/preview/` | `previewSeries` | recurrence / tasks editor | S, C |
| `POST /series/` | `createSeries` | recurrence / tasks editor | S, C, T, I |
| `GET /series/{series_id}/` | `getSeries` | recurrence / tasks editor | S |
| `GET /occurrences/{occurrence_id}/` | `getOccurrence` | recurrence / tasks editor | S, T, O |
| `GET /occurrences/{occurrence_id}/duplicate-draft/` | `duplicateOccurrenceDraft` | recurrence / tasks editor | S, T, O |
| `POST /occurrences/{occurrence_id}/complete/` | `completeOccurrence` | recurrence / tasks editor | S, C, T, V, O |
| `POST /occurrences/{occurrence_id}/reopen/` | `reopenOccurrence` | recurrence / tasks editor | S, C, T, V, O |
| `POST /occurrences/{occurrence_id}/edit-options/` | `getOccurrenceEditOptions` | recurrence / tasks editor | S, C, T, V, O |
| `POST /occurrences/{occurrence_id}/plan/` | `planOccurrenceMutation` | recurrence / tasks editor | S, C, T, V, O |
| `POST /occurrences/{occurrence_id}/edit/` | `commitEdit` | recurrence / tasks editor | S, C, T, V, O, I |
| `POST /occurrences/{occurrence_id}/delete/` | `commitDelete` | recurrence / tasks editor | S, C, T, V, O, I |
| `POST /occurrences/{occurrence_id}/detach/` | `commitDetach` | recurrence / tasks editor | S, C, T, V, O, I |
| `POST /occurrences/{occurrence_id}/stop-repeating/` | `commitStopRepeating` | recurrence / tasks editor | S, C, T, V, O, I |
| `GET /timeline/` | `getTimeline` | timeline | S, T |
| `GET /inbox/` | `getInbox` | workspace layout | S, T |
| `GET /overdue/` | `getOverdue` | workspace layout | S, T |
| `GET /activities/` | `getActivities` | tasks workspace | S, T |
| `GET /overview/` | `getOverview` | workspace layout | S, T |
| `GET /auth/csrf/` | `getCsrf` | auth | Public |
| `POST /auth/register/` | `register` | auth | C |
| `POST /auth/login/` | `login` | auth | C |
| `POST /auth/logout/` | `logout` | auth | S, C |
| `POST /auth/recovery/request/` | `requestRecovery` | auth | C |
| `POST /auth/recovery/verify/` | `verifyRecovery` | auth | C |
| `POST /auth/recovery/reset/` | `resetPassword` | auth | C, R |
| `POST /auth/recovery/cancel/` | `cancelRecovery` | auth | C |
| `GET /account/` | `getAccount` | auth/account | S |
| `POST /account/change-password/` | `changePassword` | auth/account | S, C |
| `POST /account/delete/` | `deleteAccount` | auth/account | S, C |

Reminder delivery endpoints are intentionally deferred to Phase 05.9. This is a documentation inventory, not tested client adapters.
