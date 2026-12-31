import { useEffect, useMemo, useState } from "react";
import { Repeat, X } from "@phosphor-icons/react";
import Button from "../../components/ui/Button.jsx";
import { previewSeries } from "../../services/api/tasksApi.js";

const ISO_WEEKDAYS = [
  { iso: 1, short: "M", name: "Monday" },
  { iso: 2, short: "T", name: "Tuesday" },
  { iso: 3, short: "W", name: "Wednesday" },
  { iso: 4, short: "T", name: "Thursday" },
  { iso: 5, short: "F", name: "Friday" },
  { iso: 6, short: "S", name: "Saturday" },
  { iso: 7, short: "S", name: "Sunday" },
];

const FREQUENCY_UNITS = {
  daily: ["day", "days"],
  weekly: ["week", "weeks"],
  monthly: ["month", "months"],
  yearly: ["year", "years"],
};

export function isoWeekdayFromDateString(dateStr) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(dateStr || "")) {
    return 1;
  }
  const [y, m, d] = dateStr.split("-").map(Number);
  const jsDay = new Date(Date.UTC(y, m - 1, d)).getUTCDay();
  return jsDay === 0 ? 7 : jsDay;
}

export function formatRecurrenceSummary(rule) {
  if (!rule) return "Does not repeat";
  const [singular, plural] = FREQUENCY_UNITS[rule.frequency] || ["day", "days"];
  const interval = Number(rule.interval) || 1;
  const base =
    interval === 1 ? `Every ${singular}` : `Every ${interval} ${plural}`;

  let detail = "";
  if (
    rule.frequency === "weekly" &&
    Array.isArray(rule.weekdays) &&
    rule.weekdays.length > 0
  ) {
    const names = [...rule.weekdays]
      .sort((a, b) => a - b)
      .map((iso) => ISO_WEEKDAYS.find((w) => w.iso === iso)?.name)
      .filter(Boolean);
    if (names.length === 1) {
      detail = ` on ${names[0]}`;
    } else if (names.length > 1) {
      detail = ` on ${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
    }
  }

  let endPart = "";
  if (rule.end?.kind === "date" && rule.end.date) {
    endPart = `, until ${rule.end.date}`;
  } else if (rule.end?.kind === "count" && rule.end.count) {
    endPart = `, ${rule.end.count} ${rule.end.count === 1 ? "time" : "times"}`;
  }

  return `${base}${detail}${endPart}`;
}

export default function RecurrenceSelector({
  pattern,
  initialRule = null,
  onApply,
  onClear,
  onCancel,
}) {
  const defaultIsoDay = isoWeekdayFromDateString(pattern?.anchor_date);

  const [frequency, setFrequency] = useState(
    initialRule?.frequency || "weekly",
  );
  const [interval, setInterval] = useState(String(initialRule?.interval || 1));
  const [weekdays, setWeekdays] = useState(() =>
    initialRule?.frequency === "weekly" && initialRule?.weekdays?.length
      ? [...initialRule.weekdays].sort((a, b) => a - b)
      : [defaultIsoDay],
  );
  const [endKind, setEndKind] = useState(initialRule?.end?.kind || "never");
  const [endDate, setEndDate] = useState(
    initialRule?.end?.kind === "date"
      ? initialRule.end.date
      : pattern?.anchor_date || "",
  );
  const [endCount, setEndCount] = useState(
    initialRule?.end?.kind === "count" ? String(initialRule.end.count) : "5",
  );

  const [previewState, setPreviewState] = useState({
    key: null,
    data: null,
    error: null,
  });

  const candidateRule = useMemo(() => {
    const parsedInterval = Number.parseInt(interval, 10);
    if (
      !Number.isInteger(parsedInterval) ||
      parsedInterval < 1 ||
      parsedInterval > 99
    ) {
      return { ok: false, error: "Interval must be between 1 and 99." };
    }
    const end = { kind: endKind };
    if (endKind === "date") {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(endDate)) {
        return { ok: false, error: "Enter a valid end date." };
      }
      end.date = endDate;
    } else if (endKind === "count") {
      const parsedCount = Number.parseInt(endCount, 10);
      if (
        !Number.isInteger(parsedCount) ||
        parsedCount < 1 ||
        parsedCount > 999
      ) {
        return { ok: false, error: "Occurrences must be between 1 and 999." };
      }
      end.count = parsedCount;
    }

    const rule = {
      frequency,
      interval: parsedInterval,
      end,
    };
    if (frequency === "weekly") {
      if (!weekdays.length) {
        return { ok: false, error: "Select at least one weekday." };
      }
      rule.weekdays = [...weekdays].sort((a, b) => a - b);
    }
    return { ok: true, rule };
  }, [frequency, interval, weekdays, endKind, endDate, endCount]);

  const requestKey = useMemo(
    () =>
      pattern && candidateRule.ok
        ? JSON.stringify({ pattern, rule: candidateRule.rule })
        : null,
    [pattern, candidateRule],
  );

  useEffect(() => {
    if (!requestKey || !pattern || !candidateRule.ok) {
      return undefined;
    }

    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const res = await previewSeries({
          pattern,
          rule: candidateRule.rule,
          signal: controller.signal,
        });
        if (!controller.signal.aborted) {
          setPreviewState({ key: requestKey, data: res, error: null });
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        const detailMsg =
          err?.details && typeof err.details === "object"
            ? Object.values(err.details).flat()[0]
            : null;
        setPreviewState({
          key: requestKey,
          data: null,
          error: detailMsg || err?.message || "Invalid recurrence rule.",
        });
      }
    }, 120);

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [requestKey, pattern, candidateRule]);

  const isLoadingPreview =
    Boolean(requestKey) && previewState.key !== requestKey;
  const previewError = !candidateRule.ok
    ? candidateRule.error
    : previewState.key === requestKey
      ? previewState.error
      : null;
  const previewData =
    candidateRule.ok && previewState.key === requestKey
      ? previewState.data
      : null;

  const toggleWeekday = (isoDay) => {
    setWeekdays((prev) => {
      if (prev.includes(isoDay)) {
        if (prev.length === 1) return prev; // Must keep at least one weekday
        return prev.filter((d) => d !== isoDay);
      }
      return [...prev, isoDay].sort((a, b) => a - b);
    });
  };

  const [singularUnit, pluralUnit] = FREQUENCY_UNITS[frequency] || [
    "day",
    "days",
  ];
  const unitLabel = Number(interval) === 1 ? singularUnit : pluralUnit;

  return (
    <div
      role="region"
      aria-label="Repeat configuration"
      className="flex flex-col gap-4 rounded-[24px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-medium)]"
    >
      {/* Header (Figma RecurrenceSelector 28:1118) */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Repeat
            size={18}
            className="text-[var(--color-text-secondary)]"
            aria-hidden="true"
          />
          <h3 className="m-0 text-[20px] leading-[28px] font-medium text-[var(--color-text-primary)]">
            Repeat
          </h3>
        </div>
        <button
          type="button"
          onClick={onCancel}
          aria-label="Close repeat selector"
          className="flex h-[32px] w-[32px] cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)]"
        >
          <X size={20} aria-hidden="true" />
        </button>
      </div>

      {/* Frequency */}
      <div className="flex flex-col gap-1.5">
        <label
          htmlFor="recurrence-frequency"
          className="text-[12px] leading-[16px] font-medium text-[var(--color-text-secondary)]"
        >
          Frequency
        </label>
        <select
          id="recurrence-frequency"
          value={frequency}
          onChange={(e) => setFrequency(e.target.value)}
          className="h-[44px] w-full cursor-pointer rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 text-[14px] leading-[20px] text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
        >
          <option value="daily">Daily</option>
          <option value="weekly">Weekly</option>
          <option value="monthly">Monthly</option>
          <option value="yearly">Yearly</option>
        </select>
      </div>

      {/* Repeat every */}
      <div className="flex flex-col gap-1.5">
        <label
          htmlFor="recurrence-interval"
          className="text-[12px] leading-[16px] font-medium text-[var(--color-text-secondary)]"
        >
          Repeat every
        </label>
        <div className="flex h-[44px] items-center gap-2 rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 focus-within:border-[var(--color-border-focus)]">
          <input
            id="recurrence-interval"
            type="number"
            min={1}
            max={99}
            value={interval}
            onChange={(e) => setInterval(e.target.value)}
            className="w-[64px] border-0 bg-transparent text-[14px] leading-[20px] text-[var(--color-text-primary)] focus:outline-none"
          />
          <span className="text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
            {unitLabel}
          </span>
        </div>
      </div>

      {/* Weekly ISO weekdays */}
      {frequency === "weekly" ? (
        <div className="flex flex-col gap-1.5">
          <span className="text-[12px] leading-[16px] font-medium text-[var(--color-text-secondary)]">
            On days
          </span>
          <div
            role="group"
            aria-label="Repeat weekdays"
            className="flex items-center justify-between gap-1.5"
          >
            {ISO_WEEKDAYS.map((day) => {
              const selected = weekdays.includes(day.iso);
              return (
                <button
                  key={day.iso}
                  type="button"
                  aria-label={day.name}
                  aria-pressed={selected}
                  onClick={() => toggleWeekday(day.iso)}
                  className={[
                    "flex h-[36px] w-[36px] cursor-pointer items-center justify-center rounded-full border text-[13px] font-medium transition-colors",
                    selected
                      ? "border-[var(--color-action-primary)] bg-[var(--color-action-primary)] text-[var(--color-action-on-primary)]"
                      : "border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]",
                  ].join(" ")}
                >
                  {day.short}
                </button>
              );
            })}
          </div>
        </div>
      ) : null}

      {/* Ends */}
      <div className="flex flex-col gap-1.5">
        <label
          htmlFor="recurrence-end-kind"
          className="text-[12px] leading-[16px] font-medium text-[var(--color-text-secondary)]"
        >
          Ends
        </label>
        <select
          id="recurrence-end-kind"
          value={endKind}
          onChange={(e) => setEndKind(e.target.value)}
          className="h-[44px] w-full cursor-pointer rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 text-[14px] leading-[20px] text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
        >
          <option value="never">Never</option>
          <option value="date">On a specific date</option>
          <option value="count">After N occurrences</option>
        </select>

        {endKind === "date" ? (
          <input
            id="recurrence-end-date"
            aria-label="End date"
            type="date"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
            className="mt-1 h-[44px] w-full rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 text-[14px] text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
          />
        ) : null}

        {endKind === "count" ? (
          <div className="mt-1 flex h-[44px] items-center gap-2 rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 focus-within:border-[var(--color-border-focus)]">
            <input
              id="recurrence-end-count"
              aria-label="Occurrence count"
              type="number"
              min={1}
              max={999}
              value={endCount}
              onChange={(e) => setEndCount(e.target.value)}
              className="w-[72px] border-0 bg-transparent text-[14px] text-[var(--color-text-primary)] focus:outline-none"
            />
            <span className="text-[14px] text-[var(--color-text-secondary)]">
              occurrences
            </span>
          </div>
        ) : null}
      </div>

      {/* Summary & Live bounded preview */}
      <div className="flex flex-col gap-2 rounded-[12px] bg-[var(--color-bg-hover)] p-3">
        <p className="m-0 text-[12px] leading-[16px] font-medium text-[var(--color-text-secondary)]">
          {candidateRule.ok
            ? formatRecurrenceSummary(candidateRule.rule)
            : "Adjust settings to preview"}
        </p>

        {isLoadingPreview ? (
          <p className="m-0 text-[12px] leading-[16px] text-[var(--color-text-muted)]">
            Calculating preview…
          </p>
        ) : previewError ? (
          <p
            role="alert"
            className="m-0 text-[12px] leading-[16px] font-medium text-[var(--color-status-error-text)]"
          >
            {previewError}
          </p>
        ) : previewData?.results?.length ? (
          <div className="flex flex-col gap-1">
            <span className="text-[11px] font-medium uppercase tracking-wide text-[var(--color-text-muted)]">
              First {previewData.results.length}{" "}
              {previewData.results.length === 1 ? "occurrence" : "occurrences"}
            </span>
            <ul
              aria-label="Recurrence preview dates"
              className="m-0 flex list-none flex-wrap gap-1.5 p-0"
            >
              {previewData.results.map((slot) => (
                <li
                  key={slot.nominal_date}
                  className="inline-flex items-center gap-1 rounded-full border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-2.5 py-0.5 text-[12px] leading-[16px] font-medium text-[var(--color-text-primary)]"
                >
                  <span>{slot.nominal_date}</span>
                  {slot.reanchored ? (
                    <span className="rounded-full bg-[var(--color-status-info-bg)] px-1.5 text-[10px] text-[var(--color-status-info-text)]">
                      Re-anchored
                    </span>
                  ) : null}
                  {slot.clamped ? (
                    <span className="rounded-full bg-[var(--color-status-warning-bg)] px-1.5 text-[10px] text-[var(--color-status-warning-text)]">
                      Clamped
                    </span>
                  ) : null}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>

      {/* Actions (Figma 28:1142: Cancel + Apply) */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
        {initialRule && onClear ? (
          <button
            type="button"
            onClick={onClear}
            className="cursor-pointer border-0 bg-transparent px-1 text-[13px] font-medium text-[var(--color-status-error-text)] hover:underline"
          >
            Remove repeat
          </button>
        ) : (
          <span />
        )}
        <div className="flex items-center gap-3">
          <Button type="button" variant="secondary" onClick={onCancel}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={
              !candidateRule.ok || Boolean(previewError) || isLoadingPreview
            }
            onClick={() => {
              if (candidateRule.ok) {
                onApply(candidateRule.rule);
              }
            }}
          >
            Apply
          </Button>
        </div>
      </div>
    </div>
  );
}
