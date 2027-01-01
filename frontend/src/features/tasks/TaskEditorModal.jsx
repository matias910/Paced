import { useEffect, useRef, useState } from "react";
import {
  Bell,
  CalendarBlank,
  CaretDown,
  CaretUp,
  Clock,
  Repeat,
  Tray,
  X,
} from "@phosphor-icons/react";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import ReminderSelector from "../../components/ui/ReminderSelector.jsx";
import { EffortBadge, PriorityBadge } from "../../components/ui/TaskBadges.jsx";
import { bootstrapCsrf } from "../../services/api/authApi.js";
import { generateIdempotencyKey } from "../../services/api/categoriesApi.js";
import {
  isAuthenticationRequiredError,
  isCsrfFailedError,
  isNetworkOrUnavailableError,
} from "../../services/api/errors.js";
import {
  commitOccurrenceDetach,
  commitOccurrenceEdit,
  commitStopRepeating,
  convertTaskToSeries,
  createSeries,
  createTask,
  editTask,
  getBrowserTimezone,
  getOccurrenceEditOptions,
  planOccurrenceMutation,
} from "../../services/api/tasksApi.js";
import RecurrenceScopeDialog from "./RecurrenceScopeDialog.jsx";
import RecurrenceSelector, {
  formatRecurrenceSummary,
} from "./RecurrenceSelector.jsx";
import {
  formatReminderSummary,
  localWallTimeToUtcIso,
  utcIsoToLocalParts,
} from "../../utils/dateUtils.js";
import {
  draftReminderFromDefaults,
  loadReminderDefaults,
} from "../../utils/reminderDefaults.js";

const LEVEL_OPTIONS = [
  { value: "", label: "None" },
  { value: "low", label: "Low" },
  { value: "medium", label: "Medium" },
  { value: "high", label: "High" },
];

function todayLocalIsoDate(timeZone) {
  return utcIsoToLocalParts(new Date().toISOString(), timeZone).date;
}

function formatDurationLabel(startDate, startTime, dueDate, dueTime, timeZone) {
  const s = localWallTimeToUtcIso(startDate, startTime, timeZone);
  const e = localWallTimeToUtcIso(dueDate, dueTime, timeZone);
  if (!s.ok || !e.ok) return null;
  const diffMin = Math.round(
    (Date.parse(e.utcIso) - Date.parse(s.utcIso)) / 60000,
  );
  if (diffMin <= 0 || diffMin > 23 * 60 + 59) return null;
  const h = Math.floor(diffMin / 60);
  const m = diffMin % 60;
  if (h === 0) return `${m} min`;
  if (m === 0) return `${h} hr`;
  return `${h}h ${m} min`;
}

function buildInitialDraft(
  initialTask,
  duplicateDraft,
  timeZone,
  defaultScheduleDate = null,
  reminderDefaults = null,
) {
  const today = defaultScheduleDate || todayLocalIsoDate(timeZone);

  if (duplicateDraft) {
    const sched = duplicateDraft.schedule || { kind: "unscheduled" };
    let startParts = { date: today, time: "09:00" };
    let dueParts = { date: today, time: "10:00" };
    if (sched.kind === "timed") {
      startParts = utcIsoToLocalParts(sched.start_at, timeZone);
      dueParts = utcIsoToLocalParts(sched.due_at, timeZone);
    }
    const rem = duplicateDraft.reminder || { mode: "off" };
    const timing = rem.timing || null;
    return {
      title: duplicateDraft.title || "",
      description: duplicateDraft.description || "",
      categoryId: duplicateDraft.category_id || "",
      priority: duplicateDraft.priority || "",
      effort: duplicateDraft.effort || "",
      scheduleKind: sched.kind || "unscheduled",
      allDayDate: sched.kind === "all_day" ? sched.date : today,
      startDate: startParts.date,
      startTime: startParts.time,
      dueDate: dueParts.date,
      dueTime: dueParts.time,
      reminderMode: rem.mode === "custom" ? "custom" : "off",
      reminderOffset:
        timing?.kind === "timed" ? String(timing.offset_minutes) : "30",
      reminderLocalTime:
        timing?.kind === "all_day" ? timing.local_time : "09:00",
    };
  }

  if (!initialTask) {
    const startScheduled = Boolean(defaultScheduleDate);
    const remDef = startScheduled
      ? draftReminderFromDefaults("timed", reminderDefaults)
      : {
          reminderMode: "off",
          reminderOffset: "30",
          reminderLocalTime: "09:00",
        };
    return {
      title: "",
      description: "",
      categoryId: "",
      priority: "",
      effort: "",
      scheduleKind: startScheduled ? "timed" : "unscheduled",
      allDayDate: today,
      startDate: today,
      startTime: "10:00",
      dueDate: today,
      dueTime: "10:30",
      reminderMode: remDef.reminderMode,
      reminderOffset: remDef.reminderOffset,
      reminderLocalTime: remDef.reminderLocalTime,
    };
  }

  const sched = initialTask.schedule || { kind: "unscheduled" };
  let startParts = { date: today, time: "09:00" };
  let dueParts = { date: today, time: "10:00" };
  if (sched.kind === "timed") {
    startParts = utcIsoToLocalParts(sched.start_at, timeZone);
    dueParts = utcIsoToLocalParts(sched.due_at, timeZone);
  }

  const rem = initialTask.reminder || { mode: "off", effective_timing: null };
  const timing = rem.effective_timing;
  const isOccurrenceTask = initialTask.type === "recurring_occurrence";
  const initialRemMode =
    rem.mode === "custom"
      ? "custom"
      : isOccurrenceTask && rem.mode === "inherit"
        ? "inherit"
        : "off";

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
    reminderMode: initialRemMode,
    reminderOffset:
      timing?.kind === "timed" ? String(timing.offset_minutes) : "30",
    reminderLocalTime: timing?.kind === "all_day" ? timing.local_time : "09:00",
  };
}

