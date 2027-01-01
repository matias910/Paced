/**
 * Pure local-date navigation and overlap-lane layout utilities for R09 Day/Week Timeline.
 */

export function parseIsoDateParts(isoDate) {
  const [y, m, d] = isoDate.split("-").map((n) => Number.parseInt(n, 10));
  return { year: y, month: m, day: d };
}

export function formatIsoDateParts(year, month, day) {
  const y = String(year).padStart(4, "0");
  const m = String(month).padStart(2, "0");
  const d = String(day).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function getTodayLocalIso(timeZone, now = new Date()) {
  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(now);
    const map = {};
    for (const p of parts) {
      map[p.type] = p.value;
    }
    if (map.year && map.month && map.day) {
      return `${map.year}-${map.month}-${map.day}`;
    }
  } catch {
    // Fallback to UTC
  }
  return now.toISOString().slice(0, 10);
}

export function addDaysIso(isoDate, deltaDays) {
  const { year, month, day } = parseIsoDateParts(isoDate);
  const dt = new Date(Date.UTC(year, month - 1, day + deltaDays));
  return formatIsoDateParts(
    dt.getUTCFullYear(),
    dt.getUTCMonth() + 1,
    dt.getUTCDate(),
  );
}

/**
 * Returns ISO weekday 0=Mon .. 6=Sun for a YYYY-MM-DD calendar date.
 */
export function getIsoWeekdayIndex(isoDate) {
  const { year, month, day } = parseIsoDateParts(isoDate);
  const jsDay = new Date(Date.UTC(year, month - 1, day)).getUTCDay(); // 0=Sun..6=Sat
  return (jsDay + 6) % 7;
}

/**
 * Returns the Monday (YYYY-MM-DD) of the ISO week containing `isoDate`.
 */
export function getMondayOfWeekIso(isoDate) {
  return addDaysIso(isoDate, -getIsoWeekdayIndex(isoDate));
}

/**
 * Returns 7 ISO dates [Mon..Sun] starting at `mondayIso`.
 */
export function getWeekDatesIso(mondayIso) {
  return Array.from({ length: 7 }, (_, i) => addDaysIso(mondayIso, i));
}

/**
 * Returns the UTC epoch ms for local midnight (00:00) of `isoDate` in `timeZone`.
 * Handles DST transitions accurately by converging with Intl.DateTimeFormat.
 */
export function localMidnightUtcMs(isoDate, timeZone) {
  const { year, month, day } = parseIsoDateParts(isoDate);
  const targetWallMs = Date.UTC(year, month - 1, day, 0, 0, 0);
  let guess = targetWallMs;
  for (let i = 0; i < 3; i += 1) {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hourCycle: "h23",
    }).formatToParts(new Date(guess));
    const map = {};
    for (const p of parts) map[p.type] = p.value;
    const h = Number.parseInt(map.hour, 10) % 24;
    const wallMs = Date.UTC(
      Number.parseInt(map.year, 10),
      Number.parseInt(map.month, 10) - 1,
      Number.parseInt(map.day, 10),
      h,
      Number.parseInt(map.minute, 10),
      Number.parseInt(map.second, 10),
    );
    const diff = targetWallMs - wallMs;
    if (diff === 0) break;
    guess += diff;
  }
  return guess;
}

export function formatShortDayHeader(isoDate) {
  const { year, month, day } = parseIsoDateParts(isoDate);
  const dt = new Date(Date.UTC(year, month - 1, day, 12, 0, 0));
  const weekday = new Intl.DateTimeFormat("en-US", {
    weekday: "short",
    timeZone: "UTC",
  }).format(dt);
  return { weekday, dayNumber: String(day) };
}

export function formatMonthYearTitle(isoDate) {
  const { year, month, day } = parseIsoDateParts(isoDate);
  const dt = new Date(Date.UTC(year, month - 1, day, 12, 0, 0));
  return new Intl.DateTimeFormat("en-US", {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  }).format(dt);
}

/**
 * Formats e.g. "Thursday, December 31" matching Figma Day Timeline (41:2).
 */
export function formatLongDayHeading(isoDate) {
  const { year, month, day } = parseIsoDateParts(isoDate);
  const dt = new Date(Date.UTC(year, month - 1, day, 12, 0, 0));
  return new Intl.DateTimeFormat("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
    timeZone: "UTC",
  }).format(dt);
}

/**
 * Formats e.g. "December 7 – 13" or "Dec 28 – Jan 3" matching Figma Week View (65:3858).
 */
export function formatWeekRangeHeading(mondayIso) {
  const sundayIso = addDaysIso(mondayIso, 6);
  const s = parseIsoDateParts(mondayIso);
  const e = parseIsoDateParts(sundayIso);
  const sDt = new Date(Date.UTC(s.year, s.month - 1, s.day, 12, 0, 0));
  const eDt = new Date(Date.UTC(e.year, e.month - 1, e.day, 12, 0, 0));
  if (s.month === e.month && s.year === e.year) {
    const monthName = new Intl.DateTimeFormat("en-US", {
      month: "long",
      timeZone: "UTC",
    }).format(sDt);
    return `${monthName} ${s.day} – ${e.day}`;
  }
  const sLabel = new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  }).format(sDt);
  const eLabel = new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  }).format(eDt);
  return `${sLabel} – ${eLabel}`;
}

/**
 * Formats gap duration between consecutive tasks, e.g. "4 hours free", "30 minutes free".
 */
