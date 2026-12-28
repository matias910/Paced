import { useEffect, useState } from "react";
import { X } from "@phosphor-icons/react";
import { useForm } from "react-hook-form";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import PasswordInput from "../../components/ui/PasswordInput.jsx";
import {
  isCsrfFailedError,
  isRateLimitError,
} from "../../services/api/errors.js";

export default function DeleteAccountModal({ isOpen, onClose }) {
  const { deleteAccount } = useAuth();
  const navigate = useNavigate();
  const [formError, setFormError] = useState(null);

  const {
    register: registerField,
    handleSubmit,
    setError,
    reset,
    formState: { errors, isSubmitting },
  } = useForm({
    defaultValues: {
      currentPassword: "",
      confirmIrreversible: false,
    },
  });

  useEffect(() => {
    if (!isOpen) {
      return undefined;
    }
    const handleKeyDown = (event) => {
      if (event.key === "Escape" && !isSubmitting) {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen, isSubmitting, onClose]);

  if (!isOpen) {
    return null;
  }

  const handleClose = () => {
    if (isSubmitting) {
      return;
    }
    setFormError(null);
    reset();
    onClose();
  };

  const onSubmit = async (values) => {
    if (isSubmitting) {
      return;
    }
    setFormError(null);

    try {
      const result = await deleteAccount({
        currentPassword: values.currentPassword,
        confirmIrreversible: values.confirmIrreversible === true,
      });

      if (
        result?.outcome === "deleted" ||
        result?.outcome === "unknown" ||
        result?.outcome === "session_expired"
      ) {
        reset();
        navigate("/auth", { replace: true });
      }
    } catch (error) {
      if (isCsrfFailedError(error)) {
        setFormError(
          "Your security token expired and has been refreshed. Please submit again to confirm deletion.",
        );
        return;
      }

      if (isRateLimitError(error)) {
        const waitHint = error.retryAfter
          ? ` Please try again in ${error.retryAfter} seconds.`
          : " Please wait before trying again.";
        setFormError(`Too many account deletion attempts.${waitHint}`);
        return;
      }

      if (error?.details && typeof error.details === "object") {
        let applied = false;
        for (const [field, messages] of Object.entries(error.details)) {
          const messageText = Array.isArray(messages)
            ? messages[0]
            : String(messages);
          if (field === "current_password") {
            setError("currentPassword", {
              type: "server",
              message: messageText,
            });
            applied = true;
          } else if (field === "confirm_irreversible") {
            setError("confirmIrreversible", {
              type: "server",
              message: messageText,
            });
            applied = true;
          }
        }
        if (applied) {
          return;
        }
      }

      setFormError(
        error?.message || "Unable to delete your account. Please try again.",
      );
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/35 px-4 py-6 backdrop-blur-[2px]"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) {
          handleClose();
        }
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="delete-account-title"
        className="paced-step-enter flex w-full max-w-[400px] flex-col gap-5 rounded-[var(--radius-xl)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-high)]"
      >
        <div className="flex items-start justify-between gap-4">
          <div className="flex flex-col gap-1.5">
            <h2
              id="delete-account-title"
              className="m-0 text-[20px] leading-[28px] font-medium text-[var(--color-text-primary)]"
            >
              Delete your account?
            </h2>
            <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
              This permanently removes your account and its associated data.
              This action cannot be undone.
            </p>
          </div>
          <button
            type="button"
            onClick={handleClose}
            disabled={isSubmitting}
            aria-label="Close delete account dialog"
            className="flex h-[32px] w-[32px] shrink-0 cursor-pointer items-center justify-center rounded-[var(--radius-sm)] border-0 bg-transparent text-[var(--color-text-secondary)] transition-colors duration-150 hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            <X size={18} weight="regular" aria-hidden="true" />
          </button>
        </div>

        <form
          onSubmit={handleSubmit(onSubmit)}
          noValidate
          aria-label="Delete account"
          className="flex flex-col gap-4"
        >
          {formError ? (
            <AlertBanner tone="error">{formError}</AlertBanner>
          ) : null}

          <PasswordInput
            id="delete-confirm-password"
            label="Confirm password"
            autoComplete="current-password"
            placeholder="Enter your password"
            error={errors.currentPassword?.message}
            {...registerField("currentPassword", {
              required: "Password is required to delete your account.",
            })}
          />

          <div className="flex flex-col gap-1">
            <label className="flex cursor-pointer items-start gap-2.5 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
              <input
                type="checkbox"
                className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--color-status-error)]"
                {...registerField("confirmIrreversible", {
                  validate: (value) =>
                    value === true ||
                    "You must confirm that deleting your account is permanent.",
                })}
              />
              <span>
                I understand that deleting my account is permanent and cannot be
                undone.
              </span>
            </label>
            {errors.confirmIrreversible?.message ? (
              <p
                role="alert"
                className="m-0 text-[12px] leading-[16px] font-medium text-[var(--color-status-error-text)]"
              >
                {errors.confirmIrreversible.message}
              </p>
            ) : null}
          </div>

          <div className="mt-1 flex items-center gap-3">
            <Button
              type="button"
              variant="secondary"
              onClick={handleClose}
              disabled={isSubmitting}
            >
              Cancel
            </Button>
            <button
              type="submit"
              disabled={isSubmitting}
              className="inline-flex h-[40px] cursor-pointer items-center justify-center rounded-[var(--radius-md)] border-0 bg-[var(--color-status-error-bg)] px-4 text-[14px] leading-[20px] font-medium text-[var(--color-status-error-text)] transition-opacity duration-150 hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {isSubmitting ? "Deleting..." : "Delete account"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
