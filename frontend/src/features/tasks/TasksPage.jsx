import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import PacedBrandMark from "../../components/ui/PacedBrandMark.jsx";
import TextLink from "../../components/ui/TextLink.jsx";
import ThemeSwitcher from "../../components/ui/ThemeSwitcher.jsx";
import { listCategories } from "../../services/api/categoriesApi.js";
import {
  isAuthenticationRequiredError,
  isCsrfFailedError,
} from "../../services/api/errors.js";
import { listInboxTasks } from "../../services/api/tasksApi.js";
import {
  categoriesQueryKey,
  inboxQueryKey,
} from "../../services/queries/queryClient.js";
import CategoryManagementPanel from "../categories/CategoryManagementPanel.jsx";
import TaskDetailModal from "./TaskDetailModal.jsx";
import TaskEditorModal from "./TaskEditorModal.jsx";

export default function TasksPage() {
  const { account, authGeneration, logout, handleSessionExpired } = useAuth();
  const queryClient = useQueryClient();
  const navigate = useNavigate();

  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState(null);
  const [isEditorOpen, setIsEditorOpen] = useState(false);
  const [selectedTaskId, setSelectedTaskId] = useState(null);

  const inboxKey = inboxQueryKey(account?.id, authGeneration);
  const categoriesKey = categoriesQueryKey(account?.id, authGeneration);

  const {
    data: inboxTasks = [],
    isPending: isInboxPending,
    isError: isInboxError,
    error: inboxError,
    refetch: refetchInbox,
  } = useQuery({
    queryKey: inboxKey,
    enabled: Boolean(account?.id),
    queryFn: async ({ signal }) => {
      try {
        return await listInboxTasks({ signal });
      } catch (err) {
        if (isAuthenticationRequiredError(err)) {
          handleSessionExpired();
        }
        throw err;
      }
    },
  });

  const { data: categories = [] } = useQuery({
    queryKey: categoriesKey,
    enabled: Boolean(account?.id),
    queryFn: async ({ signal }) => {
      try {
        return await listCategories({ signal });
      } catch (err) {
        if (isAuthenticationRequiredError(err)) {
          handleSessionExpired();
        }
        throw err;
      }
    },
  });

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

  const handleTaskCreated = async () => {
    setIsEditorOpen(false);
    await queryClient.invalidateQueries({ queryKey: inboxKey });
  };

  return (
    <div className="flex min-h-screen flex-col bg-[var(--color-bg-default)] text-[var(--color-text-primary)]">
      <header className="flex w-full flex-wrap items-center justify-between gap-3 border-b border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-6 py-4 sm:px-8">
        <div className="flex items-center gap-6">
          <PacedBrandMark />
          <nav
            aria-label="Workspace navigation"
            className="flex items-center gap-4"
          >
            <TextLink to="/timeline">Timeline</TextLink>
            <TextLink to="/tasks" aria-current="page">
              Tasks
            </TextLink>
            <TextLink to="/account">My account</TextLink>
          </nav>
        </div>
        <div className="flex items-center gap-3">
          <ThemeSwitcher />
          <Button
            variant="secondary"
            onClick={handleLogout}
            disabled={isLoggingOut}
          >
            {isLoggingOut ? "Signing out..." : "Sign out"}
          </Button>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-[1040px] flex-1 flex-col gap-6 px-6 py-8 sm:px-8">
        <header className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-col gap-1">
            <h1 className="m-0 text-[28px] leading-[36px] font-semibold text-[var(--color-text-primary)]">
              Tasks
            </h1>
            <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
              Capture unscheduled tasks in your Inbox and organize your
              categories.
            </p>
          </div>
          <Button type="button" onClick={() => setIsEditorOpen(true)}>
            New task
          </Button>
        </header>

        {logoutError ? (
          <AlertBanner tone="error">{logoutError}</AlertBanner>
        ) : null}

        <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_360px]">
          <section
            aria-labelledby="inbox-heading"
            className="flex flex-col gap-4 rounded-[var(--radius-lg)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-low)]"
          >
            <div className="flex items-center justify-between gap-2">
              <div>
                <h2
                  id="inbox-heading"
                  className="m-0 text-[18px] leading-[26px] font-semibold text-[var(--color-text-primary)]"
                >
                  Inbox
                </h2>
                <p className="m-0 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
                  Unscheduled independent tasks
                </p>
              </div>
              <span className="rounded-full bg-[var(--color-bg-hover)] px-2.5 py-0.5 text-[12px] font-medium text-[var(--color-text-secondary)]">
                {inboxTasks.length}
              </span>
            </div>

            {isInboxPending ? (
              <p
                role="status"
                className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]"
              >
                Loading Inbox...
              </p>
            ) : isInboxError ? (
              <div className="flex flex-col gap-3">
                <AlertBanner tone="error">
                  {inboxError?.message ||
                    "Unable to load your Inbox right now. Please try again."}
                </AlertBanner>
                <div>
                  <Button variant="secondary" onClick={() => refetchInbox()}>
                    Retry
                  </Button>
                </div>
              </div>
            ) : inboxTasks.length === 0 ? (
              <div className="rounded-[var(--radius-md)] border border-dashed border-[var(--color-border-default)] p-6 text-center">
                <p className="m-0 text-[14px] leading-[20px] font-medium text-[var(--color-text-primary)]">
                  Your Inbox is empty
                </p>
                <p className="m-0 mt-1 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
                  Click New task to capture an unscheduled task.
                </p>
              </div>
            ) : (
              <ul
                aria-label="Inbox tasks"
                className="m-0 flex list-none flex-col divide-y divide-[var(--color-border-default)] rounded-[var(--radius-md)] border border-[var(--color-border-default)] p-0"
              >
                {inboxTasks.map((task) => (
                  <li key={task.id}>
                    <button
                      type="button"
                      onClick={() => setSelectedTaskId(task.id)}
                      className="flex w-full cursor-pointer flex-col gap-1 border-0 bg-transparent px-4 py-3 text-left transition-colors hover:bg-[var(--color-bg-hover)]"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate text-[14px] leading-[20px] font-medium text-[var(--color-text-primary)]">
                          {task.title}
                        </span>
                        <span className="shrink-0 rounded-full border border-[var(--color-border-default)] px-2 py-0.5 text-[11px] font-medium text-[var(--color-text-secondary)]">
                          {task.category ? task.category.name : "Uncategorized"}
                        </span>
                      </div>
                      {task.priority || task.effort ? (
                        <div className="flex items-center gap-2 text-[12px] leading-[16px] text-[var(--color-text-muted)]">
                          {task.priority ? (
                            <span className="capitalize">
                              Priority: {task.priority}
                            </span>
                          ) : null}
                          {task.effort ? (
                            <span className="capitalize">
                              Effort: {task.effort}
                            </span>
                          ) : null}
                        </div>
                      ) : null}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <CategoryManagementPanel />
        </div>
      </main>

      <TaskEditorModal
        isOpen={isEditorOpen}
        categories={categories}
        onClose={() => setIsEditorOpen(false)}
        onCreated={handleTaskCreated}
      />
      <TaskDetailModal
        taskId={selectedTaskId}
        onClose={() => setSelectedTaskId(null)}
      />
    </div>
  );
}
