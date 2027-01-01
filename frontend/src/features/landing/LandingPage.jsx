import { useEffect, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  Bell,
  CalendarBlank,
  CaretDown,
  Check,
  CheckCircle,
  Clock,
  Folder,
  Repeat,
  Tray,
  WarningCircle,
} from "@phosphor-icons/react";
import { Link } from "react-router-dom";
import { AUTH_STATUS, useAuth } from "../../app/providers/AuthProvider.jsx";
import PacedBrandMark from "../../components/ui/PacedBrandMark.jsx";
import ThemeSwitcher from "../../components/ui/ThemeSwitcher.jsx";
import {
  DEMO_INBOX_OVERDUE,
  DEMO_TASK_GROUPS,
  DEMO_TIMELINE_TASKS,
  FAQ_ITEMS,
  FEATURE_CARDS,
  HERO_DEMO_TABS,
  STORY_STEPS,
} from "./landingDemoData.js";

function FeatureIcon({ kind }) {
  if (kind === "repeat")
    return <Repeat size={22} weight="regular" aria-hidden="true" />;
  if (kind === "folder")
    return <Folder size={22} weight="regular" aria-hidden="true" />;
  if (kind === "bell")
    return <Bell size={22} weight="regular" aria-hidden="true" />;
  return <CheckCircle size={22} weight="regular" aria-hidden="true" />;
}

/**
 * Approved Figma public landing & interactive product demo (Phase 06.5 M07).
 *
 * Uses strictly isolated illustrative data (landingDemoData.js) and never
 * touches private TanStack Query caches or authenticated API projections.
 */
