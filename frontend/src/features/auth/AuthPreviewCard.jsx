import { useState } from "react";
import { CalendarBlank, Check, DotsThree } from "@phosphor-icons/react";

const PREVIEW_DAYS = [
  {
    id: "mon-7",
    day: "Mon",
    date: "7",
    fullDate: "December 7",
    tasks: [
      {
        id: "mon-1",
        time: "8:30 AM – 9:15 AM (45 min)",
        title: "Plan the week",
        effort: "Low",
        priority: "Medium",
        status: null,
        completed: true,
      },
      {
        id: "mon-2",
        time: "2:00 PM – 3:30 PM (1h 30 min)",
        title: "Deep work session",
        effort: "High",
        priority: "High",
        status: null,
        completed: false,
      },
    ],
  },
  {
    id: "tue-8",
    day: "Tue",
    date: "8",
    fullDate: "December 8",
    tasks: [
      {
        id: "tue-1",
        time: "7:45 AM – 8:00 AM (15 min)",
        title: "Get ready",
        effort: "Medium",
        priority: "Medium",
        status: null,
        completed: true,
      },
      {
        id: "tue-2",
        time: "12:00 PM – 2:30 PM (2h 30 min)",
        title: "Class",
        effort: "Medium",
        priority: "Medium",
        status: "Ongoing",
        completed: false,
      },
    ],
  },
  {
    id: "wed-9",
    day: "Wed",
    date: "9",
    fullDate: "December 9",
    tasks: [
      {
        id: "wed-1",
        time: "9:00 AM – 10:00 AM (1h)",
        title: "Review study notes",
        effort: "Medium",
        priority: "Medium",
        status: null,
        completed: false,
      },
      {
        id: "wed-2",
        time: "5:30 PM – 6:15 PM (45 min)",
        title: "Evening run",
        effort: "Medium",
        priority: "Low",
        status: null,
        completed: false,
      },
    ],
  },
  {
    id: "thu-10",
    day: "Thu",
    date: "10",
    fullDate: "December 10",
    tasks: [
      {
        id: "thu-1",
        time: "10:00 AM – 11:30 AM (1h 30 min)",
        title: "Build project prototype",
        effort: "High",
        priority: "High",
        status: null,
        completed: false,
      },
      {
        id: "thu-2",
        time: "4:00 PM – 4:30 PM (30 min)",
        title: "Tidy workspace",
        effort: "Low",
        priority: "Low",
        status: null,
        completed: true,
      },
    ],
  },
  {
    id: "fri-11",
    day: "Fri",
    date: "11",
    fullDate: "December 11",
    tasks: [
      {
        id: "fri-1",
        time: "11:00 AM – 12:00 PM (1h)",
        title: "Weekly wrap-up",
        effort: "Low",
        priority: "Medium",
        status: null,
        completed: false,
      },
      {
        id: "fri-2",
        time: "3:00 PM – 4:00 PM (1h)",
        title: "Read a chapter",
        effort: "Low",
        priority: "Low",
        status: null,
        completed: false,
      },
    ],
  },
];

function buildInitialCompletedMap() {
  const map = {};
  for (const day of PREVIEW_DAYS) {
    for (const task of day.tasks) {
      map[task.id] = task.completed;
    }
  }
  return map;
}

