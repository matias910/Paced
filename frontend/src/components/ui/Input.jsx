import { forwardRef } from "react";

const Input = forwardRef(function Input(
  { id, label, error, hint, className = "", ...props },
  ref,
) {
  const errorId = error ? `${id}-error` : undefined;
  const hintId = !error && hint ? `${id}-hint` : undefined;
  const describedBy = errorId || hintId;

  return (
    <div className="flex w-full flex-col gap-1">
      {label ? (
        <label
          htmlFor={id}
          className="text-[12px] leading-[16px] font-medium text-[var(--color-text-secondary)]"
        >
          {label}
        </label>
      ) : null}
      <input
        ref={ref}
        id={id}
        aria-invalid={error ? "true" : "false"}
        aria-describedby={describedBy}
        className={[
          "h-[44px] w-full rounded-[var(--radius-sm)] border bg-[var(--color-bg-surface)] px-3 text-[14px] leading-[20px] text-[var(--color-text-primary)] placeholder:text-[var(--color-text-muted)] transition-colors duration-150 focus:outline-none focus:ring-2",
          error
            ? "border-[var(--color-status-error)] focus:border-[var(--color-status-error)] focus:ring-[var(--color-status-error)]/25"
            : "border-[var(--color-border-default)] focus:border-[var(--color-border-focus)] focus:ring-[var(--color-border-focus)]/20",
          className,
        ]
          .filter(Boolean)
          .join(" ")}
        {...props}
      />
      {error ? (
        <p
          id={errorId}
          role="alert"
          className="m-0 text-[12px] leading-[16px] font-medium text-[var(--color-status-error-text)]"
        >
          {error}
        </p>
      ) : hint ? (
        <p
          id={hintId}
          className="m-0 text-[12px] leading-[16px] font-medium text-[var(--color-text-muted)]"
        >
          {hint}
        </p>
      ) : null}
    </div>
  );
});

export default Input;
