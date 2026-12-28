import { forwardRef, useState } from "react";

const PasswordInput = forwardRef(function PasswordInput(
  { id, label, error, hint, className = "", ...props },
  ref,
) {
  const [visible, setVisible] = useState(false);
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
      <div
        className={[
          "flex h-[44px] w-full items-center gap-2 rounded-[var(--radius-sm)] border bg-[var(--color-bg-surface)] px-3 transition-colors duration-150 focus-within:ring-2",
          error
            ? "border-[var(--color-status-error)] focus-within:border-[var(--color-status-error)] focus-within:ring-[var(--color-status-error)]/25"
            : "border-[var(--color-border-default)] focus-within:border-[var(--color-border-focus)] focus-within:ring-[var(--color-border-focus)]/20",
        ].join(" ")}
      >
        <input
          ref={ref}
          id={id}
          type={visible ? "text" : "password"}
          aria-invalid={error ? "true" : "false"}
          aria-describedby={describedBy}
          className={[
            "min-w-0 flex-1 border-0 bg-transparent p-0 text-[14px] leading-[20px] text-[var(--color-text-primary)] placeholder:text-[var(--color-text-muted)] focus:outline-none",
            className,
          ]
            .filter(Boolean)
            .join(" ")}
          {...props}
        />
        <button
          type="button"
          onClick={() => setVisible((prev) => !prev)}
          aria-pressed={visible}
          aria-label={
            visible
              ? `Hide ${label || "password"}`
              : `Show ${label || "password"}`
          }
          className="shrink-0 cursor-pointer rounded-[var(--radius-xs)] border-0 bg-transparent px-1 py-0.5 text-[14px] leading-[20px] font-medium text-[var(--color-action-link)] transition-colors duration-150 hover:underline"
        >
          {visible ? "Hide" : "Show"}
        </button>
      </div>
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

export default PasswordInput;
