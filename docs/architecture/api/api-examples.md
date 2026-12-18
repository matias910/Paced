# Paced V1 — API request and response examples

All identifiers, codes, cookies, grants, passwords and tokens are **nonfunctional illustrative placeholders**, not real credentials. Examples are separate hypothetical calls, not a single runnable flow. API prefix /api/v1. Browser sends Cookie automatically; do not set Cookie in JavaScript. All unsafe requests require actual masked CSRF token from bootstrap/auth rotation. Password recovery grant is memory-only and reset-only. See security architecture.

## 1. Save independent timed task

```http
POST /api/v1/tasks/?timezone=America%2FBogota
Idempotency-Key: demo-create-1
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_session=example-only-session-cookie; __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "title": "Study programming",
  "description": null,
  "category_id": null,
  "priority": "high",
  "effort": "medium",
  "schedule": {
    "kind": "timed",
    "start_at": "2026-12-18T13:00:00Z",
    "due_at": "2026-12-18T14:00:00Z"
  },
  "reminder": {
    "mode": "custom",
    "timing": {
      "kind": "timed",
      "offset_minutes": 30
    }
  }
}
```

Response: HTTP 201. Cache-Control: no-store.

```json
{
  "id": "51cd1b2b-a2f9-428d-aaba-831dac541960",
  "type": "task",
  "title": "Study programming",
  "description": null,
  "category": null,
  "priority": "high",
  "effort": "medium",
  "status": "pending",
  "completed_at": null,
  "is_overdue": false,
  "reminder": {
    "mode": "custom",
    "effective_timing": {
      "kind": "timed",
      "offset_minutes": 30
    }
  },
  "version": "1",
  "schedule": {
    "kind": "timed",
    "start_at": "2026-12-18T13:00:00Z",
    "due_at": "2026-12-18T14:00:00Z"
  }
}
```

## 2. Create series

```http
POST /api/v1/series/?timezone=America%2FBogota
Idempotency-Key: demo-series-1
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_session=example-only-session-cookie; __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "title": "Study programming",
  "description": null,
  "category_id": null,
  "priority": "high",
  "effort": "medium",
  "reminder": {
    "mode": "custom",
    "timing": {
      "kind": "timed",
      "offset_minutes": 30
    }
  },
  "pattern": {
    "kind": "timed",
    "anchor_date": "2026-12-18",
    "local_start_time": "08:00",
    "duration_minutes": 60,
    "origin_timezone": "America/Bogota"
  },
  "rule": {
    "frequency": "weekly",
    "interval": 1,
    "weekdays": [
      5
    ],
    "end": {
      "kind": "never"
    }
  }
}
```

Response: HTTP 201. Cache-Control: no-store.

```json
{
  "id": "823bfa91-4128-5ae2-9d13-04c86a728f15",
  "type": "recurring_occurrence",
  "title": "Study programming",
  "description": null,
  "category": null,
  "priority": "high",
  "effort": "medium",
  "status": "pending",
  "completed_at": null,
  "is_overdue": false,
  "reminder": {
    "mode": "inherit",
    "effective_timing": {
      "kind": "timed",
      "offset_minutes": 30
    }
  },
  "version": "1",
  "schedule": {
    "kind": "timed",
    "start_at": "2026-12-18T13:00:00Z",
    "due_at": "2026-12-18T14:00:00Z"
  },
  "series_id": "318d9281-54cd-4d10-a645-380ae37c721b",
  "occurrence_ref": "opaque-example-locator",
  "recurrence": {
    "pattern": {
      "kind": "timed",
      "anchor_date": "2026-12-18",
      "local_start_time": "08:00",
      "duration_minutes": 60,
      "origin_timezone": "America/Bogota"
    },
    "rule": {
      "frequency": "weekly",
      "interval": 1,
      "weekdays": [
        5
      ],
      "end": {
        "kind": "never"
      }
    },
    "is_first_original_slot": true
  }
}
```

Illustrative returned identity/locator; real server computes both, not copied from this example.

