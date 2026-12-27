import { useState } from "react";
import { useForm } from "react-hook-form";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import {
  isCsrfFailedError,
  isNetworkOrUnavailableError,
  isRateLimitError,
} from "../../services/api/errors.js";

const PASSWORD_MIN_LENGTH = 15;
const PASSWORD_MAX_LENGTH = 128;

function formatRegisterError(error) {
  if (isRateLimitError(error)) {
    return error.retryAfter
      ? `Too many registration attempts. Please wait ${error.retryAfter} seconds and try again.`
      : "Too many registration attempts. Please wait before trying again.";
  }
  if (isCsrfFailedError(error)) {
    return "Your security token expired and has been refreshed. Please submit again.";
  }
  if (isNetworkOrUnavailableError(error)) {
    return (
      error.message ||
      "Unable to reach the server. Please check your connection and try again."
    );
  }
  return error?.message || "Unable to complete registration.";
}

export default function RegisterForm({ onSuccess }) {
  const { register: registerUser } = useAuth();
  const [formError, setFormError] = useState(null);

  const {
    register,
    handleSubmit,
    getValues,
    setError,
    formState: { errors, isSubmitting },
  } = useForm({
    defaultValues: {
      email: "",
      password: "",
      passwordConfirmation: "",
    },
  });

  const onSubmit = async (values) => {
    setFormError(null);
    try {
      const account = await registerUser({
        email: values.email,
        password: values.password,
        passwordConfirmation: values.passwordConfirmation,
      });
      if (account && onSuccess) {
        onSuccess(account);
      }
    } catch (error) {
      if (error?.details && typeof error.details === "object") {
        let mappedFieldError = false;
        const fieldMap = {
          email: "email",
          password: "password",
          password_confirmation: "passwordConfirmation",
        };
        for (const [serverField, messages] of Object.entries(error.details)) {
          const formField = fieldMap[serverField];
          if (formField && Array.isArray(messages) && messages.length > 0) {
            setError(formField, { type: "server", message: messages[0] });
            mappedFieldError = true;
          }
        }
        if (mappedFieldError) {
          return;
        }
      }
      setFormError(formatRegisterError(error));
    }
  };

  return (
    <form
      onSubmit={handleSubmit(onSubmit)}
      noValidate
      aria-label="Create account"
    >
      {formError ? <p role="alert">{formError}</p> : null}

      <div>
        <label htmlFor="register-email">Email</label>
        <input
          id="register-email"
          type="email"
          autoComplete="email"
          disabled={isSubmitting}
          {...register("email", {
            required: "Email is required.",
          })}
        />
        {errors.email ? <p role="alert">{errors.email.message}</p> : null}
      </div>

      <div>
        <label htmlFor="register-password">Password</label>
        <input
          id="register-password"
          type="password"
          autoComplete="new-password"
          disabled={isSubmitting}
          {...register("password", {
            required: "Password is required.",
            validate: (value) => {
              if (
                value.length < PASSWORD_MIN_LENGTH ||
                value.length > PASSWORD_MAX_LENGTH
              ) {
                return `Password must be between ${PASSWORD_MIN_LENGTH} and ${PASSWORD_MAX_LENGTH} characters.`;
              }
              return true;
            },
          })}
        />
        {errors.password ? <p role="alert">{errors.password.message}</p> : null}
      </div>

      <div>
        <label htmlFor="register-password-confirmation">Confirm password</label>
        <input
          id="register-password-confirmation"
          type="password"
          autoComplete="new-password"
          disabled={isSubmitting}
          {...register("passwordConfirmation", {
            required: "Please confirm your password.",
            validate: (value) =>
              value === getValues("password") || "Passwords do not match.",
          })}
        />
        {errors.passwordConfirmation ? (
          <p role="alert">{errors.passwordConfirmation.message}</p>
        ) : null}
      </div>

      <button type="submit" disabled={isSubmitting}>
        {isSubmitting ? "Creating account..." : "Create account"}
      </button>
    </form>
  );
}
