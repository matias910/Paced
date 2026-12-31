import { apiRequest } from "./client.js";

export function getBrowserTimezone() {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (typeof tz === "string" && tz.trim()) {
      return tz.trim();
    }
  } catch {
    // Fallback to UTC in restricted environments.
  }
  return "UTC";
}

export async function listInboxTasks({ timezone, signal } = {}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const data = await apiRequest(`/inbox/?timezone=${tz}`, {
    method: "GET",
    signal,
  });
  return Array.isArray(data?.results) ? data.results : [];
}

export async function fetchActivitiesPage({
  timezone,
  search,
  category,
  priority,
  effort,
  status,
  startDate,
  endDate,
  sort,
  direction,
  cursor,
  pageSize,
  signal,
} = {}) {
  const params = new URLSearchParams();
  params.set("timezone", timezone || getBrowserTimezone());
  if (search && search.trim()) params.set("search", search.trim());
  if (category && category !== "all") params.set("category", category);
  if (priority && priority !== "all") params.set("priority", priority);
  if (effort && effort !== "all") params.set("effort", effort);
  if (status && status !== "all") params.set("status", status);
  if (startDate && endDate) {
    params.set("start_date", startDate);
    params.set("end_date", endDate);
  }
  if (sort) params.set("sort", sort);
  if (direction) params.set("direction", direction);
  if (cursor) params.set("cursor", cursor);
  if (pageSize) params.set("page_size", String(pageSize));

  return apiRequest(`/activities/?${params.toString()}`, {
    method: "GET",
    signal,
  });
}

export async function listActivities({ timezone, signal } = {}) {
  const data = await fetchActivitiesPage({ timezone, signal });
  const rows = Array.isArray(data?.results) ? data.results : [];
  return rows.map((entry) =>
    entry && typeof entry === "object" && entry.activity
      ? entry.activity
      : entry,
  );
}

export async function getTimeline({
  startDate,
  endDate,
  timezone,
  signal,
} = {}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const s = encodeURIComponent(startDate || "");
  const e = encodeURIComponent(endDate || "");
  return apiRequest(`/timeline/?timezone=${tz}&start_date=${s}&end_date=${e}`, {
    method: "GET",
    signal,
  });
}

export async function getOverdue({ timezone, signal } = {}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  return apiRequest(`/overdue/?timezone=${tz}`, {
    method: "GET",
    signal,
  });
}

export async function getOverview({ timezone, signal } = {}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  return apiRequest(`/overview/?timezone=${tz}`, {
    method: "GET",
    signal,
  });
}

