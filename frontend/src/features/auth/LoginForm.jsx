import { useState } from "react";
import { useForm } from "react-hook-form";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import Input from "../../components/ui/Input.jsx";
import PasswordInput from "../../components/ui/PasswordInput.jsx";
import TextLink from "../../components/ui/TextLink.jsx";
import {
  isCsrfFailedError,
  isNetworkOrUnavailableError,
  isRateLimitError,
} from "../../services/api/errors.js";

export default function LoginForm({ onSuccess, onSwitchToRegister }) {
  const { login } = useAuth();
  const [formError, setFormError] = useState(null);
  const [showRecoveryNotice, setShowRecoveryNotice] = useState(false);

  const {
    register: registerField,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm({
    defaultValues: {
      email: "",
      password: "",
    },
  });

  const onSubmit = async (values) => {
    if (isSubmitting) {
      return;
    }
    setFormError(null);

    try {
      const account = await login({
        email: values.email,
        password: values.password,
      });
      if (account && onSuccess) {
        onSuccess(account);
      }
    } catch (error) {
      if (isCsrfFailedError(error)) {
        setFormError(
          "Your security token expired and has been refreshed. Please try logging in again.",
        );
        return;
      }

      if (isRateLimitError(error)) {
        const waitHint = error.retryAfter
          ? ` Please try again in ${error.retryAfter} seconds.`
          : " Please wait before trying again.";
        setFormError(`Too many login attempts.${waitHint}`);
        return;
      }

      if (isNetworkOrUnavailableError(error)) {
        setFormError(
          error.message ||
            "Unable to reach the server. Check your connection and try again.",
        );
        return;
      }

      if (error?.details && typeof error.details === "object") {
        let appliedFieldError = false;
        for (const [field, messages] of Object.entries(error.details)) {
          const messageText = Array.isArray(messages)
            ? messages[0]
            : String(messages);
          if (field === "email" || field === "password") {
            setError(field, { type: "server", message: messageText });
            appliedFieldError = true;
          }
        }
        if (appliedFieldError) {
          return;
        }
      }

      setFormError(
        error?.message || "Invalid email or password. Please try again.",
      );
    }
  };

  return (
    <div className="paced-step-enter flex flex-col gap-5">
      <header className="flex flex-col gap-2">
        <p className="m-0 text-[12px] leading-[16px] font-medium tracking-[0.04em] text-[var(--color-action-link)]">
          WELCOME TO PACED
        </p>
        <h1 className="m-0 text-[36px] leading-[44px] font-semibold tracking-tight text-[var(--color-text-primary)] sm:text-[40px] sm:leading-[48px]">
          Welcome back.
        </h1>
        <p className="m-0 text-[16px] leading-[24px] font-normal text-[var(--color-text-secondary)]">
          Log in to pick up where you left off.
        </p>
      </header>

      <form
        onSubmit={handleSubmit(onSubmit)}
        noValidate
        aria-label="Log in"
        className="flex flex-col gap-5"
      >
        {formError ? <AlertBanner tone="error">{formError}</AlertBanner> : null}

        <Input
          id="login-email"
          label="Email address"
          type="email"
          autoComplete="email"
          placeholder="Enter your email"
          error={errors.email?.message}
          {...registerField("email", {
            required: "Email is required.",
          })}
        />

        <PasswordInput
          id="login-password"
          label="Password"
          autoComplete="current-password"
          placeholder="Enter your password"
          error={errors.password?.message}
          {...registerField("password", {
            required: "Password is required.",
          })}
        />

        <div className="flex flex-col items-start gap-2">
          <TextLink
            aria-expanded={showRecoveryNotice}
            onClick={() => setShowRecoveryNotice((prev) => !prev)}
          >
            Forgot password?
          </TextLink>
          {showRecoveryNotice ? (
            <AlertBanner tone="info">
              Password recovery is not available yet. It will be enabled in an
              upcoming update (A08).
            </AlertBanner>
          ) : null}
        </div>

        <Button type="submit" fullWidth disabled={isSubmitting}>
          {isSubmitting ? "Logging in..." : "Log in"}
        </Button>
      </form>

      <p className="m-0 flex items-center gap-2 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
        <span>New to Paced?</span>
        <TextLink onClick={onSwitchToRegister}>Create an account</TextLink>
      </p>
    </div>
  );
}