export default function LandingPage() {
  const { status } = useAuth();
  const isAuthenticated = status === AUTH_STATUS.AUTHENTICATED;

  const [activeHeroTab, setActiveHeroTab] = useState("timeline");
  const [completedDemoIds, setCompletedDemoIds] = useState({
    "demo-tl-1": true,
  });
  const [activeStoryIndex, setActiveStoryIndex] = useState(0);
  const [openFaqId, setOpenFaqId] = useState(FAQ_ITEMS[0].id);

  // Respect prefers-reduced-motion: scroll story sync only activates when motion is allowed
  useEffect(() => {
    if (
      typeof window === "undefined" ||
      typeof IntersectionObserver === "undefined"
    ) {
      return undefined;
    }
    const reducedMotion =
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reducedMotion) return undefined;

    const elements = STORY_STEPS.map((s) =>
      document.getElementById(`landing-story-${s.id}`),
    ).filter(Boolean);
    if (elements.length === 0) return undefined;

    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            const idx = elements.indexOf(entry.target);
            if (idx >= 0) {
              setActiveStoryIndex(idx);
            }
          }
        }
      },
      { rootMargin: "-30% 0px -45% 0px", threshold: 0.2 },
    );

    elements.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, []);

  const toggleDemoTask = (id) => {
    setCompletedDemoIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const activeStory = STORY_STEPS[activeStoryIndex] || STORY_STEPS[0];
  const remainingDemoCount = DEMO_TIMELINE_TASKS.filter(
    (t) => !completedDemoIds[t.id],
  ).length;

  return (
    <div className="flex min-h-screen flex-col overflow-x-clip bg-[var(--color-bg-default)] text-[var(--color-text-primary)]">
      {/* 00 / Public navigation (Figma 57:2447) */}
      <header className="sticky top-0 z-30 border-b border-[var(--color-border-default)] bg-[var(--color-bg-default)]/95 backdrop-blur-sm">
        <div className="mx-auto flex h-[76px] w-full max-w-[1280px] items-center justify-between gap-4 px-5 sm:px-8 lg:px-10">
          <Link
            to="/"
            aria-label="Paced home"
            className="no-underline focus-visible:rounded-[8px] focus-visible:outline-2 focus-visible:outline-[var(--color-border-focus)]"
          >
            <PacedBrandMark />
          </Link>

          <nav
            aria-label="Primary navigation"
            className="flex items-center gap-3 sm:gap-5"
          >
            <a
              href="#features"
              className="hidden text-[14px] leading-[20px] font-medium text-[var(--color-text-secondary)] no-underline transition-colors hover:text-[var(--color-text-primary)] focus-visible:rounded-[6px] focus-visible:outline-2 focus-visible:outline-[var(--color-border-focus)] md:inline-block"
            >
              Features
            </a>
            <a
              href="#faq"
              className="hidden text-[14px] leading-[20px] font-medium text-[var(--color-text-secondary)] no-underline transition-colors hover:text-[var(--color-text-primary)] focus-visible:rounded-[6px] focus-visible:outline-2 focus-visible:outline-[var(--color-border-focus)] md:inline-block"
            >
              FAQ
            </a>
            <ThemeSwitcher />
            {isAuthenticated ? (
              <Link
                to="/timeline"
                className="inline-flex h-[40px] items-center justify-center rounded-[var(--radius-md)] bg-[var(--color-action-primary)] px-4 text-[14px] leading-[20px] font-medium text-[var(--color-action-on-primary)] no-underline transition-colors hover:bg-[var(--color-action-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-border-focus)]"
              >
                Open timeline
              </Link>
            ) : (
              <div className="flex items-center gap-2 sm:gap-3">
                <Link
                  to="/auth"
                  className="hidden text-[14px] leading-[20px] font-medium text-[var(--color-text-primary)] no-underline transition-colors hover:text-[var(--color-action-link)] focus-visible:rounded-[6px] focus-visible:outline-2 focus-visible:outline-[var(--color-border-focus)] sm:inline-block"
                >
                  Log in
                </Link>
                <Link
                  to="/auth"
                  className="inline-flex h-[40px] items-center justify-center rounded-[var(--radius-md)] bg-[var(--color-action-primary)] px-4 text-[14px] leading-[20px] font-medium text-[var(--color-action-on-primary)] no-underline transition-colors hover:bg-[var(--color-action-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-border-focus)]"
                >
                  Get started
                </Link>
              </div>
            )}
          </nav>
        </div>
      </header>

      <main className="flex-1">
        {/* 01 / Hero and interactive demo (Figma 57:2467) */}
        <section
          aria-labelledby="landing-hero-heading"
          className="mx-auto flex w-full max-w-[1280px] flex-col gap-10 px-5 py-12 sm:px-8 sm:py-16 lg:flex-row lg:items-center lg:gap-12 lg:px-10 lg:py-20"
        >
          <div className="flex flex-1 flex-col items-start gap-5">
            <p className="m-0 text-[12px] leading-[16px] font-semibold tracking-[0.08em] text-[var(--color-action-link)] uppercase">
              A little more clarity in every day
            </p>
            <h1
              id="landing-hero-heading"
              className="m-0 text-[36px] leading-[44px] font-bold tracking-[-0.02em] text-[var(--color-text-primary)] sm:text-[48px] sm:leading-[56px] lg:text-[56px] lg:leading-[64px]"
            >
              Make time for what really matters.
            </h1>
            <p className="m-0 max-w-[520px] text-[16px] leading-[24px] text-[var(--color-text-secondary)]">
              Organize your tasks, see your day at a glance, and make room for
              the things that matter to you. A personal planner that works at
              your pace.
            </p>
            <div className="flex flex-wrap items-center gap-3 pt-2">
              {isAuthenticated ? (
                <Link
                  to="/timeline"
                  className="inline-flex h-[48px] items-center justify-center rounded-[var(--radius-md)] bg-[var(--color-action-primary)] px-6 text-[15px] leading-[20px] font-medium text-[var(--color-action-on-primary)] no-underline transition-colors hover:bg-[var(--color-action-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-border-focus)]"
                >
                  Open timeline
                </Link>
              ) : (
                <>
                  <Link
                    to="/auth"
                    className="inline-flex h-[48px] items-center justify-center rounded-[var(--radius-md)] bg-[var(--color-action-primary)] px-6 text-[15px] leading-[20px] font-medium text-[var(--color-action-on-primary)] no-underline transition-colors hover:bg-[var(--color-action-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-border-focus)]"
                  >
                    Get started free
                  </Link>
                  <Link
                    to="/auth"
                    className="inline-flex h-[48px] items-center justify-center rounded-[var(--radius-md)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-6 text-[15px] leading-[20px] font-medium text-[var(--color-text-primary)] no-underline transition-colors hover:bg-[var(--color-bg-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-border-focus)]"
                  >
                    Sign in
                  </Link>
                </>
              )}
            </div>
          </div>

          {/* Interactive isolated product preview */}
          <div className="flex w-full flex-1 flex-col gap-3">
            <div
              data-testid="landing-demo-card"
              className="flex flex-col gap-4 rounded-[20px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-5 shadow-[var(--shadow-medium)] sm:p-6"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--color-border-default)] pb-3">
                <span className="text-[12px] leading-[16px] font-medium text-[var(--color-text-muted)]">
                  Paced / Product preview
                </span>
                <div
                  role="tablist"
                  aria-label="Product preview views"
                  className="flex items-center gap-1 rounded-[10px] bg-[var(--color-bg-default)] p-1"
                >
                  {HERO_DEMO_TABS.map((tab) => {
                    const selected = activeHeroTab === tab.id;
                    return (
                      <button
                        key={tab.id}
                        type="button"
                        role="tab"
                        aria-selected={selected}
                        onClick={() => setActiveHeroTab(tab.id)}
                        className={[
                          "cursor-pointer rounded-[8px] border-0 px-3 py-1.5 text-[12px] leading-[16px] font-medium transition-colors focus-visible:outline-2 focus-visible:outline-[var(--color-border-focus)]",
                          selected
                            ? "bg-[var(--color-action-primary)] text-[var(--color-action-on-primary)]"
                            : "bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)]",
                        ].join(" ")}
                      >
                        {tab.label}
                      </button>
                    );
                  })}
                </div>
              </div>

              {activeHeroTab === "timeline" ? (
                <div className="flex flex-col gap-3">
                  <div className="flex items-center justify-between">
                    <div>
                      <p className="m-0 text-[16px] leading-[22px] font-semibold text-[var(--color-text-primary)]">
                        Tuesday, December 8
                      </p>
                      <p className="m-0 text-[12px] leading-[16px] text-[var(--color-text-secondary)]">
                        {remainingDemoCount} of {DEMO_TIMELINE_TASKS.length}{" "}
                        tasks remaining
                      </p>
                    </div>
                    <span className="rounded-full bg-[var(--color-status-success-bg)] px-2.5 py-1 text-[12px] font-medium text-[var(--color-status-success-text)]">
                      4 hours free
                    </span>
                  </div>

                  <div className="flex flex-col gap-2.5">
                    {DEMO_TIMELINE_TASKS.map((task) => {
                      const done = Boolean(completedDemoIds[task.id]);
                      return (
                        <div
                          key={task.id}
                          className="flex items-center gap-3 rounded-[14px] border border-[var(--color-border-default)] bg-[var(--color-bg-default)] p-3.5"
                        >
                          <span
                            aria-hidden="true"
                            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[var(--color-status-success-bg)] text-[var(--color-status-success-text)]"
                          >
                            <CalendarBlank size={18} weight="regular" />
                          </span>
                          <div className="min-w-0 flex-1">
                            <p className="m-0 text-[12px] leading-[16px] text-[var(--color-text-secondary)]">
                              {task.time} · {task.duration}
                            </p>
                            <p
                              className={[
                                "m-0 truncate text-[14px] leading-[20px] font-medium",
                                done
                                  ? "text-[var(--color-text-muted)] line-through"
                                  : "text-[var(--color-text-primary)]",
                              ].join(" ")}
                            >
                              {task.title}
                            </p>
                            <div className="mt-1 flex flex-wrap items-center gap-1.5">
                              <span className="rounded-full bg-[var(--color-bg-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--color-text-secondary)]">
                                {task.category}
                              </span>
                              <span className="rounded-full bg-[var(--color-status-warning-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--color-status-warning-text)]">
                                {task.priority}
                              </span>
                              {task.status === "ongoing" && !done ? (
                                <span className="rounded-full bg-[var(--color-status-info-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--color-status-info-text)]">
                                  Ongoing
                                </span>
                              ) : null}
                            </div>
                          </div>
                          <button
                            type="button"
                            onClick={() => toggleDemoTask(task.id)}
                            aria-pressed={done}
                            aria-label={
                              done
                                ? `Mark demo task ${task.title} pending`
                                : `Mark demo task ${task.title} complete`
                            }
                            className={[
                              "flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-full border-2 transition-colors focus-visible:outline-2 focus-visible:outline-[var(--color-border-focus)]",
                              done
                                ? "border-[var(--color-action-primary)] bg-[var(--color-action-primary)] text-[var(--color-action-on-primary)]"
                                : "border-[var(--color-border-focus)] bg-transparent text-transparent",
                            ].join(" ")}
                          >
                            <Check size={14} weight="bold" aria-hidden="true" />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : activeHeroTab === "tasks" ? (
                <div className="flex flex-col gap-3">
                  {DEMO_TASK_GROUPS.map((group) => (
                    <div key={group.category} className="flex flex-col gap-2">
                      <p className="m-0 text-[12px] leading-[16px] font-semibold tracking-wide text-[var(--color-text-secondary)] uppercase">
                        {group.category}
                      </p>
                      {group.items.map((item) => (
                        <div
                          key={item.id}
                          className="flex items-center justify-between gap-3 rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-default)] px-3.5 py-2.5"
                        >
                          <div className="min-w-0">
                            <p className="m-0 truncate text-[14px] leading-[20px] font-medium text-[var(--color-text-primary)]">
                              {item.title}
                            </p>
                            <p className="m-0 text-[12px] leading-[16px] text-[var(--color-text-secondary)]">
                              {item.schedule}
                            </p>
                          </div>
                          <span className="shrink-0 rounded-full bg-[var(--color-status-warning-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--color-status-warning-text)]">
                            {item.priority}
                          </span>
                        </div>
                      ))}
                    </div>
                  ))}
                </div>
              ) : (
                <div className="flex flex-col gap-3">
                  <div className="flex flex-col gap-2">
                    <p className="m-0 flex items-center gap-1.5 text-[12px] font-semibold text-[var(--color-status-error-text)]">
                      <WarningCircle size={15} aria-hidden="true" />
                      Overdue ({DEMO_INBOX_OVERDUE.overdue.length})
                    </p>
                    {DEMO_INBOX_OVERDUE.overdue.map((item) => (
                      <div
                        key={item.id}
                        className="flex items-center justify-between rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-status-error-bg)]/40 px-3.5 py-2.5"
                      >
                        <span className="text-[14px] font-medium text-[var(--color-text-primary)]">
                          {item.title}
                        </span>
                        <span className="text-[12px] text-[var(--color-status-error-text)]">
                          {item.meta}
                        </span>
                      </div>
                    ))}
                  </div>
                  <div className="flex flex-col gap-2">
                    <p className="m-0 flex items-center gap-1.5 text-[12px] font-semibold text-[var(--color-text-secondary)]">
                      <Tray size={15} aria-hidden="true" />
                      Inbox ({DEMO_INBOX_OVERDUE.inbox.length})
                    </p>
                    {DEMO_INBOX_OVERDUE.inbox.map((item) => (
                      <div
                        key={item.id}
                        className="flex items-center justify-between rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-default)] px-3.5 py-2.5"
                      >
                        <span className="text-[14px] font-medium text-[var(--color-text-primary)]">
                          {item.title}
                        </span>
                        <span className="text-[12px] text-[var(--color-text-muted)]">
                          {item.meta}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
            <p className="m-0 text-center text-[13px] leading-[18px] text-[var(--color-text-muted)]">
              Explore the timeline, task list, and inbox before signing up.
            </p>
          </div>
        </section>

        {/* 02 / Everything in its place — scroll story + responsive carousel (Figma 57:2705) */}
        <section
          aria-labelledby="landing-story-heading"
          className="border-y border-[var(--color-border-default)] bg-[var(--color-bg-surface)] py-16 sm:py-20"
        >
          <div className="mx-auto flex w-full max-w-[1280px] flex-col gap-10 px-5 sm:px-8 lg:px-10">
            <div className="flex max-w-[640px] flex-col gap-2">
              <p className="m-0 text-[12px] leading-[16px] font-semibold tracking-[0.08em] text-[var(--color-action-link)] uppercase">
                Your day, your way
              </p>
              <h2
                id="landing-story-heading"
                className="m-0 text-[32px] leading-[40px] font-semibold tracking-[-0.015em] text-[var(--color-text-primary)] sm:text-[40px] sm:leading-[48px]"
              >
                Everything in its place.
              </h2>
              <p className="m-0 text-[16px] leading-[24px] text-[var(--color-text-secondary)]">
                A clear view of what needs your attention, without losing sight
                of the bigger picture.
              </p>
            </div>

            <div className="grid grid-cols-1 items-start gap-8 lg:grid-cols-12">
              {/* Step list (desktop scroll triggers + clickable on all sizes) */}
              <div className="flex flex-col gap-4 lg:col-span-5">
                {STORY_STEPS.map((step, idx) => {
                  const isActive = idx === activeStoryIndex;
                  return (
                    <button
                      key={step.id}
                      id={`landing-story-${step.id}`}
                      type="button"
                      onClick={() => setActiveStoryIndex(idx)}
                      aria-current={isActive ? "step" : undefined}
                      className={[
                        "flex w-full cursor-pointer flex-col gap-2 rounded-[16px] border p-5 text-left transition-colors focus-visible:outline-2 focus-visible:outline-[var(--color-border-focus)]",
                        isActive
                          ? "border-[var(--color-border-focus)] bg-[var(--color-bg-default)]"
                          : "border-[var(--color-border-default)] bg-transparent hover:bg-[var(--color-bg-hover)]",
                      ].join(" ")}
                    >
                      <span className="text-[12px] leading-[16px] font-semibold text-[var(--color-action-link)]">
                        {step.index}
                      </span>
                      <span className="text-[18px] leading-[24px] font-semibold text-[var(--color-text-primary)]">
                        {step.title}
                      </span>
                      <span className="text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
                        {step.description}
                      </span>
                    </button>
                  );
                })}
              </div>

              {/* Sticky preview panel with carousel controls */}
              <div className="flex flex-col gap-4 rounded-[20px] border border-[var(--color-border-default)] bg-[var(--color-bg-default)] p-6 lg:sticky lg:top-[104px] lg:col-span-7">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[13px] font-medium text-[var(--color-text-secondary)]">
                    {activeStory.previewLabel}
                  </span>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      aria-label="Previous preview step"
                      onClick={() =>
                        setActiveStoryIndex(
                          (prev) =>
                            (prev - 1 + STORY_STEPS.length) %
                            STORY_STEPS.length,
                        )
                      }
                      className="flex h-8 w-8 cursor-pointer items-center justify-center rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)] focus-visible:outline-2 focus-visible:outline-[var(--color-border-focus)]"
                    >
                      <ArrowLeft size={16} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      aria-label="Next preview step"
                      onClick={() =>
                        setActiveStoryIndex(
                          (prev) => (prev + 1) % STORY_STEPS.length,
                        )
                      }
                      className="flex h-8 w-8 cursor-pointer items-center justify-center rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)] focus-visible:outline-2 focus-visible:outline-[var(--color-border-focus)]"
                    >
                      <ArrowRight size={16} aria-hidden="true" />
                    </button>
                  </div>
                </div>

                <div className="flex flex-col gap-3">
                  {activeStory.highlights.map((row) => (
                    <div
                      key={row.label}
                      className="flex items-center justify-between gap-3 rounded-[14px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4"
                    >
                      <div className="flex items-center gap-3">
                        <span
                          aria-hidden="true"
                          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[var(--color-status-success-bg)] text-[var(--color-status-success-text)]"
                        >
                          <Clock size={16} weight="regular" />
                        </span>
                        <div className="flex flex-col">
                          <span className="text-[12px] font-medium text-[var(--color-text-muted)]">
                            {row.time}
                          </span>
                          <span
                            className={[
                              "text-[14px] font-medium",
                              row.done
                                ? "text-[var(--color-text-muted)] line-through"
                                : "text-[var(--color-text-primary)]",
                            ].join(" ")}
                          >
                            {row.label}
                          </span>
                        </div>
                      </div>
                      {row.active ? (
                        <span className="rounded-full bg-[var(--color-status-info-bg)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--color-status-info-text)]">
                          Active
                        </span>
                      ) : null}
                    </div>
                  ))}
                </div>

                <div
                  className="flex items-center justify-center gap-2 pt-1"
                  aria-label="Preview step indicators"
                >
                  {STORY_STEPS.map((s, idx) => (
                    <button
                      key={s.id}
                      type="button"
                      aria-label={`Show step ${idx + 1}: ${s.title}`}
                      aria-pressed={idx === activeStoryIndex}
                      onClick={() => setActiveStoryIndex(idx)}
                      className={[
                        "h-2.5 cursor-pointer rounded-full border-0 transition-all focus-visible:outline-2 focus-visible:outline-[var(--color-border-focus)]",
                        idx === activeStoryIndex
                          ? "w-7 bg-[var(--color-action-primary)]"
                          : "w-2.5 bg-[var(--color-border-default)] hover:bg-[var(--color-text-muted)]",
                      ].join(" ")}
                    />
                  ))}
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* 03 / Explore more features (Figma 57:3454) */}
        <section
          id="features"
          aria-labelledby="landing-features-heading"
          className="mx-auto flex w-full max-w-[1280px] flex-col gap-10 px-5 py-16 sm:px-8 sm:py-20 lg:px-10"
        >
          <div className="flex max-w-[600px] flex-col gap-2">
            <p className="m-0 text-[12px] leading-[16px] font-semibold tracking-[0.08em] text-[var(--color-action-link)] uppercase">
              Built for real life
            </p>
            <h2
              id="landing-features-heading"
              className="m-0 text-[32px] leading-[40px] font-semibold tracking-[-0.015em] text-[var(--color-text-primary)] sm:text-[40px] sm:leading-[48px]"
            >
              Explore more features.
            </h2>
            <p className="m-0 text-[16px] leading-[24px] text-[var(--color-text-secondary)]">
              The essentials for a calmer, more organized day.
            </p>
          </div>

          <div className="grid grid-cols-1 gap-5 md:grid-cols-2 lg:grid-cols-4">
            {FEATURE_CARDS.map((card) => (
              <article
                key={card.id}
                className="flex flex-col gap-4 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-low)]"
              >
                <span className="flex h-11 w-11 items-center justify-center rounded-[12px] bg-[var(--color-status-success-bg)] text-[var(--color-status-success-text)]">
                  <FeatureIcon kind={card.icon} />
                </span>
                <div className="flex flex-col gap-1.5">
                  <h3 className="m-0 text-[16px] leading-[24px] font-semibold text-[var(--color-text-primary)]">
                    {card.title}
                  </h3>
                  <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
                    {card.description}
                  </p>
                </div>
              </article>
            ))}
          </div>
        </section>

        {/* 04 / Frequently asked questions (Figma 57:3488) */}
        <section
          id="faq"
          aria-labelledby="landing-faq-heading"
          className="border-t border-[var(--color-border-default)] bg-[var(--color-bg-surface)] py-16 sm:py-20"
        >
          <div className="mx-auto flex w-full max-w-[840px] flex-col gap-8 px-5 sm:px-8">
            <div className="flex flex-col gap-2 text-center">
              <p className="m-0 text-[12px] leading-[16px] font-semibold tracking-[0.08em] text-[var(--color-action-link)] uppercase">
                Good to know
              </p>
              <h2
                id="landing-faq-heading"
                className="m-0 text-[32px] leading-[40px] font-semibold tracking-[-0.015em] text-[var(--color-text-primary)] sm:text-[40px] sm:leading-[48px]"
              >
                Frequently asked questions.
              </h2>
              <p className="m-0 text-[16px] leading-[24px] text-[var(--color-text-secondary)]">
                A few things you might want to know before getting started.
              </p>
            </div>

            <div className="flex flex-col gap-3">
              {FAQ_ITEMS.map((item) => {
                const isOpen = openFaqId === item.id;
                const panelId = `faq-panel-${item.id}`;
                return (
                  <div
                    key={item.id}
                    className="rounded-[14px] border border-[var(--color-border-default)] bg-[var(--color-bg-default)]"
                  >
                    <button
                      type="button"
                      aria-expanded={isOpen}
                      aria-controls={panelId}
                      onClick={() => setOpenFaqId(isOpen ? null : item.id)}
                      className="flex w-full cursor-pointer items-center justify-between gap-4 rounded-[14px] border-0 bg-transparent px-5 py-4 text-left text-[15px] leading-[22px] font-semibold text-[var(--color-text-primary)] focus-visible:outline-2 focus-visible:outline-[var(--color-border-focus)]"
                    >
                      <span>{item.question}</span>
                      <CaretDown
                        size={18}
                        aria-hidden="true"
                        className={[
                          "shrink-0 text-[var(--color-text-secondary)] transition-transform duration-150",
                          isOpen ? "rotate-180" : "",
                        ].join(" ")}
                      />
                    </button>
                    {isOpen ? (
                      <div
                        id={panelId}
                        className="px-5 pb-4 text-[14px] leading-[22px] text-[var(--color-text-secondary)]"
                      >
                        {item.answer}
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          </div>
        </section>

        {/* 05 / Final call to action (Figma 57:3528) */}
        <section
          aria-labelledby="landing-cta-heading"
          className="mx-auto flex w-full max-w-[1280px] flex-col items-center gap-4 px-5 py-16 text-center sm:px-8 sm:py-20"
        >
          <h2
            id="landing-cta-heading"
            className="m-0 text-[32px] leading-[40px] font-semibold tracking-[-0.015em] text-[var(--color-text-primary)] sm:text-[40px] sm:leading-[48px]"
          >
            Make today count.
          </h2>
          <p className="m-0 max-w-[480px] text-[16px] leading-[24px] text-[var(--color-text-secondary)]">
            Take the first step toward a day that feels a little more like
            yours.
          </p>
          <Link
            to={isAuthenticated ? "/timeline" : "/auth"}
            className="mt-2 inline-flex h-[48px] items-center justify-center rounded-[var(--radius-md)] bg-[var(--color-action-primary)] px-7 text-[15px] leading-[20px] font-medium text-[var(--color-action-on-primary)] no-underline transition-colors hover:bg-[var(--color-action-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-border-focus)]"
          >
            {isAuthenticated ? "Open timeline" : "Get started"}
          </Link>
        </section>
      </main>

      {/* 06 / Footer (Figma 57:3536) */}
      <footer className="border-t border-[var(--color-border-default)] bg-[var(--color-bg-surface)]">
        <div className="mx-auto flex w-full max-w-[1280px] flex-col gap-8 px-5 py-10 sm:px-8 lg:px-10">
          <div className="flex flex-col justify-between gap-6 sm:flex-row sm:items-start">
            <div className="flex flex-col gap-2">
              <PacedBrandMark />
              <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
                Make time for what really matters.
              </p>
            </div>
            <div className="flex flex-wrap gap-8 text-[14px] leading-[20px]">
              <div className="flex flex-col gap-2">
                <p className="m-0 font-semibold text-[var(--color-text-primary)]">
                  Content
                </p>
                <a
                  href="#features"
                  className="text-[var(--color-text-secondary)] no-underline hover:text-[var(--color-text-primary)]"
                >
                  Features
                </a>
                <Link
                  to="/auth"
                  className="text-[var(--color-text-secondary)] no-underline hover:text-[var(--color-text-primary)]"
                >
                  Get started
                </Link>
                <Link
                  to="/auth"
                  className="text-[var(--color-text-secondary)] no-underline hover:text-[var(--color-text-primary)]"
                >
                  Log in
                </Link>
              </div>
              <div className="flex flex-col gap-2">
                <p className="m-0 font-semibold text-[var(--color-text-primary)]">
                  Resources
                </p>
                <a
                  href="#faq"
                  className="text-[var(--color-text-secondary)] no-underline hover:text-[var(--color-text-primary)]"
                >
                  Frequently asked questions
                </a>
              </div>
            </div>
          </div>
          <div className="border-t border-[var(--color-border-default)] pt-6 text-[13px] text-[var(--color-text-muted)]">
            © 2026 Paced
          </div>
        </div>
      </footer>
    </div>
  );
}
