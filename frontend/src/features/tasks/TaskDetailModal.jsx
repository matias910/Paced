import { useEffect, useRef, useState } from "react";
import {
  ArrowCounterClockwise,
  Bell,
  ChartBar,
  CheckCircle,
  Clock,
  Copy,
  Flag,
  Folder,
  Repeat,
  Trash,
  WarningCircle,
  X,
} from "@phosphor-icons/react";
import { useQuery } from "@tanstack/react-query";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import { TaskCompletionCircle } from "../../components/ui/TaskBadges.jsx";
import { bootstrapCsrf } from "../../services/api/authApi.js";
import { generateIdempotencyKey } from "../../services/api/categoriesApi.js";
import {
  isAuthenticationRequiredError,
  isCsrfFailedError,
  isNetworkOrUnavailableError,
} from "../../services/api/errors.js";
import {
  commitOccurrenceDelete,
  completeOccurrence,
  completeTask,
  deleteTask,
  getBrowserTimezone,
  getDuplicateOccurrenceDraft,
  getDuplicateTaskDraft,
  getOccurrence,
  getTask,
  planOccurrenceMutation,
  reopenOccurrence,
  reopenTask,
} from "../../services/api/tasksApi.js";
import { taskDetailQueryKey } from "../../services/queries/queryClient.js";
import {
  formatReminderSummary,
  formatTaskSchedule,
} from "../../utils/dateUtils.js";
import RecurrenceScopeDialog from "./RecurrenceScopeDialog.jsx";
import { formatRecurrenceSummary } from "./RecurrenceSelector.jsx";

function semanticValueTone(level) {
  if (level === "high") return "text-[var(--color-status-error-text)]";
  if (level === "medium") return "text-[var(--color-status-warning-text)]";
  if (level === "low") return "text-[var(--color-status-info-text)]";
  return "text-[var(--color-text-secondary)]";
}

function statusValueTone(status, isOverdue) {
  if (status === "completed") return "text-[var(--color-status-success-text)]";
  if (isOverdue) return "text-[var(--color-status-error-text)]";
  return "text-[var(--color-text-primary)]";
}

