import { Check, Folder } from "@phosphor-icons/react";

const PRIORITY_STYLES = {
  high: {
    label: "Priority: High",
    classes:
      "bg-[var(--color-status-error-bg)] text-[var(--color-status-error-text)]",
  },
  medium: {
    label: "Priority: Medium",
    classes:
      "bg-[var(--color-status-warning-bg)] text-[var(--color-status-warning-text)]",
  },
  low: {
    label: "Priority: Low",
    classes:
      "bg-[var(--color-status-info-bg)] text-[var(--color-status-info-text)]",
  },
  none: {
    label: "Priority: None",
    classes: "bg-[var(--color-bg-hover)] text-[var(--color-text-secondary)]",
  },
};

const EFFORT_STYLES = {
  high: {
    label: "Effort: High",
    classes:
      "bg-[var(--color-status-error-bg)] text-[var(--color-status-error-text)]",
  },
  medium: {
    label: "Effort: Medium",
    classes:
      "bg-[var(--color-status-warning-bg)] text-[var(--color-status-warning-text)]",
  },
  low: {
    label: "Effort: Low",
    classes:
      "bg-[var(--color-status-info-bg)] text-[var(--color-status-info-text)]",
  },
  none: {
    label: "Effort: None",
    classes: "bg-[var(--color-bg-hover)] text-[var(--color-text-secondary)]",
  },
};

export function PriorityBadge({ priority, className = "" }) {
  const key = priority && PRIORITY_STYLES[priority] ? priority : "none";
  const cfg = PRIORITY_STYLES[key];
  return (
    <span
      className={[
        "inline-flex shrink-0 items-center rounded-full px-2.5 py-0.5 text-[12px] leading-[16px] font-medium whitespace-nowrap",
        cfg.classes,
        className,
      ]
        .filter(Boolean)
        .join(" ")}
    >
      {cfg.label}
    </span>
  );
}

export function EffortBadge({ effort, className = "" }) {
  const key = effort && EFFORT_STYLES[effort] ? effort : "none";
  const cfg = EFFORT_STYLES[key];
  return (
    <span
      className={[
        "inline-flex shrink-0 items-center rounded-full px-2.5 py-0.5 text-[12px] leading-[16px] font-medium whitespace-nowrap",
        cfg.classes,
        className,
      ]
        .filter(Boolean)
        .join(" ")}
    >
      {cfg.label}
    </span>
  );
}

export function StatusBadge({
  status,
  isOverdue = false,
  isOngoing = false,
  className = "",
}) {
  let label = "Pending";
  let toneClasses =
    "bg-[var(--color-bg-hover)] text-[var(--color-text-secondary)]";

  if (status === "completed") {
    label = "Completed";
    toneClasses =
      "bg-[var(--color-status-success-bg)] text-[var(--color-status-success-text)]";
  } else if (isOverdue) {
    label = "Overdue";
    toneClasses =
      "bg-[var(--color-status-error-bg)] text-[var(--color-status-error-text)]";
  } else if (isOngoing) {
    label = "Ongoing";
    toneClasses =
      "bg-[var(--color-status-info-bg)] text-[var(--color-status-info-text)]";
  }

  return (
    <span
      className={[
        "inline-flex shrink-0 items-center rounded-full px-2.5 py-0.5 text-[12px] leading-[16px] font-medium whitespace-nowrap",
        toneClasses,
        className,
      ]
        .filter(Boolean)
        .join(" ")}
    >
      {label}
    </span>
  );
}

export function CategoryTag({ name, className = "" }) {
  if (!name) {
    return (
      <span
        className={[
          "text-[14px] leading-[20px] text-[var(--color-text-secondary)]",
          className,
        ]
          .filter(Boolean)
          .join(" ")}
      >
        No category
      </span>
    );
  }
  return (
    <span
      className={[
        "inline-flex max-w-full items-center gap-1.5 rounded-full bg-[var(--color-bg-hover)] px-2.5 py-1 text-[12px] leading-[16px] font-medium text-[var(--color-text-primary)]",
        className,
      ]
        .filter(Boolean)
        .join(" ")}
    >
      <Folder
        size={14}
        weight="regular"
        className="shrink-0"
        aria-hidden="true"
      />
      <span className="truncate">{name}</span>
    </span>
  );
}

export function TaskCompletionCircle({ status, isOverdue = false }) {
  if (status === "completed") {
    return (
      <span
        aria-hidden="true"
        className="flex h-[22px] w-[22px] shrink-0 items-center justify-center rounded-full bg-[var(--color-action-primary)] text-[var(--color-action-on-primary)]"
      >
        <Check size={13} weight="bold" />
      </span>
    );
  }
  return (
    <span
      aria-hidden="true"
      className={[
        "flex h-[22px] w-[22px] shrink-0 rounded-full border-2 bg-transparent",
        isOverdue
          ? "border-[var(--color-status-error)]"
          : "border-[var(--color-action-primary)]",
      ].join(" ")}
    />
  );
}
