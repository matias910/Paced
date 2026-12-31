import { WarningCircle, X } from "@phosphor-icons/react";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";

const SCOPE_OPTIONS = [
  { value: "this", label: "This task" },
  { value: "following", label: "This and following tasks" },
  { value: "all", label: "All tasks" },
];

function formatImpactLabel(impact) {
  if (!impact) return null;
  if (impact.kind === "unbounded") return "All remaining future occurrences";
  return `${impact.count} ${impact.count === 1 ? "occurrence" : "occurrences"}`;
}

export default function RecurrenceScopeDialog({
  isOpen,
  title = "Edit repeating task",
  subtitle = "Apply changes to:",
  allowedScopes = ["this", "following", "all"],
  disabledReasons = {},
  selectedScope,
  onSelectScope,
  plan = null,
  isPlanning = false,
  isCommitting = false,
  error = null,
  primaryLabel = "Continue",
  confirmLabel = "Confirm changes",
  destructive = false,
  onContinue,
  onConfirmPlan,
  onCancel,
}) {
  if (!isOpen) {
    return null;
  }

  const busy = isPlanning || isCommitting;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4"
      onClick={(e) => {
        if (e.target === e.currentTarget && !busy) {
          onCancel();
        }
      }}
    >
      {/* Figma RecurrenceScopeDialog (28:1153) */}
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="recurrence-scope-dialog-title"
        className="flex w-full max-w-[380px] flex-col gap-4 rounded-[24px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-medium)]"
      >
        {/* Header */}
        <div className="flex items-center justify-between gap-2">
          <h3
            id="recurrence-scope-dialog-title"
            className="m-0 text-[20px] leading-[28px] font-medium text-[var(--color-text-primary)]"
          >
            {title}
          </h3>
          <button
            type="button"
            onClick={onCancel}
            disabled={busy}
            aria-label="Close scope dialog"
            className="flex h-[32px] w-[32px] cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)] disabled:opacity-50"
          >
            <X size={20} aria-hidden="true" />
          </button>
        </div>

        {error ? <AlertBanner tone="error">{error}</AlertBanner> : null}

        {!plan ? (
          <>
            <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-primary)]">
              {subtitle}
            </p>

            {/* Figma 3-option radio group */}
            <div
              role="radiogroup"
              aria-label={subtitle}
              className="flex flex-col gap-3"
            >
              {SCOPE_OPTIONS.map((opt) => {
                const isAllowed = allowedScopes.includes(opt.value);
                const isSelected = selectedScope === opt.value;
                const reason = disabledReasons[opt.value];
                return (
                  <label
                    key={opt.value}
                    className={[
                      "flex flex-col gap-1",
                      isAllowed
                        ? "cursor-pointer"
                        : "cursor-not-allowed opacity-55",
                    ].join(" ")}
                  >
                    <span className="flex items-center gap-2.5">
                      <input
                        type="radio"
                        name="recurrence-scope"
                        value={opt.value}
                        checked={isSelected}
                        disabled={!isAllowed || busy}
                        onChange={() => onSelectScope(opt.value)}
                        className="sr-only"
                      />
                      <span
                        aria-hidden="true"
                        className={[
                          "flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-full border-2 transition-colors",
                          isSelected
                            ? "border-[var(--color-action-primary)] bg-[var(--color-action-primary)]"
                            : "border-[var(--color-action-primary)] bg-transparent",
                        ].join(" ")}
                      >
                        {isSelected ? (
                          <span className="h-[6px] w-[6px] rounded-full bg-[var(--color-action-on-primary)]" />
                        ) : null}
                      </span>
                      <span className="text-[14px] leading-[20px] font-normal text-[var(--color-text-primary)]">
                        {opt.label}
                      </span>
                    </span>
                    {!isAllowed && reason ? (
                      <span className="pl-[28px] text-[12px] leading-[16px] text-[var(--color-text-muted)]">
                        {reason}
                      </span>
                    ) : null}
                  </label>
                );
              })}
            </div>

            <div className="mt-1 flex items-center gap-3 pt-1">
              <Button
                type="button"
                variant="secondary"
                onClick={onCancel}
                disabled={busy}
              >
                Cancel
              </Button>
              <Button
                type="button"
                onClick={onContinue}
                disabled={
                  busy ||
                  !selectedScope ||
                  !allowedScopes.includes(selectedScope)
                }
              >
                {isPlanning ? "Checking impact..." : primaryLabel}
              </Button>
            </div>
          </>
        ) : (
          /* Impact & Warning confirmation step */
          <div className="flex flex-col gap-3">
            <div className="flex flex-col gap-2 rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-bg-hover)] p-3.5 text-[13px] leading-[18px]">
              <div className="flex items-center gap-2 font-medium text-[var(--color-text-primary)]">
                <WarningCircle
                  size={18}
                  className="shrink-0 text-[var(--color-status-warning-text)]"
                  aria-hidden="true"
                />
                <span>Review impact before continuing</span>
              </div>

              <ul className="m-0 flex list-none flex-col gap-1.5 p-0 text-[var(--color-text-secondary)]">
                <li>
                  <strong>Affected:</strong>{" "}
                  {formatImpactLabel(plan.affected_slots)}
                </li>
                {plan.detached_protected_count > 0 ? (
                  <li>
                    <strong>Preserved as standalone:</strong>{" "}
                    {plan.detached_protected_count}
                  </li>
                ) : null}
                {plan.removed_overdue_count > 0 ? (
                  <li>
                    <strong>Overdue removed:</strong>{" "}
                    {plan.removed_overdue_count}
                  </li>
                ) : null}
              </ul>

              {plan.warnings?.length ? (
                <ul
                  aria-label="Impact warnings"
                  className="m-0 mt-1 flex list-disc flex-col gap-1 pl-4 text-[12px] leading-[16px] text-[var(--color-status-warning-text)]"
                >
                  {plan.warnings.map((w) => (
                    <li key={w.code}>{w.message}</li>
                  ))}
                </ul>
              ) : null}
            </div>

            <div className="mt-1 flex items-center gap-3 pt-1">
              <Button
                type="button"
                variant="secondary"
                onClick={onCancel}
                disabled={busy}
              >
                Cancel
              </Button>
              {onConfirmPlan ? (
                destructive ? (
                  <button
                    type="button"
                    onClick={() => onConfirmPlan(plan)}
                    disabled={busy}
                    className="inline-flex h-[40px] cursor-pointer items-center justify-center rounded-[12px] border-0 bg-[var(--color-status-error-bg)] px-4 text-[14px] leading-[20px] font-medium text-[var(--color-status-error-text)] transition-opacity hover:opacity-90 disabled:opacity-60"
                  >
                    {isCommitting ? "Applying..." : confirmLabel}
                  </button>
                ) : (
                  <Button
                    type="button"
                    onClick={() => onConfirmPlan(plan)}
                    disabled={busy}
                  >
                    {isCommitting ? "Applying..." : confirmLabel}
                  </Button>
                )
              ) : null}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
