import { useEffect, useState } from "react";
import {
  CheckCircle,
  Clock,
  Gear,
  House,
  List,
  ListChecks,
  SignOut,
  Tray,
  UserCircle,
  WarningCircle,
  X,
} from "@phosphor-icons/react";
import { Link } from "react-router-dom";
import LogoutConfirmModal from "./LogoutConfirmModal.jsx";
import PacedBrandMark from "./PacedBrandMark.jsx";

const COLLAPSE_STORAGE_KEY = "paced.sidebarCollapsed";

function readInitialCollapsed() {
  if (typeof window === "undefined" || !window.localStorage) return false;
  try {
    return window.localStorage.getItem(COLLAPSE_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

export default function WorkspaceSidebar({
  activeNav = "tasks",
  onSelectView,
  timelineView = null,
  onChangeTimelineView = null,
  counts = { overdue: 0, completed: 0, pending: 0, inbox: 0 },
  statusFilter = "all",
  onSelectStatusFilter,
  onLogout,
  isLoggingOut = false,
}) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [isCollapsed, setIsCollapsed] = useState(readInitialCollapsed);
  const [confirmLogoutOpen, setConfirmLogoutOpen] = useState(false);

  const toggleCollapsed = () => {
    setIsCollapsed((prev) => {
      const next = !prev;
      if (typeof window !== "undefined" && window.localStorage) {
        try {
          window.localStorage.setItem(COLLAPSE_STORAGE_KEY, next ? "1" : "0");
        } catch {
          // Ignore storage errors
        }
      }
      return next;
    });
  };

  useEffect(() => {
    if (!mobileOpen) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") setMobileOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileOpen]);

  const navItemClass = (isActive, compact) =>
    [
      "flex h-[44px] w-full items-center rounded-[12px] text-[14px] leading-[20px] font-medium transition-colors cursor-pointer border-0 text-left no-underline",
      compact ? "justify-center px-0" : "justify-between gap-3 px-3",
      isActive
        ? "bg-[var(--color-status-success-bg)] text-[var(--color-status-success-text)]"
        : "bg-transparent text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]",
    ].join(" ");

  const counterItemClass = (isActive, compact) =>
    [
      "flex h-[40px] w-full items-center rounded-[12px] text-[14px] leading-[20px] transition-colors cursor-pointer border-0 text-left",
      compact ? "justify-center px-0" : "justify-between gap-2 px-3",
      isActive
        ? "bg-[var(--color-bg-hover)] font-medium text-[var(--color-text-primary)]"
        : "bg-transparent text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]",
    ].join(" ");

  const handleStatusClick = (target) => {
    if (!onSelectStatusFilter) return;
    onSelectStatusFilter(statusFilter === target ? "all" : target);
    setMobileOpen(false);
  };

  const renderSidebarBody = (compact) => (
    <div className="flex h-full flex-col justify-between">
      <div className="flex flex-col">
        {/* Brand header + desktop hamburger collapse toggle (Figma 41:2) */}
        <div
          className={
            compact
              ? "flex flex-col items-center gap-2 py-1"
              : "flex h-[56px] items-center justify-between px-2"
          }
        >
          <PacedBrandMark iconOnly={compact} />
          {/* Desktop collapse/expand hamburger button */}
          <button
            type="button"
            onClick={toggleCollapsed}
            aria-label={compact ? "Expand sidebar" : "Collapse sidebar"}
            title={compact ? "Expand sidebar" : "Collapse sidebar"}
            className="hidden h-[36px] w-[36px] cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)] lg:flex"
          >
            <List size={20} aria-hidden="true" />
          </button>
          {/* Mobile drawer close button */}
          <button
            type="button"
            onClick={() => setMobileOpen(false)}
            aria-label="Close navigation menu"
            className="flex h-[32px] w-[32px] cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] lg:hidden"
          >
            <X size={20} aria-hidden="true" />
          </button>
        </div>

        {/* Primary navigation */}
        <nav
          aria-label="Workspace navigation"
          className="mt-4 flex flex-col gap-1"
        >
          {onSelectView ? (
            <button
              type="button"
              onClick={() => {
                onSelectView("inbox");
                setMobileOpen(false);
              }}
              aria-label="Inbox"
              title="Inbox"
              aria-current={activeNav === "inbox" ? "page" : undefined}
              className={navItemClass(activeNav === "inbox", compact)}
            >
              <span className="flex items-center gap-3">
                <Tray size={20} weight="regular" aria-hidden="true" />
                {!compact ? <span>Inbox</span> : null}
              </span>
              {!compact && counts.inbox > 0 ? (
                <span className="flex h-[22px] min-w-[22px] items-center justify-center rounded-full bg-[var(--color-bg-hover)] px-1.5 text-[12px] font-medium text-[var(--color-text-secondary)]">
                  {counts.inbox}
                </span>
              ) : null}
            </button>
          ) : (
            <Link
              to="/tasks?view=inbox"
              onClick={() => setMobileOpen(false)}
              aria-label="Inbox"
              title="Inbox"
              className={navItemClass(activeNav === "inbox", compact)}
            >
              <span className="flex items-center gap-3">
                <Tray size={20} weight="regular" aria-hidden="true" />
                {!compact ? <span>Inbox</span> : null}
              </span>
              {!compact && counts.inbox > 0 ? (
                <span className="flex h-[22px] min-w-[22px] items-center justify-center rounded-full bg-[var(--color-bg-hover)] px-1.5 text-[12px] font-medium text-[var(--color-text-secondary)]">
                  {counts.inbox}
                </span>
              ) : null}
            </Link>
          )}

          <Link
            to="/timeline"
            onClick={() => setMobileOpen(false)}
            aria-label="Home"
            title="Home"
            aria-current={activeNav === "timeline" ? "page" : undefined}
            className={navItemClass(activeNav === "timeline", compact)}
          >
            <span className="flex items-center gap-3">
              <House size={20} weight="regular" aria-hidden="true" />
              {!compact ? <span>Home</span> : null}
            </span>
          </Link>

          {/* Figma Home view selector (41:20) — Day & Week only (hidden when icon-only collapsed) */}
          {!compact && timelineView && onChangeTimelineView ? (
            <div className="flex h-[44px] items-center justify-between gap-2 px-2">
              <label
                htmlFor="sidebar-timeline-view"
                className="text-[12px] leading-[16px] font-medium text-[var(--color-text-secondary)]"
              >
                View
              </label>
              <select
                id="sidebar-timeline-view"
                aria-label="Timeline view"
                value={timelineView}
                onChange={(e) => {
                  onChangeTimelineView(e.target.value);
                  setMobileOpen(false);
                }}
                className="h-[36px] w-[144px] cursor-pointer rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-2.5 py-0 text-[14px] leading-none text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
              >
                <option value="day">Day</option>
                <option value="week">Week</option>
              </select>
            </div>
          ) : null}

          {onSelectView ? (
            <button
              type="button"
              onClick={() => {
                onSelectView("all");
                setMobileOpen(false);
              }}
              aria-label="Tasks"
              title="Tasks"
              aria-current={activeNav === "tasks" ? "page" : undefined}
              className={navItemClass(activeNav === "tasks", compact)}
            >
              <span className="flex items-center gap-3">
                <ListChecks size={20} weight="regular" aria-hidden="true" />
                {!compact ? <span>Tasks</span> : null}
              </span>
            </button>
          ) : (
            <Link
              to="/tasks"
              onClick={() => setMobileOpen(false)}
              aria-label="Tasks"
              title="Tasks"
              aria-current={activeNav === "tasks" ? "page" : undefined}
              className={navItemClass(activeNav === "tasks", compact)}
            >
              <span className="flex items-center gap-3">
                <ListChecks size={20} weight="regular" aria-hidden="true" />
                {!compact ? <span>Tasks</span> : null}
              </span>
            </Link>
          )}
        </nav>

        <div className="mx-2 my-4 h-px bg-[var(--color-border-default)]" />

        {/* Workspace-wide status counters */}
        <div aria-label="Task status summary" className="flex flex-col gap-1">
          <button
            type="button"
            onClick={() => handleStatusClick("overdue")}
            aria-label={`Overdue (${counts.overdue})`}
            title={`Overdue (${counts.overdue})`}
            className={counterItemClass(statusFilter === "overdue", compact)}
          >
            <span className="flex items-center gap-3">
              <WarningCircle
                size={20}
                weight="regular"
                className="text-[var(--color-status-error)]"
                aria-hidden="true"
              />
              {!compact ? <span>Overdue</span> : null}
            </span>
            {!compact ? (
              <span className="flex h-[24px] min-w-[24px] items-center justify-center rounded-full bg-[var(--color-status-error-bg)] px-1.5 text-[12px] font-medium text-[var(--color-status-error-text)]">
                {counts.overdue}
              </span>
            ) : null}
          </button>

          <button
            type="button"
            onClick={() => handleStatusClick("completed")}
            aria-label={`Completed (${counts.completed})`}
            title={`Completed (${counts.completed})`}
            className={counterItemClass(statusFilter === "completed", compact)}
          >
            <span className="flex items-center gap-3">
              <CheckCircle
                size={20}
                weight="regular"
                className="text-[var(--color-status-success)]"
                aria-hidden="true"
              />
              {!compact ? <span>Completed</span> : null}
            </span>
            {!compact ? (
              <span className="flex h-[24px] min-w-[24px] items-center justify-center rounded-full bg-[var(--color-status-success-bg)] px-1.5 text-[12px] font-medium text-[var(--color-status-success-text)]">
                {counts.completed}
              </span>
            ) : null}
          </button>

          <button
            type="button"
            onClick={() => handleStatusClick("pending")}
            aria-label={`Pending (${counts.pending})`}
            title={`Pending (${counts.pending})`}
            className={counterItemClass(statusFilter === "pending", compact)}
          >
            <span className="flex items-center gap-3">
              <Clock
                size={20}
                weight="regular"
                className="text-[var(--color-status-info)]"
                aria-hidden="true"
              />
              {!compact ? <span>Pending</span> : null}
            </span>
            {!compact ? (
              <span className="flex h-[24px] min-w-[24px] items-center justify-center rounded-full bg-[var(--color-status-info-bg)] px-1.5 text-[12px] font-medium text-[var(--color-status-info-text)]">
                {counts.pending}
              </span>
            ) : null}
          </button>
        </div>
      </div>

      {/* Bottom section — NO ThemeSwitcher per Figma (theme lives in Settings) */}
      <div className="flex flex-col gap-1 pt-4">
        <div className="mx-2 mb-3 h-px bg-[var(--color-border-default)]" />
        <Link
          to="/settings"
          onClick={() => setMobileOpen(false)}
          aria-label="Settings"
          title="Settings"
          aria-current={activeNav === "settings" ? "page" : undefined}
          className={navItemClass(activeNav === "settings", compact)}
        >
          <span className="flex items-center gap-3">
            <Gear size={20} weight="regular" aria-hidden="true" />
            {!compact ? <span>Settings</span> : null}
          </span>
        </Link>
        <Link
          to="/account"
          onClick={() => setMobileOpen(false)}
          aria-label="My account"
          title="My account"
          aria-current={activeNav === "account" ? "page" : undefined}
          className={navItemClass(activeNav === "account", compact)}
        >
          <span className="flex items-center gap-3">
            <UserCircle size={20} weight="regular" aria-hidden="true" />
            {!compact ? (
              <span className="flex flex-col">
                <span>My account</span>
                <span className="text-[11px] leading-[14px] font-normal text-[var(--color-text-muted)]">
                  Profile
                </span>
              </span>
            ) : null}
          </span>
        </Link>
        {onLogout ? (
          <button
            type="button"
            onClick={() => setConfirmLogoutOpen(true)}
            disabled={isLoggingOut}
            aria-label="Sign out"
            title="Sign out"
            className={[
              "flex h-[44px] w-full cursor-pointer items-center rounded-[12px] border-0 bg-transparent text-left text-[14px] leading-[20px] font-medium text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)] disabled:opacity-60",
              compact ? "justify-center px-0" : "gap-3 px-3",
            ].join(" ")}
          >
            <SignOut size={20} weight="regular" aria-hidden="true" />
            {!compact ? (
              <span>{isLoggingOut ? "Signing out..." : "Sign out"}</span>
            ) : null}
          </button>
        ) : null}
      </div>
    </div>
  );

  return (
    <>
      {/* Mobile & tablet top bar — hamburger menu on top right */}
      <div className="flex items-center justify-between border-b border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-4 py-3 lg:hidden">
        <PacedBrandMark />
        <button
          type="button"
          onClick={() => setMobileOpen(true)}
          aria-label="Open navigation menu"
          className="flex h-[36px] w-[36px] cursor-pointer items-center justify-center rounded-[8px] border border-[var(--color-border-default)] bg-transparent text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]"
        >
          <List size={20} aria-hidden="true" />
        </button>
      </div>

      {/* Mobile slide-over drawer */}
      {mobileOpen ? (
        <div
          className="fixed inset-0 z-40 flex lg:hidden"
          onClick={(e) => {
            if (e.target === e.currentTarget) setMobileOpen(false);
          }}
        >
          <aside className="flex h-full w-[264px] flex-col border-r border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-4 shadow-[var(--shadow-high)]">
            {renderSidebarBody(false)}
          </aside>
        </div>
      ) : null}

      {/* Desktop persistent / collapsible left sidebar */}
      <aside
        data-collapsed={isCollapsed ? "true" : "false"}
        className={[
          "sticky top-0 hidden h-screen shrink-0 flex-col border-r border-[var(--color-border-default)] bg-[var(--color-bg-surface)] py-4 transition-[width] duration-200 lg:flex",
          isCollapsed ? "w-[72px] px-2" : "w-[256px] px-3",
        ].join(" ")}
      >
        {renderSidebarBody(isCollapsed)}
      </aside>

      <LogoutConfirmModal
        isOpen={confirmLogoutOpen}
        isLoggingOut={isLoggingOut}
        onCancel={() => setConfirmLogoutOpen(false)}
        onConfirm={async () => {
          setConfirmLogoutOpen(false);
          if (onLogout) {
            await onLogout();
          }
        }}
      />
    </>
  );
}