## 3. Preview unsaved recurrence

```http
POST /api/v1/series/preview/
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_session=example-only-session-cookie; __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "pattern": {
    "kind": "timed",
    "anchor_date": "2026-12-18",
    "local_start_time": "08:00",
    "duration_minutes": 60,
    "origin_timezone": "America/Bogota"
  },
  "rule": {
    "frequency": "weekly",
    "interval": 1,
    "weekdays": [
      5
    ],
    "end": {
      "kind": "never"
    }
  }
}
```

Response: HTTP 200. Cache-Control: no-store.

```json
{
  "actual_first_date": "2026-12-18",
  "results": [
    {
      "nominal_date": "2026-12-18",
      "effective_schedule": {
        "kind": "timed",
        "start_at": "2026-12-18T13:00:00Z",
        "due_at": "2026-12-18T14:00:00Z"
      },
      "clamped": false,
      "reanchored": false
    },
    {
      "nominal_date": "2026-12-25",
      "effective_schedule": {
        "kind": "timed",
        "start_at": "2026-12-25T13:00:00Z",
        "due_at": "2026-12-25T14:00:00Z"
      },
      "clamped": false,
      "reanchored": false
    },
    {
      "nominal_date": "2027-01-01",
      "effective_schedule": {
        "kind": "timed",
        "start_at": "2027-01-01T13:00:00Z",
        "due_at": "2027-01-01T14:00:00Z"
      },
      "clamped": false,
      "reanchored": false
    },
    {
      "nominal_date": "2027-01-08",
      "effective_schedule": {
        "kind": "timed",
        "start_at": "2027-01-08T13:00:00Z",
        "due_at": "2027-01-08T14:00:00Z"
      },
      "clamped": false,
      "reanchored": false
    },
    {
      "nominal_date": "2027-01-15",
      "effective_schedule": {
        "kind": "timed",
        "start_at": "2027-01-15T13:00:00Z",
        "due_at": "2027-01-15T14:00:00Z"
      },
      "clamped": false,
      "reanchored": false
    }
  ]
}
```

Actual preview returns first up to five slots, with no saved entity.

## 4. Read independent duplicate draft

```http
GET /api/v1/occurrences/823bfa91-4128-5ae2-9d13-04c86a728f15/duplicate-draft/?timezone=America%2FBogota
X-Occurrence-Ref: opaque-example-locator
Cookie: __Host-paced_session=example-only-session-cookie
```

Response: HTTP 200. Cache-Control: no-store.

```json
{
  "task": {
    "title": "Study programming",
    "description": null,
    "category_id": null,
    "priority": "high",
    "effort": "medium",
    "schedule": {
      "kind": "timed",
      "start_at": "2026-12-18T13:00:00Z",
      "due_at": "2026-12-18T14:00:00Z"
    },
    "reminder": {
      "mode": "custom",
      "timing": {
        "kind": "timed",
        "offset_minutes": 30
      }
    }
  }
}
```

No database write. Edit draft then POST /tasks/ with new idempotency key.

## 5. Determine scope eligibility

```http
POST /api/v1/occurrences/823bfa91-4128-5ae2-9d13-04c86a728f15/edit-options/?timezone=America%2FBogota
X-Expected-Version: 7
X-Occurrence-Ref: opaque-example-locator
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_session=example-only-session-cookie; __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "changes": {
    "title": "Study Django",
    "rule_patch": {
      "weekdays": [
        1,
        5
      ]
    }
  }
}
```

Response: HTTP 200. Cache-Control: no-store.

```json
{
  "allowed_scopes": [
    "following",
    "all"
  ],
  "disabled_reasons": {
    "this": "Recurrence rule changes require a series scope."
  }
}
```

## 6. Preview structural edit

```http
POST /api/v1/occurrences/823bfa91-4128-5ae2-9d13-04c86a728f15/plan/?timezone=America%2FBogota
X-Expected-Version: 7
X-Occurrence-Ref: opaque-example-locator
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_session=example-only-session-cookie; __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "operation": "edit",
  "scope": "following",
  "changes": {
    "title": "Study Django",
    "rule_patch": {
      "weekdays": [
        1,
        5
      ]
    }
  }
}
```

