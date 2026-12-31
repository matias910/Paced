import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import {
  CategoryTag,
  PriorityBadge,
  StatusBadge,
  TaskCompletionCircle,
} from "../../components/ui/TaskBadges.jsx";
import WorkspaceSidebar from "../../components/ui/WorkspaceSidebar.jsx";
import {
  isAuthenticationRequiredError,
  isCsrfFailedError,
} from "../../services/api/errors.js";
import {
  getBrowserTimezone,
  listActivities,
  listInboxTasks,
} from "../../services/api/tasksApi.js";
import {
  activitiesQueryKey,
  inboxQueryKey,
} from "../../services/queries/queryClient.js";
import { formatTaskSchedule } from "../../utils/dateUtils.js";

export default function TimelineShellPage() {
  const { account, authGeneration, logout, handleSessionExpired } = useAuth();
  const navigate = useNavigate();
  const displayTimezone = getBrowserTimezone();
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState(null);

  const {
    data: allTasks = [],
    isPending: isActivitiesPending,
    isError: isActivitiesError,
    error: activitiesError,
    refetch: refetchActivities,
  } = useQuery({
    queryKey: activitiesQueryKey(account?.id, authGeneration),
    enabled: Boolean(account?.id),
    queryFn: async ({ signal }) => {
      try {
        return await listActivities({ timezone: displayTimezone, signal });
      } catch (err) {
        if (isAuthenticationRequiredError(err)) {
          handleSessionExpired();
        }
        throw err;
      }
    },
  });

  const { data: inboxTasks = [] } = useQuery({
    queryKey: inboxQueryKey(account?.id, authGeneration),
    enabled: Boolean(account?.id),
    queryFn: async ({ signal }) => {
      try {
        return await listInboxTasks({ timezone: displayTimezone, signal });
      } catch (err) {
        if (isAuthenticationRequiredError(err)) {
          handleSessionExpired();
        }
        throw err;
      }
    },
  });

  const counts = useMemo(() => {
    let overdue = 0;
    let completed = 0;
    let pending = 0;
    for (const t of allTasks) {
      if (t.status === "completed") completed += 1;
      else if (t.is_overdue) overdue += 1;
      else pending += 1;
    }
    return { overdue, completed, pending, inbox: inboxTasks.length };
  }, [allTasks, inboxTasks]);

  const scheduledTasks = useMemo(
    () =>
      allTasks.filter(
        (t) => t.schedule?.kind && t.schedule.kind !== "unscheduled",
      ),
    [allTasks],
  );

  const handleLogout = async () => {
    if (isLoggingOut) {
      return;
    }
    setIsLoggingOut(true);
    setLogoutError(null);
    try {
      await logout();
      navigate("/auth", { replace: true });
    } catch (error) {
      if (isCsrfFailedError(error)) {
        setLogoutError(
          "Your security token expired and has been refreshed. Please click Sign out again.",
        );
      } else {
        setLogoutError(error?.message || "Unable to complete sign-out.");
      }
    } finally {
      setIsLoggingOut(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col bg-[var(--color-bg-default)] text-[var(--color-text-primary)] lg:flex-row">
      <WorkspaceSidebar
        activeNav="timeline"
        counts={counts}
        onLogout={handleLogout}
        isLoggingOut={isLoggingOut}
      />

      <main className="flex min-w-0 flex-1 flex-col gap-6 px-5 py-6 sm:px-8 lg:p-8">
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div className="flex flex-col gap-1">
            <h1 className="m-0 text-[28px] leading-[36px] font-normal text-[var(--color-text-primary)]">
              Timeline
            </h1>
            <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
              Standalone task overview for {account?.email} ({displayTimezone}).
            </p>
          </div>
          <Link
            to="/tasks"
            className="inline-flex h-[40px] items-center justify-center rounded-[12px] bg-[var(--color-action-primary)] px-4 text-[14px] leading-[20px] font-medium text-[var(--color-action-on-primary)] no-underline transition-colors hover:bg-[var(--color-action-hover)]"
          >
            View workspace
          </Link>
        </header>

        {logoutError ? (
          <AlertBanner tone="error">{logoutError}</AlertBanner>
        ) : null}

        {/* Bounded standalone summary cards (real API data only) */}
        <section
          aria-label="Workspace summary"
          className="grid grid-cols-2 gap-3 sm:grid-cols-4"
        >
          <div className="flex flex-col gap-1 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 shadow-[var(--shadow-low)]">
            <span className="text-[12px] font-medium text-[var(--color-text-secondary)]">
              Overdue
            </span>
            <span className="text-[24px] leading-[32px] font-semibold text-[var(--color-status-error-text)]">
              {counts.overdue}
            </span>
          </div>
          <div className="flex flex-col gap-1 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 shadow-[var(--shadow-low)]">
            <span className="text-[12px] font-medium text-[var(--color-text-secondary)]">
              Pending
            </span>
            <span className="text-[24px] leading-[32px] font-semibold text-[var(--color-status-info-text)]">
              {counts.pending}
            </span>
          </div>
          <div className="flex flex-col gap-1 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 shadow-[var(--shadow-low)]">
            <span className="text-[12px] font-medium text-[var(--color-text-secondary)]">
              Completed
            </span>
            <span className="text-[24px] leading-[32px] font-semibold text-[var(--color-status-success-text)]">
              {counts.completed}
            </span>
          </div>
          <div className="flex flex-col gap-1 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 shadow-[var(--shadow-low)]">
            <span className="text-[12px] font-medium text-[var(--color-text-secondary)]">
              Inbox
            </span>
            <span className="text-[24px] leading-[32px] font-semibold text-[var(--color-text-primary)]">
              {counts.inbox}
            </span>
          </div>
        </section>

        {/* Scheduled overview */}
        <section
          aria-labelledby="timeline-scheduled-heading"
          className="flex flex-col gap-3 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-5 shadow-[var(--shadow-low)]"
        >
          <div className="flex items-center justify-between gap-2">
            <h2
              id="timeline-scheduled-heading"
              className="m-0 text-[16px] leading-[24px] font-semibold text-[var(--color-text-primary)]"
            >
              Scheduled tasks
            </h2>
            <Link
              to="/tasks"
              className="text-[13px] font-medium text-[var(--color-action-link)] no-underline hover:underline"
            >
              View all →
            </Link>
          </div>

          {isActivitiesPending ? (
            <p
              role="status"
              className="m-0 py-4 text-[14px] text-[var(--color-text-secondary)]"
            >
              Loading overview...
            </p>
          ) : isActivitiesError ? (
            <div className="flex flex-col gap-3">
              <AlertBanner tone="error">
                {activitiesError?.message || "Unable to load tasks right now."}
              </AlertBanner>
              <div>
                <Button variant="secondary" onClick={() => refetchActivities()}>
                  Retry
                </Button>
              </div>
            </div>
          ) : scheduledTasks.length === 0 ? (
            <p className="m-0 py-4 text-[14px] text-[var(--color-text-secondary)]">
              No scheduled tasks yet. Open Tasks to schedule your day.
            </p>
          ) : (
            <ul className="m-0 flex list-none flex-col divide-y divide-[var(--color-border-default)] p-0">
              {scheduledTasks.slice(0, 8).map((task) => (
                <li
                  key={task.id}
                  className="flex flex-wrap items-center justify-between gap-3 py-2.5"
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    <TaskCompletionCircle
                      status={task.status}
                      isOverdue={task.is_overdue}
                    />
                    <span
                      className={[
                        "truncate text-[14px] font-medium",
                        task.status === "completed"
                          ? "text-[var(--color-text-muted)] line-through"
                          : "text-[var(--color-text-primary)]",
                      ].join(" ")}
                    >
                      {task.title}
                    </span>
                    <PriorityBadge priority={task.priority} />
                  </div>
                  <div className="flex items-center gap-3 text-[13px] text-[var(--color-text-secondary)]">
                    <span>
                      {formatTaskSchedule(task.schedule, displayTimezone)}
                    </span>
                    <CategoryTag name={task.category?.name || null} />
                    <StatusBadge
                      status={task.status}
                      isOverdue={task.is_overdue}
                    />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* Account identity footer card */}
        <section
          aria-label="Account identity"
          className="flex flex-wrap items-center justify-between gap-2 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-5 py-3.5 text-[13px] text-[var(--color-text-secondary)]"
        >
          <span>
            Signed in as{" "}
            <strong className="text-[var(--color-text-primary)]">
              {account?.email}
            </strong>
          </span>
          <span className="text-[12px] text-[var(--color-text-muted)]">
            Account ID: {account?.id}
          </span>
        </section>
      </main>
    </div>
  );
}
