import { useMemo, useState } from "react";
import {
  DotsThree,
  Folder,
  MagnifyingGlass,
  Plus,
  Repeat,
  X,
} from "@phosphor-icons/react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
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
import { listCategories } from "../../services/api/categoriesApi.js";
import {
  isAuthenticationRequiredError,
  isCsrfFailedError,
} from "../../services/api/errors.js";
import {
  completeOccurrence,
  completeTask,
  getBrowserTimezone,
  listActivities,
  listInboxTasks,
  reopenOccurrence,
  reopenTask,
} from "../../services/api/tasksApi.js";
import {
  activitiesQueryKey,
  categoriesQueryKey,
  inboxQueryKey,
  taskDetailQueryKey,
} from "../../services/queries/queryClient.js";
import { formatTaskSchedule } from "../../utils/dateUtils.js";
import CategoryManagementPanel from "../categories/CategoryManagementPanel.jsx";
import TaskDetailModal from "./TaskDetailModal.jsx";
import TaskEditorModal from "./TaskEditorModal.jsx";

const PRIORITY_RANK = { high: 0, medium: 1, low: 2, "": 3 };

function scheduleSortKey(task) {
  const s = task.schedule;
  if (!s || s.kind === "unscheduled") return "9999-99-99T99:99:99Z";
  if (s.kind === "all_day") return `${s.date}T00:00:00Z`;
  return s.due_at || s.start_at || "9999-99-99T99:99:99Z";
}

