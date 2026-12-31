import { useRef, useState } from "react";
import { X } from "@phosphor-icons/react";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import Input from "../../components/ui/Input.jsx";
import { bootstrapCsrf } from "../../services/api/authApi.js";
import { generateIdempotencyKey } from "../../services/api/categoriesApi.js";
import {
  isAuthenticationRequiredError,
  isCsrfFailedError,
  isNetworkOrUnavailableError,
} from "../../services/api/errors.js";
import {
  createTask,
  editTask,
  getBrowserTimezone,
} from "../../services/api/tasksApi.js";
import {
  localWallTimeToUtcIso,
  utcIsoToLocalParts,
} from "../../utils/dateUtils.js";

const TIMED_REMINDER_PRESETS = [
  { value: "0", label: "At start time" },
  { value: "5", label: "5 minutes before" },
  { value: "15", label: "15 minutes before" },
  { value: "30", label: "30 minutes before" },
  { value: "60", label: "1 hour before" },
  { value: "1440", label: "1 day before" },
];

function todayLocalIsoDate(timeZone) {
  return utcIsoToLocalParts(new Date().toISOString(), timeZone).date;
}

function buildInitialDraft(initialTask, timeZone) {
  if (!initialTask) {
    const today = todayLocalIsoDate(timeZone);
    return {
      title: "",
      description: "",
      categoryId: "",
      priority: "",
      effort: "",
      scheduleKind: "unscheduled",
      allDayDate: today,
      startDate: today,
      startTime: "09:00",
      dueDate: today,
      dueTime: "10:00",
      reminderMode: "off",
      reminderOffset: "30",
      reminderLocalTime: "09:00",
    };
  }

  const today = todayLocalIsoDate(timeZone);
  const sched = initialTask.schedule || { kind: "unscheduled" };
  let startParts = { date: today, time: "09:00" };
  let dueParts = { date: today, time: "10:00" };
  if (sched.kind === "timed") {
    startParts = utcIsoToLocalParts(sched.start_at, timeZone);
    dueParts = utcIsoToLocalParts(sched.due_at, timeZone);
  }

  const rem = initialTask.reminder || { mode: "off", effective_timing: null };
  const timing = rem.effective_timing;

  return {
    title: initialTask.title || "",
    description: initialTask.description || "",
    categoryId: initialTask.category?.id || "",
    priority: initialTask.priority || "",
    effort: initialTask.effort || "",
    scheduleKind: sched.kind || "unscheduled",
    allDayDate: sched.kind === "all_day" ? sched.date : today,
    startDate: startParts.date,
    startTime: startParts.time,
    dueDate: dueParts.date,
    dueTime: dueParts.time,
    reminderMode: rem.mode === "custom" ? "custom" : "off",
    reminderOffset:
      timing?.kind === "timed" ? String(timing.offset_minutes) : "30",
    reminderLocalTime: timing?.kind === "all_day" ? timing.local_time : "09:00",
  };
}

