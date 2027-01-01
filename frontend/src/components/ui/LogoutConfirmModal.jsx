import { useEffect } from "react";
import { X } from "@phosphor-icons/react";
import Button from "./Button.jsx";

/**
 * Figma-faithful Log out confirmation dialog (ConfirmationDialog 26:1048).
 */
export default function LogoutConfirmModal({
  isOpen,
  isLoggingOut = false,
  onConfirm,
  onCancel,
}) {
  useEffect(() => {
    if (!isOpen) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape" && !isLoggingOut) {
        onCancel();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isOpen, isLoggingOut, onCancel]);

  if (!isOpen) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/35 p-4"
      onClick={(e) => {
        if (e.target === e.currentTarget && !isLoggingOut) onCancel();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="logout-confirm-title"
        className="flex w-full max-w-[400px] flex-col gap-4 rounded-[24px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-high)]"
      >
        <div className="flex items-center justify-between gap-2">
          <h2
            id="logout-confirm-title"
            className="m-0 text-[20px] leading-[28px] font-medium text-[var(--color-text-primary)]"
          >
            Log out?
          </h2>
          <button
            type="button"
            onClick={onCancel}
            disabled={isLoggingOut}
            aria-label="Close confirmation"
            className="flex h-[32px] w-[32px] cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)]"
          >
            <X size={20} aria-hidden="true" />
          </button>
        </div>

        <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
          Are you sure you want to log out of Paced on this device? You will
          need to sign in again to access your tasks.
        </p>

        <div className="flex items-center justify-end gap-3 pt-1">
          <Button
            type="button"
            variant="secondary"
            onClick={onCancel}
            disabled={isLoggingOut}
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            onClick={onConfirm}
            disabled={isLoggingOut}
          >
            {isLoggingOut ? "Logging out..." : "Log out"}
          </Button>
        </div>
      </div>
    </div>
  );
}
