import { describe, expect, it } from "vitest";
import {
  formatTaskSchedule,
  localWallTimeToUtcIso,
  utcIsoToLocalParts,
} from "./dateUtils.js";

describe("dateUtils timezone and DST handling", () => {
  it("converts explicit local wall times to UTC and back cleanly", () => {
    const res = localWallTimeToUtcIso("2026-06-15", "09:30", "America/Bogota");
    expect(res).toEqual({ ok: true, utcIso: "2026-06-15T14:30:00.000Z" });
    expect(utcIsoToLocalParts(res.utcIso, "America/Bogota")).toEqual({
      date: "2026-06-15",
      time: "09:30",
    });
    expect(utcIsoToLocalParts(res.utcIso, "Asia/Tokyo")).toEqual({
      date: "2026-06-15",
      time: "23:30",
    });
  });

  it("detects nonexistent DST spring-forward gap wall times", () => {
    // 2026-03-08 02:30 does not exist in America/New_York
    const gap = localWallTimeToUtcIso(
      "2026-03-08",
      "02:30",
      "America/New_York",
    );
    expect(gap).toEqual({ ok: false, reason: "dst_gap" });

    // 03:30 EDT DOES exist and equals 07:30Z
    const afterGap = localWallTimeToUtcIso(
      "2026-03-08",
      "03:30",
      "America/New_York",
    );
    expect(afterGap).toEqual({ ok: true, utcIso: "2026-03-08T07:30:00.000Z" });
  });

  it("formats floating all-day dates without timezone shifting", () => {
    expect(
      formatTaskSchedule(
        { kind: "all_day", date: "2026-12-30" },
        "Pacific/Kiritimati",
      ),
    ).toBe("Dec 30 · All day");
    expect(
      formatTaskSchedule({ kind: "unscheduled" }, "America/New_York"),
    ).toBe("No date · Inbox");
    expect(
      formatTaskSchedule(
        {
          kind: "timed",
          start_at: "2026-12-08T07:00:00.000Z",
          due_at: "2026-12-08T07:45:00.000Z",
        },
        "UTC",
      ),
    ).toBe("Dec 8 · 7:00–7:45 AM");
  });
});