export default function TaskEditorModal({
  isOpen,
  mode = "create",
  initialTask = null,
  duplicateDraft = null,
  restoredDraft = null,
  onDraftChange = null,
  defaultScheduleDate = null,
  inline = false,
  categories = [],
  onClose,
  onSaved,
  onVersionConflict,
}) {
  const { account, handleSessionExpired } = useAuth();
  const displayTimezone = getBrowserTimezone();
  const isEdit = mode === "edit" && Boolean(initialTask);
  const isDuplicate = mode === "duplicate" && Boolean(duplicateDraft);
  const reminderDefaults = loadReminderDefaults(account?.id);

  const [draft, setDraft] = useState(
    () =>
      restoredDraft ||
      buildInitialDraft(
        initialTask,
        duplicateDraft,
        displayTimezone,
        defaultScheduleDate,
        reminderDefaults,
      ),
  );

  useEffect(() => {
    if (!isOpen || typeof onDraftChange !== "function") return;
    onDraftChange(draft);
  }, [isOpen, draft, onDraftChange]);
  const [showReminderSelector, setShowReminderSelector] = useState(false);
  const [showMoreProperties, setShowMoreProperties] = useState(() =>
    Boolean(
      initialTask?.priority ||
      initialTask?.effort ||
      duplicateDraft?.priority ||
      duplicateDraft?.effort,
    ),
  );
  const [fieldErrors, setFieldErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const isRecurringEdit =
    isEdit && initialTask?.type === "recurring_occurrence";
  const [recurrenceRule, setRecurrenceRule] = useState(
    () => initialTask?.recurrence?.rule || null,
  );
  const [showRecurrenceSelector, setShowRecurrenceSelector] = useState(false);
  const [scopeFlow, setScopeFlow] = useState({
    isOpen: false,
    operation: "edit",
    pendingChanges: null,
    allowedScopes: ["this", "following", "all"],
    disabledReasons: {},
    selectedScope: "this",
    plan: null,
    isPlanning: false,
    isCommitting: false,
    error: null,
  });

  const pendingKeyRef = useRef(null);
  const pendingSignatureRef = useRef(null);

  useEffect(() => {
    if (!isOpen) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape" && !isSubmitting) {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isOpen, isSubmitting, onClose]);

  if (!isOpen) {
    return null;
  }

  const updateField = (field, value) => {
    setDraft((prev) => {
      const next = { ...prev, [field]: value };
      if (field === "scheduleKind") {
        if (value === "unscheduled") {
          next.reminderMode = "off";
        } else if (!isEdit && !isDuplicate) {
          const defRem = draftReminderFromDefaults(value, reminderDefaults);
          next.reminderMode = defRem.reminderMode;
          next.reminderOffset = defRem.reminderOffset;
          next.reminderLocalTime = defRem.reminderLocalTime;
        }
      }
      return next;
    });
    if (field === "scheduleKind" && value === "unscheduled") {
      setRecurrenceRule(null);
      setShowRecurrenceSelector(false);
      setShowReminderSelector(false);
    }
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

  const durationLabel =
    draft.scheduleKind === "timed"
      ? formatDurationLabel(
          draft.startDate,
          draft.startTime,
          draft.dueDate,
          draft.dueTime,
          displayTimezone,
        )
      : null;

  const buildRecurrencePattern = () => {
    if (draft.scheduleKind === "all_day") {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(draft.allDayDate)) return null;
      return { kind: "all_day", anchor_date: draft.allDayDate };
    }
    if (draft.scheduleKind === "timed") {
      const s = localWallTimeToUtcIso(
        draft.startDate,
        draft.startTime,
        displayTimezone,
      );
      const e = localWallTimeToUtcIso(
        draft.dueDate,
        draft.dueTime,
        displayTimezone,
      );
      if (!s.ok || !e.ok) return null;
      const diffMin = Math.round(
        (Date.parse(e.utcIso) - Date.parse(s.utcIso)) / 60000,
      );
      if (diffMin <= 0 || diffMin > 23 * 60 + 59) return null;
      return {
        kind: "timed",
        anchor_date: draft.startDate,
        local_start_time: draft.startTime,
        duration_minutes: diffMin,
        origin_timezone: displayTimezone,
      };
    }
    return null;
  };

  const currentPattern = buildRecurrencePattern();
  const isCompletedStandaloneEdit =
    isEdit && !isRecurringEdit && initialTask?.status === "completed";

  const buildRecurringChangesDiff = (
    trimmedTitle,
    schedulePayload,
    reminderPayload,
  ) => {
    const changes = {};
    if (trimmedTitle !== (initialTask.title || "")) {
      changes.title = trimmedTitle;
    }
    const nextDesc = draft.description ? draft.description : null;
    if (nextDesc !== (initialTask.description ?? null)) {
      changes.description = nextDesc;
    }
    const nextCat = draft.categoryId || null;
    if (nextCat !== (initialTask.category?.id ?? null)) {
      changes.category_id = nextCat;
    }
    const nextPriority = draft.priority || null;
    if (nextPriority !== (initialTask.priority ?? null)) {
      changes.priority = nextPriority;
    }
    const nextEffort = draft.effort || null;
    if (nextEffort !== (initialTask.effort ?? null)) {
      changes.effort = nextEffort;
    }
    const origRule = initialTask.recurrence?.rule;
    if (
      recurrenceRule &&
      JSON.stringify(recurrenceRule) !== JSON.stringify(origRule)
    ) {
      const rp = {};
      if (recurrenceRule.frequency !== origRule?.frequency) {
        rp.frequency = recurrenceRule.frequency;
      }
      if (recurrenceRule.interval !== origRule?.interval) {
        rp.interval = recurrenceRule.interval;
      }
      if (
        recurrenceRule.frequency === "weekly" &&
        JSON.stringify(recurrenceRule.weekdays) !==
          JSON.stringify(origRule?.weekdays)
      ) {
        rp.weekdays = recurrenceRule.weekdays;
      }
      if (
        JSON.stringify(recurrenceRule.end) !== JSON.stringify(origRule?.end)
      ) {
        rp.end = recurrenceRule.end;
      }
      if (Object.keys(rp).length > 0) {
        changes.rule_patch = rp;
      }
    }
    const origSched = initialTask.schedule;
    if (
      schedulePayload.kind !== "unscheduled" &&
      JSON.stringify(schedulePayload) !== JSON.stringify(origSched)
    ) {
      changes.schedule = schedulePayload;
    }
    const origRem = initialTask.reminder;
    const origRemNorm =
      origRem?.mode === "custom"
        ? { mode: "custom", timing: origRem.effective_timing }
        : { mode: origRem?.mode || "inherit" };
    if (JSON.stringify(reminderPayload) !== JSON.stringify(origRemNorm)) {
      changes.reminder = reminderPayload;
    }
    return changes;
  };

  const handleConfirmPlan = async (plan, operationOverride = null) => {
    if (!plan || scopeFlow.isCommitting) return;
    const activeOp = operationOverride || scopeFlow.operation || "edit";
    setScopeFlow((prev) => ({ ...prev, isCommitting: true, error: null }));
    try {
      const signature = `${activeOp}:${plan.confirmation_token}`;
      if (!pendingKeyRef.current || pendingSignatureRef.current !== signature) {
        pendingKeyRef.current = generateIdempotencyKey();
        pendingSignatureRef.current = signature;
      }
      const commitFn =
        activeOp === "stop_repeating"
          ? commitStopRepeating
          : activeOp === "detach"
            ? commitOccurrenceDetach
            : commitOccurrenceEdit;
      const res = await commitFn({
        occurrenceId: initialTask.id,
        occurrenceRef: initialTask.occurrence_ref,
        expectedVersion: plan.expected_version,
        confirmationToken: plan.confirmation_token,
        idempotencyKey: pendingKeyRef.current,
        timezone: displayTimezone,
      });
      pendingKeyRef.current = null;
      pendingSignatureRef.current = null;
      setScopeFlow((prev) => ({
        ...prev,
        isOpen: false,
        plan: null,
        isCommitting: false,
      }));
      onSaved(res?.activity || null);
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        handleSessionExpired();
        return;
      }
      if (isCsrfFailedError(err)) {
        bootstrapCsrf().catch(() => {});
        setScopeFlow((prev) => ({
          ...prev,
          isCommitting: false,
          error:
            "Your security token expired and has been refreshed. Click Confirm again.",
        }));
        return;
      }
      if (err?.code === "VERSION_CONFLICT" || err?.code === "PLAN_STALE") {
        if (onVersionConflict) onVersionConflict();
      }
      setScopeFlow((prev) => ({
        ...prev,
        isCommitting: false,
        error: err?.message || "Unable to commit recurring change.",
      }));
    }
  };

  const handleContinueScope = async () => {
    if (!scopeFlow.pendingChanges || scopeFlow.isPlanning) return;
    setScopeFlow((prev) => ({ ...prev, isPlanning: true, error: null }));
    try {
      const scope = scopeFlow.selectedScope;
      const changesForPlan = { ...scopeFlow.pendingChanges };
      if (scope !== "this" && changesForPlan.schedule) {
        const pattern = buildRecurrencePattern();
        if (pattern) {
          changesForPlan.pattern_patch = pattern;
        }
        delete changesForPlan.schedule;
      }
      const plan = await planOccurrenceMutation({
        occurrenceId: initialTask.id,
        occurrenceRef: initialTask.occurrence_ref,
        expectedVersion: initialTask.version,
        requestBody: {
          operation: "edit",
          scope,
          changes: changesForPlan,
        },
        timezone: displayTimezone,
      });
      if (
        !plan.requires_explicit_confirmation &&
        (!plan.warnings || plan.warnings.length === 0)
      ) {
        setScopeFlow((prev) => ({ ...prev, plan, isPlanning: false }));
        await handleConfirmPlan(plan, "edit");
        return;
      }
      setScopeFlow((prev) => ({ ...prev, plan, isPlanning: false }));
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        handleSessionExpired();
        return;
      }
      setScopeFlow((prev) => ({
        ...prev,
        isPlanning: false,
        error: err?.message || "Unable to preview impact for this edit.",
      }));
    }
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
    if (draft.scheduleKind !== "unscheduled") {
      if (draft.reminderMode === "inherit" && isRecurringEdit) {
        reminderPayload = { mode: "inherit" };
      } else if (draft.reminderMode === "custom") {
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
      if (isRecurringEdit) {
        const changes = buildRecurringChangesDiff(
          trimmedTitle,
          schedulePayload,
          reminderPayload,
        );
        if (draft.scheduleKind === "unscheduled") {
          const detachChanges = { ...changes };
          delete detachChanges.schedule;
          delete detachChanges.reminder;
          delete detachChanges.rule_patch;
          const plan = await planOccurrenceMutation({
            occurrenceId: initialTask.id,
            occurrenceRef: initialTask.occurrence_ref,
            expectedVersion: initialTask.version,
            requestBody: {
              operation: "detach",
              ...(Object.keys(detachChanges).length > 0
                ? { changes: detachChanges }
                : {}),
            },
            timezone: displayTimezone,
          });
          if (
            !plan.requires_explicit_confirmation &&
            (!plan.warnings || plan.warnings.length === 0)
          ) {
            await handleConfirmPlan(plan, "detach");
            return;
          }
          setScopeFlow({
            isOpen: true,
            operation: "detach",
            pendingChanges: detachChanges,
            allowedScopes: ["this"],
            disabledReasons: {},
            selectedScope: "this",
            plan,
            isPlanning: false,
            isCommitting: false,
            error: null,
          });
          return;
        }
        if (!recurrenceRule) {
          const stopChanges = { ...changes };
          delete stopChanges.rule_patch;
          const plan = await planOccurrenceMutation({
            occurrenceId: initialTask.id,
            occurrenceRef: initialTask.occurrence_ref,
            expectedVersion: initialTask.version,
            requestBody: {
              operation: "stop_repeating",
              ...(Object.keys(stopChanges).length > 0
                ? { changes: stopChanges }
                : {}),
            },
            timezone: displayTimezone,
          });
          setScopeFlow({
            isOpen: true,
            operation: "stop_repeating",
            pendingChanges: stopChanges,
            allowedScopes: ["following"],
            disabledReasons: {},
            selectedScope: "following",
            plan,
            isPlanning: false,
            isCommitting: false,
            error: null,
          });
          return;
        }
        if (Object.keys(changes).length === 0) {
          setFormError("Make at least one change before saving.");
          return;
        }
        const options = await getOccurrenceEditOptions({
          occurrenceId: initialTask.id,
          occurrenceRef: initialTask.occurrence_ref,
          expectedVersion: initialTask.version,
          changes,
          timezone: displayTimezone,
        });
        const allowed = options?.allowed_scopes || [];
        setScopeFlow({
          isOpen: true,
          operation: "edit",
          pendingChanges: changes,
          allowedScopes: allowed,
          disabledReasons: options?.disabled_reasons || {},
          selectedScope: allowed[0] || "",
          plan: null,
          isPlanning: false,
          isCommitting: false,
          error: null,
        });
        return;
      }
      if (recurrenceRule && draft.scheduleKind !== "unscheduled") {
        const pattern = buildRecurrencePattern();
        if (!pattern) {
          setFormError("Set a valid schedule before saving recurrence.");
          return;
        }
        const signature = JSON.stringify({
          mode: isEdit ? "convert" : "create_series",
          taskId: isEdit ? initialTask.id : null,
          title: trimmedTitle,
          description: draft.description,
          categoryId: draft.categoryId,
          priority: draft.priority,
          effort: draft.effort,
          pattern,
          rule: recurrenceRule,
          reminder: reminderPayload,
        });
        if (
          !pendingKeyRef.current ||
          pendingSignatureRef.current !== signature
        ) {
          pendingKeyRef.current = generateIdempotencyKey();
          pendingSignatureRef.current = signature;
        }
        if (isEdit) {
          const converted = await convertTaskToSeries({
            taskId: initialTask.id,
            expectedVersion: initialTask.version,
            pattern,
            rule: recurrenceRule,
            changes: {
              title: trimmedTitle,
              description: draft.description ? draft.description : null,
              category_id: draft.categoryId || null,
              priority: draft.priority || null,
              effort: draft.effort || null,
              reminder: reminderPayload,
            },
            idempotencyKey: pendingKeyRef.current,
            timezone: displayTimezone,
          });
          pendingKeyRef.current = null;
          pendingSignatureRef.current = null;
          onSaved(converted);
        } else {
          const created = await createSeries({
            title: trimmedTitle,
            description: draft.description || undefined,
            categoryId: draft.categoryId || undefined,
            priority: draft.priority || undefined,
            effort: draft.effort || undefined,
            pattern,
            rule: recurrenceRule,
            reminder: reminderPayload,
            idempotencyKey: pendingKeyRef.current,
            timezone: displayTimezone,
          });
          pendingKeyRef.current = null;
          pendingSignatureRef.current = null;
          onSaved(created);
        }
      } else if (isEdit) {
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
            : "Could not reach the server. Click Create task again to safely retry without duplicating.",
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
    <aside
      role="dialog"
      aria-modal="false"
      aria-labelledby="task-editor-title"
      className={
        inline
          ? "fixed inset-x-3 bottom-3 z-40 flex max-h-[85vh] flex-col gap-5 overflow-y-auto rounded-[24px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-5 shadow-[var(--shadow-high)] lg:static lg:z-auto lg:max-h-none lg:w-[400px] lg:shrink-0 lg:self-start lg:p-6 lg:shadow-[var(--shadow-medium)] xl:w-[420px]"
          : "fixed inset-x-3 bottom-3 z-40 flex max-h-[85vh] flex-col gap-5 overflow-y-auto rounded-[24px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-5 shadow-[var(--shadow-high)] sm:inset-x-auto sm:top-6 sm:right-6 sm:bottom-auto sm:max-h-[calc(100vh-3rem)] sm:w-[440px] sm:p-6"
      }
    >
      {/* Top bar (Figma 45:1564) */}
      <div className="flex items-center justify-between gap-3">
        <h2
          id="task-editor-title"
          className="m-0 text-[20px] leading-[28px] font-medium text-[var(--color-text-primary)]"
        >
          {isEdit
            ? "Edit task"
            : isDuplicate
              ? "Duplicate task"
              : "Create task"}
        </h2>
        <button
          type="button"
          onClick={handleClose}
          disabled={isSubmitting}
          aria-label="Close task editor"
          className="flex h-[32px] w-[32px] cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)]"
        >
          <X size={20} aria-hidden="true" />
        </button>
      </div>

      <form
        onSubmit={handleSubmit}
        noValidate
        aria-label={
          isEdit ? "Edit task" : isDuplicate ? "Duplicate task" : "Create task"
        }
        className="flex flex-col gap-4"
      >
        {formError ? <AlertBanner tone="error">{formError}</AlertBanner> : null}

        {/* Large Figma inline title input + All day checkbox + duration label (Figma 45:1564) */}
        <div className="flex flex-col gap-1">
          <div className="flex items-center justify-between gap-2 border-b border-[var(--color-border-default)] pb-2 focus-within:border-[var(--color-border-focus)]">
            <input
              id="task-title"
              aria-label="Title"
              type="text"
              autoFocus
              maxLength={200}
              placeholder="Task title"
              value={draft.title}
              onChange={(e) => updateField("title", e.target.value)}
              disabled={isSubmitting}
              className="w-full border-0 bg-transparent p-0 text-[18px] leading-[26px] font-medium text-[var(--color-text-primary)] placeholder:text-[var(--color-text-muted)] focus:outline-none"
            />
            {durationLabel ? (
              <span className="shrink-0 text-[12px] leading-[16px] font-medium text-[var(--color-text-secondary)]">
                {durationLabel}
              </span>
            ) : null}
            <label className="flex shrink-0 cursor-pointer items-center gap-1.5 pl-1 text-[13px] leading-[18px] text-[var(--color-text-primary)] select-none">
              <input
                type="checkbox"
                checked={draft.scheduleKind === "all_day"}
                onChange={(e) =>
                  updateField(
                    "scheduleKind",
                    e.target.checked ? "all_day" : "timed",
                  )
                }
                disabled={isSubmitting}
                className="h-[16px] w-[16px] cursor-pointer accent-[var(--color-action-primary)]"
              />
              <span>All day</span>
            </label>
          </div>
          {fieldErrors.title ? (
            <p
              role="alert"
              className="m-0 text-[12px] leading-[16px] font-medium text-[var(--color-status-error-text)]"
            >
              {fieldErrors.title}
            </p>
          ) : null}
        </div>

        {/* Schedule controls (Figma soft pill layout) */}
        <div className="flex flex-col gap-2.5">
          {draft.scheduleKind === "unscheduled" ? (
            <div className="flex items-center justify-between gap-2 rounded-[8px] bg-[var(--color-bg-hover)] px-3 py-2.5">
              <span className="flex items-center gap-2 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
                <Tray size={18} aria-hidden="true" />
                <span>In Inbox (no date)</span>
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => updateField("scheduleKind", "timed")}
                  disabled={isSubmitting}
                  className="cursor-pointer rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-2.5 py-1 text-[12px] font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-bg-default)]"
                >
                  Schedule time
                </button>
                <button
                  type="button"
                  onClick={() => updateField("scheduleKind", "all_day")}
                  disabled={isSubmitting}
                  className="cursor-pointer rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-2.5 py-1 text-[12px] font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-bg-default)]"
                >
                  All day
                </button>
              </div>
            </div>
          ) : (
            <>
              {/* Row 1: Date + All day checkbox */}
              <div className="flex flex-wrap items-center gap-2.5">
                <div className="flex flex-1 items-center gap-2 rounded-[8px] bg-[var(--color-bg-hover)] px-3 py-2">
                  <CalendarBlank
                    size={18}
                    className="shrink-0 text-[var(--color-text-secondary)]"
                    aria-hidden="true"
                  />
                  {draft.scheduleKind === "all_day" ? (
                    <input
                      id="task-all-day-date"
                      aria-label="Date"
                      type="date"
                      value={draft.allDayDate}
                      onChange={(e) =>
                        updateField("allDayDate", e.target.value)
                      }
                      disabled={isSubmitting}
                      className="w-full border-0 bg-transparent text-[14px] text-[var(--color-text-primary)] focus:outline-none"
                    />
                  ) : (
                    <input
                      id="task-start-date"
                      aria-label="Start date"
                      type="date"
                      value={draft.startDate}
                      onChange={(e) => {
                        const next = e.target.value;
                        setDraft((prev) => ({
                          ...prev,
                          startDate: next,
                          dueDate:
                            prev.dueDate === prev.startDate
                              ? next
                              : prev.dueDate,
                        }));
                      }}
                      disabled={isSubmitting}
                      className="w-full border-0 bg-transparent text-[14px] text-[var(--color-text-primary)] focus:outline-none"
                    />
                  )}
                </div>
              </div>
              {fieldErrors.allDayDate ? (
                <p
                  role="alert"
                  className="m-0 text-[12px] font-medium text-[var(--color-status-error-text)]"
                >
                  {fieldErrors.allDayDate}
                </p>
              ) : null}

              {/* Row 2 (timed): Start/End time + End date */}
              {draft.scheduleKind === "timed" ? (
                <div className="flex flex-col gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="flex flex-1 items-center gap-2 rounded-[8px] bg-[var(--color-bg-hover)] px-3 py-2">
                      <Clock
                        size={18}
                        className="shrink-0 text-[var(--color-text-secondary)]"
                        aria-hidden="true"
                      />
                      <input
                        id="task-start-time"
                        aria-label="Start time"
                        type="time"
                        value={draft.startTime}
                        onChange={(e) =>
                          updateField("startTime", e.target.value)
                        }
                        disabled={isSubmitting}
                        className="border-0 bg-transparent text-[14px] text-[var(--color-text-primary)] focus:outline-none"
                      />
                      <span className="text-[var(--color-text-muted)]">–</span>
                      <input
                        id="task-due-time"
                        aria-label="End time"
                        type="time"
                        value={draft.dueTime}
                        onChange={(e) => updateField("dueTime", e.target.value)}
                        disabled={isSubmitting}
                        className="border-0 bg-transparent text-[14px] text-[var(--color-text-primary)] focus:outline-none"
                      />
                    </div>
                    <div className="flex items-center gap-1.5 rounded-[8px] bg-[var(--color-bg-hover)] px-2.5 py-2">
                      <span className="text-[12px] text-[var(--color-text-muted)]">
                        End
                      </span>
                      <input
                        id="task-due-date"
                        aria-label="End date"
                        type="date"
                        value={draft.dueDate}
                        onChange={(e) => updateField("dueDate", e.target.value)}
                        disabled={isSubmitting}
                        className="border-0 bg-transparent text-[13px] text-[var(--color-text-primary)] focus:outline-none"
                      />
                    </div>
                  </div>
                  {fieldErrors.startTime ? (
                    <p
                      role="alert"
                      className="m-0 text-[12px] font-medium text-[var(--color-status-error-text)]"
                    >
                      {fieldErrors.startTime}
                    </p>
                  ) : null}
                  {fieldErrors.dueTime ? (
                    <p
                      role="alert"
                      className="m-0 text-[12px] font-medium text-[var(--color-status-error-text)]"
                    >
                      {fieldErrors.dueTime}
                    </p>
                  ) : null}
                </div>
              ) : null}

              {/* Row 3: Reminder pill + Figma ReminderSelector (28:1180) */}
              <div className="flex flex-col gap-2">
                <button
                  type="button"
                  onClick={() => setShowReminderSelector((prev) => !prev)}
                  disabled={isSubmitting}
                  aria-expanded={showReminderSelector}
                  aria-label="Reminder"
                  className="flex h-[40px] w-full cursor-pointer items-center justify-between gap-2 rounded-[8px] border-0 bg-[var(--color-bg-hover)] px-3 text-left text-[14px] text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-bg-default)] disabled:cursor-not-allowed disabled:opacity-60"
                >
                  <span className="flex items-center gap-2">
                    <Bell
                      size={18}
                      className="shrink-0 text-[var(--color-text-secondary)]"
                      aria-hidden="true"
                    />
                    <span>
                      Reminder:{" "}
                      {formatReminderSummary({
                        mode: draft.reminderMode,
                        effective_timing:
                          draft.reminderMode === "custom"
                            ? draft.scheduleKind === "timed"
                              ? {
                                  kind: "timed",
                                  offset_minutes: Number.parseInt(
                                    draft.reminderOffset,
                                    10,
                                  ),
                                }
                              : {
                                  kind: "all_day",
                                  local_time: draft.reminderLocalTime,
                                }
                            : draft.reminderMode === "inherit"
                              ? initialTask?.reminder?.effective_timing || null
                              : null,
                      })}
                    </span>
                  </span>
                  <CaretDown
                    size={16}
                    className="shrink-0 text-[var(--color-text-secondary)]"
                    aria-hidden="true"
                  />
                </button>

                {showReminderSelector ? (
                  <ReminderSelector
                    scheduleKind={draft.scheduleKind}
                    allowInherit={isRecurringEdit}
                    inheritedSummary={
                      initialTask?.reminder?.effective_timing
                        ? formatReminderSummary({
                            mode: "custom",
                            effective_timing:
                              initialTask.reminder.effective_timing,
                          })
                        : "Off"
                    }
                    initialMode={draft.reminderMode}
                    initialOffset={draft.reminderOffset}
                    initialLocalTime={draft.reminderLocalTime}
                    onApply={({ mode: nextMode, offset, localTime }) => {
                      setDraft((prev) => ({
                        ...prev,
                        reminderMode: nextMode,
                        reminderOffset: offset,
                        reminderLocalTime: localTime,
                      }));
                      setShowReminderSelector(false);
                    }}
                    onCancel={() => setShowReminderSelector(false)}
                  />
                ) : null}
              </div>
              {fieldErrors.reminderLocalTime ? (
                <p
                  role="alert"
                  className="m-0 text-[12px] font-medium text-[var(--color-status-error-text)]"
                >
                  {fieldErrors.reminderLocalTime}
                </p>
              ) : null}

              {/* Row 3b: Repeat selector pill (Figma RecurrenceSelector 28:1117) */}
              {isCompletedStandaloneEdit ? (
                <div className="flex items-center gap-2 rounded-[8px] bg-[var(--color-bg-disabled)] px-3 py-2 text-[13px] text-[var(--color-text-muted)]">
                  <Repeat size={18} aria-hidden="true" />
                  <span>
                    Reopen this task before converting it to a recurring series.
                  </span>
                </div>
              ) : (
                <div className="flex flex-col gap-2">
                  <button
                    type="button"
                    onClick={() => setShowRecurrenceSelector((prev) => !prev)}
                    disabled={isSubmitting || !currentPattern}
                    aria-expanded={showRecurrenceSelector}
                    className="flex h-[40px] w-full cursor-pointer items-center justify-between gap-2 rounded-[8px] border-0 bg-[var(--color-bg-hover)] px-3 text-left text-[14px] text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-bg-default)] disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    <span className="flex items-center gap-2">
                      <Repeat
                        size={18}
                        className="shrink-0 text-[var(--color-text-secondary)]"
                        aria-hidden="true"
                      />
                      <span>{formatRecurrenceSummary(recurrenceRule)}</span>
                    </span>
                    <CaretDown
                      size={16}
                      className="shrink-0 text-[var(--color-text-secondary)]"
                      aria-hidden="true"
                    />
                  </button>

                  {showRecurrenceSelector && currentPattern ? (
                    <RecurrenceSelector
                      pattern={currentPattern}
                      initialRule={recurrenceRule}
                      onApply={(nextRule) => {
                        setRecurrenceRule(nextRule);
                        setShowRecurrenceSelector(false);
                      }}
                      onClear={() => {
                        setRecurrenceRule(null);
                        setShowRecurrenceSelector(false);
                      }}
                      onCancel={() => setShowRecurrenceSelector(false)}
                    />
                  ) : null}
                </div>
              )}

              {/* Row 4: Move to Inbox bar (Figma 45:1564) */}
              <button
                type="button"
                onClick={() => updateField("scheduleKind", "unscheduled")}
                disabled={isSubmitting}
                className="flex h-[40px] w-full cursor-pointer items-center gap-2 rounded-[8px] border-0 bg-[var(--color-bg-hover)] px-3 text-left text-[14px] text-[var(--color-text-secondary)] transition-colors hover:text-[var(--color-text-primary)]"
              >
                <Tray size={18} aria-hidden="true" />
                <span>Move to Inbox</span>
              </button>
            </>
          )}
        </div>

        {/* Description textarea (Figma 45:1564) */}
        <div className="flex flex-col gap-1">
          <textarea
            id="task-description"
            aria-label="Description"
            rows={3}
            maxLength={2000}
            placeholder="Add description…"
            value={draft.description}
            onChange={(e) => updateField("description", e.target.value)}
            disabled={isSubmitting}
            className="w-full resize-none rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-2.5 text-[14px] leading-[20px] text-[var(--color-text-primary)] placeholder:text-[var(--color-text-muted)] focus:border-[var(--color-border-focus)] focus:outline-none"
          />
          {fieldErrors.description ? (
            <p
              role="alert"
              className="m-0 text-[12px] font-medium text-[var(--color-status-error-text)]"
            >
              {fieldErrors.description}
            </p>
          ) : null}
        </div>

        {/* Category select (Figma 45:1564) */}
        <select
          id="task-category"
          aria-label="Category"
          value={draft.categoryId}
          onChange={(e) => updateField("categoryId", e.target.value)}
          disabled={isSubmitting}
          className="h-[44px] w-full cursor-pointer rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-0 text-[14px] leading-none text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
        >
          <option value="">No category</option>
          {categories.map((cat) => (
            <option key={cat.id} value={cat.id}>
              {cat.name}
            </option>
          ))}
        </select>

        {/* Collapsible More properties (Figma 45:1564 + 63:4265) */}
        <div className="flex flex-col gap-3">
          <button
            type="button"
            onClick={() => setShowMoreProperties((prev) => !prev)}
            aria-expanded={showMoreProperties}
            className="flex h-[40px] w-full cursor-pointer items-center justify-between rounded-[8px] border-0 bg-[var(--color-bg-hover)] px-3 text-[14px] font-medium text-[var(--color-text-primary)]"
          >
            <span>More properties</span>
            {showMoreProperties ? (
              <CaretUp size={18} aria-hidden="true" />
            ) : (
              <CaretDown size={18} aria-hidden="true" />
            )}
          </button>

          {showMoreProperties ? (
            <div className="flex flex-col gap-3">
              <div
                role="group"
                aria-label="Priority"
                className="flex flex-wrap items-center gap-2"
              >
                {LEVEL_OPTIONS.map((opt) => {
                  const selected = draft.priority === opt.value;
                  return (
                    <button
                      key={`priority-${opt.value || "none"}`}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => updateField("priority", opt.value)}
                      disabled={isSubmitting}
                      className={[
                        "cursor-pointer rounded-full border-0 bg-transparent p-0",
                        selected
                          ? "ring-2 ring-[var(--color-border-focus)] ring-offset-2 ring-offset-[var(--color-bg-surface)]"
                          : "opacity-80 hover:opacity-100",
                      ].join(" ")}
                    >
                      <PriorityBadge priority={opt.value || null} />
                    </button>
                  );
                })}
              </div>

              <div
                role="group"
                aria-label="Effort"
                className="flex flex-wrap items-center gap-2"
              >
                {LEVEL_OPTIONS.map((opt) => {
                  const selected = draft.effort === opt.value;
                  return (
                    <button
                      key={`effort-${opt.value || "none"}`}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => updateField("effort", opt.value)}
                      disabled={isSubmitting}
                      className={[
                        "cursor-pointer rounded-full border-0 bg-transparent p-0",
                        selected
                          ? "ring-2 ring-[var(--color-border-focus)] ring-offset-2 ring-offset-[var(--color-bg-surface)]"
                          : "opacity-80 hover:opacity-100",
                      ].join(" ")}
                    >
                      <EffortBadge effort={opt.value || null} />
                    </button>
                  );
                })}
              </div>
            </div>
          ) : null}
        </div>

        {/* Footer actions */}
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
                : "Create task"}
          </Button>
        </div>
      </form>

      <RecurrenceScopeDialog
        isOpen={scopeFlow.isOpen}
        title={
          scopeFlow.operation === "stop_repeating"
            ? "Stop repeating"
            : scopeFlow.operation === "detach"
              ? "Move to Inbox"
              : "Edit repeating task"
        }
        subtitle="Apply changes to:"
        allowedScopes={scopeFlow.allowedScopes}
        disabledReasons={scopeFlow.disabledReasons}
        selectedScope={scopeFlow.selectedScope}
        onSelectScope={(nextScope) =>
          setScopeFlow((prev) => ({
            ...prev,
            selectedScope: nextScope,
            plan: null,
            error: null,
          }))
        }
        plan={scopeFlow.plan}
        isPlanning={scopeFlow.isPlanning}
        isCommitting={scopeFlow.isCommitting}
        error={scopeFlow.error}
        confirmLabel={
          scopeFlow.operation === "stop_repeating"
            ? "Stop repeating"
            : scopeFlow.operation === "detach"
              ? "Move to Inbox"
              : "Confirm changes"
        }
        destructive={scopeFlow.operation === "stop_repeating"}
        onContinue={handleContinueScope}
        onConfirmPlan={(plan) => handleConfirmPlan(plan)}
        onCancel={() =>
          setScopeFlow((prev) => ({
            ...prev,
            isOpen: false,
            plan: null,
            error: null,
          }))
        }
      />
    </aside>
  );
}
