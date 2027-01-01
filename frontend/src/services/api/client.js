import { clearCsrfToken, getCsrfToken, setCsrfToken } from "./csrfStore.js";
import { ApiError } from "./errors.js";

const API_BASE = "/api/v1";
const UNSAFE_METHODS = new Set(["POST", "PATCH", "PUT", "DELETE"]);

function buildApiUrl(path) {
  if (
    typeof path !== "string" ||
    !path.startsWith("/") ||
    path.startsWith("//")
  ) {
    throw new Error("API path must be a relative path starting with '/'.");
  }
  return `${API_BASE}${path}`;
}

function parseRetryAfter(headerValue) {
  if (!headerValue) {
    return null;
  }
  const parsed = Number.parseInt(headerValue, 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
}

async function performFetch(url, init) {
  try {
    return await fetch(url, init);
  } catch (error) {
    if (error && error.name === "AbortError") {
      throw new ApiError({
        kind: "aborted",
        code: "REQUEST_ABORTED",
        message: "The request was cancelled.",
      });
    }
    throw new ApiError({
      kind: "network",
      code: "NETWORK_ERROR",
      message:
        "Unable to reach the server. Check your connection and try again.",
    });
  }
}

async function parseJsonSafe(response) {
  const text = await response.text();
  if (!text) {
    return null;
  }
  try {
    return JSON.parse(text);
  } catch {
    throw new ApiError({
      kind: "invalid_response",
      status: response.status,
      code: "INVALID_RESPONSE",
      message: "Received an unexpected response from the server.",
    });
  }
}

export async function bootstrapCsrf({ signal } = {}) {
  const response = await performFetch(buildApiUrl("/auth/csrf/"), {
    method: "GET",
    credentials: "same-origin",
    cache: "no-store",
    headers: { Accept: "application/json" },
    signal,
  });

  if (!response.ok) {
    const body = await parseJsonSafe(response).catch(() => null);
    throw new ApiError({
      kind: "api",
      status: response.status,
      code: body?.code || "CSRF_BOOTSTRAP_FAILED",
      message: body?.message || "Unable to initialize security token.",
      details: body?.details || null,
      retryAfter: parseRetryAfter(response.headers.get("Retry-After")),
    });
  }

  const data = await parseJsonSafe(response);
  if (!data || typeof data.csrf_token !== "string" || !data.csrf_token) {
    throw new ApiError({
      kind: "invalid_response",
      status: response.status,
      code: "INVALID_RESPONSE",
      message: "Security token missing from server response.",
    });
  }

  setCsrfToken(data.csrf_token);
  return data.csrf_token;
}

function shouldNotifyScheduleMutation(method, path) {
  if (!UNSAFE_METHODS.has(method)) return false;
  return (
    path.startsWith("/tasks/") ||
    path.startsWith("/recurring-series/") ||
    path.startsWith("/occurrences/")
  );
}

function emitScheduleMutated() {
  if (
    typeof window !== "undefined" &&
    typeof window.dispatchEvent === "function"
  ) {
    try {
      window.dispatchEvent(new CustomEvent("paced:schedule-mutated"));
    } catch {
      // Ignore in restricted environments
    }
  }
}

export async function apiRequest(
  path,
  { method = "GET", body, headers: extraHeaders, signal, requireCsrf } = {},
) {
  const normalizedMethod = method.toUpperCase();
  const needsCsrf =
    requireCsrf !== undefined
      ? requireCsrf
      : UNSAFE_METHODS.has(normalizedMethod);

  let csrfToken = getCsrfToken();
  if (needsCsrf && !csrfToken) {
    csrfToken = await bootstrapCsrf({ signal });
  }

  const headers = {
    Accept: "application/json",
    ...(extraHeaders || {}),
  };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (needsCsrf && csrfToken) {
    headers["X-CSRFToken"] = csrfToken;
  }

  const response = await performFetch(buildApiUrl(path), {
    method: normalizedMethod,
    credentials: "same-origin",
    cache: "no-store",
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    signal,
  });

  if (response.status === 204) {
    if (shouldNotifyScheduleMutation(normalizedMethod, path)) {
      emitScheduleMutated();
    }
    return undefined;
  }

  if (!response.ok) {
    const errorBody = await parseJsonSafe(response).catch(() => null);
    const code =
      typeof errorBody?.code === "string"
        ? errorBody.code
        : response.status >= 500
          ? "INTERNAL_ERROR"
          : "REQUEST_FAILED";
    const message =
      typeof errorBody?.message === "string"
        ? errorBody.message
        : "The request could not be completed.";
    const details =
      errorBody &&
      typeof errorBody.details === "object" &&
      errorBody.details !== null
        ? errorBody.details
        : null;
    const retryAfter = parseRetryAfter(response.headers.get("Retry-After"));

    // On CSRF_FAILED: clear stale token and never auto-replay the unsafe request.
    if (response.status === 403 && code === "CSRF_FAILED") {
      clearCsrfToken();
    }

    throw new ApiError({
      kind: "api",
      status: response.status,
      code,
      message,
      details,
      retryAfter,
    });
  }

  const data = await parseJsonSafe(response);
  if (shouldNotifyScheduleMutation(normalizedMethod, path)) {
    emitScheduleMutated();
  }
  return data;
}
