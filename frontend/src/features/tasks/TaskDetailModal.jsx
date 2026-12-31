import {
  Bell,
  ChartBar,
  Clock,
  Flag,
  Folder,
  WarningCircle,
  X,
} from "@phosphor-icons/react";
import { useQuery } from "@tanstack/react-query";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import { TaskCompletionCircle } from "../../components/ui/TaskBadges.jsx";
import { isAuthenticationRequiredError } from "../../services/api/errors.js";
import { getBrowserTimezone, getTask } from "../../services/api/tasksApi.js";
import { taskDetailQueryKey } from "../../services/queries/queryClient.js";
import {
  formatReminderSummary,
  formatTaskSchedule,
} from "../../utils/dateUtils.js";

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

export default function TaskDetailModal({ taskId, onClose, onEdit }) {
  const { account, authGeneration, handleSessionExpired } = useAuth();
  const displayTimezone = getBrowserTimezone();

  const {
    data: task,
    isPending,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: taskDetailQueryKey(account?.id, authGeneration, taskId),
    enabled: Boolean(account?.id && taskId),
    queryFn: async ({ signal }) => {
      try {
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

  return (
    <aside
      role="dialog"
      aria-modal="false"
      aria-labelledby="task-detail-title"
      className="fixed top-6 right-6 z-40 flex max-h-[calc(100vh-3rem)] w-[400px] max-w-[calc(100vw-2rem)] flex-col gap-5 overflow-y-auto rounded-[24px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-high)]"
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
              <span>{formatTaskSchedule(task.schedule, displayTimezone)}</span>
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

      <div className="flex items-center justify-end gap-3 pt-1">
        <Button type="button" variant="secondary" onClick={onClose}>
          Close
        </Button>
        {task && onEdit ? (
          <Button type="button" onClick={() => onEdit(task)}>
            Edit
          </Button>
        ) : null}
      </div>
    </aside>
  );
}
