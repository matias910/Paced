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
import PacedBrandMark from "./PacedBrandMark.jsx";
import ThemeSwitcher from "./ThemeSwitcher.jsx";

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

  useEffect(() => {
    if (!mobileOpen) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") setMobileOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileOpen]);

  const navItemClass = (isActive) =>
    [
      "flex h-[44px] w-full items-center justify-between gap-3 rounded-[12px] px-3 text-[14px] leading-[20px] font-medium transition-colors cursor-pointer border-0 text-left no-underline",
      isActive
        ? "bg-[var(--color-status-success-bg)] text-[var(--color-status-success-text)]"
        : "bg-transparent text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]",
    ].join(" ");

  const counterItemClass = (isActive) =>
    [
      "flex h-[40px] w-full items-center justify-between gap-2 rounded-[12px] px-3 text-[14px] leading-[20px] transition-colors cursor-pointer border-0 text-left",
      isActive
        ? "bg-[var(--color-bg-hover)] font-medium text-[var(--color-text-primary)]"
        : "bg-transparent text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]",
    ].join(" ");

  const handleStatusClick = (target) => {
    if (!onSelectStatusFilter) return;
    onSelectStatusFilter(statusFilter === target ? "all" : target);
    setMobileOpen(false);
  };

  const sidebarBody = (
    <div className="flex h-full flex-col justify-between">
      <div className="flex flex-col">
        {/* Brand header */}
        <div className="flex h-[56px] items-center justify-between px-2">
          <PacedBrandMark />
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
              aria-current={activeNav === "inbox" ? "page" : undefined}
              className={navItemClass(activeNav === "inbox")}
            >
              <span className="flex items-center gap-3">
                <Tray size={20} weight="regular" aria-hidden="true" />
                <span>Inbox</span>
              </span>
              {counts.inbox > 0 ? (
                <span className="flex h-[22px] min-w-[22px] items-center justify-center rounded-full bg-[var(--color-bg-hover)] px-1.5 text-[12px] font-medium text-[var(--color-text-secondary)]">
                  {counts.inbox}
                </span>
              ) : null}
            </button>
          ) : (
            <Link
              to="/tasks?view=inbox"
              onClick={() => setMobileOpen(false)}
              className={navItemClass(activeNav === "inbox")}
            >
              <span className="flex items-center gap-3">
                <Tray size={20} weight="regular" aria-hidden="true" />
                <span>Inbox</span>
              </span>
              {counts.inbox > 0 ? (
                <span className="flex h-[22px] min-w-[22px] items-center justify-center rounded-full bg-[var(--color-bg-hover)] px-1.5 text-[12px] font-medium text-[var(--color-text-secondary)]">
                  {counts.inbox}
                </span>
              ) : null}
            </Link>
          )}

          <Link
            to="/timeline"
            onClick={() => setMobileOpen(false)}
            aria-current={activeNav === "timeline" ? "page" : undefined}
            className={navItemClass(activeNav === "timeline")}
          >
            <span className="flex items-center gap-3">
              <House size={20} weight="regular" aria-hidden="true" />
              <span>Home</span>
            </span>
          </Link>

          {/* Figma Home view selector (41:20) — Day & Week only */}
          {timelineView && onChangeTimelineView ? (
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
                className="h-[36px] w-[144px] cursor-pointer rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-2.5 text-[14px] text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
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
              aria-current={activeNav === "tasks" ? "page" : undefined}
              className={navItemClass(activeNav === "tasks")}
            >
              <span className="flex items-center gap-3">
                <ListChecks size={20} weight="regular" aria-hidden="true" />
                <span>Tasks</span>
              </span>
            </button>
          ) : (
            <Link
              to="/tasks"
              onClick={() => setMobileOpen(false)}
              aria-current={activeNav === "tasks" ? "page" : undefined}
              className={navItemClass(activeNav === "tasks")}
            >
              <span className="flex items-center gap-3">
                <ListChecks size={20} weight="regular" aria-hidden="true" />
                <span>Tasks</span>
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
            className={counterItemClass(statusFilter === "overdue")}
          >
            <span className="flex items-center gap-3">
              <WarningCircle
                size={20}
                weight="regular"
                className="text-[var(--color-status-error)]"
                aria-hidden="true"
              />
              <span>Overdue</span>
            </span>
            <span className="flex h-[24px] min-w-[24px] items-center justify-center rounded-full bg-[var(--color-status-error-bg)] px-1.5 text-[12px] font-medium text-[var(--color-status-error-text)]">
              {counts.overdue}
            </span>
          </button>

          <button
            type="button"
            onClick={() => handleStatusClick("completed")}
            className={counterItemClass(statusFilter === "completed")}
          >
            <span className="flex items-center gap-3">
              <CheckCircle
                size={20}
                weight="regular"
                className="text-[var(--color-status-success)]"
                aria-hidden="true"
              />
              <span>Completed</span>
            </span>
            <span className="flex h-[24px] min-w-[24px] items-center justify-center rounded-full bg-[var(--color-status-success-bg)] px-1.5 text-[12px] font-medium text-[var(--color-status-success-text)]">
              {counts.completed}
            </span>
          </button>

          <button
            type="button"
            onClick={() => handleStatusClick("pending")}
            className={counterItemClass(statusFilter === "pending")}
          >
            <span className="flex items-center gap-3">
              <Clock
                size={20}
                weight="regular"
                className="text-[var(--color-status-info)]"
                aria-hidden="true"
              />
              <span>Pending</span>
            </span>
            <span className="flex h-[24px] min-w-[24px] items-center justify-center rounded-full bg-[var(--color-status-info-bg)] px-1.5 text-[12px] font-medium text-[var(--color-status-info-text)]">
              {counts.pending}
            </span>
          </button>
        </div>
      </div>

      {/* Bottom section */}
      <div className="flex flex-col gap-1 pt-4">
        <div className="mx-2 mb-3 h-px bg-[var(--color-border-default)]" />
        <div className="px-2 pb-2">
          <ThemeSwitcher />
        </div>
        <Link
          to="/settings"
          onClick={() => setMobileOpen(false)}
          aria-current={activeNav === "settings" ? "page" : undefined}
          className={navItemClass(activeNav === "settings")}
        >
          <span className="flex items-center gap-3">
            <Gear size={20} weight="regular" aria-hidden="true" />
            <span>Settings</span>
          </span>
        </Link>
        <Link
          to="/account"
          onClick={() => setMobileOpen(false)}
          aria-current={activeNav === "account" ? "page" : undefined}
          className={navItemClass(activeNav === "account")}
        >
          <span className="flex items-center gap-3">
            <UserCircle size={20} weight="regular" aria-hidden="true" />
            <span>My account</span>
          </span>
        </Link>
        {onLogout ? (
          <button
            type="button"
            onClick={onLogout}
            disabled={isLoggingOut}
            className="flex h-[44px] w-full cursor-pointer items-center gap-3 rounded-[12px] border-0 bg-transparent px-3 text-left text-[14px] leading-[20px] font-medium text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)] disabled:opacity-60"
          >
            <SignOut size={20} weight="regular" aria-hidden="true" />
            <span>{isLoggingOut ? "Signing out..." : "Sign out"}</span>
          </button>
        ) : null}
      </div>
    </div>
  );

  return (
    <>
      {/* Mobile top bar */}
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
            {sidebarBody}
          </aside>
        </div>
      ) : null}

      {/* Desktop persistent left sidebar */}
      <aside className="sticky top-0 hidden h-screen w-[256px] shrink-0 flex-col border-r border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-4 lg:flex">
        {sidebarBody}
      </aside>
    </>
  );
}