Response: HTTP 200. Cache-Control: no-store.

```json
{
  "confirmation_token": "opaque-example-plan",
  "expected_version": "7",
  "operation": "edit",
  "scope": "following",
  "requires_explicit_confirmation": true,
  "warnings": [
    {
      "code": "STRUCTURAL_EDIT",
      "message": "Review the recurrence rule replacement before saving."
    }
  ],
  "affected_slots": {
    "kind": "unbounded"
  },
  "detached_protected_count": 0,
  "removed_overdue_count": 0,
  "invalidated_future_pending": {
    "kind": "finite",
    "count": 0
  }
}
```

Illustrative unbounded series impact; never expand infinity. Plan does not write.

## 7. Commit confirmed edit

```http
POST /api/v1/occurrences/823bfa91-4128-5ae2-9d13-04c86a728f15/edit/?timezone=America%2FBogota
X-Expected-Version: 7
X-Occurrence-Ref: opaque-example-locator
Idempotency-Key: demo-edit-1
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_session=example-only-session-cookie; __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "confirmation_token": "opaque-example-plan",
  "confirmed": true
}
```

Response: HTTP 200. Cache-Control: no-store.

```json
{
  "series_id": "318d9281-54cd-4d10-a645-380ae37c721b",
  "version": "8",
  "activity": {
    "id": "823bfa91-4128-5ae2-9d13-04c86a728f15",
    "type": "recurring_occurrence",
    "title": "Study Django",
    "description": null,
    "category": null,
    "priority": "high",
    "effort": "medium",
    "status": "pending",
    "completed_at": null,
    "is_overdue": false,
    "reminder": {
      "mode": "inherit",
      "effective_timing": {
        "kind": "timed",
        "offset_minutes": 30
      }
    },
    "version": "8",
    "schedule": {
      "kind": "timed",
      "start_at": "2026-12-18T13:00:00Z",
      "due_at": "2026-12-18T14:00:00Z"
    },
    "series_id": "318d9281-54cd-4d10-a645-380ae37c721b",
    "occurrence_ref": "opaque-example-locator-v8",
    "recurrence": {
      "pattern": {
        "kind": "timed",
        "anchor_date": "2026-12-18",
        "local_start_time": "08:00",
        "duration_minutes": 60,
        "origin_timezone": "America/Bogota"
      },
      "rule": {
        "frequency": "weekly",
        "interval": 1,
        "weekdays": [
          1,
          5
        ],
        "end": {
          "kind": "never"
        }
      },
      "is_first_original_slot": true
    }
  },
  "refresh_required": true
}
```

## 8. Read one calendar day

```http
GET /api/v1/timeline/?timezone=America%2FBogota&start_date=2026-12-18&end_date=2026-12-19
Cookie: __Host-paced_session=example-only-session-cookie
```

Response: HTTP 200. Cache-Control: no-store.