export default function TaskEditorModal({
  isOpen,
  mode = "create",
  initialTask = null,
  categories = [],
  onClose,
  onSaved,
  onVersionConflict,
}) {
  const { handleSessionExpired } = useAuth();
  const displayTimezone = getBrowserTimezone();
  const isEdit = mode === "edit" && Boolean(initialTask);

  const [draft, setDraft] = useState(() =>
    buildInitialDraft(initialTask, displayTimezone),
  );
  const [fieldErrors, setFieldErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const pendingKeyRef = useRef(null);
  const pendingSignatureRef = useRef(null);

  if (!isOpen) {
    return null;
  }

  const updateField = (field, value) => {
    setDraft((prev) => {
      const next = { ...prev, [field]: value };
      // Deliberately reconcile incompatible reminder state on schedule switch.
      if (field === "scheduleKind" && value === "unscheduled") {
        next.reminderMode = "off";
      }
      return next;
    });
    if (fieldErrors[field]) {
      setFieldErrors((prev) => ({ ...prev, [field]: undefined }));
    }
    if (formError) {
      setFormError(null);
    }
  };

  const handleClose = () => {
    if (isSubmitting) {
      return;
    }
    onClose();
  };

  const buildScheduleAndReminder = () => {
    const errors = {};
    let schedulePayload = { kind: "unscheduled" };

    if (draft.scheduleKind === "all_day") {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(draft.allDayDate)) {
        errors.allDayDate = "Enter a valid calendar date.";
      } else {
        schedulePayload = { kind: "all_day", date: draft.allDayDate };
      }
    } else if (draft.scheduleKind === "timed") {
      const startRes = localWallTimeToUtcIso(
        draft.startDate,
        draft.startTime,
        displayTimezone,
      );
      const dueRes = localWallTimeToUtcIso(
        draft.dueDate,
        draft.dueTime,
        displayTimezone,
      );
      if (!startRes.ok) {
        errors.startTime =
          startRes.reason === "dst_gap"
            ? "This start time does not exist due to a daylight-saving jump."
            : "Enter a valid start date and time.";
      }
      if (!dueRes.ok) {
        errors.dueTime =
          dueRes.reason === "dst_gap"
            ? "This end time does not exist due to a daylight-saving jump."
            : "Enter a valid end date and time.";
      }
      if (startRes.ok && dueRes.ok) {
        const diffMs = Date.parse(dueRes.utcIso) - Date.parse(startRes.utcIso);
        if (diffMs <= 0) {
          errors.dueTime = "End time must be after start time.";
        } else if (diffMs > (23 * 60 + 59) * 60 * 1000) {
          errors.dueTime =
            "Timed task duration must not exceed 23 hours 59 minutes.";
        } else {
          schedulePayload = {
            kind: "timed",
            start_at: startRes.utcIso,
            due_at: dueRes.utcIso,
          };
        }
      }
    }

    let reminderPayload = { mode: "off" };
    if (
      draft.scheduleKind !== "unscheduled" &&
      draft.reminderMode === "custom"
    ) {
      if (draft.scheduleKind === "timed") {
        reminderPayload = {
          mode: "custom",
          timing: {
            kind: "timed",
            offset_minutes: Number.parseInt(draft.reminderOffset, 10),
          },
        };
      } else if (draft.scheduleKind === "all_day") {
        if (!/^([01]\d|2[0-3]):([0-5]\d)$/.test(draft.reminderLocalTime)) {
          errors.reminderLocalTime = "Enter a valid HH:MM reminder time.";
        } else {
          reminderPayload = {
            mode: "custom",
            timing: {
              kind: "all_day",
              local_time: draft.reminderLocalTime,
            },
          };
        }
      }
    }

    return { errors, schedulePayload, reminderPayload };
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (isSubmitting) {
      return;
    }

    const trimmedTitle = draft.title.trim();
    const nextErrors = {};
    if (!trimmedTitle) {
      nextErrors.title = "Title is required.";
    } else if (trimmedTitle.length > 200) {
      nextErrors.title = "Title must be at most 200 characters.";
    }
    if (draft.description.length > 2000) {
      nextErrors.description = "Description must be at most 2000 characters.";
    }

    const {
      errors: schedErrors,
      schedulePayload,
      reminderPayload,
    } = buildScheduleAndReminder();
    Object.assign(nextErrors, schedErrors);

    if (Object.keys(nextErrors).length > 0) {
      setFieldErrors(nextErrors);
      return;
    }

    setIsSubmitting(true);
    setFieldErrors({});
    setFormError(null);

    try {
      if (isEdit) {
        const patch = {
          title: trimmedTitle,
          description: draft.description ? draft.description : null,
          category_id: draft.categoryId || null,
          priority: draft.priority || null,
          effort: draft.effort || null,
          schedule: schedulePayload,
          reminder: reminderPayload,
        };
        const updated = await editTask({
          taskId: initialTask.id,
          expectedVersion: initialTask.version,
          patch,
          timezone: displayTimezone,
        });
        onSaved(updated);
      } else {
        const signature = JSON.stringify({
          title: trimmedTitle,
          description: draft.description,
          categoryId: draft.categoryId,
          priority: draft.priority,
          effort: draft.effort,
          schedule: schedulePayload,
          reminder: reminderPayload,
        });
        if (
          !pendingKeyRef.current ||
          pendingSignatureRef.current !== signature
        ) {
          pendingKeyRef.current = generateIdempotencyKey();
          pendingSignatureRef.current = signature;
        }
        const created = await createTask({
          title: trimmedTitle,
          description: draft.description || undefined,
          categoryId: draft.categoryId || undefined,
          priority: draft.priority || undefined,
          effort: draft.effort || undefined,
          schedule: schedulePayload,
          reminder: reminderPayload,
          idempotencyKey: pendingKeyRef.current,
          timezone: displayTimezone,
        });
        pendingKeyRef.current = null;
        pendingSignatureRef.current = null;
        onSaved(created);
      }
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        handleSessionExpired();
        return;
      }
      if (isCsrfFailedError(err)) {
        bootstrapCsrf().catch(() => {});
        setFormError(
          "Your security token expired and has been refreshed. Please click Save again.",
        );
        return;
      }
      if (err?.code === "VERSION_CONFLICT") {
        setFormError(
          "This task was modified elsewhere. Your edits have been preserved — close and reopen to review the latest version before saving.",
        );
        if (onVersionConflict) {
          onVersionConflict();
        }
        return;
      }
      if (isNetworkOrUnavailableError(err)) {
        setFormError(
          isEdit
            ? "Could not reach the server. Please check your connection and try saving again."
            : "Could not reach the server. Click Save task again to safely retry without duplicating.",
        );
        return;
      }

      pendingKeyRef.current = null;
      pendingSignatureRef.current = null;

      if (err?.details && typeof err.details === "object") {
        const mapped = {};
        for (const [k, msgs] of Object.entries(err.details)) {
          mapped[k] = Array.isArray(msgs) ? msgs[0] : String(msgs);
        }
        setFieldErrors(mapped);
        if (mapped.non_field_errors) {
          setFormError(mapped.non_field_errors);
        } else if (!mapped.title && !mapped.description) {
          setFormError(Object.values(mapped)[0]);
        }
        return;
      }
      setFormError(err?.message || "Unable to save task.");
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/50 p-4"
      onClick={(event) => {
        if (event.target === event.currentTarget) {
          handleClose();
        }
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="task-editor-title"
        className="my-auto flex w-full max-w-[520px] flex-col gap-5 rounded-[var(--radius-xl)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-high)]"
      >
        <div className="flex items-start justify-between gap-4">
          <div className="flex flex-col gap-1">
            <h2
              id="task-editor-title"
              className="m-0 text-[20px] leading-[28px] font-semibold text-[var(--color-text-primary)]"
            >
              {isEdit ? "Edit task" : "New task"}
            </h2>
            <p className="m-0 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
              Timezone: {displayTimezone}
            </p>
          </div>
          <button
            type="button"
            onClick={handleClose}
            disabled={isSubmitting}
            aria-label="Close task editor"
            className="flex h-[32px] w-[32px] cursor-pointer items-center justify-center rounded-[var(--radius-sm)] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)]"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        <form
          onSubmit={handleSubmit}
          noValidate
          aria-label={isEdit ? "Edit task" : "Create task"}
          className="flex flex-col gap-4"
        >
          {formError ? (
            <AlertBanner tone="error">{formError}</AlertBanner>
          ) : null}

          <Input
            id="task-title"
            label="Title"
            type="text"
            maxLength={200}
            placeholder="What needs to be done?"
            value={draft.title}
            onChange={(e) => updateField("title", e.target.value)}
            error={fieldErrors.title}
            disabled={isSubmitting}
          />

          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="task-description"
              className="text-[13px] leading-[18px] font-medium text-[var(--color-text-primary)]"
            >
              Description
            </label>
            <textarea
              id="task-description"
              rows={2}
              maxLength={2000}
              placeholder="Optional notes or details"
              value={draft.description}
              onChange={(e) => updateField("description", e.target.value)}
              disabled={isSubmitting}
              className="w-full rounded-[var(--radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-2 text-[14px] leading-[20px] text-[var(--color-text-primary)] placeholder:text-[var(--color-text-muted)] focus:border-[var(--color-border-focus)] focus:outline-none"
            />
            {fieldErrors.description ? (
              <p
                role="alert"
                className="m-0 text-[12px] leading-[16px] font-medium text-[var(--color-status-error-text)]"
              >
                {fieldErrors.description}
              </p>
            ) : null}
          </div>

          {/* Schedule selector */}
          <div className="flex flex-col gap-3 rounded-[var(--radius-md)] border border-[var(--color-border-default)] p-3.5">
            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="task-schedule-kind"
                className="text-[13px] leading-[18px] font-medium text-[var(--color-text-primary)]"
              >
                Schedule
              </label>
              <select
                id="task-schedule-kind"
                value={draft.scheduleKind}
                onChange={(e) => updateField("scheduleKind", e.target.value)}
                disabled={isSubmitting}
                className="h-[40px] rounded-[var(--radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-2.5 text-[14px] text-[var(--color-text-primary)]"
              >
                <option value="unscheduled">Unscheduled (Inbox)</option>
                <option value="all_day">All-day</option>
                <option value="timed">Timed</option>
              </select>
            </div>

            {draft.scheduleKind === "all_day" ? (
              <Input
                id="task-all-day-date"
                label="Date"
                type="date"
                value={draft.allDayDate}
                onChange={(e) => updateField("allDayDate", e.target.value)}
                error={fieldErrors.allDayDate}
                disabled={isSubmitting}
              />
            ) : null}

            {draft.scheduleKind === "timed" ? (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <Input
                  id="task-start-date"
                  label="Start date"
                  type="date"
                  value={draft.startDate}
                  onChange={(e) => {
                    const next = e.target.value;
                    setDraft((prev) => ({
                      ...prev,
                      startDate: next,
                      dueDate:
                        prev.dueDate === prev.startDate ? next : prev.dueDate,
                    }));
                  }}
                  disabled={isSubmitting}
                />
                <Input
                  id="task-start-time"
                  label="Start time"
                  type="time"
                  value={draft.startTime}
                  onChange={(e) => updateField("startTime", e.target.value)}
                  error={fieldErrors.startTime}
                  disabled={isSubmitting}
                />
                <Input
                  id="task-due-date"
                  label="End date"
                  type="date"
                  value={draft.dueDate}
                  onChange={(e) => updateField("dueDate", e.target.value)}
                  disabled={isSubmitting}
                />
                <Input
                  id="task-due-time"
                  label="End time"
                  type="time"
                  value={draft.dueTime}
                  onChange={(e) => updateField("dueTime", e.target.value)}
                  error={fieldErrors.dueTime}
                  disabled={isSubmitting}
                />
              </div>
            ) : null}

            {/* Reminder configuration */}
            {draft.scheduleKind !== "unscheduled" ? (
              <div className="grid grid-cols-1 gap-3 border-t border-[var(--color-border-default)] pt-3 sm:grid-cols-2">
                <div className="flex flex-col gap-1.5">
                  <label
                    htmlFor="task-reminder-mode"
                    className="text-[13px] leading-[18px] font-medium text-[var(--color-text-primary)]"
                  >
                    Reminder
                  </label>
                  <select
                    id="task-reminder-mode"
                    value={draft.reminderMode}
                    onChange={(e) =>
                      updateField("reminderMode", e.target.value)
                    }
                    disabled={isSubmitting}
                    className="h-[40px] rounded-[var(--radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-2.5 text-[14px] text-[var(--color-text-primary)]"
                  >
                    <option value="off">Off</option>
                    <option value="custom">Custom</option>
                  </select>
                </div>

                {draft.reminderMode === "custom" &&
                draft.scheduleKind === "timed" ? (
                  <div className="flex flex-col gap-1.5">
                    <label
                      htmlFor="task-reminder-offset"
                      className="text-[13px] leading-[18px] font-medium text-[var(--color-text-primary)]"
                    >
                      Remind me
                    </label>
                    <select
                      id="task-reminder-offset"
                      value={draft.reminderOffset}
                      onChange={(e) =>
                        updateField("reminderOffset", e.target.value)
                      }
                      disabled={isSubmitting}
                      className="h-[40px] rounded-[var(--radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-2.5 text-[14px] text-[var(--color-text-primary)]"
                    >
                      {TIMED_REMINDER_PRESETS.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </div>
                ) : null}

                {draft.reminderMode === "custom" &&
                draft.scheduleKind === "all_day" ? (
                  <Input
                    id="task-reminder-time"
                    label="Reminder time"
                    type="time"
                    value={draft.reminderLocalTime}
                    onChange={(e) =>
                      updateField("reminderLocalTime", e.target.value)
                    }
                    error={fieldErrors.reminderLocalTime}
                    disabled={isSubmitting}
                  />
                ) : null}

                <p className="col-span-full m-0 text-[12px] leading-[16px] text-[var(--color-text-muted)]">
                  Reminder configuration is saved; browser notification delivery
                  arrives in a later milestone.
                </p>
              </div>
            ) : null}
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="task-category"
                className="text-[13px] leading-[18px] font-medium text-[var(--color-text-primary)]"
              >
                Category
              </label>
              <select
                id="task-category"
                value={draft.categoryId}
                onChange={(e) => updateField("categoryId", e.target.value)}
                disabled={isSubmitting}
                className="h-[40px] rounded-[var(--radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-2.5 text-[14px] text-[var(--color-text-primary)]"
              >
                <option value="">Uncategorized</option>
                {categories.map((cat) => (
                  <option key={cat.id} value={cat.id}>
                    {cat.name}
                  </option>
                ))}
              </select>
            </div>

            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="task-priority"
                className="text-[13px] leading-[18px] font-medium text-[var(--color-text-primary)]"
              >
                Priority
              </label>
              <select
                id="task-priority"
                value={draft.priority}
                onChange={(e) => updateField("priority", e.target.value)}
                disabled={isSubmitting}
                className="h-[40px] rounded-[var(--radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-2.5 text-[14px] text-[var(--color-text-primary)]"
              >
                <option value="">None</option>
                <option value="low">Low</option>
                <option value="medium">Medium</option>
                <option value="high">High</option>
              </select>
            </div>

            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="task-effort"
                className="text-[13px] leading-[18px] font-medium text-[var(--color-text-primary)]"
              >
                Effort
              </label>
              <select
                id="task-effort"
                value={draft.effort}
                onChange={(e) => updateField("effort", e.target.value)}
                disabled={isSubmitting}
                className="h-[40px] rounded-[var(--radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-2.5 text-[14px] text-[var(--color-text-primary)]"
              >
                <option value="">None</option>
                <option value="low">Low</option>
                <option value="medium">Medium</option>
                <option value="high">High</option>
              </select>
            </div>
          </div>

          <div className="mt-1 flex items-center justify-end gap-3">
            <Button
              type="button"
              variant="secondary"
              onClick={handleClose}
              disabled={isSubmitting}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting
                ? "Saving..."
                : isEdit
                  ? "Save changes"
                  : "Save task"}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
