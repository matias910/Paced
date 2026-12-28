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

export default function ChangePasswordModal({ isOpen, onClose }) {
  const { changePassword } = useAuth();
  const navigate = useNavigate();
  const [formError, setFormError] = useState(null);

  const {
    register: registerField,
    handleSubmit,
    getValues,
    setError,
    reset,
    formState: { errors, isSubmitting },
  } = useForm({
    defaultValues: {
      currentPassword: "",
      newPassword: "",
      passwordConfirmation: "",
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
      const result = await changePassword({
        currentPassword: values.currentPassword,
        newPassword: values.newPassword,
        passwordConfirmation: values.passwordConfirmation,
      });

      if (
        result?.outcome === "changed" ||
        result?.outcome === "unknown" ||
        result?.outcome === "session_expired"
      ) {
        reset();
        navigate("/auth", { replace: true });
      }
    } catch (error) {
      if (isCsrfFailedError(error)) {
        setFormError(
          "Your security token expired and has been refreshed. Please submit again to change your password.",
        );
        return;
      }

      if (isRateLimitError(error)) {
        const waitHint = error.retryAfter
          ? ` Please try again in ${error.retryAfter} seconds.`
          : " Please wait before trying again.";
        setFormError(`Too many password change attempts.${waitHint}`);
        return;
      }

      if (error?.details && typeof error.details === "object") {
        let appliedFieldError = false;
        for (const [field, messages] of Object.entries(error.details)) {
          const messageText = Array.isArray(messages)
            ? messages[0]
            : String(messages);
          if (field === "current_password") {
            setError("currentPassword", {
              type: "server",
              message: messageText,
            });
            appliedFieldError = true;
          } else if (field === "new_password") {
            setError("newPassword", { type: "server", message: messageText });
            appliedFieldError = true;
          } else if (field === "password_confirmation") {
            setError("passwordConfirmation", {
              type: "server",
              message: messageText,
            });
            appliedFieldError = true;
          }
        }
        if (appliedFieldError) {
          return;
        }
      }

      setFormError(
        error?.message || "Unable to update your password. Please try again.",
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
        aria-labelledby="change-password-title"
        className="paced-step-enter flex w-full max-w-[400px] flex-col gap-5 rounded-[var(--radius-xl)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-high)]"
      >
        <div className="flex items-start justify-between gap-4">
          <div className="flex flex-col gap-1.5">
            <h2
              id="change-password-title"
              className="m-0 text-[20px] leading-[28px] font-medium text-[var(--color-text-primary)]"
            >
              Change password
            </h2>
            <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
              Enter your current password and choose a new one.
            </p>
          </div>
          <button
            type="button"
            onClick={handleClose}
            disabled={isSubmitting}
            aria-label="Close change password dialog"
            className="flex h-[32px] w-[32px] shrink-0 cursor-pointer items-center justify-center rounded-[var(--radius-sm)] border-0 bg-transparent text-[var(--color-text-secondary)] transition-colors duration-150 hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            <X size={18} weight="regular" aria-hidden="true" />
          </button>
        </div>

        <form
          onSubmit={handleSubmit(onSubmit)}
          noValidate
          aria-label="Change password"
          className="flex flex-col gap-4"
        >
          {formError ? (
            <AlertBanner tone="error">{formError}</AlertBanner>
          ) : null}

          <PasswordInput
            id="change-current-password"
            label="Current password"
            autoComplete="current-password"
            placeholder="Enter current password"
            error={errors.currentPassword?.message}
            {...registerField("currentPassword", {
              required: "Current password is required.",
            })}
          />

          <PasswordInput
            id="change-new-password"
            label="New password"
            autoComplete="new-password"
            placeholder="Enter new password"
            hint="Use 15–128 characters. Spaces and symbols are allowed."
            error={errors.newPassword?.message}
            {...registerField("newPassword", {
              required: "New password is required.",
              validate: (value) => {
                if (value.length < 15 || value.length > 128) {
                  return "Password must be between 15 and 128 characters.";
                }
                if (value === getValues("currentPassword")) {
                  return "New password must be different from your current password.";
                }
                return true;
              },
            })}
          />

          <PasswordInput
            id="change-confirm-password"
            label="Confirm password"
            autoComplete="new-password"
            placeholder="Confirm new password"
            error={errors.passwordConfirmation?.message}
            {...registerField("passwordConfirmation", {
              required: "Please confirm your new password.",
              validate: (value) =>
                value === getValues("newPassword") || "Passwords do not match.",
            })}
          />

          <div className="mt-1 flex items-center gap-3">
            <Button
              type="button"
              variant="secondary"
              onClick={handleClose}
              disabled={isSubmitting}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting ? "Saving..." : "Save password"}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
