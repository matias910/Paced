import { describe, expect, it } from "vitest";
import {
  addDaysIso,
  buildDayTimelineBuckets,
  computeElapsedProgress,
  formatFreeGapLabel,
  formatLongDayHeading,
  formatWeekRangeHeading,
  getMondayOfWeekIso,
  getWeekDatesIso,
  localMidnightUtcMs,
} from "./timelineLayout.js";

describe("timelineLayout (R09)", () => {
  it("computes Monday-start ISO week dates across month boundaries", () => {
    // 2027-06-09 is Wednesday -> Monday is 2027-06-07
    expect(getMondayOfWeekIso("2027-06-09")).toBe("2027-06-07");
    expect(getWeekDatesIso("2027-06-07")).toEqual([
      "2027-06-07",
      "2027-06-08",
      "2027-06-09",
      "2027-06-10",
      "2027-06-11",
      "2027-06-12",
      "2027-06-13",
    ]);
    // Sunday 2027-06-13 -> Monday is still 2027-06-07
    expect(getMondayOfWeekIso("2027-06-13")).toBe("2027-06-07");
    expect(addDaysIso("2027-06-30", 1)).toBe("2027-07-01");
  });

  it("assigns overlap lanes for concurrent timed events and handles cross-midnight", () => {
    const activities = [
      {
        id: "all-day-1",
        title: "Holiday",
        schedule: { kind: "all_day", date: "2027-06-07" },
      },
      {
        id: "cross-midnight",
        title: "Late deploy",
        schedule: {
          kind: "timed",
          start_at: "2027-06-06T23:00:00Z",
          due_at: "2027-06-07T01:30:00Z",
        },
      },
      {
        id: "overlap-a",
        title: "Standup",
        schedule: {
          kind: "timed",
          start_at: "2027-06-07T09:00:00Z",
          due_at: "2027-06-07T10:00:00Z",
        },
      },
      {
        id: "overlap-b",
        title: "Design sync",
        schedule: {
          kind: "timed",
          start_at: "2027-06-07T09:30:00Z",
          due_at: "2027-06-07T10:30:00Z",
        },
      },
      {
        id: "boundary-end",
        title: "Ends at midnight",
        schedule: {
          kind: "timed",
          start_at: "2027-06-06T22:00:00Z",
          due_at: "2027-06-07T00:00:00Z",
        },
      },
    ];

    const buckets = buildDayTimelineBuckets(activities, "2027-06-07", "UTC");
    expect(buckets.allDay.map((a) => a.id)).toEqual(["all-day-1"]);
    expect(buckets.timedClusters).toHaveLength(2);

    // Cluster 0: cross-midnight event clipped at day start
    expect(buckets.timedClusters[0].laneCount).toBe(1);
    expect(buckets.timedClusters[0].items[0].activity.id).toBe(
      "cross-midnight",
    );
    expect(buckets.timedClusters[0].items[0].startsBeforeDay).toBe(true);
    expect(buckets.timedClusters[0].items[0].endsAfterDay).toBe(false);

    // Cluster 1: two overlapping events placed in 2 side-by-side lanes
    expect(buckets.timedClusters[1].laneCount).toBe(2);
    expect(buckets.timedClusters[1].items.map((i) => i.laneIndex)).toEqual([
      0, 1,
    ]);
  });

  it("computes DST-accurate local midnight across spring-forward in America/New_York", () => {
    // 2027-03-14 is US spring-forward day (23-hour day in America/New_York)
    const startMs = localMidnightUtcMs("2027-03-14", "America/New_York");
    const endMs = localMidnightUtcMs("2027-03-15", "America/New_York");
    expect((endMs - startMs) / (60 * 60 * 1000)).toBe(23);
  });

  it("formats long day headings, week ranges, free gaps, and ongoing elapsed progress", () => {
    expect(formatLongDayHeading("2026-12-31")).toBe("Thursday, December 31");
    expect(formatWeekRangeHeading("2026-12-07")).toBe("December 7 – 13");
    expect(formatWeekRangeHeading("2026-12-28")).toBe("Dec 28 – Jan 3");
    expect(formatFreeGapLabel(4 * 60 * 60 * 1000)).toBe("4 hours free");
    expect(formatFreeGapLabel(30 * 60 * 1000)).toBe("30 minutes free");
    expect(formatFreeGapLabel(90 * 60 * 1000)).toBe("1h 30m free");

    // 5:30 PM -> 6:30 PM, evaluated at 6:00 PM = 0.5 (halfway filled)
    const start = "2026-12-31T17:30:00Z";
    const due = "2026-12-31T18:30:00Z";
    expect(
      computeElapsedProgress(start, due, Date.parse("2026-12-31T18:00:00Z")),
    ).toBeCloseTo(0.5);
    expect(
      computeElapsedProgress(start, due, Date.parse("2026-12-31T17:00:00Z")),
    ).toBeNull();
    expect(
      computeElapsedProgress(start, due, Date.parse("2026-12-31T18:30:00Z")),
    ).toBeNull();
  });
});
