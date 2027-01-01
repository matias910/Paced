/**
 * Centralized timezone & DST-aware date utilities for Paced frontend.
 *
 * Keeps wire representations cleanly separated from editor wall times:
 * - Timed wire values: canonical UTC ISO-8601 ending in `Z`.
 * - All-day wire values: floating calendar date `YYYY-MM-DD` (never converted to UTC).
 */

const PARTS_FORMATTERS = new Map();

function getPartsFormatter(timeZone) {
  let fmt = PARTS_FORMATTERS.get(timeZone);
  if (!fmt) {
    fmt = new Intl.DateTimeFormat("en-CA", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hourCycle: "h23",
    });
    PARTS_FORMATTERS.set(timeZone, fmt);
  }
  return fmt;
}

function extractWallParts(epochMs, timeZone) {
  const parts = getPartsFormatter(timeZone).formatToParts(new Date(epochMs));
  const map = {};
  for (const p of parts) {
    if (p.type !== "literal") {
      map[p.type] = Number.parseInt(p.value, 10);
    }
  }
  // Normalize rare "24" hour edge case
  const hour = map.hour === 24 ? 0 : map.hour;
  return {
    year: map.year,
    month: map.month,
    day: map.day,
    hour,
    minute: map.minute,
    second: map.second,
  };
}

function pad2(num) {
  return String(num).padStart(2, "0");
}

/**
 * Convert a UTC ISO string into `{ date: "YYYY-MM-DD", time: "HH:MM" }`
 * in the caller's explicit IANA display timezone.
 */
export function utcIsoToLocalParts(utcIso, timeZone) {
  const epochMs = Date.parse(utcIso);
  if (!Number.isFinite(epochMs)) {
    return { date: "", time: "" };
  }
  const p = extractWallParts(epochMs, timeZone);
  return {
    date: `${p.year}-${pad2(p.month)}-${pad2(p.day)}`,
    time: `${pad2(p.hour)}:${pad2(p.minute)}`,
  };
}

/**
 * Resolve an explicit local wall time `(dateStr: "YYYY-MM-DD", timeStr: "HH:MM")`
 * in an IANA `timeZone` to a canonical UTC ISO string ending in `Z`.
 *
 * Explicitly detects nonexistent DST spring-forward gap wall times (e.g.,
 * `2026-03-08 02:30` in `America/New_York`) and returns `{ ok: false, reason: "dst_gap" }`
 * rather than silently normalizing to another hour.
 */
export function localWallTimeToUtcIso(dateStr, timeStr, timeZone) {
  const dateMatch = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateStr || "");
  const timeMatch = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(timeStr || "");
  if (!dateMatch || !timeMatch) {
    return { ok: false, reason: "invalid_format" };
  }

  const year = Number(dateMatch[1]);
  const month = Number(dateMatch[2]);
  const day = Number(dateMatch[3]);
  const hour = Number(timeMatch[1]);
  const minute = Number(timeMatch[2]);

  // Verify real calendar date (rejects e.g. 2026-02-30)
  const checkUtc = new Date(Date.UTC(year, month - 1, day, hour, minute, 0, 0));
  if (
    checkUtc.getUTCFullYear() !== year ||
    checkUtc.getUTCMonth() !== month - 1 ||
    checkUtc.getUTCDate() !== day
  ) {
    return { ok: false, reason: "invalid_date" };
  }

  const targetWallAsUtcMs = checkUtc.getTime();

  // Fixed-point iteration using actual Intl timezone offset at candidate instant.
  let candidateMs = targetWallAsUtcMs;
  for (let i = 0; i < 4; i += 1) {
    const wall = extractWallParts(candidateMs, timeZone);
    const wallAsUtcMs = Date.UTC(
      wall.year,
      wall.month - 1,
      wall.day,
      wall.hour,
      wall.minute,
      wall.second,
      0,
    );
    const diffMs = targetWallAsUtcMs - wallAsUtcMs;
    if (diffMs === 0) {
      break;
    }
    candidateMs += diffMs;
  }

  // Round-trip verification: if the wall clock doesn't match, it fell in a DST gap!
  const verified = extractWallParts(candidateMs, timeZone);
  if (
    verified.year !== year ||
    verified.month !== month ||
    verified.day !== day ||
    verified.hour !== hour ||
    verified.minute !== minute
  ) {
    return { ok: false, reason: "dst_gap" };
  }

  return { ok: true, utcIso: new Date(candidateMs).toISOString() };
}

function formatShortMonthDayFromIso(isoDate) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDate || "");
  if (!m) return isoDate || "";
  const dt = new Date(
    Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), 12, 0, 0),
  );
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  }).format(dt);
}

function format12HourTime(epochMs, timeZone) {
  const fmt = new Intl.DateTimeFormat("en-US", {
    timeZone,
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  });
  return fmt.format(new Date(epochMs));
}

export function formatTaskSchedule(schedule, timeZone) {
  if (!schedule || schedule.kind === "unscheduled") {
    return "No date · Inbox";
  }
  if (schedule.kind === "all_day") {
    return `${formatShortMonthDayFromIso(schedule.date)} · All day`;
  }
  if (schedule.kind === "timed") {
    const start = utcIsoToLocalParts(schedule.start_at, timeZone);
    const due = utcIsoToLocalParts(schedule.due_at, timeZone);
    const startMs = Date.parse(schedule.start_at);
    const dueMs = Date.parse(schedule.due_at);
    if (!Number.isFinite(startMs) || !Number.isFinite(dueMs)) {
      return "No date · Inbox";
    }
    const start12 = format12HourTime(startMs, timeZone);
    const due12 = format12HourTime(dueMs, timeZone);
    if (start.date === due.date) {
      const dateLabel = formatShortMonthDayFromIso(start.date);
      // Match Figma: "Dec 8 · 7:00–7:45 AM" when same AM/PM, else "Dec 8 · 11:30 AM–12:30 PM"
      const sParts = start12.split(/\s+/);
      const dParts = due12.split(/\s+/);
      if (sParts.length === 2 && dParts.length === 2 && sParts[1] === dParts[1]) {
        return `${dateLabel} · ${sParts[0]}–${due12}`;
      }
      return `${dateLabel} · ${start12}–${due12}`;
    }
    return `${formatShortMonthDayFromIso(start.date)}, ${start12} – ${formatShortMonthDayFromIso(due.date)}, ${due12}`;
  }
  return "No date · Inbox";
}

export function formatReminderSummary(reminder) {
  if (!reminder || reminder.mode === "off") {
    return "Off";
  }
  const timing = reminder.effective_timing;
  if (!timing) {
    return reminder.mode === "inherit" ? "Inherit (Off)" : "Off";
  }
  let timingLabel = "Off";
  if (timing.kind === "timed") {
    if (timing.offset_minutes === 0) {
      timingLabel = "At start time";
    } else if (timing.offset_minutes === 60) {
      timingLabel = "1 hour before";
    } else if (timing.offset_minutes === 1440) {
      timingLabel = "1 day before";
    } else {
      timingLabel = `${timing.offset_minutes} minutes before`;
    }
  } else if (timing.kind === "all_day") {
    timingLabel = `On the day at ${timing.local_time}`;
  }
  return reminder.mode === "inherit" ? `Inherit (${timingLabel})` : timingLabel;
}
