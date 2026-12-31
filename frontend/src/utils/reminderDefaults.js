/**
 * User/device default reminder preferences for new tasks in Paced.
 *
 * Per approved V1 requirements:
 * - Timed tasks default to 30 minutes before start when enabled.
 * - All-day tasks default to Off (suggested 09:00 when enabled).
 * - Stored in device localStorage (scoped per account ID when signed in)
 *   so Settings changes immediately apply to newly created tasks.
 */

export const TIMED_REMINDER_PRESETS = [
  { value: "0", label: "At start time" },
  { value: "5", label: "5 minutes before" },
  { value: "15", label: "15 minutes before" },
  { value: "30", label: "30 minutes before" },
  { value: "60", label: "1 hour before" },
  { value: "1440", label: "1 day before" },
];

export const DEFAULT_TIMED_OFFSET = "30";
export const SUGGESTED_ALL_DAY_TIME = "09:00";

const VALID_TIMED_VALUES = new Set([
  "off",
  ...TIMED_REMINDER_PRESETS.map((p) => p.value),
]);

const HHMM_RE = /^([01]\d|2[0-3]):([0-5]\d)$/;

function storageKey(accountId) {
  return accountId
    ? `paced.reminderDefaults.${accountId}`
    : "paced.reminderDefaults";
}

export function getDefaultReminderPrefs() {
  return {
    timedDefault: DEFAULT_TIMED_OFFSET,
    allDayDefault: "off",
  };
}

export function loadReminderDefaults(accountId) {
  const fallback = getDefaultReminderPrefs();
  if (typeof window === "undefined" || !window.localStorage) {
    return fallback;
  }
  try {
    const raw = window.localStorage.getItem(storageKey(accountId));
    if (!raw) return fallback;
    const parsed = JSON.parse(raw);
    const timedDefault = VALID_TIMED_VALUES.has(String(parsed?.timedDefault))
      ? String(parsed.timedDefault)
      : fallback.timedDefault;
    const rawAllDay = String(parsed?.allDayDefault ?? "off");
    const allDayDefault =
      rawAllDay === "off" || HHMM_RE.test(rawAllDay)
        ? rawAllDay
        : fallback.allDayDefault;
    return { timedDefault, allDayDefault };
  } catch {
    return fallback;
  }
}

export function saveReminderDefaults(accountId, prefs) {
  const normalized = {
    timedDefault: VALID_TIMED_VALUES.has(String(prefs?.timedDefault))
      ? String(prefs.timedDefault)
      : DEFAULT_TIMED_OFFSET,
    allDayDefault:
      prefs?.allDayDefault === "off" || HHMM_RE.test(String(prefs?.allDayDefault))
        ? String(prefs.allDayDefault)
        : "off",
  };
  if (typeof window !== "undefined" && window.localStorage) {
    try {
      window.localStorage.setItem(
        storageKey(accountId),
        JSON.stringify(normalized),
      );
    } catch {
      // Ignore quota/private-mode storage errors
    }
  }
  return normalized;
}

export function draftReminderFromDefaults(scheduleKind, defaults) {
  if (scheduleKind === "timed") {
    if (!defaults || defaults.timedDefault === "off") {
      return {
        reminderMode: "off",
        reminderOffset: DEFAULT_TIMED_OFFSET,
        reminderLocalTime: SUGGESTED_ALL_DAY_TIME,
      };
    }
    return {
      reminderMode: "custom",
      reminderOffset: defaults.timedDefault,
      reminderLocalTime: SUGGESTED_ALL_DAY_TIME,
    };
  }
  if (scheduleKind === "all_day") {
    if (!defaults || defaults.allDayDefault === "off") {
      return {
        reminderMode: "off",
        reminderOffset: DEFAULT_TIMED_OFFSET,
        reminderLocalTime: SUGGESTED_ALL_DAY_TIME,
      };
    }
    return {
      reminderMode: "custom",
      reminderOffset: DEFAULT_TIMED_OFFSET,
      reminderLocalTime: defaults.allDayDefault,
    };
  }
  return {
    reminderMode: "off",
    reminderOffset: DEFAULT_TIMED_OFFSET,
    reminderLocalTime: SUGGESTED_ALL_DAY_TIME,
  };
}
