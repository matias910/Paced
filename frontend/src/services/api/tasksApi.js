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

export async function createTask({
  title,
  description,
  categoryId,
  priority,
  effort,
  idempotencyKey,
  timezone,
  signal,
}) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  const body = {
    title,
    schedule: { kind: "unscheduled" },
    reminder: { mode: "off" },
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

export async function getTask({ taskId, timezone, signal }) {
  const tz = encodeURIComponent(timezone || getBrowserTimezone());
  return apiRequest(`/tasks/${taskId}/?timezone=${tz}`, {
    method: "GET",
    signal,
  });
}
