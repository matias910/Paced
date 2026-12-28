import { useEffect, useState } from "react";
import { Check } from "@phosphor-icons/react";
import { useForm } from "react-hook-form";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import Input from "../../components/ui/Input.jsx";
import PasswordInput from "../../components/ui/PasswordInput.jsx";
import TextLink from "../../components/ui/TextLink.jsx";
import {
  bootstrapCsrf,
  cancelRecovery,
  requestRecovery,
  resetRecoveryPassword,
  verifyRecovery,
} from "../../services/api/authApi.js";
import { clearCsrfToken } from "../../services/api/csrfStore.js";
import {
  isCsrfFailedError,
  isNetworkOrUnavailableError,
  isRateLimitError,
} from "../../services/api/errors.js";

const SIMPLE_EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export default function RecoveryFlow({ onBackToLogin }) {
  const [step, setStep] = useState("email"); // "email" | "code" | "reset" | "success"
  const [email, setEmail] = useState("");
  const [challengeId, setChallengeId] = useState(null);
  // Reset grant lives ONLY in component memory — never in URLs or storage.
  const [resetGrant, setResetGrant] = useState(null);

  const [cooldownSeconds, setCooldownSeconds] = useState(0);
  const [isResending, setIsResending] = useState(false);
  const [isCanceling, setIsCanceling] = useState(false);
  const [formError, setFormError] = useState(null);
  const [statusNotice, setStatusNotice] = useState(null);

  // Visual-only countdown guidance (backend enforces authoritative cooldown).
  useEffect(() => {
    if (cooldownSeconds <= 0) {
      return undefined;
    }
    const timer = window.setInterval(() => {
      setCooldownSeconds((prev) => (prev > 1 ? prev - 1 : 0));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [cooldownSeconds]);

  // Clear in-memory grant on unmount (handled automatically by React state GC).

  const emailForm = useForm({ defaultValues: { email: "" } });
  const codeForm = useForm({ defaultValues: { code: "" } });
  const resetForm = useForm({
    defaultValues: { newPassword: "", passwordConfirmation: "" },
  });

  const handleRequestSubmit = async (values) => {
    setFormError(null);
    setStatusNotice(null);
    try {
      const result = await requestRecovery({ email: values.email });
      setEmail(values.email.trim());
      setChallengeId(result.challengeId);
      setResetGrant(null);
      setCooldownSeconds(result.resendAfterSeconds || 60);
      codeForm.reset({ code: "" });
      setStep("code");
    } catch (error) {
      if (isCsrfFailedError(error)) {
        bootstrapCsrf().catch(() => {});
        setFormError(
          "Your security token expired and has been refreshed. Please submit again.",
        );
        return;
      }
      if (isRateLimitError(error)) {
        const wait = error.retryAfter
          ? ` Please wait ${error.retryAfter} seconds before trying again.`
          : " Please wait before trying again.";
        setFormError(`Too many recovery requests.${wait}`);
        if (error.retryAfter) {
          setCooldownSeconds(error.retryAfter);
        }
        return;
      }
      if (error?.details?.email) {
        const msg = Array.isArray(error.details.email)
          ? error.details.email[0]
          : String(error.details.email);
        emailForm.setError("email", { type: "server", message: msg });
        return;
      }
      setFormError(
        error?.message || "Unable to request a recovery code right now.",
      );
    }
  };

  const handleResend = async () => {
    if (isResending || !email) {
      return;
    }
    setIsResending(true);
    setFormError(null);
    setStatusNotice(null);
    try {
      const result = await requestRecovery({ email });
      setChallengeId(result.challengeId);
      setResetGrant(null);
      setCooldownSeconds(result.resendAfterSeconds || 60);
      codeForm.reset({ code: "" });
      setStatusNotice(
        "If an account exists for that email, a new recovery code will be sent.",
      );
    } catch (error) {
      if (isCsrfFailedError(error)) {
        bootstrapCsrf().catch(() => {});
        setFormError(
          "Your security token expired and has been refreshed. Please try again.",
        );
      } else if (isRateLimitError(error)) {
        const wait = error.retryAfter
          ? ` Please wait ${error.retryAfter} seconds.`
          : " Please wait before requesting another code.";
        setFormError(`Please wait before requesting a new code.${wait}`);
        if (error.retryAfter) {
          setCooldownSeconds(error.retryAfter);
        }
      } else {
        setFormError(
          error?.message || "Unable to resend a recovery code right now.",
        );
      }
    } finally {
      setIsResending(false);
    }
  };

  const handleCancelAndGoTo = async (destination) => {
    if (isCanceling) {
      return;
    }
    setIsCanceling(true);
    setFormError(null);
    setStatusNotice(null);
    const activeId = challengeId;
    setResetGrant(null);
    setChallengeId(null);
    setCooldownSeconds(0);

    try {
      if (activeId) {
        await cancelRecovery({ challengeId: activeId });
      }
    } catch {
      // Neutral cancellation: local recovery state is cleared regardless.
    } finally {
      setIsCanceling(false);
    }

    if (destination === "login") {
      onBackToLogin();
    } else {
      emailForm.reset({ email });
      setStep("email");
    }
  };

  const handleVerifySubmit = async (values) => {
    if (!challengeId) {
      setFormError("Recovery session expired. Please request a new code.");
      return;
    }
    setFormError(null);
    setStatusNotice(null);
    try {
      const result = await verifyRecovery({
        challengeId,
        code: values.code.trim(),
      });
      setResetGrant(result.resetGrant);
      resetForm.reset({ newPassword: "", passwordConfirmation: "" });
      setStep("reset");
    } catch (error) {
      if (isCsrfFailedError(error)) {
        bootstrapCsrf().catch(() => {});
        setFormError(
          "Your security token expired and has been refreshed. Please submit again.",
        );
        return;
      }
      if (isRateLimitError(error)) {
        const wait = error.retryAfter
          ? ` Please try again in ${error.retryAfter} seconds.`
          : " Please wait before trying again.";
        setFormError(`Too many verification attempts.${wait}`);
        return;
      }
      if (error?.details?.code) {
        const msg = Array.isArray(error.details.code)
          ? error.details.code[0]
          : String(error.details.code);
        codeForm.setError("code", { type: "server", message: msg });
        return;
      }
      setFormError(
        error?.message || "Recovery code is invalid or has expired.",
      );
    }
  };

  const handleResetSubmit = async (values) => {
    const activeGrant = resetGrant;
    if (!activeGrant) {
      setFormError(
        "Your reset authorization is no longer active. Please start recovery again.",
      );
      return;
    }
    setFormError(null);
    setStatusNotice(null);
    try {
      await resetRecoveryPassword({
        resetGrant: activeGrant,
        newPassword: values.newPassword,
        passwordConfirmation: values.passwordConfirmation,
      });
      setResetGrant(null);
      setChallengeId(null);
      clearCsrfToken();
      resetForm.reset();
      setStep("success");
    } catch (error) {
      if (isCsrfFailedError(error)) {
        bootstrapCsrf().catch(() => {});
        setFormError(
          "Your security token expired and has been refreshed. Please submit again.",
        );
        return;
      }
      if (isNetworkOrUnavailableError(error)) {
        // Unknown outcome: clear in-memory grant, NEVER claim success or auto-replay.
        setResetGrant(null);
        setChallengeId(null);
        clearCsrfToken();
        setFormError(
          "Could not confirm whether your password was updated. Please return to log in to check your account, or start recovery again.",
        );
        return;
      }
      if (isRateLimitError(error)) {
        const wait = error.retryAfter
          ? ` Please try again in ${error.retryAfter} seconds.`
          : " Please wait before trying again.";
        setFormError(`Too many reset attempts.${wait}`);
        return;
      }
      if (error?.details && typeof error.details === "object") {
        let applied = false;
        for (const [field, messages] of Object.entries(error.details)) {
          const msg = Array.isArray(messages) ? messages[0] : String(messages);
          if (field === "new_password") {
            resetForm.setError("newPassword", { type: "server", message: msg });
            applied = true;
          } else if (field === "password_confirmation") {
            resetForm.setError("passwordConfirmation", {
              type: "server",
              message: msg,
            });
            applied = true;
          }
        }
        if (applied) {
          return;
        }
      }
      if (error?.code === "RESET_GRANT_INVALID") {
        setResetGrant(null);
      }
      setFormError(
        error?.message ||
          "Password reset authorization is invalid or has expired.",
      );
    }
  };

  if (step === "email") {
    return (
      <div
        key="recovery-email"
        className="paced-step-enter flex flex-col gap-5"
      >
        <header className="flex flex-col gap-2">
          <p className="m-0 text-[12px] leading-[16px] font-medium tracking-[0.04em] text-[var(--color-action-link)]">
            PASSWORD RECOVERY · 1 OF 3
          </p>
          <h1 className="m-0 text-[36px] leading-[44px] font-semibold tracking-tight text-[var(--color-text-primary)] sm:text-[40px] sm:leading-[48px]">
            Forgot your password?
          </h1>
          <p className="m-0 text-[16px] leading-[24px] font-normal text-[var(--color-text-secondary)]">
            Enter your email address to request a recovery code.
          </p>
        </header>

        <form
          onSubmit={emailForm.handleSubmit(handleRequestSubmit)}
          noValidate
          aria-label="Request password recovery"
          className="flex flex-col gap-5"
        >
          {formError ? (
            <AlertBanner tone="error">{formError}</AlertBanner>
          ) : null}

          <Input
            id="recovery-email"
            label="Email address"
            type="email"
            autoComplete="email"
            placeholder="Enter your email"
            error={emailForm.formState.errors.email?.message}
            {...emailForm.register("email", {
              required: "Email is required.",
              pattern: {
                value: SIMPLE_EMAIL_PATTERN,
                message: "Enter a valid email address.",
              },
            })}
          />

          <Button
            type="submit"
            fullWidth
            disabled={emailForm.formState.isSubmitting}
          >
            {emailForm.formState.isSubmitting ? "Sending..." : "Send code"}
          </Button>
        </form>

        <div>
          <TextLink onClick={onBackToLogin}>Back to log in</TextLink>
        </div>
      </div>
    );
  }

  if (step === "code") {
    return (
      <div key="recovery-code" className="paced-step-enter flex flex-col gap-5">
        <header className="flex flex-col gap-2">
          <p className="m-0 text-[12px] leading-[16px] font-medium tracking-[0.04em] text-[var(--color-action-link)]">
            PASSWORD RECOVERY · 2 OF 3
          </p>
          <h1 className="m-0 text-[36px] leading-[44px] font-semibold tracking-tight text-[var(--color-text-primary)] sm:text-[40px] sm:leading-[48px]">
            Check your email.
          </h1>
          <p className="m-0 text-[16px] leading-[24px] font-normal text-[var(--color-text-secondary)]">
            If an account exists for that email, a recovery code will be sent.
          </p>
        </header>

        <form
          onSubmit={codeForm.handleSubmit(handleVerifySubmit)}
          noValidate
          aria-label="Verify recovery code"
          className="flex flex-col gap-5"
        >
          {formError ? (
            <AlertBanner tone="error">{formError}</AlertBanner>
          ) : null}
          {statusNotice ? (
            <AlertBanner tone="info">{statusNotice}</AlertBanner>
          ) : null}

          <Input
            id="recovery-code"
            label="Recovery code"
            type="text"
            inputMode="numeric"
            autoComplete="one-time-code"
            maxLength={6}
            placeholder="Enter code"
            error={codeForm.formState.errors.code?.message}
            {...codeForm.register("code", {
              required: "Recovery code is required.",
              pattern: {
                value: /^\d{6}$/,
                message: "Enter the 6-digit recovery code.",
              },
            })}
          />

          <Button
            type="submit"
            fullWidth
            disabled={codeForm.formState.isSubmitting}
          >
            {codeForm.formState.isSubmitting ? "Verifying..." : "Verify code"}
          </Button>
        </form>

        <div className="flex flex-col items-start gap-3">
          <p className="m-0 flex items-center gap-2 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
            <span>Didn&apos;t receive a code?</span>
            <TextLink
              onClick={handleResend}
              disabled={isResending || cooldownSeconds > 0}
              className="disabled:cursor-not-allowed disabled:opacity-60"
            >
              {isResending
                ? "Sending..."
                : cooldownSeconds > 0
                  ? `Try again (${cooldownSeconds}s)`
                  : "Try again"}
            </TextLink>
          </p>

          <div className="flex items-center gap-4">
            <TextLink
              onClick={() => handleCancelAndGoTo("email")}
              disabled={isCanceling}
            >
              Change email address
            </TextLink>
            <TextLink
              onClick={() => handleCancelAndGoTo("login")}
              disabled={isCanceling}
            >
              Cancel recovery
            </TextLink>
          </div>
        </div>
      </div>
    );
  }

  if (step === "reset") {
    return (
      <div
        key="recovery-reset"
        className="paced-step-enter flex flex-col gap-5"
      >
        <header className="flex flex-col gap-2">
          <p className="m-0 text-[12px] leading-[16px] font-medium tracking-[0.04em] text-[var(--color-action-link)]">
            PASSWORD RECOVERY · 3 OF 3
          </p>
          <h1 className="m-0 text-[36px] leading-[44px] font-semibold tracking-tight text-[var(--color-text-primary)] sm:text-[40px] sm:leading-[48px]">
            Set a new password.
          </h1>
          <p className="m-0 text-[16px] leading-[24px] font-normal text-[var(--color-text-secondary)]">
            Choose a new password for your Paced account.
          </p>
        </header>

        <form
          onSubmit={resetForm.handleSubmit(handleResetSubmit)}
          noValidate
          aria-label="Set a new password"
          className="flex flex-col gap-5"
        >
          {formError ? (
            <AlertBanner tone="error">{formError}</AlertBanner>
          ) : null}

          <PasswordInput
            id="recovery-new-password"
            label="New password"
            autoComplete="new-password"
            placeholder="Enter new password"
            hint="Use 15–128 characters. Spaces and symbols are allowed."
            error={resetForm.formState.errors.newPassword?.message}
            {...resetForm.register("newPassword", {
              required: "New password is required.",
              validate: (value) => {
                if (value.length < 15 || value.length > 128) {
                  return "Password must be between 15 and 128 characters.";
                }
                return true;
              },
            })}
          />

          <PasswordInput
            id="recovery-confirm-password"
            label="Confirm password"
            autoComplete="new-password"
            placeholder="Confirm password"
            error={resetForm.formState.errors.passwordConfirmation?.message}
            {...resetForm.register("passwordConfirmation", {
              required: "Please confirm your new password.",
              validate: (value) =>
                value === resetForm.getValues("newPassword") ||
                "Passwords do not match.",
            })}
          />

          <Button
            type="submit"
            fullWidth
            disabled={resetForm.formState.isSubmitting}
          >
            {resetForm.formState.isSubmitting
              ? "Updating..."
              : "Set new password"}
          </Button>
        </form>

        <div>
          <TextLink
            onClick={() => handleCancelAndGoTo("login")}
            disabled={isCanceling}
          >
            Cancel recovery
          </TextLink>
        </div>
      </div>
    );
  }

  return (
    <div
      key="recovery-success"
      className="paced-step-enter flex flex-col gap-5"
    >
      <header className="flex flex-col gap-2">
        <p className="m-0 text-[12px] leading-[16px] font-medium tracking-[0.04em] text-[var(--color-action-link)]">
          PASSWORD RECOVERY
        </p>
        <h1 className="m-0 text-[36px] leading-[44px] font-semibold tracking-tight text-[var(--color-text-primary)] sm:text-[40px] sm:leading-[48px]">
          You&apos;re all set.
        </h1>
        <p className="m-0 text-[16px] leading-[24px] font-normal text-[var(--color-text-secondary)]">
          Your password has been updated. Log in with your new password to
          continue.
        </p>
      </header>

      <div
        aria-hidden="true"
        className="flex h-[48px] w-[48px] items-center justify-center rounded-full bg-[var(--color-status-success-bg)] text-[var(--color-status-success-text)]"
      >
        <Check size={24} weight="regular" />
      </div>

      <Button type="button" fullWidth onClick={onBackToLogin}>
        Back to log in
      </Button>
    </div>
  );
}
