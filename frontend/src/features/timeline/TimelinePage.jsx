import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CalendarBlank,
  CaretLeft,
  CaretRight,
  Clock,
  DotsThree,
  Plus,
  Repeat,
  Tray,
  WarningCircle,
  X,
} from "@phosphor-icons/react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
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
  getBrowserTimezone,
  getOverdue,
  getOverview,
  getTimeline,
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
  timelineQueryKey,
} from "../../services/queries/queryClient.js";
import { formatTaskSchedule } from "../../utils/dateUtils.js";
import TaskDetailModal from "../tasks/TaskDetailModal.jsx";
import TaskEditorModal from "../tasks/TaskEditorModal.jsx";
import {
  addDaysIso,
  buildDayTimelineBuckets,
  computeElapsedProgress,
  formatFreeGapLabel,
  formatLocalTimeRange,
  formatLongDayHeading,
  formatMonthYearTitle,
  formatShortDayHeader,
  formatWeekRangeHeading,
  getMondayOfWeekIso,
  getTodayLocalIso,
  getWeekDatesIso,
} from "./timelineLayout.js";

function isInteractiveTarget(target) {
  if (!target || !(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return (
    tag === "INPUT" ||
    tag === "TEXTAREA" ||
    tag === "SELECT" ||
    target.isContentEditable
  );
}

export default function TimelinePage() {
  const { account, authGeneration, logout, handleSessionExpired } = useAuth();
  const {
    saveOriginRoute,
    saveTimelineSnapshot,
    getTimelineSnapshot,
    saveEditorDraft,
    getEditorDraft,
    clearEditorDraft,
  } = useWorkspaceContext();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const displayTimezone = getBrowserTimezone();
  const todayIso = getTodayLocalIso(displayTimezone);

  const initialTimelineSnapshot = getTimelineSnapshot();
  const initialSavedDraft = getEditorDraft("timeline");

  const [viewMode, setViewMode] = useState(() =>
    initialTimelineSnapshot?.viewMode === "week" ? "week" : "day",
  ); // "day" | "week" ONLY
  const [selectedDate, setSelectedDate] = useState(
    () => initialTimelineSnapshot?.selectedDate || todayIso,
  );
  const [activeDrawer, setActiveDrawer] = useState(
    () => initialTimelineSnapshot?.activeDrawer || null,
  ); // null | "inbox" | "overdue"
  const [selectedActivity, setSelectedActivity] = useState(null);
  const [editorState, setEditorState] = useState(() =>
    initialSavedDraft
      ? {
          isOpen: true,
          mode: initialSavedDraft.mode || "create",
          initialTask: initialSavedDraft.initialTask || null,
          duplicateDraft: initialSavedDraft.duplicateDraft || null,
          restoredDraft: initialSavedDraft.draft || null,
        }
      : {
          isOpen: false,
          mode: "create",
          initialTask: null,
          duplicateDraft: null,
          restoredDraft: null,
        },
  );

  useEffect(() => {
    saveOriginRoute({ pathname: "/timeline", search: "", label: "Timeline" });
    saveTimelineSnapshot({ viewMode, selectedDate, activeDrawer });
  }, [
    viewMode,
    selectedDate,
    activeDrawer,
    saveOriginRoute,
    saveTimelineSnapshot,
  ]);

  const handleTimelineDraftChange = useCallback(
    (nextDraft) => {
      saveEditorDraft("timeline", {
        mode: editorState.mode,
        initialTask: editorState.initialTask,
        duplicateDraft: editorState.duplicateDraft,
        draft: nextDraft,
      });
    },
    [
      editorState.mode,
      editorState.initialTask,
      editorState.duplicateDraft,
      saveEditorDraft,
    ],
  );
  const [togglingId, setTogglingId] = useState(null);
  const [openMenuId, setOpenMenuId] = useState(null);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [actionError, setActionError] = useState(null);
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState(null);

  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 30000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    if (!openMenuId) return undefined;
    const onDocClick = () => setOpenMenuId(null);
    window.addEventListener("click", onDocClick);
    return () => window.removeEventListener("click", onDocClick);
  }, [openMenuId]);

  const mondayIso = useMemo(
    () => getMondayOfWeekIso(selectedDate),
    [selectedDate],
  );
  const weekDates = useMemo(() => getWeekDatesIso(mondayIso), [mondayIso]);

  const rangeStart = viewMode === "week" ? mondayIso : selectedDate;
  const rangeEnd =
    viewMode === "week"
      ? addDaysIso(mondayIso, 7)
      : addDaysIso(selectedDate, 1);

  const {
    data: timelineData,
    isPending: isTimelinePending,
    isError: isTimelineError,
    error: timelineError,
    refetch: refetchTimeline,
  } = useQuery({
    queryKey: timelineQueryKey(
      account?.id,
      authGeneration,
      rangeStart,
      rangeEnd,
      displayTimezone,
    ),
    enabled: Boolean(account?.id),
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    queryFn: async ({ signal }) => {
      try {
        return await getTimeline({
          startDate: rangeStart,
          endDate: rangeEnd,
          timezone: displayTimezone,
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

  const { data: overview } = useQuery({
    queryKey: overviewQueryKey(account?.id, authGeneration, displayTimezone),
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

  const {
    data: inboxTasks = [],
    isPending: isInboxPending,
    isError: isInboxError,
    refetch: refetchInbox,
  } = useQuery({
    queryKey: inboxQueryKey(account?.id, authGeneration),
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

  const {
    data: overdueData,
    isPending: isOverduePending,
    isError: isOverdueError,
    refetch: refetchOverdue,
  } = useQuery({
    queryKey: overdueQueryKey(account?.id, authGeneration, displayTimezone),
    enabled: Boolean(account?.id) && activeDrawer === "overdue",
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

  const { data: categories = [] } = useQuery({
    queryKey: categoriesQueryKey(account?.id, authGeneration),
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

  const timelineItems = useMemo(
    () => (Array.isArray(timelineData?.results) ? timelineData.results : []),
    [timelineData],
  );
  const overdueItems = useMemo(
    () => (Array.isArray(overdueData?.results) ? overdueData.results : []),
    [overdueData],
  );

  const counts = useMemo(
    () => ({
      overdue: overview?.overdue ?? 0,
      completed: overview?.completed ?? 0,
      pending: overview?.pending ?? 0,
      inbox: inboxTasks.length,
    }),
    [overview, inboxTasks],
  );

  const invalidateWorkspace = useCallback(async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["timeline", account?.id] }),
      queryClient.invalidateQueries({ queryKey: ["overview", account?.id] }),
      queryClient.invalidateQueries({ queryKey: ["overdue", account?.id] }),
      queryClient.invalidateQueries({
        queryKey: inboxQueryKey(account?.id, authGeneration),
      }),
      queryClient.invalidateQueries({
        queryKey: activitiesQueryKey(account?.id, authGeneration),
      }),
    ]);
  }, [queryClient, account?.id, authGeneration]);

  useTimeBoundaryRefresh(invalidateWorkspace, Boolean(account?.id));

  const stepRange = (dir) => {
    const delta = viewMode === "week" ? 7 * dir : dir;
    setSelectedDate((prev) => addDaysIso(prev, delta));
  };

  const jumpToday = () => {
    setSelectedDate(getTodayLocalIso(displayTimezone));
  };

  // Keyboard navigation: ArrowLeft / ArrowRight / t (Today) / d (Day) / w (Week) / Escape
  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (editorState.isOpen || selectedActivity) return;
      if (e.key === "Escape" && activeDrawer) {
        setActiveDrawer(null);
        return;
      }
      if (isInteractiveTarget(e.target)) return;
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        const delta = viewMode === "week" ? -7 : -1;
        setSelectedDate((prev) => addDaysIso(prev, delta));
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        const delta = viewMode === "week" ? 7 : 1;
        setSelectedDate((prev) => addDaysIso(prev, delta));
      } else if (e.key === "t" || e.key === "T") {
        e.preventDefault();
        setSelectedDate(getTodayLocalIso(displayTimezone));
      } else if (e.key === "d" || e.key === "D") {
        e.preventDefault();
        setViewMode("day");
      } else if (e.key === "w" || e.key === "W") {
        e.preventDefault();
        setViewMode("week");
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    editorState.isOpen,
    selectedActivity,
    activeDrawer,
    viewMode,
    displayTimezone,
  ]);

  const handleToggleActivityStatus = async (act, event) => {
    event?.stopPropagation();
    if (!act || togglingId) return;
    setTogglingId(act.id);
    setActionError(null);
    try {
      const isOcc = act.type === "recurring_occurrence";
      if (isOcc) {
        if (act.status === "completed") {
          await reopenOccurrence({
            occurrenceId: act.id,
            occurrenceRef: act.occurrence_ref,
            expectedVersion: act.version,
            timezone: displayTimezone,
          });
        } else {
          await completeOccurrence({
            occurrenceId: act.id,
            occurrenceRef: act.occurrence_ref,
            expectedVersion: act.version,
            timezone: displayTimezone,
          });
        }
      } else if (act.status === "completed") {
        await reopenTask({
          taskId: act.id,
          expectedVersion: act.version,
          timezone: displayTimezone,
        });
      } else {
        await completeTask({
          taskId: act.id,
          expectedVersion: act.version,
          timezone: displayTimezone,
        });
      }
      await invalidateWorkspace();
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        handleSessionExpired();
        return;
      }
      setActionError(err?.message || "Unable to update task status.");
    } finally {
      setTogglingId(null);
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

  const dayBuckets = useMemo(
    () => buildDayTimelineBuckets(timelineItems, selectedDate, displayTimezone),
    [timelineItems, selectedDate, displayTimezone],
  );

  const weekBucketsByDate = useMemo(() => {
    const map = {};
    for (const d of weekDates) {
      map[d] = buildDayTimelineBuckets(timelineItems, d, displayTimezone);
    }
    return map;
  }, [timelineItems, weekDates, displayTimezone]);

  const openCreateEditor = () => {
    setSelectedActivity(null);
    setEditorState({
      isOpen: true,
      mode: "create",
      initialTask: null,
      duplicateDraft: null,
    });
  };

  const openDetailFor = (act) => {
    setEditorState({
      isOpen: false,
      mode: "create",
      initialTask: null,
      duplicateDraft: null,
    });
    setSelectedActivity({
      id: act.id,
      type: act.type || "task",
      occurrenceRef: act.occurrence_ref || null,
    });
  };

  const handleSidebarViewSelect = (target) => {
    if (target === "inbox") {
      setActiveDrawer((prev) => (prev === "inbox" ? null : "inbox"));
    } else if (target === "all") {
      navigate("/tasks");
    }
  };

  const handleSidebarStatusSelect = (target) => {
    if (target === "overdue") {
      setActiveDrawer((prev) => (prev === "overdue" ? null : "overdue"));
    } else if (target === "completed" || target === "pending") {
      navigate(`/tasks?status=${target}`);
    } else {
      setActiveDrawer(null);
    }
  };

  const monthHeading = formatMonthYearTitle(selectedDate);

  return (
    <div className="flex min-h-screen flex-col bg-[var(--color-bg-default)] text-[var(--color-text-primary)] lg:flex-row">
      <WorkspaceSidebar
        activeNav={activeDrawer === "inbox" ? "inbox" : "timeline"}
        onSelectView={handleSidebarViewSelect}
        timelineView={viewMode}
        onChangeTimelineView={setViewMode}
        counts={counts}
        statusFilter={activeDrawer === "overdue" ? "overdue" : "all"}
        onSelectStatusFilter={handleSidebarStatusSelect}
        onLogout={handleLogout}
        isLoggingOut={isLoggingOut}
      />

      <main className="relative flex min-w-0 flex-1 flex-col gap-5 px-4 py-5 sm:px-6 lg:px-8 lg:py-6">
        {/* Figma Top Calendar Header */}
        <header className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="m-0 text-[28px] leading-[36px] font-medium text-[var(--color-text-primary)]">
              {monthHeading}
            </h1>
            <span className="rounded-full bg-[var(--color-bg-surface)] px-2.5 py-1 text-[12px] font-medium text-[var(--color-text-secondary)]">
              {displayTimezone}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Prev / Today / Next */}
            <div
              role="group"
              aria-label="Date navigation"
              className="flex items-center gap-1 rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-1"
            >
              <button
                type="button"
                onClick={() => stepRange(-1)}
                aria-label={
                  viewMode === "week" ? "Previous week" : "Previous day"
                }
                className="flex h-[32px] w-[32px] cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]"
              >
                <CaretLeft size={18} aria-hidden="true" />
              </button>
              <button
                type="button"
                onClick={jumpToday}
                className="h-[32px] cursor-pointer rounded-[8px] border-0 bg-transparent px-3 text-[13px] font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]"
              >
                Today
              </button>
              <button
                type="button"
                onClick={() => stepRange(1)}
                aria-label={viewMode === "week" ? "Next week" : "Next day"}
                className="flex h-[32px] w-[32px] cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]"
              >
                <CaretRight size={18} aria-hidden="true" />
              </button>
            </div>

            {/* Day / Week segmented toggle (NO Month, NO 3-Day) */}
            <div
              role="group"
              aria-label="Calendar view mode"
              className="flex items-center rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-1"
            >
              <button
                type="button"
                aria-pressed={viewMode === "day"}
                onClick={() => setViewMode("day")}
                className={[
                  "h-[32px] cursor-pointer rounded-[8px] border-0 px-3 text-[13px] font-medium transition-colors",
                  viewMode === "day"
                    ? "bg-[var(--color-action-primary)] text-[var(--color-action-on-primary)]"
                    : "bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)]",
                ].join(" ")}
              >
                Day
              </button>
              <button
                type="button"
                aria-pressed={viewMode === "week"}
                onClick={() => setViewMode("week")}
                className={[
                  "h-[32px] cursor-pointer rounded-[8px] border-0 px-3 text-[13px] font-medium transition-colors",
                  viewMode === "week"
                    ? "bg-[var(--color-action-primary)] text-[var(--color-action-on-primary)]"
                    : "bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)]",
                ].join(" ")}
              >
                Week
              </button>
            </div>
          </div>
        </header>

        {/* Figma 7-day Monday–Sunday CalendarDay strip */}
        <div
          role="tablist"
          aria-label="Week days"
          className="grid grid-cols-7 gap-1.5 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-2 shadow-[var(--shadow-low)]"
        >
          {weekDates.map((iso) => {
            const { weekday, dayNumber } = formatShortDayHeader(iso);
            const isSelected = iso === selectedDate;
            const isToday = iso === todayIso;
            return (
              <button
                key={iso}
                type="button"
                role="tab"
                aria-selected={isSelected}
                aria-label={`${weekday} ${iso}`}
                onClick={() => setSelectedDate(iso)}
                className={[
                  "flex cursor-pointer flex-col items-center justify-center gap-1 rounded-[12px] border-0 py-2 transition-colors",
                  isSelected
                    ? "bg-[var(--color-action-primary)] text-[var(--color-action-on-primary)]"
                    : "bg-transparent text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]",
                ].join(" ")}
              >
                <span
                  className={[
                    "text-[12px] leading-[16px] font-medium",
                    isSelected
                      ? "text-[var(--color-action-on-primary)] opacity-90"
                      : "text-[var(--color-text-secondary)]",
                  ].join(" ")}
                >
                  {weekday}
                </span>
                <span className="flex h-[28px] w-[28px] items-center justify-center rounded-full text-[14px] font-semibold">
                  {dayNumber}
                </span>
                {isToday ? (
                  <span
                    aria-label="Today"
                    className={[
                      "h-[4px] w-[4px] rounded-full",
                      isSelected
                        ? "bg-[var(--color-action-on-primary)]"
                        : "bg-[var(--color-action-primary)]",
                    ].join(" ")}
                  />
                ) : (
                  <span className="h-[4px] w-[4px]" />
                )}
              </button>
            );
          })}
        </div>

        {logoutError ? (
          <AlertBanner tone="error">{logoutError}</AlertBanner>
        ) : null}
        {actionError ? (
          <AlertBanner tone="error">{actionError}</AlertBanner>
        ) : null}

        {/* Side-by-side main content + inline Task Details / Create & Edit Task (Figma 45:1564) */}
        <div className="flex flex-col gap-6 lg:flex-row lg:items-start">
          <div className="flex min-w-0 flex-1 flex-col gap-4">
            {/* Loading / Error / Day / Week content */}
            {isTimelinePending ? (
              <section
                role="status"
                aria-label="Loading schedule"
                className="flex flex-col gap-3 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-low)]"
              >
                <p className="m-0 text-[14px] font-medium text-[var(--color-text-secondary)]">
                  Loading schedule...
                </p>
                <div className="h-[64px] animate-pulse rounded-[12px] bg-[var(--color-bg-hover)]" />
                <div className="h-[64px] animate-pulse rounded-[12px] bg-[var(--color-bg-hover)]" />
              </section>
            ) : isTimelineError ? (
              <section
                aria-label="Schedule error"
                className="flex flex-col items-start gap-3 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-low)]"
              >
                <AlertBanner tone="error">
                  {timelineError?.message ||
                    "Unable to load your schedule right now."}
                </AlertBanner>
                <Button variant="secondary" onClick={() => refetchTimeline()}>
                  Retry
                </Button>
              </section>
            ) : viewMode === "day" ? (
              /* ================= DAY VIEW (Figma 41:2) ================= */
              (() => {
                const allDayItems = dayBuckets.allDay;
                const timedItemsFlat = dayBuckets.timedClusters.flatMap(
                  (c) => c.items,
                );
                const totalDayTasks =
                  allDayItems.length + timedItemsFlat.length;
                const remainingDayTasks =
                  allDayItems.filter((a) => a.status !== "completed").length +
                  timedItemsFlat.filter(
                    (i) => i.activity.status !== "completed",
                  ).length;

                return (
                  <section
                    aria-label={`Day schedule for ${selectedDate}`}
                    className="flex flex-col gap-4"
                  >
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <h2 className="m-0 text-[28px] leading-[36px] font-normal tracking-[-0.01em] text-[var(--color-text-primary)]">
                        {formatLongDayHeading(selectedDate)}
                      </h2>
                      <span className="text-[13px] leading-[18px] font-medium text-[var(--color-text-secondary)]">
                        {totalDayTasks === 0
                          ? "0 tasks remaining"
                          : `${remainingDayTasks} of ${totalDayTasks} ${totalDayTasks === 1 ? "task" : "tasks"} remaining`}
                      </span>
                    </div>

                    {totalDayTasks === 0 ? (
                      <div className="flex flex-col items-center justify-center gap-3 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-6 py-12 text-center shadow-[var(--shadow-low)]">
                        <CalendarBlank
                          size={36}
                          className="text-[var(--color-text-muted)]"
                          aria-hidden="true"
                        />
                        <div className="flex flex-col gap-1">
                          <p className="m-0 text-[16px] font-medium text-[var(--color-text-primary)]">
                            No tasks scheduled for{" "}
                            {formatLongDayHeading(selectedDate)}
                          </p>
                          <p className="m-0 text-[14px] text-[var(--color-text-secondary)]">
                            Create a task or switch to another day to see your
                            schedule.
                          </p>
                        </div>
                        <Button type="button" onClick={openCreateEditor}>
                          Create task
                        </Button>
                      </div>
                    ) : (
                      <div className="flex flex-col gap-4">
                        {/* All-day row */}
                        {allDayItems.length > 0 ? (
                          <div
                            aria-label="All-day tasks"
                            className="flex flex-col gap-2 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 shadow-[var(--shadow-low)]"
                          >
                            <span className="text-[12px] font-medium text-[var(--color-text-secondary)]">
                              All day
                            </span>
                            <div className="flex flex-col gap-2">
                              {allDayItems.map((act) => (
                                <div
                                  key={act.id}
                                  className={[
                                    "relative flex items-center justify-between gap-3 rounded-[12px] border bg-[var(--color-bg-default)] px-3.5 py-2.5",
                                    act.status !== "completed" && act.is_overdue
                                      ? "border-[var(--color-status-error)]"
                                      : "border-[var(--color-border-default)]",
                                  ].join(" ")}
                                >
                                  <button
                                    type="button"
                                    onClick={() => openDetailFor(act)}
                                    className="flex min-w-0 flex-1 cursor-pointer items-center gap-2.5 border-0 bg-transparent p-0 text-left"
                                  >
                                    <span
                                      className={[
                                        "truncate text-[14px] leading-[20px] font-medium",
                                        act.status === "completed"
                                          ? "text-[var(--color-text-muted)] line-through"
                                          : "text-[var(--color-text-primary)]",
                                      ].join(" ")}
                                    >
                                      {act.title}
                                    </span>
                                    {act.type === "recurring_occurrence" ? (
                                      <Repeat
                                        size={14}
                                        className="shrink-0 text-[var(--color-text-secondary)]"
                                        aria-label="Recurring"
                                      />
                                    ) : null}
                                    <EffortBadge effort={act.effort} />
                                    <PriorityBadge priority={act.priority} />
                                    <CategoryTag
                                      name={act.category?.name || null}
                                    />
                                    <StatusBadge
                                      status={act.status}
                                      isOverdue={act.is_overdue}
                                    />
                                  </button>
                                  <div className="flex shrink-0 items-center gap-1">
                                    <button
                                      type="button"
                                      disabled={togglingId === act.id}
                                      onClick={(e) =>
                                        handleToggleActivityStatus(act, e)
                                      }
                                      aria-label={
                                        act.status === "completed"
                                          ? `Reopen ${act.title}`
                                          : `Complete ${act.title}`
                                      }
                                      className="flex h-[32px] w-[32px] shrink-0 cursor-pointer items-center justify-center rounded-full border-0 bg-transparent p-0 hover:bg-[var(--color-bg-hover)]"
                                    >
                                      <TaskCompletionCircle
                                        status={act.status}
                                        isOverdue={act.is_overdue}
                                      />
                                    </button>
                                    <button
                                      type="button"
                                      aria-label={`More actions for ${act.title}`}
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        setOpenMenuId((prev) =>
                                          prev === act.id ? null : act.id,
                                        );
                                      }}
                                      className="flex h-[32px] w-[32px] shrink-0 cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)]"
                                    >
                                      <DotsThree
                                        size={20}
                                        weight="bold"
                                        aria-hidden="true"
                                      />
                                    </button>
                                  </div>
                                  {openMenuId === act.id ? (
                                    <div
                                      role="menu"
                                      onClick={(e) => e.stopPropagation()}
                                      className="absolute top-12 right-3 z-30 flex min-w-[148px] flex-col rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-1.5 shadow-[var(--shadow-medium)]"
                                    >
                                      <button
                                        type="button"
                                        role="menuitem"
                                        onClick={() => {
                                          setOpenMenuId(null);
                                          setSelectedActivity(null);
                                          setEditorState({
                                            isOpen: true,
                                            mode: "edit",
                                            initialTask: act,
                                            duplicateDraft: null,
                                          });
                                        }}
                                        className="cursor-pointer rounded-[8px] border-0 bg-transparent px-3 py-2 text-left text-[13px] font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]"
                                      >
                                        Edit
                                      </button>
                                      <button
                                        type="button"
                                        role="menuitem"
                                        onClick={() => {
                                          setOpenMenuId(null);
                                          openDetailFor(act);
                                        }}
                                        className="cursor-pointer rounded-[8px] border-0 bg-transparent px-3 py-2 text-left text-[13px] font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]"
                                      >
                                        View details
                                      </button>
                                      <button
                                        type="button"
                                        role="menuitem"
                                        onClick={(e) => {
                                          setOpenMenuId(null);
                                          handleToggleActivityStatus(act, e);
                                        }}
                                        className="cursor-pointer rounded-[8px] border-0 bg-transparent px-3 py-2 text-left text-[13px] font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]"
                                      >
                                        {act.status === "completed"
                                          ? "Reopen"
                                          : "Mark completed"}
                                      </button>
                                    </div>
                                  ) : null}
                                </div>
                              ))}
                            </div>
                          </div>
                        ) : null}

                        {/* Timed overlap-lane clusters with Figma connecting rail (solid / dotted + free time) */}
                        {dayBuckets.timedClusters.length > 0 ? (
                          <div
                            aria-label="Timed schedule"
                            className="flex flex-col"
                          >
                            {dayBuckets.timedClusters.map((cluster, cIdx) => {
                              const first = cluster.items[0];
                              const gutterLabel = first.startsBeforeDay
                                ? "12:00 AM"
                                : formatLocalTimeRange(
                                    first.activity.schedule.start_at,
                                    first.activity.schedule.due_at,
                                    displayTimezone,
                                  ).startLabel;

                              const nextCluster =
                                dayBuckets.timedClusters[cIdx + 1] || null;
                              const gapMs = nextCluster
                                ? nextCluster.startMs - cluster.endMs
                                : null;
                              const freeLabel =
                                gapMs !== null && gapMs > 0
                                  ? formatFreeGapLabel(gapMs)
                                  : "";

                              return (
                                <div
                                  key={`cluster-${cIdx}-${first.activity.id}`}
                                  className="flex flex-col"
                                >
                                  <div
                                    data-overlap-lanes={cluster.laneCount}
                                    className="flex flex-col gap-2 sm:flex-row sm:items-stretch sm:gap-3"
                                  >
                                    <div className="w-[72px] shrink-0 pt-5 text-left text-[12px] leading-[16px] font-medium text-[var(--color-text-muted)] sm:text-right">
                                      {gutterLabel}
                                    </div>

                                    <div
                                      className="grid min-w-0 flex-1 gap-2.5"
                                      style={{
                                        gridTemplateColumns: `repeat(${cluster.laneCount}, minmax(0, 1fr))`,
                                      }}
                                    >
                                      {cluster.items.map((item) => {
                                        const act = item.activity;
                                        const timeMeta = formatLocalTimeRange(
                                          act.schedule.start_at,
                                          act.schedule.due_at,
                                          displayTimezone,
                                        );
                                        const elapsedProgress =
                                          act.status === "pending"
                                            ? computeElapsedProgress(
                                                act.schedule.start_at,
                                                act.schedule.due_at,
                                                nowMs,
                                              )
                                            : null;
                                        const isOngoing =
                                          elapsedProgress !== null;
                                        const isOverdueCard =
                                          act.status !== "completed" &&
                                          act.is_overdue;
                                        const iconTone =
                                          act.status === "completed"
                                            ? "bg-[var(--color-status-success-bg)] text-[var(--color-status-success-text)]"
                                            : isOverdueCard
                                              ? "bg-[var(--color-status-error-bg)] text-[var(--color-status-error-text)]"
                                              : "bg-[var(--color-status-info-bg)] text-[var(--color-status-info-text)]";

                                        return (
                                          <article
                                            key={act.id}
                                            data-lane-index={item.laneIndex}
                                            className={[
                                              "relative flex items-center gap-3 rounded-[16px] border bg-[var(--color-bg-surface)] p-4 shadow-[var(--shadow-low)] transition-colors hover:border-[var(--color-border-focus)]",
                                              isOverdueCard
                                                ? "border-[var(--color-status-error)]"
                                                : "border-[var(--color-border-default)]",
                                            ].join(" ")}
                                          >
                                            {/* Left icon circle with Figma ongoing elapsed fill-up effect */}
                                            <div
                                              data-elapsed-progress={
                                                isOngoing
                                                  ? Math.round(
                                                      elapsedProgress * 100,
                                                    )
                                                  : undefined
                                              }
                                              className={[
                                                "relative flex h-[40px] w-[40px] shrink-0 items-center justify-center overflow-hidden rounded-full",
                                                iconTone,
                                              ].join(" ")}
                                            >
                                              {isOngoing ? (
                                                <span
                                                  aria-hidden="true"
                                                  className="pointer-events-none absolute inset-x-0 bottom-0 bg-[var(--color-status-info)] opacity-35 transition-[height] duration-300"
                                                  style={{
                                                    height: `${Math.round(elapsedProgress * 100)}%`,
                                                  }}
                                                />
                                              ) : null}
                                              <span className="relative z-10 flex items-center justify-center">
                                                {act.type ===
                                                "recurring_occurrence" ? (
                                                  <Repeat
                                                    size={20}
                                                    aria-hidden="true"
                                                  />
                                                ) : (
                                                  <Clock
                                                    size={20}
                                                    aria-hidden="true"
                                                  />
                                                )}
                                              </span>
                                            </div>

                                            <button
                                              type="button"
                                              onClick={() => openDetailFor(act)}
                                              className="flex min-w-0 flex-1 cursor-pointer flex-col gap-1 border-0 bg-transparent p-0 text-left"
                                            >
                                              <span className="text-[12px] leading-[16px] font-medium text-[var(--color-text-secondary)]">
                                                {timeMeta.rangeLabel}
                                                {item.startsBeforeDay
                                                  ? " · Continues from previous day"
                                                  : ""}
                                                {item.endsAfterDay
                                                  ? " · Ends next day"
                                                  : ""}
                                              </span>
                                              <span
                                                className={[
                                                  "truncate text-[14px] leading-[20px] font-medium",
                                                  act.status === "completed"
                                                    ? "text-[var(--color-text-muted)] line-through"
                                                    : "text-[var(--color-text-primary)]",
                                                ].join(" ")}
                                              >
                                                {act.title}
                                              </span>
                                              <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                                                <EffortBadge
                                                  effort={act.effort}
                                                />
                                                <PriorityBadge
                                                  priority={act.priority}
                                                />
                                                <CategoryTag
                                                  name={
                                                    act.category?.name || null
                                                  }
                                                />
                                                <StatusBadge
                                                  status={act.status}
                                                  isOverdue={act.is_overdue}
                                                  isOngoing={isOngoing}
                                                />
                                              </div>
                                            </button>

                                            <div className="flex shrink-0 items-center gap-1">
                                              <button
                                                type="button"
                                                disabled={togglingId === act.id}
                                                onClick={(e) =>
                                                  handleToggleActivityStatus(
                                                    act,
                                                    e,
                                                  )
                                                }
                                                aria-label={
                                                  act.status === "completed"
                                                    ? `Reopen ${act.title}`
                                                    : `Complete ${act.title}`
                                                }
                                                className="flex h-[32px] w-[32px] shrink-0 cursor-pointer items-center justify-center rounded-full border-0 bg-transparent p-0 hover:bg-[var(--color-bg-hover)]"
                                              >
                                                <TaskCompletionCircle
                                                  status={act.status}
                                                  isOverdue={act.is_overdue}
                                                />
                                              </button>
                                              <button
                                                type="button"
                                                aria-label={`More actions for ${act.title}`}
                                                onClick={(e) => {
                                                  e.stopPropagation();
                                                  setOpenMenuId((prev) =>
                                                    prev === act.id
                                                      ? null
                                                      : act.id,
                                                  );
                                                }}
                                                className="flex h-[32px] w-[32px] shrink-0 cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)]"
                                              >
                                                <DotsThree
                                                  size={20}
                                                  weight="bold"
                                                  aria-hidden="true"
                                                />
                                              </button>
                                            </div>

                                            {openMenuId === act.id ? (
                                              <div
                                                role="menu"
                                                onClick={(e) =>
                                                  e.stopPropagation()
                                                }
                                                className="absolute top-14 right-4 z-30 flex min-w-[148px] flex-col rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-1.5 shadow-[var(--shadow-medium)]"
                                              >
                                                <button
                                                  type="button"
                                                  role="menuitem"
                                                  onClick={() => {
                                                    setOpenMenuId(null);
                                                    setSelectedActivity(null);
                                                    setEditorState({
                                                      isOpen: true,
                                                      mode: "edit",
                                                      initialTask: act,
                                                      duplicateDraft: null,
                                                    });
                                                  }}
                                                  className="cursor-pointer rounded-[8px] border-0 bg-transparent px-3 py-2 text-left text-[13px] font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]"
                                                >
                                                  Edit
                                                </button>
                                                <button
                                                  type="button"
                                                  role="menuitem"
                                                  onClick={() => {
                                                    setOpenMenuId(null);
                                                    openDetailFor(act);
                                                  }}
                                                  className="cursor-pointer rounded-[8px] border-0 bg-transparent px-3 py-2 text-left text-[13px] font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]"
                                                >
                                                  View details
                                                </button>
                                                <button
                                                  type="button"
                                                  role="menuitem"
                                                  onClick={(e) => {
                                                    setOpenMenuId(null);
                                                    handleToggleActivityStatus(
                                                      act,
                                                      e,
                                                    );
                                                  }}
                                                  className="cursor-pointer rounded-[8px] border-0 bg-transparent px-3 py-2 text-left text-[13px] font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]"
                                                >
                                                  {act.status === "completed"
                                                    ? "Reopen"
                                                    : "Mark completed"}
                                                </button>
                                              </div>
                                            ) : null}
                                          </article>
                                        );
                                      })}
                                    </div>
                                  </div>

                                  {/* Connecting timeline rail between consecutive tasks (Figma 41:2) */}
                                  {nextCluster ? (
                                    <div className="flex items-center gap-3">
                                      <div className="hidden w-[72px] shrink-0 sm:block" />
                                      <div className="flex items-center gap-3 pl-[35px]">
                                        {gapMs !== null && gapMs > 0 ? (
                                          <>
                                            <span
                                              aria-hidden="true"
                                              className="block h-[40px] border-l-2 border-dashed border-[var(--color-border-default)]"
                                            />
                                            <span className="text-[12px] leading-[16px] font-medium text-[var(--color-text-muted)]">
                                              {freeLabel}
                                            </span>
                                          </>
                                        ) : (
                                          <span
                                            aria-hidden="true"
                                            className="block h-[22px] border-l-2 border-solid border-[var(--color-border-default)]"
                                          />
                                        )}
                                      </div>
                                    </div>
                                  ) : null}
                                </div>
                              );
                            })}
                          </div>
                        ) : null}
                      </div>
                    )}
                  </section>
                );
              })()
            ) : (
              /* ================= WEEK VIEW (Figma 65:3858) ================= */
              (() => {
                const uniqueWeekActs = new Map();
                for (const iso of weekDates) {
                  const b = weekBucketsByDate[iso];
                  if (!b) continue;
                  for (const a of b.allDay) uniqueWeekActs.set(a.id, a);
                  for (const c of b.timedClusters) {
                    for (const it of c.items) {
                      uniqueWeekActs.set(it.activity.id, it.activity);
                    }
                  }
                }
                const totalWeekTasks = uniqueWeekActs.size;
                const completedWeekTasks = Array.from(
                  uniqueWeekActs.values(),
                ).filter((a) => a.status === "completed").length;

                return (
                  <section
                    aria-label={`Week schedule starting ${mondayIso}`}
                    className="flex flex-col gap-4"
                  >
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <h2 className="m-0 text-[28px] leading-[36px] font-normal tracking-[-0.01em] text-[var(--color-text-primary)]">
                        {formatWeekRangeHeading(mondayIso)}
                      </h2>
                      <span className="text-[13px] leading-[18px] font-medium text-[var(--color-text-secondary)]">
                        {totalWeekTasks}{" "}
                        {totalWeekTasks === 1 ? "task" : "tasks"} this week ·{" "}
                        {completedWeekTasks} completed
                      </span>
                    </div>

                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-7">
                      {weekDates.map((iso) => {
                        const { weekday, dayNumber } =
                          formatShortDayHeader(iso);
                        const bucket = weekBucketsByDate[iso] || {
                          allDay: [],
                          timedClusters: [],
                        };
                        const isSelected = iso === selectedDate;
                        const isToday = iso === todayIso;
                        const dayTaskCount =
                          bucket.allDay.length +
                          bucket.timedClusters.reduce(
                            (acc, c) => acc + c.items.length,
                            0,
                          );

                        return (
                          <div
                            key={iso}
                            aria-label={`${weekday} ${iso}`}
                            className={[
                              "flex min-h-[360px] flex-col gap-2 rounded-[16px] border bg-[var(--color-bg-surface)] p-3 shadow-[var(--shadow-low)] lg:min-h-[calc(100vh-290px)]",
                              isSelected
                                ? "border-[var(--color-action-primary)]"
                                : "border-[var(--color-border-default)]",
                            ].join(" ")}
                          >
                            <button
                              type="button"
                              onClick={() => {
                                setSelectedDate(iso);
                                setViewMode("day");
                              }}
                              className="flex cursor-pointer items-center justify-between border-0 border-b border-[var(--color-border-default)] bg-transparent px-1 pb-2 text-left hover:opacity-80"
                            >
                              <span className="text-[12px] font-medium text-[var(--color-text-secondary)]">
                                {dayTaskCount === 0
                                  ? "No tasks"
                                  : `${dayTaskCount} ${dayTaskCount === 1 ? "task" : "tasks"}`}
                              </span>
                              <span
                                className={[
                                  "flex h-[24px] w-[24px] items-center justify-center rounded-full text-[12px] font-semibold lg:hidden",
                                  isToday
                                    ? "bg-[var(--color-action-primary)] text-[var(--color-action-on-primary)]"
                                    : "text-[var(--color-text-primary)]",
                                ].join(" ")}
                              >
                                {dayNumber}
                              </span>
                            </button>

                            {/* All-day chips */}
                            {bucket.allDay.map((act) => (
                              <button
                                key={act.id}
                                type="button"
                                onClick={() => openDetailFor(act)}
                                className={[
                                  "flex w-full cursor-pointer flex-col gap-0.5 rounded-[8px] border-0 p-2 text-left text-[12px] leading-[16px]",
                                  act.status === "completed"
                                    ? "bg-[var(--color-bg-hover)] text-[var(--color-text-muted)]"
                                    : act.is_overdue
                                      ? "bg-[var(--color-status-error-bg)] text-[var(--color-status-error-text)]"
                                      : "bg-[var(--color-status-success-bg)] text-[var(--color-status-success-text)]",
                                ].join(" ")}
                              >
                                <span className="flex items-center justify-between gap-1 font-medium opacity-80">
                                  <span>All day</span>
                                  {act.type === "recurring_occurrence" ? (
                                    <Repeat size={12} aria-hidden="true" />
                                  ) : null}
                                </span>
                                <span
                                  className={[
                                    "truncate text-[13px] font-medium",
                                    act.status === "completed"
                                      ? "line-through"
                                      : "",
                                  ].join(" ")}
                                >
                                  {act.title}
                                </span>
                                <span className="text-[11px] opacity-80">
                                  {act.status === "completed"
                                    ? "Completed"
                                    : act.is_overdue
                                      ? "Overdue"
                                      : "Pending"}
                                </span>
                              </button>
                            ))}

                            {/* Timed overlap clusters */}
                            {bucket.timedClusters.map((cluster, cIdx) => (
                              <div
                                key={`wk-${iso}-${cIdx}`}
                                data-overlap-lanes={cluster.laneCount}
                                className="grid gap-1.5"
                                style={{
                                  gridTemplateColumns: `repeat(${Math.min(cluster.laneCount, 2)}, minmax(0, 1fr))`,
                                }}
                              >
                                {cluster.items.map((item) => {
                                  const act = item.activity;
                                  const timeMeta = formatLocalTimeRange(
                                    act.schedule.start_at,
                                    act.schedule.due_at,
                                    displayTimezone,
                                  );
                                  const isOngoing =
                                    act.status === "pending" &&
                                    computeElapsedProgress(
                                      act.schedule.start_at,
                                      act.schedule.due_at,
                                      nowMs,
                                    ) !== null;
                                  return (
                                    <button
                                      key={act.id}
                                      type="button"
                                      onClick={() => openDetailFor(act)}
                                      className={[
                                        "flex min-w-0 cursor-pointer flex-col gap-0.5 rounded-[8px] border-0 p-2 text-left text-[12px] leading-[16px]",
                                        act.status === "completed"
                                          ? "bg-[var(--color-bg-hover)] text-[var(--color-text-muted)]"
                                          : act.is_overdue
                                            ? "bg-[var(--color-status-error-bg)] text-[var(--color-status-error-text)]"
                                            : isOngoing
                                              ? "bg-[var(--color-status-info-bg)] text-[var(--color-status-info-text)]"
                                              : "bg-[var(--color-status-success-bg)] text-[var(--color-status-success-text)]",
                                      ].join(" ")}
                                    >
                                      <span className="truncate text-[11px] font-medium opacity-85">
                                        {item.startsBeforeDay
                                          ? "← 12:00 AM"
                                          : timeMeta.startLabel}
                                        {item.endsAfterDay ? " →" : ""}
                                      </span>
                                      <span
                                        className={[
                                          "truncate text-[13px] font-medium",
                                          act.status === "completed"
                                            ? "line-through"
                                            : "",
                                        ].join(" ")}
                                      >
                                        {act.title}
                                      </span>
                                      <span className="text-[11px] opacity-80">
                                        {act.status === "completed"
                                          ? "Completed"
                                          : act.is_overdue
                                            ? "Overdue"
                                            : isOngoing
                                              ? "Ongoing"
                                              : "Pending"}
                                      </span>
                                    </button>
                                  );
                                })}
                              </div>
                            ))}

                            {dayTaskCount === 0 ? (
                              <span className="py-6 text-center text-[13px] text-[var(--color-text-muted)]">
                                Free day
                              </span>
                            ) : null}
                          </div>
                        );
                      })}
                    </div>
                  </section>
                );
              })()
            )}
          </div>

          {/* Inline Side-by-Side Task Details Panel (Figma 45:1564) */}
          {selectedActivity ? (
            <TaskDetailModal
              inline
              taskId={selectedActivity.id}
              activityType={selectedActivity.type}
              occurrenceRef={selectedActivity.occurrenceRef}
              onClose={() => setSelectedActivity(null)}
              onEdit={(loadedTask) => {
                setSelectedActivity(null);
                setEditorState({
                  isOpen: true,
                  mode: "edit",
                  initialTask: loadedTask,
                  duplicateDraft: null,
                });
              }}
              onDuplicate={(draft) => {
                setSelectedActivity(null);
                setEditorState({
                  isOpen: true,
                  mode: "duplicate",
                  initialTask: null,
                  duplicateDraft: draft,
                });
              }}
              onStatusChanged={async (updated) => {
                await invalidateWorkspace();
                if (updated?.id) {
                  setSelectedActivity({
                    id: updated.id,
                    type: updated.type || "task",
                    occurrenceRef: updated.occurrence_ref || null,
                  });
                }
              }}
              onDeleted={async () => {
                setSelectedActivity(null);
                await invalidateWorkspace();
              }}
            />
          ) : null}

          {/* Inline Side-by-Side Create / Edit Task Panel (Figma 45:1564) */}
          {editorState.isOpen ? (
            <TaskEditorModal
              inline
              key={`${editorState.mode}:${editorState.initialTask?.id || "new"}:${editorState.initialTask?.version || ""}:${selectedDate}`}
              isOpen={editorState.isOpen}
              mode={editorState.mode}
              initialTask={editorState.initialTask}
              duplicateDraft={editorState.duplicateDraft}
              restoredDraft={editorState.restoredDraft}
              onDraftChange={handleTimelineDraftChange}
              defaultScheduleDate={
                editorState.mode === "create" ? selectedDate : null
              }
              categories={categories}
              onClose={() => {
                clearEditorDraft("timeline");
                setEditorState({
                  isOpen: false,
                  mode: "create",
                  initialTask: null,
                  duplicateDraft: null,
                  restoredDraft: null,
                });
              }}
              onSaved={async () => {
                clearEditorDraft("timeline");
                setEditorState({
                  isOpen: false,
                  mode: "create",
                  initialTask: null,
                  duplicateDraft: null,
                  restoredDraft: null,
                });
                await invalidateWorkspace();
              }}
              onVersionConflict={invalidateWorkspace}
            />
          ) : null}
        </div>

        {/* Figma Floating Action Button with "Create task" label (hidden when editor open) */}
        {!editorState.isOpen ? (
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
        ) : null}
      </main>

      {/* Figma Inbox Drawer (45:796) & Overdue Drawer (45:1047) */}
      {activeDrawer ? (
        <aside
          role="dialog"
          aria-modal="false"
          aria-label={activeDrawer === "inbox" ? "Inbox" : "Overdue tasks"}
          className="fixed inset-y-0 right-0 z-40 flex w-full max-w-[400px] flex-col gap-4 border-l border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-5 shadow-[var(--shadow-high)]"
        >
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              {activeDrawer === "inbox" ? (
                <Tray
                  size={20}
                  className="text-[var(--color-text-secondary)]"
                  aria-hidden="true"
                />
              ) : (
                <WarningCircle
                  size={20}
                  className="text-[var(--color-status-error)]"
                  aria-hidden="true"
                />
              )}
              <h2 className="m-0 text-[20px] leading-[28px] font-medium text-[var(--color-text-primary)]">
                {activeDrawer === "inbox" ? "Inbox" : "Overdue"}
              </h2>
            </div>
            <button
              type="button"
              onClick={() => setActiveDrawer(null)}
              aria-label={`Close ${activeDrawer} drawer`}
              className="flex h-[32px] w-[32px] cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)]"
            >
              <X size={20} aria-hidden="true" />
            </button>
          </div>

          <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto">
            {activeDrawer === "inbox" ? (
              isInboxPending ? (
                <p
                  role="status"
                  className="m-0 text-[14px] text-[var(--color-text-secondary)]"
                >
                  Loading inbox...
                </p>
              ) : isInboxError ? (
                <div className="flex flex-col gap-2">
                  <AlertBanner tone="error">
                    Unable to load inbox tasks.
                  </AlertBanner>
                  <Button variant="secondary" onClick={() => refetchInbox()}>
                    Retry
                  </Button>
                </div>
              ) : inboxTasks.length === 0 ? (
                <p className="m-0 py-6 text-center text-[14px] text-[var(--color-text-secondary)]">
                  Your Inbox is clear.
                </p>
              ) : (
                inboxTasks.map((task) => (
                  <button
                    key={task.id}
                    type="button"
                    onClick={() => openDetailFor(task)}
                    className="flex w-full cursor-pointer flex-col gap-1 rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-default)] p-3 text-left hover:border-[var(--color-border-focus)]"
                  >
                    <span className="truncate text-[14px] font-medium text-[var(--color-text-primary)]">
                      {task.title}
                    </span>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <PriorityBadge priority={task.priority} />
                      <CategoryTag name={task.category?.name || null} />
                    </div>
                  </button>
                ))
              )
            ) : isOverduePending ? (
              <p
                role="status"
                className="m-0 text-[14px] text-[var(--color-text-secondary)]"
              >
                Loading overdue tasks...
              </p>
            ) : isOverdueError ? (
              <div className="flex flex-col gap-2">
                <AlertBanner tone="error">
                  Unable to load overdue tasks.
                </AlertBanner>
                <Button variant="secondary" onClick={() => refetchOverdue()}>
                  Retry
                </Button>
              </div>
            ) : overdueItems.length === 0 ? (
              <p className="m-0 py-6 text-center text-[14px] text-[var(--color-text-secondary)]">
                No overdue tasks.
              </p>
            ) : (
              overdueItems.map((act) => (
                <button
                  key={act.id}
                  type="button"
                  onClick={() => openDetailFor(act)}
                  className="flex w-full cursor-pointer flex-col gap-1 rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-default)] p-3 text-left hover:border-[var(--color-border-focus)]"
                >
                  <span className="truncate text-[14px] font-medium text-[var(--color-text-primary)]">
                    {act.title}
                  </span>
                  <span className="text-[12px] text-[var(--color-status-error-text)]">
                    {formatTaskSchedule(act.schedule, displayTimezone)}
                  </span>
                </button>
              ))
            )}
          </div>

          {activeDrawer === "inbox" ? (
            <Button type="button" onClick={openCreateEditor}>
              Create task
            </Button>
          ) : null}
        </aside>
      ) : null}

      {/* Task / Occurrence Detail & Editor panels are now rendered inline side-by-side above */}
    </div>
  );
}
