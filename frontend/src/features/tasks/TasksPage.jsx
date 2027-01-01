import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowsDownUp,
  DotsThree,
  Folder,
  FunnelSimple,
  MagnifyingGlass,
  Plus,
  Repeat,
  SquaresFour,
  X,
} from "@phosphor-icons/react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import { useWorkspaceContext } from "../../app/providers/WorkspaceContextProvider.jsx";
import { useTimeBoundaryRefresh } from "../../hooks/useTimeBoundaryRefresh.js";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import {
  CategoryTag,
  EffortBadge,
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
  fetchActivitiesPage,
  getBrowserTimezone,
  getOverdue,
  getOverview,
  listInboxTasks,
  reopenOccurrence,
  reopenTask,
} from "../../services/api/tasksApi.js";
import {
  activitiesQueryKey,
  categoriesQueryKey,
  inboxQueryKey,
  overdueQueryKey,
  overviewQueryKey,
  taskDetailQueryKey,
} from "../../services/queries/queryClient.js";
import { formatTaskSchedule } from "../../utils/dateUtils.js";
import { computeElapsedProgress } from "../timeline/timelineLayout.js";
import CategoryManagementPanel from "../categories/CategoryManagementPanel.jsx";
import TaskDetailModal from "./TaskDetailModal.jsx";
import TaskEditorModal from "./TaskEditorModal.jsx";

function groupByCategoryOrdered(tasks) {
  const groups = new Map();
  for (const task of tasks) {
    const key = task.category?.id || "__uncategorized__";
    const label = task.category?.name || "Uncategorized";
    if (!groups.has(key)) {
      groups.set(key, {
        key,
        label,
        isUncategorized: !task.category,
        items: [],
      });
    }
    groups.get(key).items.push(task);
  }
  return Array.from(groups.values()).sort((a, b) => {
    if (a.isUncategorized !== b.isUncategorized) {
      return a.isUncategorized ? 1 : -1;
    }
    return a.label.localeCompare(b.label);
  });
}

