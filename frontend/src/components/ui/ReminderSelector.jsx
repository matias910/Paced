import { useState } from "react";
import { X } from "@phosphor-icons/react";
import Button from "./Button.jsx";
import {
  DEFAULT_TIMED_OFFSET,
  SUGGESTED_ALL_DAY_TIME,
  TIMED_REMINDER_PRESETS,
} from "../../utils/reminderDefaults.js";

/**
 * Figma-faithful ReminderSelector component (node-id=28:1180).
 *
 * Reconciled per handoff H02:
 * - Timed reminders anchor to task start ("Notify me before the task starts.").
 * - Open-session delivery note ("Reminders are shown while Paced is open.").
 * - Supports `off` / `custom` for standalone tasks & series, plus `inherit`
 *   for individual recurring occurrences.
 */
export default function ReminderSelector({
  scheduleKind = "timed",
  allowInherit = false,
  inheritedSummary = null,
  initialMode = "off",
  initialOffset = DEFAULT_TIMED_OFFSET,
  initialLocalTime = SUGGESTED_ALL_DAY_TIME,
  onApply,
  onCancel,
}) {
  const [mode, setMode] = useState(
    allowInherit && initialMode === "inherit"
      ? "inherit"
      : initialMode === "custom"
        ? "custom"
        : "off",
  );
  const [offset, setOffset] = useState(String(initialOffset || DEFAULT_TIMED_OFFSET));
  const [localTime, setLocalTime] = useState(
    initialLocalTime || SUGGESTED_ALL_DAY_TIME,
  );

  // For standalone timed tasks without inherit, expose a single clean Select
  // matching Figma 28:1180 (Off + 6 approved start-anchored presets).
  const isSingleTimedSelect = !allowInherit && scheduleKind === "timed";
  const singleTimedValue = mode === "custom" ? offset : "off";

  const handleSingleTimedChange = (val) => {
    if (val === "off") {
      setMode("off");
    } else {
      setMode("custom");
      setOffset(val);
    }
  };

  const handleApply = () => {
    onApply({
      mode,
      offset,
      localTime: localTime || SUGGESTED_ALL_DAY_TIME,
    });
  };

  return (
    <div
      role="group"
      aria-label="Reminder settings"
      className="flex flex-col gap-4 rounded-[24px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-medium)]"
    >
      {/* Heading */}
      <div className="flex items-center justify-between gap-2">
        <h3 className="m-0 text-[20px] leading-[28px] font-medium text-[var(--color-text-primary)]">
          Reminder
        </h3>
        <button
          type="button"
          onClick={onCancel}
          aria-label="Close reminder selector"
          className="flex h-[28px] w-[28px] cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)]"
        >
          <X size={20} aria-hidden="true" />
        </button>
      </div>

      {/* Reconciled H02 subtitle */}
      <p className="m-0 text-[14px] leading-[20px] font-normal text-[var(--color-text-secondary)]">
        {scheduleKind === "all_day"
          ? "Notify me on the day of the task."
          : "Notify me before the task starts."}
      </p>

      {/* Selector controls */}
      {isSingleTimedSelect ? (
        <select
          id="reminder-selector-timed"
          aria-label="Reminder timing"
          value={singleTimedValue}
          onChange={(e) => handleSingleTimedChange(e.target.value)}
          className="h-[44px] w-full cursor-pointer rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-0 text-[14px] leading-none text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
        >
          <option value="off">Off</option>
          {TIMED_REMINDER_PRESETS.map((preset) => (
            <option key={preset.value} value={preset.value}>
              {preset.label}
            </option>
          ))}
        </select>
      ) : (
        <div className="flex flex-col gap-3">
          <select
            id="reminder-selector-mode"
            aria-label="Reminder mode"
            value={mode}
            onChange={(e) => setMode(e.target.value)}
            className="h-[44px] w-full cursor-pointer rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-0 text-[14px] leading-none text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
          >
            {allowInherit ? (
              <option value="inherit">
                {inheritedSummary
                  ? `Inherit from series (${inheritedSummary})`
                  : "Inherit from series"}
              </option>
            ) : null}
            <option value="off">Off</option>
            <option value="custom">
              {scheduleKind === "all_day" ? "On the day at time" : "Custom"}
            </option>
          </select>

          {mode === "custom" && scheduleKind === "timed" ? (
            <select
              id="reminder-selector-offset"
              aria-label="Reminder offset"
              value={offset}
              onChange={(e) => setOffset(e.target.value)}
              className="h-[44px] w-full cursor-pointer rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-0 text-[14px] leading-none text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
            >
              {TIMED_REMINDER_PRESETS.map((preset) => (
                <option key={preset.value} value={preset.value}>
                  {preset.label}
                </option>
              ))}
            </select>
          ) : null}

          {mode === "custom" && scheduleKind === "all_day" ? (
            <input
              id="reminder-selector-local-time"
              aria-label="Reminder local time"
              type="time"
              value={localTime}
              onChange={(e) => setLocalTime(e.target.value)}
              className="h-[44px] w-full rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 text-[14px] leading-[20px] text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
            />
          ) : null}
        </div>
      )}

      {/* Open-session note */}
      <p className="m-0 text-[12px] leading-[16px] font-medium text-[var(--color-text-secondary)]">
        Reminders are shown while Paced is open.
      </p>

      {/* Actions */}
      <div className="flex items-center gap-4">
        <Button type="button" variant="secondary" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="button" variant="primary" onClick={handleApply}>
          Apply
        </Button>
      </div>
    </div>
  );
}
