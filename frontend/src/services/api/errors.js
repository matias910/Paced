export class ApiError extends Error {
  constructor({
    kind,
    status = null,
    code = "UNKNOWN_ERROR",
    message = "An unexpected error occurred.",
    details = null,
    retryAfter = null,
  }) {
    super(message);
    this.name = "ApiError";
    this.kind = kind;
    this.status = status;
    this.code = code;
    this.details = details;
    this.retryAfter = retryAfter;
  }
}

export function isAbortError(error) {
  return error instanceof ApiError && error.kind === "aborted";
}

export function isAuthenticationRequiredError(error) {
  return (
    error instanceof ApiError &&
    error.kind === "api" &&
    error.status === 403 &&
    error.code === "AUTHENTICATION_REQUIRED"
  );
}

export function isCsrfFailedError(error) {
  return (
    error instanceof ApiError &&
    error.kind === "api" &&
    error.status === 403 &&
    error.code === "CSRF_FAILED"
  );
}

export function isRateLimitError(error) {
  return (
    error instanceof ApiError &&
    error.kind === "api" &&
    (error.status === 429 || error.code === "RATE_LIMIT_EXCEEDED")
  );
}

export function isNetworkOrUnavailableError(error) {
  if (!(error instanceof ApiError)) {
    return false;
  }
  if (error.kind === "network" || error.kind === "invalid_response") {
    return true;
  }
  return (
    error.kind === "api" &&
    (error.status === null ||
      error.status >= 500 ||
      error.code === "DATA_UNAVAILABLE")
  );
}
