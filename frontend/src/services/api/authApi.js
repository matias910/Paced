import { apiRequest, bootstrapCsrf } from "./client.js";
import { setCsrfToken } from "./csrfStore.js";
import { ApiError } from "./errors.js";

function assertValidAccount(data) {
  if (
    !data ||
    typeof data.id !== "string" ||
    !data.id ||
    typeof data.email !== "string" ||
    !data.email
  ) {
    throw new ApiError({
      kind: "invalid_response",
      code: "INVALID_RESPONSE",
      message: "Account payload from server was invalid.",
    });
  }
  return { id: data.id, email: data.email };
}

export { bootstrapCsrf };

export async function getCurrentAccount({ signal } = {}) {
  const data = await apiRequest("/account/", {
    method: "GET",
    signal,
  });
  return assertValidAccount(data);
}

export async function registerAccount(
  { email, password, passwordConfirmation },
  { signal } = {},
) {
  const data = await apiRequest("/auth/register/", {
    method: "POST",
    body: {
      email,
      password,
      password_confirmation: passwordConfirmation,
    },
    signal,
  });

  const account = assertValidAccount(data?.account);
  if (typeof data?.csrf_token !== "string" || !data.csrf_token) {
    throw new ApiError({
      kind: "invalid_response",
      code: "INVALID_RESPONSE",
      message: "Rotated CSRF token missing from registration response.",
    });
  }
  setCsrfToken(data.csrf_token);
  return { account, csrfToken: data.csrf_token };
}

export async function loginAccount({ email, password }, { signal } = {}) {
  const data = await apiRequest("/auth/login/", {
    method: "POST",
    body: {
      email,
      password,
    },
    signal,
  });

  const account = assertValidAccount(data?.account);
  if (typeof data?.csrf_token !== "string" || !data.csrf_token) {
    throw new ApiError({
      kind: "invalid_response",
      code: "INVALID_RESPONSE",
      message: "Rotated CSRF token missing from login response.",
    });
  }
  setCsrfToken(data.csrf_token);
  return { account, csrfToken: data.csrf_token };
}

export async function logoutAccount({ signal } = {}) {
  await apiRequest("/auth/logout/", {
    method: "POST",
    body: {},
    signal,
  });
}

export async function changePasswordAccount({
  currentPassword,
  newPassword,
  passwordConfirmation,
  signal,
}) {
  await apiRequest("/account/change-password/", {
    method: "POST",
    body: {
      current_password: currentPassword,
      new_password: newPassword,
      password_confirmation: passwordConfirmation,
    },
    signal,
  });
}
