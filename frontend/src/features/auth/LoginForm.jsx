import { useState } from "react";
import { useForm } from "react-hook-form";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import {
  isCsrfFailedError,
  isNetworkOrUnavailableError,
  isRateLimitError,
} from "../../services/api/errors.js";

function formatAuthError(error) {
  if (isRateLimitError(error)) {
    return error.retryAfter
      ? `Too many attempts. Please wait ${error.retryAfter} seconds and try again.`
      : "Too many attempts. Please wait before trying again.";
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
  return error?.message || "Unable to sign in. Please try again.";
}

export default function LoginForm({ onSuccess }) {
  const { login } = useAuth();
  const [formError, setFormError] = useState(null);

  const {
    register,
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
      if (error?.details && typeof error.details === "object") {
        let mappedFieldError = false;
        for (const [field, messages] of Object.entries(error.details)) {
          if (
            (field === "email" || field === "password") &&
            Array.isArray(messages) &&
            messages.length > 0
          ) {
            setError(field, { type: "server", message: messages[0] });
            mappedFieldError = true;
          }
        }
        if (mappedFieldError) {
          return;
        }
      }
      setFormError(formatAuthError(error));
    }
  };

  return (
    <form onSubmit={handleSubmit(onSubmit)} noValidate aria-label="Sign in">
      {formError ? <p role="alert">{formError}</p> : null}

      <div>
        <label htmlFor="login-email">Email</label>
        <input
          id="login-email"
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
        <label htmlFor="login-password">Password</label>
        <input
          id="login-password"
          type="password"
          autoComplete="current-password"
          disabled={isSubmitting}
          {...register("password", {
            required: "Password is required.",
          })}
        />
        {errors.password ? <p role="alert">{errors.password.message}</p> : null}
      </div>

      <button type="submit" disabled={isSubmitting}>
        {isSubmitting ? "Signing in..." : "Sign in"}
      </button>
    </form>
  );
}
