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

export async function requestRecovery({ email, signal }) {
  const data = await apiRequest("/auth/recovery/request/", {
    method: "POST",
    body: { email },
    signal,
    requireCsrf: true,
  });
  return {
    challengeId: data.challenge_id,
    expiresInSeconds: data.expires_in_seconds,
    resendAfterSeconds: data.resend_after_seconds,
    message: data.message,
  };
}

export async function verifyRecovery({ challengeId, code, signal }) {
  const data = await apiRequest("/auth/recovery/verify/", {
    method: "POST",
    body: {
      challenge_id: challengeId,
      code,
    },
    signal,
    requireCsrf: true,
  });
  return {
    resetGrant: data.reset_grant,
    expiresInSeconds: data.expires_in_seconds,
  };
}

export async function resetRecoveryPassword({
  resetGrant,
  newPassword,
  passwordConfirmation,
  signal,
}) {
  await apiRequest("/auth/recovery/reset/", {
    method: "POST",
    headers: {
      "X-Reset-Grant": resetGrant,
    },
    body: {
      new_password: newPassword,
      password_confirmation: passwordConfirmation,
    },
    signal,
    requireCsrf: true,
  });
}

export async function cancelRecovery({ challengeId, signal }) {
  await apiRequest("/auth/recovery/cancel/", {
    method: "POST",
    body: { challenge_id: challengeId },
    signal,
    requireCsrf: true,
  });
}

export async function deleteAccount({
  currentPassword,
  confirmIrreversible,
  signal,
}) {
  await apiRequest("/account/delete/", {
    method: "POST",
    body: {
      current_password: currentPassword,
      confirm_irreversible: confirmIrreversible,
    },
    signal,
    requireCsrf: true,
  });
}
