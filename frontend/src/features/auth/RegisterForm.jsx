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

const SIMPLE_EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export default function RegisterForm({ onSuccess, onSwitchToLogin }) {
  const { register: registerAccount } = useAuth();
  const [step, setStep] = useState(1);
  const [formError, setFormError] = useState(null);

  const {
    register: registerField,
    handleSubmit,
    getValues,
    trigger,
    setError,
    formState: { errors, isSubmitting },
  } = useForm({
    defaultValues: {
      email: "",
      password: "",
      passwordConfirmation: "",
    },
  });

  const handleContinue = async () => {
    setFormError(null);
    const valid = await trigger("email");
    if (valid) {
      setStep(2);
    }
  };

  const handleStep1Submit = async (event) => {
    event.preventDefault();
    await handleContinue();
  };

  const onSubmit = async (values) => {
    if (isSubmitting) {
      return;
    }
    setFormError(null);

    try {
      const account = await registerAccount({
        email: values.email,
        password: values.password,
        passwordConfirmation: values.passwordConfirmation,
      });
      if (account && onSuccess) {
        onSuccess(account);
      }
    } catch (error) {
      if (isCsrfFailedError(error)) {
        setFormError(
          "Your security token expired and has been refreshed. Please try creating your account again.",
        );
        return;
      }

      if (isRateLimitError(error)) {
        const waitHint = error.retryAfter
          ? ` Please try again in ${error.retryAfter} seconds.`
          : " Please wait before trying again.";
        setFormError(`Too many registration attempts.${waitHint}`);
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
        let hasEmailError = false;
        for (const [field, messages] of Object.entries(error.details)) {
          const messageText = Array.isArray(messages)
            ? messages[0]
            : String(messages);
          if (field === "email") {
            setError("email", { type: "server", message: messageText });
            hasEmailError = true;
            appliedFieldError = true;
          } else if (field === "password") {
            setError("password", { type: "server", message: messageText });
            appliedFieldError = true;
          } else if (field === "password_confirmation") {
            setError("passwordConfirmation", {
              type: "server",
              message: messageText,
            });
            appliedFieldError = true;
          }
        }
        if (hasEmailError) {
          setStep(1);
          return;
        }
        if (appliedFieldError) {
          return;
        }
      }

      setFormError(
        error?.message || "Unable to create account with the provided details.",
      );
    }
  };

  if (step === 1) {
    return (
      <div
        key="register-step-1"
        className="paced-step-enter flex flex-col gap-5"
      >
        <header className="flex flex-col gap-2">
          <p className="m-0 text-[12px] leading-[16px] font-medium tracking-[0.04em] text-[var(--color-action-link)]">
            CREATE ACCOUNT · 1 OF 2
          </p>
          <h1 className="m-0 text-[36px] leading-[44px] font-semibold tracking-tight text-[var(--color-text-primary)] sm:text-[40px] sm:leading-[48px]">
            Find your pace.
          </h1>
          <p className="m-0 text-[16px] leading-[24px] font-normal text-[var(--color-text-secondary)]">
            Start with your email address for your new account.
          </p>
        </header>

        <form
          onSubmit={handleStep1Submit}
          noValidate
          aria-label="Create account step 1"
          className="flex flex-col gap-5"
        >
          {formError ? (
            <AlertBanner tone="error">{formError}</AlertBanner>
          ) : null}

          <Input
            id="register-email"
            label="Email address"
            type="email"
            autoComplete="email"
            placeholder="Enter your email"
            error={errors.email?.message}
            {...registerField("email", {
              required: "Email is required.",
              pattern: {
                value: SIMPLE_EMAIL_PATTERN,
                message: "Enter a valid email address.",
              },
            })}
          />

          <Button type="submit" fullWidth>
            Continue
          </Button>
        </form>

        <p className="m-0 flex items-center gap-2 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
          <span>Already have an account?</span>
          <TextLink onClick={onSwitchToLogin}>Log in</TextLink>
        </p>
      </div>
    );
  }

  return (
    <div key="register-step-2" className="paced-step-enter flex flex-col gap-5">
      <header className="flex flex-col gap-2">
        <p className="m-0 text-[12px] leading-[16px] font-medium tracking-[0.04em] text-[var(--color-action-link)]">
          CREATE ACCOUNT · 2 OF 2
        </p>
        <h1 className="m-0 text-[36px] leading-[44px] font-semibold tracking-tight text-[var(--color-text-primary)] sm:text-[40px] sm:leading-[48px]">
          Make it yours.
        </h1>
        <p className="m-0 text-[16px] leading-[24px] font-normal text-[var(--color-text-secondary)]">
          Choose a strong password to keep your account secure.
        </p>
        <p className="m-0 text-[12px] leading-[16px] font-medium text-[var(--color-text-muted)]">
          Account email: {getValues("email").trim()}
        </p>
      </header>

      <form
        onSubmit={handleSubmit(onSubmit)}
        noValidate
        aria-label="Create account step 2"
        className="flex flex-col gap-5"
      >
        {formError ? <AlertBanner tone="error">{formError}</AlertBanner> : null}

        <PasswordInput
          id="register-password"
          label="Password"
          autoComplete="new-password"
          placeholder="Create a password"
          error={errors.password?.message}
          {...registerField("password", {
            required: "Password is required.",
            validate: (value) => {
              if (value.length < 15 || value.length > 128) {
                return "Password must be between 15 and 128 characters.";
              }
              return true;
            },
          })}
        />

        <PasswordInput
          id="register-password-confirmation"
          label="Confirm password"
          autoComplete="new-password"
          placeholder="Confirm your password"
          error={errors.passwordConfirmation?.message}
          {...registerField("passwordConfirmation", {
            required: "Please confirm your password.",
            validate: (value) =>
              value === getValues("password") || "Passwords do not match.",
          })}
        />

        <p className="m-0 text-[12px] leading-[16px] font-medium text-[var(--color-text-muted)]">
          Use a strong, unique password (15–128 characters).
        </p>

        <Button type="submit" fullWidth disabled={isSubmitting}>
          {isSubmitting ? "Creating account..." : "Create account"}
        </Button>

        <div>
          <TextLink
            onClick={() => {
              setFormError(null);
              setStep(1);
            }}
          >
            Back to details
          </TextLink>
        </div>
      </form>
    </div>
  );
}
