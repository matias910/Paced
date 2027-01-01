import { Bell, X } from "@phosphor-icons/react";

/**
 * Non-blocking, accessible in-app reminder toast stack (Phase 06.5 M05).
 *
 * Per approved V1 scope (RT43):
 * - Immediate open-session in-app alert only.
 * - No notification history panel, no snooze, no read/unread inbox.
 */
export default function ReminderToastStack({ reminders, onDismiss }) {
  if (!Array.isArray(reminders) || reminders.length === 0) {
    return null;
  }

  return (
    <div
      aria-label="Active reminders"
      className="pointer-events-none fixed right-4 bottom-4 z-50 flex w-[calc(100%-2rem)] max-w-[380px] flex-col gap-2.5 sm:right-6 sm:bottom-6"
    >
      {reminders.map((item) => (
        <div
          key={item.claimId}
          role="alert"
          aria-live="assertive"
          data-testid="in-app-reminder-toast"
          className="pointer-events-auto flex items-start gap-3 rounded-[14px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 text-[var(--color-text-primary)] shadow-lg"
        >
          <span
            aria-hidden="true"
            className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[var(--color-status-info-bg)] text-[var(--color-status-info-text)]"
          >
            <Bell size={18} weight="regular" />
          </span>
          <div className="min-w-0 flex-1">
            <p className="m-0 text-[12px] leading-[16px] font-medium text-[var(--color-text-secondary)]">
              Reminder
            </p>
            <p className="m-0 mt-0.5 truncate text-[14px] leading-[20px] font-semibold text-[var(--color-text-primary)]">
              {item.title}
            </p>
            {item.body ? (
              <p className="m-0 mt-0.5 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
                {item.body}
              </p>
            ) : null}
          </div>
          <button
            type="button"
            onClick={() => onDismiss(item.claimId)}
            aria-label={`Dismiss reminder for ${item.title}`}
            className="flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)] focus-visible:outline-2 focus-visible:outline-[var(--color-border-focus)]"
          >
            <X size={16} weight="regular" />
          </button>
        </div>
      ))}
    </div>
  );
}