export function formatFreeGapLabel(gapMs) {
  const totalMins = Math.round(gapMs / 60000);
  if (totalMins <= 0) return "";
  const hours = Math.floor(totalMins / 60);
  const mins = totalMins % 60;
  if (hours === 0) {
    return `${mins} ${mins === 1 ? "minute" : "minutes"} free`;
  }
  if (mins === 0) {
    return `${hours} ${hours === 1 ? "hour" : "hours"} free`;
  }
  return `${hours}h ${mins}m free`;
}

/**
 * Computes clamped [0..1] elapsed time progress for an ongoing timed task.
 * Returns null if the task is not currently ongoing.
 */
export function computeElapsedProgress(startIso, dueIso, nowMs = Date.now()) {
  const startMs = Date.parse(startIso);
  const dueMs = Date.parse(dueIso);
  if (!Number.isFinite(startMs) || !Number.isFinite(dueMs) || dueMs <= startMs) {
    return null;
  }
  if (nowMs < startMs || nowMs >= dueMs) {
    return null;
  }
  return Math.max(0, Math.min(1, (nowMs - startMs) / (dueMs - startMs)));
}

export function formatLocalTimeRange(startIso, dueIso, timeZone) {
  try {
    const fmt = new Intl.DateTimeFormat("en-US", {
      timeZone,
      hour: "numeric",
      minute: "2-digit",
    });
    const startMs = Date.parse(startIso);
    const dueMs = Date.parse(dueIso);
    const startLabel = fmt.format(new Date(startMs));
    const dueLabel = fmt.format(new Date(dueMs));
    const mins = Math.max(1, Math.round((dueMs - startMs) / 60000));
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    const dur = h === 0 ? `${m} min` : m === 0 ? `${h} hr` : `${h}h ${m}m`;
    return {
      startLabel,
      rangeLabel: `${startLabel} – ${dueLabel} (${dur})`,
    };
  } catch {
    return { startLabel: startIso, rangeLabel: `${startIso} – ${dueIso}` };
  }
}

/**
 * Partitions activities for a single local day `dayIso` into:
 * - `allDay`: floating all-day items matching `dayIso`
 * - `timedClusters`: array of overlap clusters, each containing positioned items
 *   with `{ activity, laneIndex, laneCount, startsBeforeDay, endsAfterDay, clippedStartMs, clippedEndMs }`
 *
 * Uses half-open overlap `[dayStartMs, dayEndMs)` so cross-midnight events appear
 * cleanly on both days they span without duplication or dropping.
 */
export function buildDayTimelineBuckets(activities, dayIso, timeZone) {
  const dayStartMs = localMidnightUtcMs(dayIso, timeZone);
  const nextDayIso = addDaysIso(dayIso, 1);
  const dayEndMs = localMidnightUtcMs(nextDayIso, timeZone);

  const allDay = [];
  const timedRaw = [];

  for (const act of activities) {
    const sched = act?.schedule;
    if (!sched) continue;
    if (sched.kind === "all_day" && sched.date === dayIso) {
      allDay.push(act);
    } else if (sched.kind === "timed" && sched.start_at && sched.due_at) {
      const startMs = Date.parse(sched.start_at);
      const endMs = Date.parse(sched.due_at);
      if (startMs < dayEndMs && endMs > dayStartMs) {
        timedRaw.push({
          activity: act,
          startMs,
          endMs,
          clippedStartMs: Math.max(startMs, dayStartMs),
          clippedEndMs: Math.min(endMs, dayEndMs),
          startsBeforeDay: startMs < dayStartMs,
          endsAfterDay: endMs > dayEndMs,
        });
      }
    }
  }

  timedRaw.sort((a, b) => {
    if (a.clippedStartMs !== b.clippedStartMs) {
      return a.clippedStartMs - b.clippedStartMs;
    }
    if (a.clippedEndMs !== b.clippedEndMs) {
      return b.clippedEndMs - a.clippedEndMs;
    }
    return String(a.activity.id).localeCompare(String(b.activity.id));
  });

  // Group into connected overlap clusters and assign greedy non-overlapping lanes
  const clusters = [];
  let currentCluster = [];
  let clusterMaxEnd = -Infinity;

  for (const item of timedRaw) {
    if (currentCluster.length === 0) {
      currentCluster.push(item);
      clusterMaxEnd = item.clippedEndMs;
    } else if (item.clippedStartMs < clusterMaxEnd) {
      currentCluster.push(item);
      clusterMaxEnd = Math.max(clusterMaxEnd, item.clippedEndMs);
    } else {
      clusters.push(currentCluster);
      currentCluster = [item];
      clusterMaxEnd = item.clippedEndMs;
    }
  }
  if (currentCluster.length > 0) {
    clusters.push(currentCluster);
  }

  const timedClusters = clusters.map((cluster) => {
    const laneEnds = [];
    const placed = cluster.map((item) => {
      let laneIndex = laneEnds.findIndex((end) => end <= item.clippedStartMs);
      if (laneIndex === -1) {
        laneIndex = laneEnds.length;
        laneEnds.push(item.clippedEndMs);
      } else {
        laneEnds[laneIndex] = item.clippedEndMs;
      }
      return { ...item, laneIndex };
    });
    const laneCount = Math.max(1, laneEnds.length);
    const endMs = Math.max(...cluster.map((i) => i.clippedEndMs));
    return {
      startMs: cluster[0].clippedStartMs,
      endMs,
      laneCount,
      items: placed.map((p) => ({ ...p, laneCount })),
    };
  });

  return { allDay, timedClusters };
}
