import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import RecurrenceSelector, {
  formatRecurrenceSummary,
} from "./RecurrenceSelector.jsx";

vi.mock("../../services/api/tasksApi.js", async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    previewSeries: vi.fn(),
  };
});

import { previewSeries } from "../../services/api/tasksApi.js";

describe("RecurrenceSelector (Figma 28:1117)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("formats human-readable recurrence summaries", () => {
    expect(formatRecurrenceSummary(null)).toBe("Does not repeat");
    expect(
      formatRecurrenceSummary({
        frequency: "weekly",
        interval: 1,
        weekdays: [1, 3, 5],
        end: { kind: "never" },
      }),
    ).toBe("Every week on Monday, Wednesday and Friday");
    expect(
      formatRecurrenceSummary({
        frequency: "monthly",
        interval: 2,
        end: { kind: "count", count: 5 },
      }),
    ).toBe("Every 2 months, 5 times");
  });

  it("fetches live bounded preview and applies rule", async () => {
    previewSeries.mockResolvedValue({
      actual_first_date: "2026-01-09",
      results: [
        {
          nominal_date: "2026-01-09",
          effective_schedule: { kind: "all_day", date: "2026-01-09" },
          clamped: false,
          reanchored: true,
        },
        {
          nominal_date: "2026-01-12",
          effective_schedule: { kind: "all_day", date: "2026-01-12" },
          clamped: false,
          reanchored: false,
        },
      ],
    });

    const onApply = vi.fn();

    render(
      <RecurrenceSelector
        pattern={{ kind: "all_day", anchor_date: "2026-01-07" }}
        onApply={onApply}
        onCancel={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(previewSeries).toHaveBeenCalled();
    });

    expect(await screen.findByText("2026-01-09")).toBeInTheDocument();
    expect(screen.getByText("Re-anchored")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(onApply).toHaveBeenCalledWith(
      expect.objectContaining({
        frequency: "weekly",
        interval: 1,
        end: { kind: "never" },
      }),
    );
  });
});
