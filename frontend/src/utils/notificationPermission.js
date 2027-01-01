/**
 * Browser desktop notification permission helpers (Phase 06.5 M05).
 *
 * Invariants:
 * - Maps browser state strictly to: "unsupported" | "default" | "granted" | "denied".
 * - Never prompts on page load, login, registration, or editor open.
 *   `requestDesktopNotificationPermission()` may only be called from an explicit user action.
 * - Never persists permission in localStorage or syncs it to the backend.
 * - Desktop API failures never imply delivery and never trigger claim replay.
 */

export const NOTIFICATION_PERMISSION_STATE = Object.freeze({
  UNSUPPORTED: "unsupported",
  DEFAULT: "default",
  GRANTED: "granted",
  DENIED: "denied",
});

export function isDesktopNotificationSupported(
  win = typeof window !== "undefined" ? window : null,
) {
  return Boolean(win && typeof win.Notification === "function");
}

export function getDesktopNotificationPermission(
  win = typeof window !== "undefined" ? window : null,
) {
  if (!isDesktopNotificationSupported(win)) {
    return NOTIFICATION_PERMISSION_STATE.UNSUPPORTED;
  }
  const raw = win.Notification.permission;
  if (raw === "granted") return NOTIFICATION_PERMISSION_STATE.GRANTED;
  if (raw === "denied") return NOTIFICATION_PERMISSION_STATE.DENIED;
  return NOTIFICATION_PERMISSION_STATE.DEFAULT;
}

export function canDisplayDesktopNotification(
  win = typeof window !== "undefined" ? window : null,
) {
  return (
    getDesktopNotificationPermission(win) ===
    NOTIFICATION_PERMISSION_STATE.GRANTED
  );
}

export async function requestDesktopNotificationPermission(
  win = typeof window !== "undefined" ? window : null,
) {
  if (!isDesktopNotificationSupported(win)) {
    return NOTIFICATION_PERMISSION_STATE.UNSUPPORTED;
  }
  try {
    const result = await win.Notification.requestPermission();
    if (result === "granted") return NOTIFICATION_PERMISSION_STATE.GRANTED;
    if (result === "denied") return NOTIFICATION_PERMISSION_STATE.DENIED;
    return NOTIFICATION_PERMISSION_STATE.DEFAULT;
  } catch {
    return getDesktopNotificationPermission(win);
  }
}

export function showDesktopNotification(
  { title, body, tag },
  win = typeof window !== "undefined" ? window : null,
) {
  if (!canDisplayDesktopNotification(win)) {
    return { ok: false, reason: "not_granted" };
  }
  try {
    const notification = new win.Notification(title || "Paced Reminder", {
      body: body || "",
      tag: tag || undefined,
    });
    return { ok: true, notification };
  } catch {
    // OS/browser notification failure is missed, never replayed or claimed as delivered.
    return { ok: false, reason: "api_error" };
  }
}

export function formatReminderTimingSummary(timing) {
  if (!timing || typeof timing !== "object") {
    return "Scheduled reminder";
  }
  if (timing.kind === "timed") {
    const offset = Number(timing.offset_minutes);
    if (offset === 0) return "Starting now";
    if (offset === 1440) return "Starts in 1 day";
    if (offset === 60) return "Starts in 1 hour";
    if (Number.isFinite(offset) && offset > 0) {
      return `Starts in ${offset} minutes`;
    }
    return "Upcoming task";
  }
  if (timing.kind === "all_day") {
    return timing.local_time
      ? `All-day reminder (${timing.local_time})`
      : "All-day reminder";
  }
  return "Scheduled reminder";
}
