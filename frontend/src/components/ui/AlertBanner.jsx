const TONE_CLASSES = {
  error:
    "bg-[var(--color-status-error-bg)] text-[var(--color-status-error-text)]",
  info: "bg-[var(--color-status-info-bg)] text-[var(--color-status-info-text)]",
  warning:
    "bg-[var(--color-status-warning-bg)] text-[var(--color-status-warning-text)]",
  success:
    "bg-[var(--color-status-success-bg)] text-[var(--color-status-success-text)]",
};

export default function AlertBanner({
  tone = "error",
  role,
  children,
  className = "",
}) {
  const resolvedRole = role || (tone === "error" ? "alert" : "status");

  return (
    <div
      role={resolvedRole}
      className={[
        "w-full rounded-[var(--radius-md)] px-3.5 py-2.5 text-[13px] leading-[18px] font-medium",
        TONE_CLASSES[tone] || TONE_CLASSES.error,
        className,
      ]
        .filter(Boolean)
        .join(" ")}
    >
      {children}
    </div>
  );
}