```json
{
  "as_of": "2026-12-18T12:00:00Z",
  "display_timezone": "America/Bogota",
  "results": [
    {
      "id": "51cd1b2b-a2f9-428d-aaba-831dac541960",
      "type": "task",
      "title": "Study programming",
      "description": null,
      "category": null,
      "priority": "high",
      "effort": "medium",
      "status": "pending",
      "completed_at": null,
      "is_overdue": false,
      "reminder": {
        "mode": "custom",
        "effective_timing": {
          "kind": "timed",
          "offset_minutes": 30
        }
      },
      "version": "1",
      "schedule": {
        "kind": "timed",
        "start_at": "2026-12-18T13:00:00Z",
        "due_at": "2026-12-18T14:00:00Z"
      }
    },
    {
      "id": "823bfa91-4128-5ae2-9d13-04c86a728f15",
      "type": "recurring_occurrence",
      "title": "Study programming",
      "description": null,
      "category": null,
      "priority": "high",
      "effort": "medium",
      "status": "pending",
      "completed_at": null,
      "is_overdue": false,
      "reminder": {
        "mode": "inherit",
        "effective_timing": {
          "kind": "timed",
          "offset_minutes": 30
        }
      },
      "version": "7",
      "schedule": {
        "kind": "timed",
        "start_at": "2026-12-18T13:00:00Z",
        "due_at": "2026-12-18T14:00:00Z"
      },
      "series_id": "318d9281-54cd-4d10-a645-380ae37c721b",
      "occurrence_ref": "opaque-example-locator",
      "recurrence": {
        "pattern": {
          "kind": "timed",
          "anchor_date": "2026-12-18",
          "local_start_time": "08:00",
          "duration_minutes": 60,
          "origin_timezone": "America/Bogota"
        },
        "rule": {
          "frequency": "weekly",
          "interval": 1,
          "weekdays": [
            5
          ],
          "end": {
            "kind": "never"
          }
        },
        "is_first_original_slot": true
      }
    }
  ]
}
```

## 9. Read first Tasks page

```http
GET /api/v1/activities/?timezone=America%2FBogota&status=pending&sort=title&direction=asc
Cookie: __Host-paced_session=example-only-session-cookie
```

Response: HTTP 200. Cache-Control: no-store.

```json
{
  "as_of": "2026-12-18T12:00:00Z",
  "display_timezone": "America/Bogota",
  "snapshot": "opaque-demo-snapshot",
  "results": [
    {
      "position": "0",
      "activity": {
        "id": "51cd1b2b-a2f9-428d-aaba-831dac541960",
        "type": "task",
        "title": "Study programming",
        "description": null,
        "category": null,
        "priority": "high",
        "effort": "medium",
        "status": "pending",
        "completed_at": null,
        "is_overdue": false,
        "reminder": {
          "mode": "custom",
          "effective_timing": {
            "kind": "timed",
            "offset_minutes": 30
          }
        },
        "version": "1",
        "schedule": {
          "kind": "timed",
          "start_at": "2026-12-18T13:00:00Z",
          "due_at": "2026-12-18T14:00:00Z"
        }
      }
    },
    {
      "position": "1",
      "activity": {
        "id": "823bfa91-4128-5ae2-9d13-04c86a728f15",
        "type": "recurring_occurrence",
        "title": "Study programming",
        "description": null,
        "category": null,
        "priority": "high",
        "effort": "medium",
        "status": "pending",
        "completed_at": null,
        "is_overdue": false,
        "reminder": {
          "mode": "inherit",
          "effective_timing": {
            "kind": "timed",
            "offset_minutes": 30
          }
        },
        "version": "7",
        "schedule": {
          "kind": "timed",
          "start_at": "2026-12-18T13:00:00Z",
          "due_at": "2026-12-18T14:00:00Z"
        },
        "series_id": "318d9281-54cd-4d10-a645-380ae37c721b",
        "occurrence_ref": "opaque-example-locator",
        "recurrence": {
          "pattern": {
            "kind": "timed",
            "anchor_date": "2026-12-18",
            "local_start_time": "08:00",
            "duration_minutes": 60,
            "origin_timezone": "America/Bogota"
          },
          "rule": {
            "frequency": "weekly",
            "interval": 1,
            "weekdays": [
              5
            ],
            "end": {
              "kind": "never"
            }
          },
          "is_first_original_slot": true
        }
      }
    }
  ],
  "next_cursor": null
}
```

First page includes all eligible nonpaginated results. Positions are snapshot-wide.

## 10. Read workspace counters

```http
GET /api/v1/overview/?timezone=America%2FBogota
Cookie: __Host-paced_session=example-only-session-cookie
```

Response: HTTP 200. Cache-Control: no-store.

```json
{
  "as_of": "2026-12-18T12:00:00Z",
  "display_timezone": "America/Bogota",
  "pending": 2,
  "overdue": 0,
  "completed": 0
}
```