export default function TaskDetailModal({
  taskId,
  activityType = "task",
  occurrenceRef = null,
  inline = false,
  onClose,
  onEdit,
  onDeleted,
  onStatusChanged,
  onDuplicate,
}) {
  const { account, authGeneration, handleSessionExpired } = useAuth();
  const displayTimezone = getBrowserTimezone();
  const isOccurrence = activityType === "recurring_occurrence";

  const [actionError, setActionError] = useState(null);
  const [isTogglingStatus, setIsTogglingStatus] = useState(false);
  const [isDuplicating, setIsDuplicating] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [deleteError, setDeleteError] = useState(null);
  const [isDeleting, setIsDeleting] = useState(false);
  const [deleteScopeFlow, setDeleteScopeFlow] = useState({
    isOpen: false,
    selectedScope: "this",
    plan: null,
    isPlanning: false,
    isCommitting: false,
    error: null,
  });
  const pendingDeleteKeyRef = useRef(null);
  const pendingDeleteTargetRef = useRef(null);

  useEffect(() => {
    if (!taskId) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        if (confirmingDelete && !isDeleting) {
          setConfirmingDelete(false);
        } else if (!confirmingDelete) {
          onClose();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [taskId, confirmingDelete, isDeleting, onClose]);

  const {
    data: task,
    isPending,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: [
      ...taskDetailQueryKey(account?.id, authGeneration, taskId),
      activityType,
      occurrenceRef || "",
    ],
    enabled: Boolean(
      account?.id && taskId && (!isOccurrence || Boolean(occurrenceRef)),
    ),
    queryFn: async ({ signal }) => {
      try {
        if (isOccurrence) {
          return await getOccurrence({
            occurrenceId: taskId,
            occurrenceRef,
            timezone: displayTimezone,
            signal,
          });
        }
        return await getTask({ taskId, timezone: displayTimezone, signal });
      } catch (err) {
        if (isAuthenticationRequiredError(err)) {
          handleSessionExpired();
        }
        throw err;
      }
    },
  });

  if (!taskId) {
    return null;
  }

  const statusLabel =
    task?.status === "completed"
      ? "Completed"
      : task?.is_overdue
        ? "Overdue"
        : "Pending";

  const handleToggleStatus = async () => {
    if (!task || isTogglingStatus) return;
    setIsTogglingStatus(true);
    setActionError(null);
    try {
      let updated;
      if (isOccurrence) {
        const activeRef = task.occurrence_ref || occurrenceRef;
        updated =
          task.status === "completed"
            ? await reopenOccurrence({
                occurrenceId: task.id,
                occurrenceRef: activeRef,
                expectedVersion: task.version,
                timezone: displayTimezone,
              })
            : await completeOccurrence({
                occurrenceId: task.id,
                occurrenceRef: activeRef,
                expectedVersion: task.version,
                timezone: displayTimezone,
              });
      } else {
        updated =
          task.status === "completed"
            ? await reopenTask({
                taskId: task.id,
                expectedVersion: task.version,
                timezone: displayTimezone,
              })
            : await completeTask({
                taskId: task.id,
                expectedVersion: task.version,
                timezone: displayTimezone,
              });
      }
      if (onStatusChanged) {
        await onStatusChanged(updated);
      } else {
        await refetch();
      }
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        handleSessionExpired();
        return;
      }
      if (isCsrfFailedError(err)) {
        bootstrapCsrf().catch(() => {});
        setActionError(
          "Your security token expired and has been refreshed. Please try again.",
        );
        return;
      }
      if (err?.code === "VERSION_CONFLICT") {
        setActionError(
          "This task was modified elsewhere. The details have been refreshed.",
        );
        await refetch();
        return;
      }
      setActionError(err?.message || "Unable to update task status.");
    } finally {
      setIsTogglingStatus(false);
    }
  };

  const handleDuplicate = async () => {
    if (!task || isDuplicating || !onDuplicate) return;
    setIsDuplicating(true);
    setActionError(null);
    try {
      const res = isOccurrence
        ? await getDuplicateOccurrenceDraft({
            occurrenceId: task.id,
            occurrenceRef: task.occurrence_ref || occurrenceRef,
            timezone: displayTimezone,
          })
        : await getDuplicateTaskDraft({
            taskId: task.id,
            timezone: displayTimezone,
          });
      if (res?.task) {
        onDuplicate(res.task);
      }
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        handleSessionExpired();
        return;
      }
      setActionError(err?.message || "Unable to load duplicate draft.");
    } finally {
      setIsDuplicating(false);
    }
  };

  const openDeleteConfirm = () => {
    setDeleteError(null);
    pendingDeleteKeyRef.current = null;
    pendingDeleteTargetRef.current = null;
    if (isOccurrence) {
      setDeleteScopeFlow({
        isOpen: true,
        selectedScope: "this",
        plan: null,
        isPlanning: false,
        isCommitting: false,
        error: null,
      });
      return;
    }
    setConfirmingDelete(true);
  };

  const handlePlanOccurrenceDelete = async () => {
    if (!task || deleteScopeFlow.isPlanning) return;
    setDeleteScopeFlow((prev) => ({ ...prev, isPlanning: true, error: null }));
    try {
      const plan = await planOccurrenceMutation({
        occurrenceId: task.id,
        occurrenceRef: task.occurrence_ref || occurrenceRef,
        expectedVersion: task.version,
        requestBody: {
          operation: "delete",
          scope: deleteScopeFlow.selectedScope,
        },
        timezone: displayTimezone,
      });
      setDeleteScopeFlow((prev) => ({ ...prev, plan, isPlanning: false }));
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        handleSessionExpired();
        return;
      }
      setDeleteScopeFlow((prev) => ({
        ...prev,
        isPlanning: false,
        error: err?.message || "Unable to preview delete impact.",
      }));
    }
  };

  const handleConfirmOccurrenceDelete = async (plan) => {
    if (!task || !plan || deleteScopeFlow.isCommitting) return;
    const targetSignature = `delete:${plan.confirmation_token}`;
    if (
      !pendingDeleteKeyRef.current ||
      pendingDeleteTargetRef.current !== targetSignature
    ) {
      pendingDeleteKeyRef.current = generateIdempotencyKey();
      pendingDeleteTargetRef.current = targetSignature;
    }
    setDeleteScopeFlow((prev) => ({
      ...prev,
      isCommitting: true,
      error: null,
    }));
    try {
      await commitOccurrenceDelete({
        occurrenceId: task.id,
        occurrenceRef: task.occurrence_ref || occurrenceRef,
        expectedVersion: plan.expected_version,
        confirmationToken: plan.confirmation_token,
        idempotencyKey: pendingDeleteKeyRef.current,
        timezone: displayTimezone,
      });
      pendingDeleteKeyRef.current = null;
      pendingDeleteTargetRef.current = null;
      setDeleteScopeFlow({
        isOpen: false,
        selectedScope: "this",
        plan: null,
        isPlanning: false,
        isCommitting: false,
        error: null,
      });
      if (onDeleted) {
        await onDeleted(task.id);
      } else {
        onClose();
      }
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        handleSessionExpired();
        return;
      }
      if (isCsrfFailedError(err)) {
        bootstrapCsrf().catch(() => {});
        setDeleteScopeFlow((prev) => ({
          ...prev,
          isCommitting: false,
          error:
            "Your security token expired and has been refreshed. Click Delete again.",
        }));
        return;
      }
      if (err?.code === "VERSION_CONFLICT" || err?.code === "PLAN_STALE") {
        refetch();
      }
      setDeleteScopeFlow((prev) => ({
        ...prev,
        isCommitting: false,
        error: err?.message || "Unable to delete recurring occurrence.",
      }));
    }
  };

  const closeDeleteConfirm = () => {
    if (isDeleting) return;
    setConfirmingDelete(false);
    setDeleteError(null);
    pendingDeleteKeyRef.current = null;
    pendingDeleteTargetRef.current = null;
  };

  const handleConfirmDelete = async () => {
    if (!task || isDeleting) return;

    const targetSignature = `${task.id}:${task.version}`;
    if (
      !pendingDeleteKeyRef.current ||
      pendingDeleteTargetRef.current !== targetSignature
    ) {
      pendingDeleteKeyRef.current = generateIdempotencyKey();
      pendingDeleteTargetRef.current = targetSignature;
    }

    setIsDeleting(true);
    setDeleteError(null);

    try {
      await deleteTask({
        taskId: task.id,
        expectedVersion: task.version,
        idempotencyKey: pendingDeleteKeyRef.current,
      });
      pendingDeleteKeyRef.current = null;
      pendingDeleteTargetRef.current = null;
      setConfirmingDelete(false);
      if (onDeleted) {
        await onDeleted(task.id);
      } else {
        onClose();
      }
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        handleSessionExpired();
        return;
      }
      if (isCsrfFailedError(err)) {
        bootstrapCsrf().catch(() => {});
        setDeleteError(
          "Your security token expired and has been refreshed. Click Delete task again to confirm.",
        );
        return;
      }
      if (isNetworkOrUnavailableError(err)) {
        setDeleteError(
          "Could not reach the server. Click Delete task again to safely retry.",
        );
        return;
      }

      pendingDeleteKeyRef.current = null;
      pendingDeleteTargetRef.current = null;

      if (err?.code === "VERSION_CONFLICT") {
        setDeleteError(
          "This task was modified elsewhere. Close this dialog to review the latest version.",
        );
        refetch();
        return;
      }
      if (err?.code === "RESOURCE_NOT_FOUND") {
        setConfirmingDelete(false);
        if (onDeleted) {
          await onDeleted(task.id);
        } else {
          onClose();
        }
        return;
      }
      setDeleteError(err?.message || "Unable to delete task.");
    } finally {
      setIsDeleting(false);
    }
  };

  return (
    <>
      <aside
        role="dialog"
        aria-modal="false"
        aria-labelledby="task-detail-title"
        className={
          inline
            ? "fixed inset-x-3 bottom-3 z-40 flex max-h-[85vh] flex-col gap-5 overflow-y-auto rounded-[24px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-5 shadow-[var(--shadow-high)] lg:static lg:z-auto lg:max-h-none lg:w-[400px] lg:shrink-0 lg:self-start lg:p-6 lg:shadow-[var(--shadow-medium)] xl:w-[420px]"
            : "fixed inset-x-3 bottom-3 z-40 flex max-h-[85vh] flex-col gap-5 overflow-y-auto rounded-[24px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-5 shadow-[var(--shadow-high)] sm:inset-x-auto sm:top-6 sm:right-6 sm:bottom-auto sm:max-h-[calc(100vh-3rem)] sm:w-[400px] sm:p-6"
        }
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3">
            {task ? (
              <TaskCompletionCircle
                status={task.status}
                isOverdue={task.is_overdue}
              />
            ) : null}
            <h2
              id="task-detail-title"
              className="m-0 truncate text-[20px] leading-[28px] font-medium text-[var(--color-text-primary)]"
            >
              {task ? task.title : "Task details"}
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close task details"
            className="flex h-[32px] w-[32px] shrink-0 cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)]"
          >
            <X size={20} aria-hidden="true" />
          </button>
        </div>

        {actionError ? (
          <AlertBanner tone="error">{actionError}</AlertBanner>
        ) : null}

        {isPending ? (
          <p
            role="status"
            className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]"
          >
            Loading task...
          </p>
        ) : isError ? (
          <div className="flex flex-col gap-3">
            <AlertBanner tone="error">
              {error?.message || "Unable to load task details."}
            </AlertBanner>
            <div>
              <Button variant="secondary" onClick={() => refetch()}>
                Retry
              </Button>
            </div>
          </div>
        ) : task ? (
          <div className="flex flex-col gap-5">
            <ul className="m-0 flex list-none flex-col gap-3.5 p-0 text-[14px] leading-[20px]">
              <li className="flex items-center gap-3 text-[var(--color-text-primary)]">
                <Clock
                  size={20}
                  weight="regular"
                  className="shrink-0 text-[var(--color-text-secondary)]"
                  aria-hidden="true"
                />
                <span>
                  {formatTaskSchedule(task.schedule, displayTimezone)}
                </span>
              </li>

              <li className="flex items-center gap-3 text-[var(--color-text-primary)]">
                <Bell
                  size={20}
                  weight="regular"
                  className="shrink-0 text-[var(--color-text-secondary)]"
                  aria-hidden="true"
                />
                <span>{formatReminderSummary(task.reminder)}</span>
              </li>

              {task.type === "recurring_occurrence" && task.recurrence?.rule ? (
                <li className="flex items-center gap-3 text-[var(--color-text-primary)]">
                  <Repeat
                    size={20}
                    weight="regular"
                    className="shrink-0 text-[var(--color-text-secondary)]"
                    aria-hidden="true"
                  />
                  <span>{formatRecurrenceSummary(task.recurrence.rule)}</span>
                </li>
              ) : null}

              <li className="flex items-center gap-3">
                <WarningCircle
                  size={20}
                  weight="regular"
                  className="shrink-0 text-[var(--color-text-secondary)]"
                  aria-hidden="true"
                />
                <span className="text-[var(--color-text-secondary)]">
                  Status:
                </span>
                <span
                  className={[
                    "font-medium",
                    statusValueTone(task.status, task.is_overdue),
                  ].join(" ")}
                >
                  {statusLabel}
                </span>
              </li>

              <li className="flex items-center gap-3">
                <ChartBar
                  size={20}
                  weight="regular"
                  className="shrink-0 text-[var(--color-text-secondary)]"
                  aria-hidden="true"
                />
                <span className="text-[var(--color-text-secondary)]">
                  Effort:
                </span>
                <span
                  className={[
                    "font-medium capitalize",
                    semanticValueTone(task.effort),
                  ].join(" ")}
                >
                  {task.effort || "None"}
                </span>
              </li>

              <li className="flex items-center gap-3">
                <Flag
                  size={20}
                  weight="regular"
                  className="shrink-0 text-[var(--color-text-secondary)]"
                  aria-hidden="true"
                />
                <span className="text-[var(--color-text-secondary)]">
                  Priority:
                </span>
                <span
                  className={[
                    "font-medium capitalize",
                    semanticValueTone(task.priority),
                  ].join(" ")}
                >
                  {task.priority || "None"}
                </span>
              </li>

              <li className="flex items-center gap-3">
                <Folder
                  size={20}
                  weight="regular"
                  className="shrink-0 text-[var(--color-text-secondary)]"
                  aria-hidden="true"
                />
                <span className="text-[var(--color-text-secondary)]">
                  Category:
                </span>
                <span className="font-medium text-[var(--color-text-primary)]">
                  {task.category ? task.category.name : "No category"}
                </span>
              </li>
            </ul>

            {task.description ? (
              <p className="m-0 border-t border-[var(--color-border-default)] pt-4 whitespace-pre-wrap text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
                {task.description}
              </p>
            ) : (
              <p className="m-0 border-t border-[var(--color-border-default)] pt-4 text-[14px] leading-[20px] italic text-[var(--color-text-muted)]">
                No description
              </p>
            )}
          </div>
        ) : null}

        <div className="flex flex-wrap items-center justify-between gap-2.5 pt-1">
          {task ? (
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleToggleStatus}
                disabled={isTogglingStatus}
                className="inline-flex h-[40px] cursor-pointer items-center gap-1.5 rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 text-[14px] leading-[20px] font-medium text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-bg-hover)] disabled:opacity-60"
              >
                {task.status === "completed" ? (
                  <>
                    <ArrowCounterClockwise size={16} aria-hidden="true" />
                    <span>{isTogglingStatus ? "Updating..." : "Reopen"}</span>
                  </>
                ) : (
                  <>
                    <CheckCircle size={16} aria-hidden="true" />
                    <span>{isTogglingStatus ? "Updating..." : "Complete"}</span>
                  </>
                )}
              </button>

              {onDuplicate ? (
                <button
                  type="button"
                  onClick={handleDuplicate}
                  disabled={isDuplicating}
                  className="inline-flex h-[40px] cursor-pointer items-center gap-1.5 rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 text-[14px] leading-[20px] font-medium text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-bg-hover)] disabled:opacity-60"
                >
                  <Copy size={16} aria-hidden="true" />
                  <span>{isDuplicating ? "Loading..." : "Duplicate"}</span>
                </button>
              ) : null}

              <button
                type="button"
                onClick={openDeleteConfirm}
                aria-label="Delete"
                className="inline-flex h-[40px] cursor-pointer items-center gap-1.5 rounded-[12px] border-0 bg-[var(--color-status-error-bg)] px-3 text-[14px] leading-[20px] font-medium text-[var(--color-status-error-text)] transition-opacity hover:opacity-90"
              >
                <Trash size={16} aria-hidden="true" />
                <span>Delete</span>
              </button>
            </div>
          ) : (
            <span />
          )}

          <div className="flex items-center gap-2">
            <Button type="button" variant="secondary" onClick={onClose}>
              Close
            </Button>
            {task && onEdit ? (
              <Button type="button" onClick={() => onEdit(task)}>
                Edit
              </Button>
            ) : null}
          </div>
        </div>
      </aside>

      {confirmingDelete && task ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
          onClick={(event) => {
            if (event.target === event.currentTarget) {
              closeDeleteConfirm();
            }
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-task-title"
            className="flex w-full max-w-[400px] flex-col gap-4 rounded-[24px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-high)]"
          >
            <div className="flex flex-col gap-1.5">
              <h3
                id="delete-task-title"
                className="m-0 text-[18px] leading-[26px] font-semibold text-[var(--color-text-primary)]"
              >
                Delete task?
              </h3>
              <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
                Permanently delete <strong>{task.title}</strong>? This action
                cannot be undone.
              </p>
            </div>

            {deleteError ? (
              <AlertBanner tone="error">{deleteError}</AlertBanner>
            ) : null}

            <div className="flex items-center justify-end gap-3">
              <Button
                type="button"
                variant="secondary"
                onClick={closeDeleteConfirm}
                disabled={isDeleting}
              >
                Cancel
              </Button>
              <button
                type="button"
                onClick={handleConfirmDelete}
                disabled={isDeleting}
                className="inline-flex h-[40px] cursor-pointer items-center justify-center rounded-[12px] border-0 bg-[var(--color-status-error-bg)] px-4 text-[14px] leading-[20px] font-medium text-[var(--color-status-error-text)] transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {isDeleting ? "Deleting..." : "Delete task"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
      <RecurrenceScopeDialog
        isOpen={deleteScopeFlow.isOpen}
        title="Delete repeating task"
        subtitle="Delete:"
        allowedScopes={["this", "following", "all"]}
        selectedScope={deleteScopeFlow.selectedScope}
        onSelectScope={(nextScope) =>
          setDeleteScopeFlow((prev) => ({
            ...prev,
            selectedScope: nextScope,
            plan: null,
            error: null,
          }))
        }
        plan={deleteScopeFlow.plan}
        isPlanning={deleteScopeFlow.isPlanning}
        isCommitting={deleteScopeFlow.isCommitting}
        error={deleteScopeFlow.error}
        primaryLabel="Continue"
        confirmLabel="Delete"
        destructive
        onContinue={handlePlanOccurrenceDelete}
        onConfirmPlan={handleConfirmOccurrenceDelete}
        onCancel={() =>
          setDeleteScopeFlow((prev) => ({
            ...prev,
            isOpen: false,
            plan: null,
            error: null,
          }))
        }
      />
    </>
  );
}