export default function TasksPage() {
  const { account, authGeneration, logout, handleSessionExpired } = useAuth();
  const {
    saveOriginRoute,
    saveTasksSnapshot,
    getTasksSnapshot,
    saveEditorDraft,
    getEditorDraft,
    clearEditorDraft,
  } = useWorkspaceContext();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const displayTimezone = getBrowserTimezone();

  // Restore valid in-memory tasks filters when returning to bare /tasks within same owner/generation
  const didAttemptRestoreRef = useRef(false);
  useEffect(() => {
    if (didAttemptRestoreRef.current) return;
    didAttemptRestoreRef.current = true;
    if (searchParams.toString() === "") {
      const saved = getTasksSnapshot();
      if (saved?.searchString) {
        setSearchParams(new URLSearchParams(saved.searchString), {
          replace: true,
        });
      }
    }
  }, [getTasksSnapshot, searchParams, setSearchParams]);

  // URL-persisted workspace state for exact context restoration across navigation
  const view = searchParams.get("view") === "inbox" ? "inbox" : "all";
  const urlSearch = searchParams.get("search") || "";
  const categoryFilter = searchParams.get("category") || "all";
  const priorityFilter = searchParams.get("priority") || "all";
  const effortFilter = searchParams.get("effort") || "all";
  const statusFilter = searchParams.get("status") || "all";
  const startDateFilter = searchParams.get("start_date") || "";
  const endDateFilter = searchParams.get("end_date") || "";
  const sortBy = searchParams.get("sort") || "due_at";
  const sortDirection =
    searchParams.get("direction") === "desc" ? "desc" : "asc";
  const groupByCategory = searchParams.get("group") === "category";

  const [searchInput, setSearchInput] = useState(urlSearch);
  const [showFiltersPanel, setShowFiltersPanel] = useState(
    () =>
      priorityFilter !== "all" ||
      effortFilter !== "all" ||
      Boolean(startDateFilter || endDateFilter),
  );
  const [showCategoriesPanel, setShowCategoriesPanel] = useState(false);
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState(null);

  const initialSavedTasksDraft = getEditorDraft("tasks");
  const [editorState, setEditorState] = useState(() =>
    initialSavedTasksDraft
      ? {
          isOpen: true,
          mode: initialSavedTasksDraft.mode || "create",
          task: initialSavedTasksDraft.initialTask || null,
          duplicateDraft: initialSavedTasksDraft.duplicateDraft || null,
          restoredDraft: initialSavedTasksDraft.draft || null,
        }
      : {
          isOpen: false,
          mode: "create",
          task: null,
          duplicateDraft: null,
          restoredDraft: null,
        },
  );

  const searchParamsString = searchParams.toString();
  useEffect(() => {
    const search = searchParamsString ? `?${searchParamsString}` : "";
    saveOriginRoute({ pathname: "/tasks", search, label: "Tasks" });
    saveTasksSnapshot({
      searchString: searchParamsString,
      showFiltersPanel,
    });
  }, [
    searchParamsString,
    showFiltersPanel,
    saveOriginRoute,
    saveTasksSnapshot,
  ]);

  const handleTasksDraftChange = useCallback(
    (nextDraft) => {
      saveEditorDraft("tasks", {
        mode: editorState.mode,
        initialTask: editorState.task,
        duplicateDraft: editorState.duplicateDraft,
        draft: nextDraft,
      });
    },
    [
      editorState.mode,
      editorState.task,
      editorState.duplicateDraft,
      saveEditorDraft,
    ],
  );
  const [togglingTaskId, setTogglingTaskId] = useState(null);
  const [selectedActivity, setSelectedActivity] = useState(null);

  // Completed-task continuation state keyed by current query signature
  const [paginationState, setPaginationState] = useState({
    sig: "",
    extraEntries: [],
    nextCursorOverride: undefined,
    isLoadingMore: false,
    cursorNotice: null,
  });

  const updateUrlParam = (updates) => {
    const next = new URLSearchParams(searchParams);
    for (const [k, v] of Object.entries(updates)) {
      if (v === null || v === undefined || v === "" || v === "all") {
        next.delete(k);
      } else {
        next.set(k, v);
      }
    }
    setSearchParams(next, { replace: true });
  };

  // Debounce search input -> URL -> server query (250ms)
  useEffect(() => {
    if (searchInput === urlSearch) return undefined;
    const handle = window.setTimeout(() => {
      const next = new URLSearchParams(searchParams);
      if (searchInput.trim()) {
        next.set("search", searchInput.trim());
      } else {
        next.delete("search");
      }
      setSearchParams(next, { replace: true });
    }, 250);
    return () => window.clearTimeout(handle);
  }, [searchInput, urlSearch, searchParams, setSearchParams]);

  const activeFilterParams = useMemo(
    () => ({
      search: urlSearch,
      category: categoryFilter,
      priority: priorityFilter,
      effort: effortFilter,
      status:
        statusFilter === "pending" || statusFilter === "completed"
          ? statusFilter
          : "all",
      startDate:
        startDateFilter && endDateFilter && endDateFilter > startDateFilter
          ? startDateFilter
          : "",
      endDate:
        startDateFilter && endDateFilter && endDateFilter > startDateFilter
          ? endDateFilter
          : "",
      sort: sortBy,
      direction: sortDirection,
    }),
    [
      urlSearch,
      categoryFilter,
      priorityFilter,
      effortFilter,
      statusFilter,
      startDateFilter,
      endDateFilter,
      sortBy,
      sortDirection,
    ],
  );

  const querySignature = JSON.stringify({
    view,
    statusFilter,
    displayTimezone,
    ...activeFilterParams,
  });

  const inboxKey = inboxQueryKey(account?.id, authGeneration);
  const categoriesKey = categoriesQueryKey(account?.id, authGeneration);
  const overviewKey = overviewQueryKey(
    account?.id,
    authGeneration,
    displayTimezone,
  );
  const overdueKey = overdueQueryKey(
    account?.id,
    authGeneration,
    displayTimezone,
  );
  const activitiesPageKey = [
    ...activitiesQueryKey(account?.id, authGeneration),
    activeFilterParams,
    displayTimezone,
  ];

  // Authoritative server-filtered, server-sorted Activities page
  const {
    data: activitiesPage,
    isPending: isActivitiesPending,
    isError: isActivitiesError,
    error: activitiesError,
    refetch: refetchActivities,
  } = useQuery({
    queryKey: activitiesPageKey,
    enabled:
      Boolean(account?.id) && view !== "inbox" && statusFilter !== "overdue",
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    queryFn: async ({ signal }) => {
      try {
        return await fetchActivitiesPage({
          timezone: displayTimezone,
          search: activeFilterParams.search,
          category: activeFilterParams.category,
          priority: activeFilterParams.priority,
          effort: activeFilterParams.effort,
          status: activeFilterParams.status,
          startDate: activeFilterParams.startDate,
          endDate: activeFilterParams.endDate,
          sort: activeFilterParams.sort,
          direction: activeFilterParams.direction,
          signal,
        });
      } catch (err) {
        if (isAuthenticationRequiredError(err)) {
          handleSessionExpired();
        }
        throw err;
      }
    },
  });

  // Authoritative Overdue list when statusFilter === "overdue"
  const {
    data: overdueData,
    isPending: isOverduePending,
    isError: isOverdueError,
    error: overdueError,
    refetch: refetchOverdue,
  } = useQuery({
    queryKey: overdueKey,
    enabled:
      Boolean(account?.id) && view !== "inbox" && statusFilter === "overdue",
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    queryFn: async ({ signal }) => {
      try {
        return await getOverdue({ timezone: displayTimezone, signal });
      } catch (err) {
        if (isAuthenticationRequiredError(err)) {
          handleSessionExpired();
        }
        throw err;
      }
    },
  });

  // Authoritative Inbox list
  const {
    data: inboxTasks = [],
    isPending: isInboxPending,
    isError: isInboxError,
    error: inboxError,
    refetch: refetchInbox,
  } = useQuery({
    queryKey: inboxKey,
    enabled: Boolean(account?.id),
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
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

  // Exact workspace-wide counters from GET /api/v1/overview/ (independent of filters!)
  const { data: overviewData } = useQuery({
    queryKey: overviewKey,
    enabled: Boolean(account?.id),
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    queryFn: async ({ signal }) => {
      try {
        return await getOverview({ timezone: displayTimezone, signal });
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

  // Combine page 1 + any loaded completed continuation pages by global `position`
  const mergedActivityTasks = useMemo(() => {
    const baseEntries = Array.isArray(activitiesPage?.results)
      ? activitiesPage.results
      : [];
    const extraEntries =
      paginationState.sig === querySignature
        ? paginationState.extraEntries
        : [];
    const byPos = new Map();
    for (const entry of [...baseEntries, ...extraEntries]) {
      if (entry && typeof entry === "object" && entry.activity) {
        byPos.set(Number.parseInt(entry.position, 10), entry.activity);
      } else if (entry?.id) {
        byPos.set(byPos.size, entry);
      }
    }
    return Array.from(byPos.entries())
      .sort((a, b) => a[0] - b[0])
      .map(([, act]) => act);
  }, [activitiesPage, paginationState, querySignature]);

  const activeNextCursor =
    paginationState.sig === querySignature &&
    paginationState.nextCursorOverride !== undefined
      ? paginationState.nextCursorOverride
      : (activitiesPage?.next_cursor ?? null);

  const cursorNotice =
    paginationState.sig === querySignature
      ? paginationState.cursorNotice
      : null;

  const visibleTasks = useMemo(() => {
    if (view === "inbox") {
      const q = urlSearch.trim().toLowerCase();
      return inboxTasks.filter((task) => {
        if (q) {
          const hay = `${task.title} ${task.description || ""}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        if (categoryFilter === "uncategorized") {
          if (task.category) return false;
        } else if (categoryFilter !== "all") {
          if (task.category?.id !== categoryFilter) return false;
        }
        return true;
      });
    }
    if (statusFilter === "overdue") {
      const raw = Array.isArray(overdueData?.results)
        ? overdueData.results
        : [];
      const q = urlSearch.trim().toLowerCase();
      return raw.filter((task) => {
        if (q) {
          const hay = `${task.title} ${task.description || ""}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        if (categoryFilter === "uncategorized") {
          if (task.category) return false;
        } else if (categoryFilter !== "all") {
          if (task.category?.id !== categoryFilter) return false;
        }
        return true;
      });
    }
    return mergedActivityTasks;
  }, [
    view,
    statusFilter,
    inboxTasks,
    overdueData,
    mergedActivityTasks,
    urlSearch,
    categoryFilter,
  ]);

  const groupedSections = useMemo(() => {
    if (!groupByCategory) {
      return [{ key: "__all__", label: null, items: visibleTasks }];
    }
    return groupByCategoryOrdered(visibleTasks);
  }, [groupByCategory, visibleTasks]);

  const counts = useMemo(() => {
    if (overviewData) {
      return {
        overdue: overviewData.overdue ?? 0,
        completed: overviewData.completed ?? 0,
        pending: overviewData.pending ?? 0,
        inbox: inboxTasks.length,
      };
    }
    // Fallback before overview resolves
    let overdue = 0;
    let completed = 0;
    let pending = 0;
    for (const t of mergedActivityTasks) {
      if (t.status === "completed") completed += 1;
      else if (t.is_overdue) overdue += 1;
      else pending += 1;
    }
    return { overdue, completed, pending, inbox: inboxTasks.length };
  }, [overviewData, inboxTasks, mergedActivityTasks]);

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

  const isLoading =
    view === "inbox"
      ? isInboxPending
      : statusFilter === "overdue"
        ? isOverduePending
        : isActivitiesPending;
  const isError =
    view === "inbox"
      ? isInboxError
      : statusFilter === "overdue"
        ? isOverdueError
        : isActivitiesError;
  const loadError =
    view === "inbox"
      ? inboxError
      : statusFilter === "overdue"
        ? overdueError
        : activitiesError;
  const refetchCurrent =
    view === "inbox"
      ? refetchInbox
      : statusFilter === "overdue"
        ? refetchOverdue
        : refetchActivities;

  const refreshTaskQueries = async (taskId) => {
    setPaginationState({
      sig: querySignature,
      extraEntries: [],
      nextCursorOverride: undefined,
      isLoadingMore: false,
      cursorNotice: null,
    });
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: inboxKey }),
      queryClient.invalidateQueries({
        queryKey: activitiesQueryKey(account?.id, authGeneration),
      }),
      queryClient.invalidateQueries({ queryKey: overviewKey }),
      queryClient.invalidateQueries({ queryKey: overdueKey }),
      queryClient.invalidateQueries({ queryKey: ["timeline", account?.id] }),
      ...(taskId
        ? [
            queryClient.invalidateQueries({
              queryKey: taskDetailQueryKey(account?.id, authGeneration, taskId),
            }),
          ]
        : []),
    ]);
  };

  useTimeBoundaryRefresh(() => {
    queryClient.invalidateQueries({ queryKey: overviewKey });
    queryClient.invalidateQueries({ queryKey: overdueKey });
  }, Boolean(account?.id));

  const handleLoadMoreCompleted = async () => {
    if (!activeNextCursor || paginationState.isLoadingMore) return;
    setPaginationState((prev) => ({
      sig: querySignature,
      extraEntries: prev.sig === querySignature ? prev.extraEntries : [],
      nextCursorOverride:
        prev.sig === querySignature ? prev.nextCursorOverride : undefined,
      isLoadingMore: true,
      cursorNotice: null,
    }));
    try {
      const nextPage = await fetchActivitiesPage({
        timezone: displayTimezone,
        search: activeFilterParams.search,
        category: activeFilterParams.category,
        priority: activeFilterParams.priority,
        effort: activeFilterParams.effort,
        status: activeFilterParams.status,
        startDate: activeFilterParams.startDate,
        endDate: activeFilterParams.endDate,
        sort: activeFilterParams.sort,
        direction: activeFilterParams.direction,
        cursor: activeNextCursor,
      });
      setPaginationState((prev) => ({
        sig: querySignature,
        extraEntries: [
          ...(prev.sig === querySignature ? prev.extraEntries : []),
          ...(Array.isArray(nextPage?.results) ? nextPage.results : []),
        ],
        nextCursorOverride: nextPage?.next_cursor ?? null,
        isLoadingMore: false,
        cursorNotice: null,
      }));
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        handleSessionExpired();
        return;
      }
      if (err?.code === "CURSOR_STALE") {
        setPaginationState({
          sig: querySignature,
          extraEntries: [],
          nextCursorOverride: undefined,
          isLoadingMore: false,
          cursorNotice:
            "Your tasks changed while paging — refreshed from the start.",
        });
        await refetchActivities();
        return;
      }
      setPaginationState((prev) => ({
        ...prev,
        isLoadingMore: false,
        cursorNotice: err?.message || "Unable to load more completed tasks.",
      }));
    }
  };

  const handleSelectView = (nextView) => {
    if (nextView === "inbox") {
      updateUrlParam({ view: "inbox", status: null });
    } else {
      updateUrlParam({ view: null, status: null });
    }
  };

  const handleClearAllFilters = () => {
    setSearchInput("");
    setSearchParams(view === "inbox" ? { view: "inbox" } : {}, {
      replace: true,
    });
  };

  const hasActiveFilters = Boolean(
    urlSearch ||
    categoryFilter !== "all" ||
    priorityFilter !== "all" ||
    effortFilter !== "all" ||
    statusFilter !== "all" ||
    startDateFilter ||
    endDateFilter,
  );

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

  const renderTaskRow = (task) => {
    const isCompleted = task.status === "completed";
    const isToggling = togglingTaskId === task.id;
    const isOngoing =
      !isCompleted &&
      !task.is_overdue &&
      task.schedule?.kind === "timed" &&
      computeElapsedProgress(task.schedule.start_at, task.schedule.due_at) !==
        null;
    return (
      <li
        key={task.id}
        className="grid grid-cols-1 items-center gap-2 rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-4 py-3.5 transition-colors hover:border-[var(--color-border-focus)] hover:bg-[var(--color-bg-hover)] md:grid-cols-[minmax(0,1fr)_180px_140px_110px_40px] md:gap-3"
      >
        <div className="flex min-w-0 items-center gap-3">
          <button
            type="button"
            role="checkbox"
            aria-checked={isCompleted}
            aria-label={
              isCompleted ? `Reopen ${task.title}` : `Complete ${task.title}`
            }
            disabled={isToggling}
            onClick={(e) => handleQuickToggleComplete(e, task)}
            className="flex shrink-0 cursor-pointer items-center justify-center rounded-full border-0 bg-transparent p-0 disabled:opacity-50"
          >
            <TaskCompletionCircle
              status={task.status}
              isOverdue={task.is_overdue}
            />
          </button>

          <button
            type="button"
            onClick={() => openDetail(task)}
            className="flex min-w-0 flex-1 cursor-pointer flex-wrap items-center gap-2 border-0 bg-transparent p-0 text-left"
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
            {task.type === "recurring_occurrence" ? (
              <span
                aria-label="Recurring series"
                className="inline-flex items-center gap-1 rounded-full bg-[var(--color-bg-hover)] px-2 py-0.5 text-[11px] font-medium text-[var(--color-text-secondary)]"
              >
                <Repeat size={12} aria-hidden="true" />
                <span>Repeats</span>
              </span>
            ) : null}
            <PriorityBadge priority={task.priority} />
            <EffortBadge effort={task.effort} />
          </button>
        </div>

        <div className="pl-9 text-[13px] leading-[18px] text-[var(--color-text-secondary)] md:pl-0">
          {formatTaskSchedule(task.schedule, displayTimezone)}
        </div>

        <div className="pl-9 md:pl-0">
          <CategoryTag name={task.category?.name || null} />
        </div>

        <div className="pl-9 md:pl-0">
          <StatusBadge
            status={task.status}
            isOverdue={task.is_overdue}
            isOngoing={isOngoing}
          />
        </div>

        <div className="hidden justify-end md:flex">
          <button
            type="button"
            onClick={() => openDetail(task)}
            aria-label="Task details"
            className="flex h-[32px] w-[32px] cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-muted)] hover:bg-[var(--color-bg-default)] hover:text-[var(--color-text-primary)]"
          >
            <DotsThree size={20} weight="bold" aria-hidden="true" />
          </button>
        </div>
      </li>
    );
  };

  return (
    <div className="flex min-h-screen flex-col bg-[var(--color-bg-default)] text-[var(--color-text-primary)] lg:flex-row">
      <WorkspaceSidebar
        activeNav={view === "inbox" ? "inbox" : "tasks"}
        onSelectView={handleSelectView}
        counts={counts}
        statusFilter={statusFilter}
        onSelectStatusFilter={(nextStatus) => {
          updateUrlParam({
            status: nextStatus === "all" ? null : nextStatus,
            view:
              view === "inbox" && nextStatus !== "all"
                ? null
                : view === "inbox"
                  ? "inbox"
                  : null,
          });
        }}
        onLogout={handleLogout}
        isLoggingOut={isLoggingOut}
      />

      <main className="flex min-w-0 flex-1 flex-col gap-5 px-5 py-6 pb-28 sm:px-8 lg:p-8 lg:pb-28">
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
        {cursorNotice ? (
          <AlertBanner tone="info">{cursorNotice}</AlertBanner>
        ) : null}

        {/* Figma Controls bar (45:250 & 45:2723) */}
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
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              className="w-full border-0 bg-transparent text-[14px] leading-[20px] text-[var(--color-text-primary)] placeholder:text-[var(--color-text-muted)] focus:outline-none"
            />
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Filter by category"
              value={categoryFilter}
              onChange={(e) => updateUrlParam({ category: e.target.value })}
              className="h-[44px] cursor-pointer rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-0 text-[14px] leading-none text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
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
              onChange={(e) => updateUrlParam({ sort: e.target.value })}
              className="h-[44px] cursor-pointer rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-0 text-[14px] leading-none text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
            >
              <option value="due_at">Sort: Due date</option>
              <option value="priority">Sort: Priority</option>
              <option value="effort">Sort: Effort</option>
              <option value="title">Sort: Title</option>
            </select>

            <Button
              type="button"
              variant="secondary"
              onClick={() =>
                updateUrlParam({
                  direction: sortDirection === "asc" ? "desc" : "asc",
                })
              }
              aria-label={`Sort direction: ${sortDirection === "asc" ? "ascending" : "descending"}`}
              className="h-[44px]"
            >
              <ArrowsDownUp size={18} aria-hidden="true" />
              <span>{sortDirection === "asc" ? "Asc" : "Desc"}</span>
            </Button>

            <Button
              type="button"
              variant={groupByCategory ? "primary" : "secondary"}
              onClick={() =>
                updateUrlParam({
                  group: groupByCategory ? null : "category",
                })
              }
              aria-pressed={groupByCategory}
              className="h-[44px]"
            >
              <SquaresFour size={18} aria-hidden="true" />
              <span>Group</span>
            </Button>

            <Button
              type="button"
              variant={showFiltersPanel ? "primary" : "secondary"}
              onClick={() => setShowFiltersPanel((prev) => !prev)}
              aria-expanded={showFiltersPanel}
              className="h-[44px]"
            >
              <FunnelSimple size={18} aria-hidden="true" />
              <span>Filters</span>
            </Button>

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

        {/* Figma Filters panel (45:2723): AND-combined priority, effort, status & date overlap */}
        {showFiltersPanel ? (
          <section
            aria-label="Task filters"
            className="flex flex-wrap items-end gap-3 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 shadow-[var(--shadow-low)]"
          >
            <label className="flex flex-col gap-1 text-[12px] font-medium text-[var(--color-text-secondary)]">
              <span>Priority</span>
              <select
                aria-label="Filter by priority"
                value={priorityFilter}
                onChange={(e) => updateUrlParam({ priority: e.target.value })}
                className="h-[38px] rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-default)] px-2.5 text-[14px] text-[var(--color-text-primary)]"
              >
                <option value="all">Any priority</option>
                <option value="high">High</option>
                <option value="medium">Medium</option>
                <option value="low">Low</option>
                <option value="none">None</option>
              </select>
            </label>

            <label className="flex flex-col gap-1 text-[12px] font-medium text-[var(--color-text-secondary)]">
              <span>Effort</span>
              <select
                aria-label="Filter by effort"
                value={effortFilter}
                onChange={(e) => updateUrlParam({ effort: e.target.value })}
                className="h-[38px] rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-default)] px-2.5 text-[14px] text-[var(--color-text-primary)]"
              >
                <option value="all">Any effort</option>
                <option value="high">High</option>
                <option value="medium">Medium</option>
                <option value="low">Low</option>
                <option value="none">None</option>
              </select>
            </label>

            <label className="flex flex-col gap-1 text-[12px] font-medium text-[var(--color-text-secondary)]">
              <span>Status</span>
              <select
                aria-label="Filter by status"
                value={statusFilter}
                onChange={(e) => updateUrlParam({ status: e.target.value })}
                className="h-[38px] rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-default)] px-2.5 text-[14px] text-[var(--color-text-primary)]"
              >
                <option value="all">Any status</option>
                <option value="pending">Pending</option>
                <option value="completed">Completed</option>
                <option value="overdue">Overdue</option>
              </select>
            </label>

            <label className="flex flex-col gap-1 text-[12px] font-medium text-[var(--color-text-secondary)]">
              <span>From date</span>
              <input
                type="date"
                aria-label="Filter start date"
                value={startDateFilter}
                onChange={(e) => updateUrlParam({ start_date: e.target.value })}
                className="h-[38px] rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-default)] px-2.5 text-[14px] text-[var(--color-text-primary)]"
              />
            </label>

            <label className="flex flex-col gap-1 text-[12px] font-medium text-[var(--color-text-secondary)]">
              <span>Before date</span>
              <input
                type="date"
                aria-label="Filter end date"
                value={endDateFilter}
                onChange={(e) => updateUrlParam({ end_date: e.target.value })}
                className="h-[38px] rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-default)] px-2.5 text-[14px] text-[var(--color-text-primary)]"
              />
            </label>

            {hasActiveFilters ? (
              <Button
                type="button"
                variant="secondary"
                onClick={handleClearAllFilters}
                className="h-[38px]"
              >
                Clear filters
              </Button>
            ) : null}
          </section>
        ) : null}

        {/* Inline collapsible Category Management panel */}
        {showCategoriesPanel ? (
          <div className="relative">
            <button
              type="button"
              onClick={() => setShowCategoriesPanel(false)}
              aria-label="Close categories panel"
              className="absolute top-4 right-4 z-10 flex h-[32px] w-[32px] cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)]"
            >
              <X size={18} aria-hidden="true" />
            </button>
            <CategoryManagementPanel />
          </div>
        ) : null}

        {/* Figma Tasks table card (45:250) */}
        <section
          aria-label={view === "inbox" ? "Inbox tasks" : "All tasks"}
          className="flex flex-col overflow-hidden rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] shadow-[var(--shadow-low)]"
        >
          <div className="hidden grid-cols-[minmax(0,1fr)_180px_140px_110px_40px] items-center gap-3 border-b border-[var(--color-border-default)] px-5 py-3 text-[12px] leading-[16px] font-medium text-[var(--color-text-muted)] md:grid">
            <span>Task / priority</span>
            <span>Schedule</span>
            <span>Category</span>
            <span>Status</span>
            <span />
          </div>

          {isLoading ? (
            <div role="status" className="px-5 py-10 text-center">
              <p className="m-0 text-[14px] text-[var(--color-text-secondary)]">
                Loading tasks...
              </p>
            </div>
          ) : isError ? (
            <div className="flex flex-col gap-3 p-5">
              <AlertBanner tone="error">
                {loadError?.message || "Unable to load tasks right now."}
              </AlertBanner>
              <div>
                <Button variant="secondary" onClick={() => refetchCurrent()}>
                  Retry
                </Button>
              </div>
            </div>
          ) : visibleTasks.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-2 px-6 py-12 text-center">
              <p className="m-0 text-[16px] leading-[24px] font-medium text-[var(--color-text-primary)]">
                {hasActiveFilters
                  ? "No matching tasks"
                  : view === "inbox"
                    ? "Your Inbox is clear"
                    : "No tasks found"}
              </p>
              <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
                {hasActiveFilters
                  ? "Try clearing your search or filters."
                  : "Use the + button to create your first task."}
              </p>
              {hasActiveFilters ? (
                <Button
                  type="button"
                  variant="secondary"
                  onClick={handleClearAllFilters}
                >
                  Clear filters
                </Button>
              ) : null}
            </div>
          ) : (
            <div className="flex flex-col">
              {groupedSections.map((group) => (
                <div key={group.key} className="flex flex-col">
                  {group.label ? (
                    <div className="flex items-center justify-between border-b border-[var(--color-border-default)] bg-[var(--color-bg-hover)] px-5 py-2 text-[12px] font-semibold text-[var(--color-text-secondary)]">
                      <span>{group.label}</span>
                      <span>{group.items.length}</span>
                    </div>
                  ) : null}
                  <ul
                    aria-label={
                      group.label ? `${group.label} tasks` : "Tasks list"
                    }
                    className="m-0 flex list-none flex-col gap-3 p-4"
                  >
                    {group.items.map(renderTaskRow)}
                  </ul>
                </div>
              ))}
            </div>
          )}

          {/* Completed pagination continuation control */}
          {view !== "inbox" &&
          statusFilter !== "overdue" &&
          activeNextCursor ? (
            <div className="flex items-center justify-center border-t border-[var(--color-border-default)] px-5 py-3">
              <Button
                type="button"
                variant="secondary"
                disabled={paginationState.isLoadingMore}
                onClick={handleLoadMoreCompleted}
              >
                {paginationState.isLoadingMore
                  ? "Loading more..."
                  : "Load more completed"}
              </Button>
            </div>
          ) : null}

          {!isLoading && !isError && visibleTasks.length > 0 ? (
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--color-border-default)] px-5 py-3 text-[12px] leading-[16px] text-[var(--color-text-muted)]">
              <span>
                {visibleCounts.total}{" "}
                {visibleCounts.total === 1 ? "task" : "tasks"} ·{" "}
                {visibleCounts.completed} completed · {visibleCounts.overdue}{" "}
                overdue · {visibleCounts.pending} pending
              </span>
            </div>
          ) : null}
        </section>

        {/* Figma Floating Action Button with Create task label (45:250) */}
        <div className="fixed right-6 bottom-6 z-30 flex items-center gap-3">
          <span
            aria-hidden="true"
            className="hidden text-[14px] leading-[20px] font-medium text-[var(--color-text-secondary)] sm:inline"
          >
            Create task
          </span>
          <button
            type="button"
            onClick={openCreateEditor}
            aria-label="Create task"
            className="flex h-[56px] w-[56px] cursor-pointer items-center justify-center rounded-[16px] border-0 bg-[var(--color-action-primary)] text-[var(--color-action-on-primary)] shadow-[var(--shadow-high)] transition-colors hover:bg-[var(--color-action-hover)]"
          >
            <Plus size={24} weight="bold" aria-hidden="true" />
          </button>
        </div>

        {/* Task Details Panel */}
        <TaskDetailModal
          taskId={selectedActivity?.id || null}
          activityType={selectedActivity?.type || "task"}
          occurrenceRef={selectedActivity?.occurrenceRef || null}
          onClose={() => setSelectedActivity(null)}
          onEdit={openEditFromDetail}
          onDuplicate={openDuplicateFromDetail}
          onStatusChanged={async (updated) => {
            if (updated?.occurrence_ref) {
              setSelectedActivity((prev) =>
                prev
                  ? { ...prev, occurrenceRef: updated.occurrence_ref }
                  : prev,
              );
            }
            await refreshTaskQueries(updated?.id || selectedActivity?.id);
          }}
          onDeleted={async (deletedId) => {
            setSelectedActivity(null);
            await refreshTaskQueries(deletedId);
          }}
        />

        {/* Shared Task Editor Modal */}
        {editorState.isOpen ? (
          <TaskEditorModal
            key={`${editorState.mode}:${editorState.task?.id || "new"}:${editorState.task?.version || ""}`}
            isOpen={editorState.isOpen}
            mode={editorState.mode}
            initialTask={editorState.task}
            duplicateDraft={editorState.duplicateDraft}
            restoredDraft={editorState.restoredDraft}
            onDraftChange={handleTasksDraftChange}
            categories={categories}
            onClose={() => {
              clearEditorDraft("tasks");
              setEditorState({
                isOpen: false,
                mode: "create",
                task: null,
                duplicateDraft: null,
                restoredDraft: null,
              });
            }}
            onSaved={async (saved) => {
              clearEditorDraft("tasks");
              await handleTaskSaved(saved);
            }}
            onVersionConflict={() => refreshTaskQueries(editorState.task?.id)}
          />
        ) : null}
      </main>
    </div>
  );
}