export async function createTask({
  title,
  description,
  categoryId,
  priority,
  effort,
  schedule = { kind: "unscheduled" },
  reminder = { mode: "off" },
  idempotencyKey,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const body = {
    title,
    schedule,
    reminder,
  };
  if (description !== undefined && description !== "") {
    body.description = description;
  }
  if (categoryId) {
    body.category_id = categoryId;
  }
  if (priority) {
    body.priority = priority;
  }
  if (effort) {
    body.effort = effort;
  }

  return apiRequest(`/tasks/?timezone=${tz}`, {
    method: "POST",
    headers: {
      "Idempotency-Key": idempotencyKey,
    },
    body,
    signal,
  });
}

export async function editTask({
  taskId,
  expectedVersion,
  patch,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  return apiRequest(`/tasks/${taskId}/?timezone=${tz}`, {
    method: "PATCH",
    headers: {
      "X-Expected-Version": String(expectedVersion),
    },
    body: patch,
    signal,
  });
}

export async function getTask({ taskId, timezone, signal }) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  return apiRequest(`/tasks/${taskId}/?timezone=${tz}`, {
    method: "GET",
    signal,
  });
}

export async function deleteTask({
  taskId,
  expectedVersion,
  idempotencyKey,
  signal,
}) {
  return apiRequest(`/tasks/${taskId}/`, {
    method: "DELETE",
    headers: {
      "X-Expected-Version": String(expectedVersion),
      "Idempotency-Key": idempotencyKey,
    },
    signal,
  });
}

export async function completeTask({
  taskId,
  expectedVersion,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  return apiRequest(`/tasks/${taskId}/complete/?timezone=${tz}`, {
    method: "POST",
    headers: {
      "X-Expected-Version": String(expectedVersion),
    },
    signal,
  });
}

export async function reopenTask({
  taskId,
  expectedVersion,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  return apiRequest(`/tasks/${taskId}/reopen/?timezone=${tz}`, {
    method: "POST",
    headers: {
      "X-Expected-Version": String(expectedVersion),
    },
    signal,
  });
}

export async function getDuplicateTaskDraft({ taskId, timezone, signal }) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  return apiRequest(`/tasks/${taskId}/duplicate-draft/?timezone=${tz}`, {
    method: "GET",
    signal,
  });
}

export async function previewSeries({ pattern, rule, signal }) {
  return apiRequest("/series/preview/", {
    method: "POST",
    body: { pattern, rule },
    signal,
  });
}

export async function createSeries({
  title,
  description,
  categoryId,
  priority,
  effort,
  pattern,
  rule,
  reminder = { mode: "off" },
  idempotencyKey,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const body = {
    title,
    pattern,
    rule,
    reminder,
  };
  if (description !== undefined && description !== "") {
    body.description = description;
  }
  if (categoryId) {
    body.category_id = categoryId;
  }
  if (priority) {
    body.priority = priority;
  }
  if (effort) {
    body.effort = effort;
  }

  return apiRequest(`/series/?timezone=${tz}`, {
    method: "POST",
    headers: {
      "Idempotency-Key": idempotencyKey,
    },
    body,
    signal,
  });
}

export async function getSeries({ seriesId, signal }) {
  return apiRequest(`/series/${seriesId}/`, {
    method: "GET",
    signal,
  });
}

export async function convertTaskToSeries({
  taskId,
  expectedVersion,
  pattern,
  rule,
  changes,
  idempotencyKey,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const body = { pattern, rule };
  if (changes && Object.keys(changes).length > 0) {
    body.changes = changes;
  }

  return apiRequest(`/tasks/${taskId}/convert-to-series/?timezone=${tz}`, {
    method: "POST",
    headers: {
      "X-Expected-Version": String(expectedVersion),
      "Idempotency-Key": idempotencyKey,
    },
    body,
    signal,
  });
}

export async function getOccurrence({
  occurrenceId,
  occurrenceRef,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const ref = encodeURIComponent(occurrenceRef || "");
  return apiRequest(
    `/occurrences/${occurrenceId}/?timezone=${tz}&occurrence_ref=${ref}`,
    {
      method: "GET",
      signal,
    },
  );
}

export async function completeOccurrence({
  occurrenceId,
  occurrenceRef,
  expectedVersion,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const ref = encodeURIComponent(occurrenceRef || "");
  return apiRequest(
    `/occurrences/${occurrenceId}/complete/?timezone=${tz}&occurrence_ref=${ref}`,
    {
      method: "POST",
      headers: {
        "X-Expected-Version": String(expectedVersion),
      },
      signal,
    },
  );
}

export async function reopenOccurrence({
  occurrenceId,
  occurrenceRef,
  expectedVersion,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const ref = encodeURIComponent(occurrenceRef || "");
  return apiRequest(
    `/occurrences/${occurrenceId}/reopen/?timezone=${tz}&occurrence_ref=${ref}`,
    {
      method: "POST",
      headers: {
        "X-Expected-Version": String(expectedVersion),
      },
      signal,
    },
  );
}

export async function getDuplicateOccurrenceDraft({
  occurrenceId,
  occurrenceRef,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const ref = encodeURIComponent(occurrenceRef || "");
  return apiRequest(
    `/occurrences/${occurrenceId}/duplicate-draft/?timezone=${tz}&occurrence_ref=${ref}`,
    {
      method: "GET",
      signal,
    },
  );
}

export async function getOccurrenceEditOptions({
  occurrenceId,
  occurrenceRef,
  expectedVersion,
  changes,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const ref = encodeURIComponent(occurrenceRef || "");
  return apiRequest(
    `/occurrences/${occurrenceId}/edit-options/?timezone=${tz}&occurrence_ref=${ref}`,
    {
      method: "POST",
      headers: {
        "X-Expected-Version": String(expectedVersion),
      },
      body: { changes },
      signal,
    },
  );
}

export async function planOccurrenceMutation({
  occurrenceId,
  occurrenceRef,
  expectedVersion,
  requestBody,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const ref = encodeURIComponent(occurrenceRef || "");
  return apiRequest(
    `/occurrences/${occurrenceId}/plan/?timezone=${tz}&occurrence_ref=${ref}`,
    {
      method: "POST",
      headers: {
        "X-Expected-Version": String(expectedVersion),
      },
      body: requestBody,
      signal,
    },
  );
}

export async function commitOccurrenceEdit({
  occurrenceId,
  occurrenceRef,
  expectedVersion,
  confirmationToken,
  idempotencyKey,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const ref = encodeURIComponent(occurrenceRef || "");
  return apiRequest(
    `/occurrences/${occurrenceId}/edit/?timezone=${tz}&occurrence_ref=${ref}`,
    {
      method: "POST",
      headers: {
        "X-Expected-Version": String(expectedVersion),
        "Idempotency-Key": idempotencyKey,
      },
      body: {
        confirmation_token: confirmationToken,
        confirmed: true,
      },
      signal,
    },
  );
}

export async function commitOccurrenceDelete({
  occurrenceId,
  occurrenceRef,
  expectedVersion,
  confirmationToken,
  idempotencyKey,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const ref = encodeURIComponent(occurrenceRef || "");
  return apiRequest(
    `/occurrences/${occurrenceId}/delete/?timezone=${tz}&occurrence_ref=${ref}`,
    {
      method: "POST",
      headers: {
        "X-Expected-Version": String(expectedVersion),
        "Idempotency-Key": idempotencyKey,
      },
      body: {
        confirmation_token: confirmationToken,
        confirmed: true,
      },
      signal,
    },
  );
}

export async function commitStopRepeating({
  occurrenceId,
  occurrenceRef,
  expectedVersion,
  confirmationToken,
  idempotencyKey,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const ref = encodeURIComponent(occurrenceRef || "");
  return apiRequest(
    `/occurrences/${occurrenceId}/stop-repeating/?timezone=${tz}&occurrence_ref=${ref}`,
    {
      method: "POST",
      headers: {
        "X-Expected-Version": String(expectedVersion),
        "Idempotency-Key": idempotencyKey,
      },
      body: {
        confirmation_token: confirmationToken,
        confirmed: true,
      },
      signal,
    },
  );
}

export async function commitOccurrenceDetach({
  occurrenceId,
  occurrenceRef,
  expectedVersion,
  confirmationToken,
  idempotencyKey,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const ref = encodeURIComponent(occurrenceRef || "");
  return apiRequest(
    `/occurrences/${occurrenceId}/detach/?timezone=${tz}&occurrence_ref=${ref}`,
    {
      method: "POST",
      headers: {
        "X-Expected-Version": String(expectedVersion),
        "Idempotency-Key": idempotencyKey,
      },
      body: {
        confirmation_token: confirmationToken,
        confirmed: true,
      },
      signal,
    },
  );
}