## 11. Version conflict

```http
PATCH /api/v1/tasks/51cd1b2b-a2f9-428d-aaba-831dac541960/?timezone=America%2FBogota
X-Expected-Version: 1
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_session=example-only-session-cookie; __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "title": "Changed elsewhere"
}
```

Response: HTTP 409. Cache-Control: no-store.

```json
{
  "code": "VERSION_CONFLICT",
  "message": "This task has changed. Refresh and review your edit."
}
```

## 12. Invalid timed schedule

```http
POST /api/v1/tasks/?timezone=America%2FBogota
Idempotency-Key: demo-invalid-1
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_session=example-only-session-cookie; __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "title": "Study programming",
  "description": null,
  "category_id": null,
  "priority": "high",
  "effort": "medium",
  "schedule": {
    "kind": "timed",
    "start_at": "2026-12-18T14:00:00Z",
    "due_at": "2026-12-18T13:00:00Z"
  },
  "reminder": {
    "mode": "custom",
    "timing": {
      "kind": "timed",
      "offset_minutes": 30
    }
  }
}
```

Response: HTTP 400. Cache-Control: no-store.

```json
{
  "code": "VALIDATION_ERROR",
  "message": "The task contains invalid fields.",
  "details": {
    "schedule.due_at": [
      "End time must be after start time."
    ]
  }
}
```

Cross-field temporal relation is runtime semantic validation, not JSON Schema shape.

## 13. Delete task

```http
DELETE /api/v1/tasks/51cd1b2b-a2f9-428d-aaba-831dac541960/
X-Expected-Version: 1
Idempotency-Key: demo-delete-1
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_session=example-only-session-cookie; __Host-paced_csrf=example-only-csrf-cookie
```

Response: HTTP 204. Cache-Control: no-store.

Only after UI confirmation; no response body.

## 14. Stale cursor

```http
GET /api/v1/activities/?timezone=America%2FBogota&cursor=expired-example-cursor
Cookie: __Host-paced_session=example-only-session-cookie
```

Response: HTTP 409. Cache-Control: no-store.

```json
{
  "code": "CURSOR_STALE",
  "message": "Refresh the task list to continue."
}
```

## 15. Bootstrap CSRF

```http
GET /api/v1/auth/csrf/
```

Response: HTTP 200. Cache-Control: no-store.

```json
{
  "csrf_token": "example-only-masked-csrf"
}
```

Server sets Secure host-only CSRF cookie; real masked token is returned by Django, not this placeholder.

## 16. Register and authenticate

```http
POST /api/v1/auth/register/
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "email": "planner@example.invalid",
  "password": "illustrative-only password 1",
  "password_confirmation": "illustrative-only password 1"
}
```

Response: HTTP 201. Cache-Control: no-store.

```json
{
  "account": {
    "id": "ec832e03-423c-4881-8f5a-0873c7cce838",
    "email": "planner@example.invalid"
  },
  "csrf_token": "example-only-rotated-mask"
}
```

Server rotates session/CSRF and sets protected cookies; existing email rejection generic.

## 17. Login

```http
POST /api/v1/auth/login/
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "email": "planner@example.invalid",
  "password": "illustrative-only password 1"
}
```

Response: HTTP 200. Cache-Control: no-store.

```json
{
  "account": {
    "id": "ec832e03-423c-4881-8f5a-0873c7cce838",
    "email": "planner@example.invalid"
  },
  "csrf_token": "example-only-rotated-mask"
}
```

Example values only; use new mask/cookies for subsequent mutations.

## 18. Read account

```http
GET /api/v1/account/
Cookie: __Host-paced_session=example-only-session-cookie
```

Response: HTTP 200. Cache-Control: no-store.

```json
{
  "id": "ec832e03-423c-4881-8f5a-0873c7cce838",
  "email": "planner@example.invalid"
}
```

## 19. Logout

```http
POST /api/v1/auth/logout/
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_session=example-only-session-cookie; __Host-paced_csrf=example-only-csrf-cookie
```

