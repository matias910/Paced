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
| POST | /tasks/{task_id}/convert-to-series/ | convertTaskToSeries | 200 | ConvertToSeries | OccurrenceActivity | V I | Convert independent task to recurrence |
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

SessionCookie is required for current account read, logout/change-password/delete; all unsafe calls require CsrfCookie + CsrfHeader, including pre-authentication. Recovery reset additionally requires ResetGrant (no authenticated session required). Bootstrap GET is public. No reminder delivery claim endpoint in this contract yet (Phase 05.9); all reminder configuration remains in editor payloads. No raw technical entity CRUD, history/snooze, cloud theme or closed-app delivery.
