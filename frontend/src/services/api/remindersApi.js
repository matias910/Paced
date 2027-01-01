import { apiRequest } from "./client.js";
import { getBrowserTimezone } from "./tasksApi.js";

/**
 * Fetch bounded upcoming reminder triggers from the authoritative backend.
 * Read-only: does not create observations or claims.
 */
export async function fetchUpcomingReminders({
  timezone,
  limit = 100,
  signal,
} = {}) {
  const params = new URLSearchParams();
  params.set("timezone", timezone || getBrowserTimezone());
  if (limit !== undefined && limit !== null) {
    params.set("limit", String(limit));
  }
  return apiRequest(`/reminder-delivery/upcoming/?${params.toString()}`, {
    method: "GET",
    signal,
  });
}

/**
 * Record initial pre-trigger observations or renew contiguous evidence.
 * Server enforces first observation strictly before trigger_at and max 30s gap.
 */
export async function observeReminders({
  observerId,
  timezone,
  items,
  signal,
}) {
  return apiRequest("/reminder-delivery/observe/", {
    method: "POST",
    body: {
      observer_id: observerId,
      timezone: timezone || getBrowserTimezone(),
      items,
    },
    signal,
  });
}

/**
 * Atomically claim a single account-wide delivery admission (FR04).
 *
 * CRITICAL: Never automatically retry or replay this mutation on network
 * error, timeout, or unknown outcome — a committed claim cannot be re-granted.
 */
export async function claimReminderDelivery({
  observerId,
  observationRef,
  triggerRef,
  timezone,
  channel,
  signal,
}) {
  return apiRequest("/reminder-delivery/claim/", {
    method: "POST",
    body: {
      observer_id: observerId,
      observation_ref: observationRef,
      trigger_ref: triggerRef,
      timezone: timezone || getBrowserTimezone(),
      channel,
    },
    signal,
  });
}