export default function TasksPage() {
  const { account, authGeneration, logout, handleSessionExpired } = useAuth();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const displayTimezone = getBrowserTimezone();

  const view = searchParams.get("view") === "inbox" ? "inbox" : "all";

  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [sortBy, setSortBy] = useState("due_date");
  const [showCategoriesPanel, setShowCategoriesPanel] = useState(false);

  const [editorState, setEditorState] = useState({
    isOpen: false,
    mode: "create",
    task: null,
    duplicateDraft: null,
  });
  const [togglingTaskId, setTogglingTaskId] = useState(null);
  const [selectedActivity, setSelectedActivity] = useState(null);

  const inboxKey = inboxQueryKey(account?.id, authGeneration);
  const activitiesKey = activitiesQueryKey(account?.id, authGeneration);
  const categoriesKey = categoriesQueryKey(account?.id, authGeneration);

  const {
    data: allTasks = [],
    isPending: isActivitiesPending,
    isError: isActivitiesError,
    error: activitiesError,
    refetch: refetchActivities,
  } = useQuery({
    queryKey: activitiesKey,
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
        return await listInboxTasks({ timezone: displayTimezone, signal });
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

  // Workspace-wide counts (Figma sidebar badges)
  const counts = useMemo(() => {
    let overdue = 0;
    let completed = 0;
    let pending = 0;
    for (const t of allTasks) {
      if (t.status === "completed") {
        completed += 1;
      } else if (t.is_overdue) {
        overdue += 1;
      } else {
        pending += 1;
      }
    }
    return { overdue, completed, pending, inbox: inboxTasks.length };
  }, [allTasks, inboxTasks]);

  const baseTasks = view === "inbox" ? inboxTasks : allTasks;
  const isLoading = view === "inbox" ? isInboxPending : isActivitiesPending;
  const isError = view === "inbox" ? isInboxError : isActivitiesError;
  const loadError = view === "inbox" ? inboxError : activitiesError;
  const refetchCurrent = view === "inbox" ? refetchInbox : refetchActivities;

  const visibleTasks = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const filtered = baseTasks.filter((task) => {
      if (q) {
        const hay =
          `${task.title} ${task.description || ""} ${task.category?.name || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      if (categoryFilter === "uncategorized") {
        if (task.category) return false;
      } else if (categoryFilter !== "all") {
        if (task.category?.id !== categoryFilter) return false;
      }
      if (statusFilter === "completed") {
        if (task.status !== "completed") return false;
      } else if (statusFilter === "overdue") {
        if (task.status === "completed" || !task.is_overdue) return false;
      } else if (statusFilter === "pending") {
        if (task.status === "completed" || task.is_overdue) return false;
      }
      return true;
    });

    const sorted = [...filtered];
    if (sortBy === "priority") {
      sorted.sort(
        (a, b) =>
          (PRIORITY_RANK[a.priority || ""] ?? 3) -
          (PRIORITY_RANK[b.priority || ""] ?? 3),
      );
    } else if (sortBy === "title") {
      sorted.sort((a, b) => a.title.localeCompare(b.title));
    } else {
      sorted.sort((a, b) =>
        scheduleSortKey(a).localeCompare(scheduleSortKey(b)),
      );
    }
    return sorted;
  }, [baseTasks, searchQuery, categoryFilter, statusFilter, sortBy]);

  const visibleCounts = useMemo(() => {
    let overdue = 0;
    let completed = 0;
    let pending = 0;
    for (const t of visibleTasks) {
      if (t.status === "completed") completed += 1;
      else if (t.is_overdue) overdue += 1;
      else pending += 1;
    }
    return { total: visibleTasks.length, completed, overdue, pending };
  }, [visibleTasks]);

  const refreshTaskQueries = async (taskId) => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: inboxKey }),
      queryClient.invalidateQueries({ queryKey: activitiesKey }),
      ...(taskId
        ? [
            queryClient.invalidateQueries({
              queryKey: taskDetailQueryKey(account?.id, authGeneration, taskId),
            }),
          ]
        : []),
    ]);
  };

  const handleSelectView = (nextView) => {
    setStatusFilter("all");
    if (nextView === "inbox") {
      setSearchParams({ view: "inbox" });
    } else {
      setSearchParams({});
    }
  };

  const handleLogout = async () => {
    if (isLoggingOut) return;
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

  const handleTaskSaved = async (savedTask) => {
    setEditorState({
      isOpen: false,
      mode: "create",
      task: null,
      duplicateDraft: null,
    });
    await refreshTaskQueries(savedTask?.id);
  };

  const openCreateEditor = () => {
    setSelectedActivity(null);
    setEditorState({
      isOpen: true,
      mode: "create",
      task: null,
      duplicateDraft: null,
    });
  };

  const openDetail = (task) => {
    setEditorState({
      isOpen: false,
      mode: "create",
      task: null,
      duplicateDraft: null,
    });
    setSelectedActivity({
      id: task.id,
      type: task.type || "task",
      occurrenceRef: task.occurrence_ref || null,
    });
  };

  const openEditFromDetail = (task) => {
    setSelectedActivity(null);
    setEditorState({
      isOpen: true,
      mode: "edit",
      task,
      duplicateDraft: null,
    });
  };

  const openDuplicateFromDetail = (draftTask) => {
    setSelectedActivity(null);
    setEditorState({
      isOpen: true,
      mode: "duplicate",
      task: null,
      duplicateDraft: draftTask,
    });
  };

  const handleQuickToggleComplete = async (event, task) => {
    event.stopPropagation();
    if (togglingTaskId) return;
    setTogglingTaskId(task.id);
    try {
      let updated;
      if (task.type === "recurring_occurrence") {
        updated =
          task.status === "completed"
            ? await reopenOccurrence({
                occurrenceId: task.id,
                occurrenceRef: task.occurrence_ref,
                expectedVersion: task.version,
                timezone: displayTimezone,
              })
            : await completeOccurrence({
                occurrenceId: task.id,
                occurrenceRef: task.occurrence_ref,
                expectedVersion: task.version,
                timezone: displayTimezone,
              });
      } else if (task.status === "completed") {
        updated = await reopenTask({
          taskId: task.id,
          expectedVersion: task.version,
          timezone: displayTimezone,
        });
      } else {
        updated = await completeTask({
          taskId: task.id,
          expectedVersion: task.version,
          timezone: displayTimezone,
        });
      }
      if (
        updated &&
        selectedActivity &&
        selectedActivity.id === updated.id &&
        updated.occurrence_ref
      ) {
        setSelectedActivity((prev) =>
          prev ? { ...prev, occurrenceRef: updated.occurrence_ref } : prev,
        );
      }
      await refreshTaskQueries(task.id);
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        handleSessionExpired();
      } else {
        await refreshTaskQueries(task.id);
      }
    } finally {
      setTogglingTaskId(null);
    }
  };

  return (
    <div className="flex min-h-screen flex-col bg-[var(--color-bg-default)] text-[var(--color-text-primary)] lg:flex-row">
      <WorkspaceSidebar
        activeNav={view === "inbox" ? "inbox" : "tasks"}
        onSelectView={handleSelectView}
        counts={counts}
        statusFilter={statusFilter}
        onSelectStatusFilter={(nextStatus) => {
          setStatusFilter(nextStatus);
          if (view === "inbox" && nextStatus !== "all") {
            setSearchParams({});
          }
        }}
        onLogout={handleLogout}
        isLoggingOut={isLoggingOut}
      />

      <main className="flex min-w-0 flex-1 flex-col gap-6 px-5 py-6 pb-28 sm:px-8 lg:p-8 lg:pb-28">
        {/* Page title */}
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div className="flex flex-col gap-1">
            <h1 className="m-0 text-[28px] leading-[36px] font-normal text-[var(--color-text-primary)]">
              {view === "inbox" ? "Inbox" : "Tasks"}
            </h1>
            <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
              {view === "inbox"
                ? "Unscheduled tasks waiting to be planned."
                : "All your tasks, in one place."}
            </p>
          </div>
        </header>

        {logoutError ? (
          <AlertBanner tone="error">{logoutError}</AlertBanner>
        ) : null}

        {/* Figma Controls bar (45:250) */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex h-[44px] w-full items-center gap-2.5 rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3.5 sm:w-[320px] focus-within:border-[var(--color-border-focus)]">
            <MagnifyingGlass
              size={18}
              className="shrink-0 text-[var(--color-text-muted)]"
              aria-hidden="true"
            />
            <input
              type="search"
              aria-label="Search tasks"
              placeholder="Search tasks..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full border-0 bg-transparent text-[14px] leading-[20px] text-[var(--color-text-primary)] placeholder:text-[var(--color-text-muted)] focus:outline-none"
            />
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <select
              aria-label="Filter by category"
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
              className="h-[44px] cursor-pointer rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 text-[14px] text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
            >
              <option value="all">All categories</option>
              <option value="uncategorized">No category</option>
              {categories.map((cat) => (
                <option key={cat.id} value={cat.id}>
                  {cat.name}
                </option>
              ))}
            </select>

            <select
              aria-label="Sort tasks"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
              className="h-[44px] cursor-pointer rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 text-[14px] text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
            >
              <option value="due_date">Sort: Due date</option>
              <option value="priority">Sort: Priority</option>
              <option value="title">Sort: Title</option>
            </select>

            <Button
              type="button"
              variant="secondary"
              onClick={() => setShowCategoriesPanel((prev) => !prev)}
              aria-expanded={showCategoriesPanel}
              className="h-[44px]"
            >
              <Folder size={18} aria-hidden="true" />
              <span>Categories</span>
            </Button>
          </div>
        </div>

        {/* Active filter chip */}
        {statusFilter !== "all" ? (
          <div className="flex items-center gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-[var(--color-bg-hover)] px-3 py-1 text-[12px] font-medium capitalize text-[var(--color-text-primary)]">
              Status: {statusFilter}
              <button
                type="button"
                onClick={() => setStatusFilter("all")}
                aria-label="Clear status filter"
                className="flex cursor-pointer items-center border-0 bg-transparent p-0 text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]"
              >
                <X size={14} aria-hidden="true" />
              </button>
            </span>
          </div>
        ) : null}

        {/* Inline Category Management panel (stays inside /tasks, no separate route) */}
        {showCategoriesPanel ? <CategoryManagementPanel /> : null}

        {/* Unified Figma Task List Card (45:250) */}
        <section
          aria-label={view === "inbox" ? "Inbox tasks" : "All tasks"}
          className="flex flex-col rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 shadow-[var(--shadow-low)]"
        >
          {/* Table Header */}
          <div className="hidden grid-cols-[minmax(0,1fr)_180px_150px_110px] items-center gap-4 border-b border-[var(--color-border-default)] px-2 pb-3 text-[12px] leading-[16px] font-medium text-[var(--color-text-secondary)] md:grid">
            <span>Task / priority</span>
            <span>Schedule</span>
            <span>Category</span>
            <span>Status</span>
          </div>

          {isLoading ? (
            <p
              role="status"
              className="m-0 py-10 text-center text-[14px] leading-[20px] text-[var(--color-text-secondary)]"
            >
              Loading tasks...
            </p>
          ) : isError ? (
            <div className="flex flex-col gap-3 py-6">
              <AlertBanner tone="error">
                {loadError?.message ||
                  "Unable to load your tasks right now. Please try again."}
              </AlertBanner>
              <div>
                <Button variant="secondary" onClick={() => refetchCurrent()}>
                  Retry
                </Button>
              </div>
            </div>
          ) : visibleTasks.length === 0 ? (
            <div className="py-12 text-center">
              <p className="m-0 text-[15px] leading-[22px] font-medium text-[var(--color-text-primary)]">
                {view === "inbox" ? "Your Inbox is empty" : "No tasks found"}
              </p>
              <p className="m-0 mt-1 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
                {searchQuery ||
                categoryFilter !== "all" ||
                statusFilter !== "all"
                  ? "Try clearing your search or filters."
                  : "Click Create task to add your first task."}
              </p>
            </div>
          ) : (
            <ul
              aria-label={view === "inbox" ? "Inbox tasks" : "Tasks list"}
              className="m-0 flex list-none flex-col divide-y divide-[var(--color-border-default)] p-0"
            >
              {visibleTasks.map((task) => {
                const isCompleted = task.status === "completed";
                return (
                  <li
                    key={task.id}
                    className="grid grid-cols-1 items-center gap-2 py-2.5 md:grid-cols-[minmax(0,1fr)_180px_150px_110px] md:gap-4"
                  >
                    {/* Figma TaskRow inner card */}
                    <div className="flex w-full min-w-0 items-center justify-between gap-2 rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-2.5 transition-colors hover:bg-[var(--color-bg-hover)]">
                      <button
                        type="button"
                        role="checkbox"
                        aria-checked={isCompleted}
                        onClick={(e) => handleQuickToggleComplete(e, task)}
                        disabled={togglingTaskId === task.id}
                        aria-label={
                          isCompleted
                            ? `Reopen ${task.title}`
                            : `Complete ${task.title}`
                        }
                        className="flex shrink-0 cursor-pointer items-center justify-center rounded-full border-0 bg-transparent p-0 disabled:opacity-60"
                      >
                        <TaskCompletionCircle
                          status={task.status}
                          isOverdue={task.is_overdue}
                        />
                      </button>
                      <button
                        type="button"
                        onClick={() => openDetail(task)}
                        className="flex min-w-0 flex-1 cursor-pointer items-center justify-between gap-3 border-0 bg-transparent p-0 text-left"
                      >
                        <span
                          className={[
                            "truncate text-[14px] leading-[20px] font-medium",
                            isCompleted
                              ? "text-[var(--color-text-muted)] line-through"
                              : "text-[var(--color-text-primary)]",
                          ].join(" ")}
                        >
                          {task.title}
                        </span>
                        <div className="flex shrink-0 items-center gap-2">
                          {task.type === "recurring_occurrence" ? (
                            <span
                              title="Recurring series"
                              aria-label="Recurring series"
                              className="inline-flex items-center gap-1 rounded-full bg-[var(--color-bg-hover)] px-2 py-0.5 text-[11px] font-medium text-[var(--color-text-secondary)]"
                            >
                              <Repeat size={13} aria-hidden="true" />
                              <span>Repeats</span>
                            </span>
                          ) : null}
                          <PriorityBadge priority={task.priority} />
                          <DotsThree
                            size={20}
                            weight="bold"
                            className="text-[var(--color-text-muted)]"
                            aria-hidden="true"
                          />
                        </div>
                      </button>
                    </div>

                    {/* Schedule column */}
                    <div className="px-1 text-[14px] leading-[20px] text-[var(--color-text-secondary)] md:px-0">
                      {formatTaskSchedule(task.schedule, displayTimezone)}
                    </div>

                    {/* Category column */}
                    <div className="flex items-center px-1 md:px-0">
                      <CategoryTag name={task.category?.name || null} />
                    </div>

                    {/* Status column */}
                    <div className="flex items-center px-1 md:px-0">
                      <StatusBadge
                        status={task.status}
                        isOverdue={task.is_overdue}
                      />
                    </div>
                  </li>
                );
              })}
            </ul>
          )}

          {/* Footer summary inside card (Figma 45:250) */}
          {!isLoading && !isError ? (
            <div className="mt-1 border-t border-[var(--color-border-default)] px-2 pt-3 text-[12px] leading-[16px] text-[var(--color-text-secondary)]">
              {visibleCounts.total}{" "}
              {visibleCounts.total === 1 ? "task" : "tasks"} ·{" "}
              {visibleCounts.completed} completed · {visibleCounts.overdue}{" "}
              overdue · {visibleCounts.pending} pending
            </div>
          ) : null}
        </section>
      </main>

      {/* Figma FloatingActionButton (45:250 bottom-right) */}
      <button
        type="button"
        onClick={openCreateEditor}
        aria-label="Create task"
        className="fixed right-6 bottom-6 z-30 flex cursor-pointer items-center gap-3 border-0 bg-transparent p-0 focus:outline-none lg:right-8 lg:bottom-8"
      >
        <span className="hidden rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-1.5 text-[14px] leading-[20px] font-medium text-[var(--color-text-primary)] shadow-[var(--shadow-low)] sm:inline-block">
          Create task
        </span>
        <span className="flex h-[56px] w-[56px] items-center justify-center rounded-[16px] bg-[var(--color-action-primary)] text-[var(--color-action-on-primary)] shadow-[var(--shadow-medium)] transition-colors hover:bg-[var(--color-action-hover)]">
          <Plus size={24} weight="bold" aria-hidden="true" />
        </span>
      </button>

      {/* Non-modal floating right-side TaskEditor (45:1564 + 63:4265) */}
      {editorState.isOpen ? (
        <TaskEditorModal
          key={`${editorState.mode}-${editorState.task?.id || "new"}-${editorState.task?.version || "0"}-${editorState.duplicateDraft?.title || ""}`}
          isOpen={editorState.isOpen}
          mode={editorState.mode}
          initialTask={editorState.task}
          duplicateDraft={editorState.duplicateDraft}
          categories={categories}
          onClose={() =>
            setEditorState({
              isOpen: false,
              mode: "create",
              task: null,
              duplicateDraft: null,
            })
          }
          onSaved={handleTaskSaved}
          onVersionConflict={() => refreshTaskQueries(editorState.task?.id)}
        />
      ) : null}

      {/* Non-modal floating right-side TaskDetails (26:983) */}
      <TaskDetailModal
        key={
          selectedActivity
            ? `${selectedActivity.type}:${selectedActivity.id}`
            : "none"
        }
        taskId={selectedActivity?.id || null}
        activityType={selectedActivity?.type || "task"}
        occurrenceRef={selectedActivity?.occurrenceRef || null}
        onClose={() => setSelectedActivity(null)}
        onEdit={openEditFromDetail}
        onDuplicate={openDuplicateFromDetail}
        onStatusChanged={async (updatedTask) => {
          if (updatedTask?.occurrence_ref) {
            setSelectedActivity((prev) =>
              prev
                ? { ...prev, occurrenceRef: updatedTask.occurrence_ref }
                : prev,
            );
          }
          await refreshTaskQueries(updatedTask?.id);
        }}
        onDeleted={async (deletedId) => {
          setSelectedActivity(null);
          await refreshTaskQueries(deletedId);
        }}
      />
    </div>
  );
}
