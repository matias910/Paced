# Paced V1 — API request and response examples

All identifiers, tokens, versions and values below are illustrative, not real records. The public API prefix is /api/v1. All routes require authentication; actual mechanism is intentionally omitted until Phase 05.6. Schemas in openapi.yaml are authoritative for shapes; semantic validation is implemented later.

## 1. Save independent timed task

```http
POST /api/v1/tasks/?timezone=America%2FBogota
Idempotency-Key: demo-create-1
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

Response: HTTP 201.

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

Response: HTTP 201.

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

Response: HTTP 200.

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
```

Response: HTTP 200.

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

Response: HTTP 200.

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

Response: HTTP 200.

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
Content-Type: application/json

{
  "confirmation_token": "opaque-example-plan",
  "confirmed": true
}
```

Response: HTTP 200.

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
```

Response: HTTP 200.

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
```

Response: HTTP 200.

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
```

Response: HTTP 200.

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
Content-Type: application/json

{
  "title": "Changed elsewhere"
}
```

Response: HTTP 409.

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

Response: HTTP 400.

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
```

Response: HTTP 204.

Only after UI confirmation; no response body.

## 14. Stale cursor

```http
GET /api/v1/activities/?timezone=America%2FBogota&cursor=expired-example-cursor
```

Response: HTTP 409.

```json
{
  "code": "CURSOR_STALE",
  "message": "Refresh the task list to continue."
}
```
