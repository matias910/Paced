export default function Button({
  children,
  type = "button",
  variant = "primary",
  fullWidth = false,
  disabled = false,
  className = "",
  ...props
}) {
  const variantClasses =
    variant === "secondary"
      ? "border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]"
      : "bg-[var(--color-action-primary)] text-[var(--color-action-on-primary)] hover:bg-[var(--color-action-hover)]";

  return (
    <button
      type={type}
      disabled={disabled}
      className={[
        "inline-flex h-[40px] items-center justify-center gap-2 rounded-[var(--radius-md)] px-4 text-[14px] leading-[20px] font-medium transition-colors duration-150 cursor-pointer disabled:cursor-not-allowed disabled:opacity-60",
        fullWidth ? "w-full" : "",
        variantClasses,
        className,
      ]
        .filter(Boolean)
        .join(" ")}
      {...props}
    >
      {children}
    </button>
  );
}
