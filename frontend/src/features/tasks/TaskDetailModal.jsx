import { X } from "@phosphor-icons/react";
import { useQuery } from "@tanstack/react-query";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import { isAuthenticationRequiredError } from "../../services/api/errors.js";
import { getBrowserTimezone, getTask } from "../../services/api/tasksApi.js";
import { taskDetailQueryKey } from "../../services/queries/queryClient.js";
import {
  formatReminderSummary,
  formatTaskSchedule,
} from "../../utils/dateUtils.js";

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

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
      onClick={(event) => {
        if (event.target === event.currentTarget) {
          onClose();
        }
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="task-detail-title"
        className="flex w-full max-w-[480px] flex-col gap-4 rounded-[var(--radius-xl)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-high)]"
      >
        <div className="flex items-start justify-between gap-4">
          <h2
            id="task-detail-title"
            className="m-0 text-[20px] leading-[28px] font-semibold text-[var(--color-text-primary)]"
          >
            {task ? task.title : "Task details"}
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close task details"
            className="flex h-[32px] w-[32px] cursor-pointer items-center justify-center rounded-[var(--radius-sm)] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)]"
          >
            <X size={18} aria-hidden="true" />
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
          <div className="flex flex-col gap-4">
            {task.description ? (
              <p className="m-0 whitespace-pre-wrap text-[14px] leading-[20px] text-[var(--color-text-primary)]">
                {task.description}
              </p>
            ) : (
              <p className="m-0 text-[14px] leading-[20px] italic text-[var(--color-text-muted)]">
                No description
              </p>
            )}

            <dl className="m-0 grid grid-cols-2 gap-3 rounded-[var(--radius-md)] border border-[var(--color-border-default)] p-4 text-[13px] leading-[18px]">
              <div>
                <dt className="font-medium text-[var(--color-text-muted)]">
                  Schedule
                </dt>
                <dd className="m-0 mt-0.5 text-[var(--color-text-primary)]">
                  {formatTaskSchedule(task.schedule, displayTimezone)}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-[var(--color-text-muted)]">
                  Reminder
                </dt>
                <dd className="m-0 mt-0.5 text-[var(--color-text-primary)]">
                  {formatReminderSummary(task.reminder)}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-[var(--color-text-muted)]">
                  Category
                </dt>
                <dd className="m-0 mt-0.5 text-[var(--color-text-primary)]">
                  {task.category ? task.category.name : "Uncategorized"}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-[var(--color-text-muted)]">
                  Priority
                </dt>
                <dd className="m-0 mt-0.5 capitalize text-[var(--color-text-primary)]">
                  {task.priority || "None"}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-[var(--color-text-muted)]">
                  Effort
                </dt>
                <dd className="m-0 mt-0.5 capitalize text-[var(--color-text-primary)]">
                  {task.effort || "None"}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-[var(--color-text-muted)]">
                  Status
                </dt>
                <dd className="m-0 mt-0.5 capitalize text-[var(--color-text-primary)]">
                  {task.status}
                  {task.is_overdue ? " (Overdue)" : ""}
                </dd>
              </div>
            </dl>
          </div>
        ) : null}

        <div className="flex items-center justify-end gap-3">
          {task && onEdit ? (
            <Button type="button" onClick={() => onEdit(task)}>
              Edit task
            </Button>
          ) : null}
          <Button type="button" variant="secondary" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
    </div>
  );
}