Response: HTTP 204. Cache-Control: no-store.

Server deletes current session and expires cookie; no body.

## 20. Request recovery

```http
POST /api/v1/auth/recovery/request/
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "email": "planner@example.invalid"
}
```

Response: HTTP 202. Cache-Control: no-store.

```json
{
  "challenge_id": "03abc024-fe6e-4bbf-987d-a4983f8e6aa1",
  "expires_in_seconds": 600,
  "resend_after_seconds": 60,
  "message": "If the account is eligible, a recovery code will be sent."
}
```

Neutral for real and nonexistent; 202 does not prove email delivery.

## 21. Verify code

```http
POST /api/v1/auth/recovery/verify/
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "challenge_id": "03abc024-fe6e-4bbf-987d-a4983f8e6aa1",
  "code": "012345"
}
```

Response: HTTP 200. Cache-Control: no-store.

```json
{
  "reset_grant": "example-only-reset-grant",
  "expires_in_seconds": 600
}
```

Illustrative code; raw grant stored only in temporary client memory.

## 22. Reset password

```http
POST /api/v1/auth/recovery/reset/
X-CSRFToken: example-only-masked-csrf
X-Reset-Grant: example-only-reset-grant
Cookie: __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "new_password": "illustrative-only password 2",
  "password_confirmation": "illustrative-only password 2"
}
```

Response: HTTP 204. Cache-Control: no-store.

No auto-login; invalidates all sessions and recovery authorization.

## 23. Cancel recovery

```http
POST /api/v1/auth/recovery/cancel/
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "challenge_id": "03abc024-fe6e-4bbf-987d-a4983f8e6aa1"
}
```

Response: HTTP 204. Cache-Control: no-store.

Separate hypothetical flow; cancel revokes any associated grant, returns neutral 204.

## 24. Change password

```http
POST /api/v1/account/change-password/
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_session=example-only-session-cookie; __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "current_password": "illustrative-only password 1",
  "new_password": "illustrative-only password 2",
  "password_confirmation": "illustrative-only password 2"
}
```

Response: HTTP 204. Cache-Control: no-store.

Separate hypothetical signed-in user; revokes all sessions and returns to Auth.

## 25. Delete account

```http
POST /api/v1/account/delete/
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_session=example-only-session-cookie; __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "current_password": "illustrative-only password 1",
  "confirm_irreversible": true
}
```

Response: HTTP 204. Cache-Control: no-store.

Separate hypothetical action; no auto-replay after uncertain response.

## 26. Expired session

```http
GET /api/v1/account/
```

Response: HTTP 403. Cache-Control: no-store.

```json
{
  "code": "AUTHENTICATION_REQUIRED",
  "message": "Please sign in to continue."
}
```

## 27. CSRF failure

```http
POST /api/v1/auth/login/
Cookie: __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "email": "planner@example.invalid",
  "password": "illustrative-only password 1"
}
```

Response: HTTP 403. Cache-Control: no-store.

```json
{
  "code": "CSRF_FAILED",
  "message": "Refresh authentication and try again."
}
```

Missing header intentionally models rejection.

## 28. Invalid credentials

```http
POST /api/v1/auth/login/
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "email": "planner@example.invalid",
  "password": "illustrative-only password 1"
}
```

Response: HTTP 403. Cache-Control: no-store.

```json
{
  "code": "INVALID_CREDENTIALS",
  "message": "Unable to sign in with those credentials."
}
```

## 29. Recovery throttled

```http
POST /api/v1/auth/recovery/request/
X-CSRFToken: example-only-masked-csrf
Cookie: __Host-paced_csrf=example-only-csrf-cookie
Content-Type: application/json

{
  "email": "planner@example.invalid"
}
```

Response: HTTP 429. Cache-Control: no-store.

```json
{
  "code": "RATE_LIMIT_EXCEEDED",
  "message": "Please wait before trying again."
}
```

Retry-After when known, no account existence information.