export default function AuthPreviewCard() {
  const [selectedDayId, setSelectedDayId] = useState("tue-8");
  const [completedById, setCompletedById] = useState(buildInitialCompletedMap);

  const activeDay =
    PREVIEW_DAYS.find((d) => d.id === selectedDayId) || PREVIEW_DAYS[1];

  const toggleTask = (taskId) => {
    setCompletedById((prev) => ({
      ...prev,
      [taskId]: !prev[taskId],
    }));
  };

  return (
    <section
      aria-label="Interactive Paced day preview"
      className="flex w-full max-w-[560px] flex-col gap-4 rounded-[var(--radius-xl)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-medium)]"
    >
      <div className="flex items-center justify-between gap-3">
        <h2 className="m-0 text-[20px] leading-[28px] font-medium text-[var(--color-text-primary)]">
          Your day
        </h2>
        <span className="text-[12px] leading-[16px] font-medium text-[var(--color-text-secondary)]">
          {activeDay.fullDate}
        </span>
      </div>

      <div
        role="tablist"
        aria-label="Preview week days"
        className="grid h-[64px] grid-cols-5 items-center gap-2 rounded-[var(--radius-md)] bg-[var(--color-bg-default)] p-1"
      >
        {PREVIEW_DAYS.map((item) => {
          const isSelected = item.id === activeDay.id;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={isSelected}
              onClick={() => setSelectedDayId(item.id)}
              className={[
                "flex h-[56px] cursor-pointer flex-col items-center justify-center gap-1 rounded-[var(--radius-md)] border-0 p-1 transition-colors duration-150",
                isSelected
                  ? "bg-[var(--color-action-primary)] text-[var(--color-action-on-primary)]"
                  : "bg-transparent text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]",
              ].join(" ")}
            >
              <span className="text-[12px] leading-[16px] font-medium">
                {item.day}
              </span>
              <span className="text-[16px] leading-[24px] font-semibold">
                {item.date}
              </span>
            </button>
          );
        })}
      </div>

      <div key={activeDay.id} className="paced-step-enter flex flex-col gap-4">
        {activeDay.tasks.map((task) => {
          const isCompleted = Boolean(completedById[task.id]);
          return (
            <div
              key={task.id}
              className="flex items-center gap-3 rounded-[var(--radius-lg)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 transition-colors duration-150"
            >
              <div
                aria-hidden="true"
                className="flex h-[40px] w-[40px] shrink-0 items-center justify-center rounded-full bg-[var(--color-status-success-bg)] text-[var(--color-status-success-text)]"
              >
                <CalendarBlank size={22} weight="regular" />
              </div>

              <div className="flex min-w-0 flex-1 flex-col items-start gap-1">
                <span className="text-[12px] leading-[16px] font-medium text-[var(--color-text-secondary)]">
                  {task.time}
                </span>
                <span
                  className={[
                    "truncate text-[14px] leading-[20px] font-medium transition-colors duration-150",
                    isCompleted
                      ? "text-[var(--color-text-muted)] line-through"
                      : "text-[var(--color-text-primary)]",
                  ].join(" ")}
                >
                  {task.title}
                </span>
                <div className="flex flex-wrap items-center gap-1">
                  <span className="rounded-full bg-[var(--color-status-warning-bg)] px-2 py-1 text-[12px] leading-[16px] font-medium text-[var(--color-status-warning-text)]">
                    Effort: {task.effort}
                  </span>
                  <span className="rounded-full bg-[var(--color-status-warning-bg)] px-2 py-1 text-[12px] leading-[16px] font-medium text-[var(--color-status-warning-text)]">
                    Priority: {task.priority}
                  </span>
                  {task.status && !isCompleted ? (
                    <span className="rounded-full bg-[var(--color-status-info-bg)] px-2 py-1 text-[12px] leading-[16px] font-medium text-[var(--color-status-info-text)]">
                      {task.status}
                    </span>
                  ) : null}
                </div>
              </div>

              <button
                type="button"
                onClick={() => toggleTask(task.id)}
                aria-pressed={isCompleted}
                aria-label={
                  isCompleted
                    ? `Mark sample task "${task.title}" as pending`
                    : `Mark sample task "${task.title}" as completed`
                }
                className="flex h-[32px] w-[32px] shrink-0 cursor-pointer items-center justify-center rounded-full border-0 bg-transparent p-0 transition-transform duration-150 hover:scale-105"
              >
                <span
                  className={[
                    "flex h-[24px] w-[24px] items-center justify-center rounded-full transition-colors duration-150",
                    isCompleted
                      ? "bg-[var(--color-action-primary)] text-[var(--color-action-on-primary)]"
                      : "border-2 border-[var(--color-border-focus)] bg-transparent",
                  ].join(" ")}
                >
                  {isCompleted ? (
                    <Check size={14} weight="bold" aria-hidden="true" />
                  ) : null}
                </span>
              </button>

              <span
                aria-hidden="true"
                className="flex h-[20px] w-[20px] shrink-0 items-center justify-center text-[var(--color-text-muted)]"
              >
                <DotsThree size={20} weight="bold" />
              </span>
            </div>
          );
        })}
      </div>

      <p className="m-0 text-[14px] leading-[20px] font-normal text-[var(--color-text-secondary)]">
        One task at a time.
      </p>
    </section>
  );
}
