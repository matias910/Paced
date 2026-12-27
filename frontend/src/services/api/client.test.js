import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  bootstrapCsrf,
  loginAccount,
  logoutAccount,
  registerAccount,
} from "./authApi.js";
import { apiRequest } from "./client.js";
import { clearCsrfToken, getCsrfToken, setCsrfToken } from "./csrfStore.js";
import {
  ApiError,
  isAbortError,
  isAuthenticationRequiredError,
  isCsrfFailedError,
  isNetworkOrUnavailableError,
  isRateLimitError,
} from "./errors.js";

function jsonResponse(body, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json",
      ...extraHeaders,
    },
  });
}

describe("centralized API client and CSRF handling", () => {
  beforeEach(() => {
    clearCsrfToken();
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    clearCsrfToken();
  });

  it("enforces relative /api/v1/ URLs and same-origin credentials", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(jsonResponse({ id: "u-1", email: "a@example.com" }));

    await apiRequest("/account/");

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/v1/account/");
    expect(init.credentials).toBe("same-origin");
    expect(init.cache).toBe("no-store");

    await expect(
      apiRequest("https://evil.example/api/v1/account/"),
    ).rejects.toThrow(/relative path/i);
  });

  it("handles HTTP 204 responses without attempting JSON parsing", async () => {
    setCsrfToken("token-before-logout");
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response(null, { status: 204 }));

    const result = await logoutAccount();

    expect(result).toBeUndefined();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/auth/logout/");
    expect(fetchMock.mock.calls[0][1].headers["X-CSRFToken"]).toBe(
      "token-before-logout",
    );
  });

  it("bootstraps CSRF before unsafe requests and stores the token in memory only", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation((url) => {
        if (url === "/api/v1/auth/csrf/") {
          return Promise.resolve(
            jsonResponse({ csrf_token: "masked-token-1" }),
          );
        }
        if (url === "/api/v1/auth/login/") {
          return Promise.resolve(
            jsonResponse({
              account: { id: "acc-1", email: "user@example.com" },
              csrf_token: "masked-token-rotated",
            }),
          );
        }
        throw new Error(`Unexpected URL: ${url}`);
      });

    const data = await loginAccount({
      email: "user@example.com",
      password: "  exact-password-123!  ",
    });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/auth/csrf/");
    expect(fetchMock.mock.calls[1][0]).toBe("/api/v1/auth/login/");
    expect(fetchMock.mock.calls[1][1].headers["X-CSRFToken"]).toBe(
      "masked-token-1",
    );
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({
      email: "user@example.com",
      password: "  exact-password-123!  ",
    });
    expect(data.account).toEqual({ id: "acc-1", email: "user@example.com" });
    // Rotated token replaced the old in-memory token.
    expect(getCsrfToken()).toBe("masked-token-rotated");
    // Never persisted to browser storage.
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("replaces the in-memory CSRF token on registration", async () => {
    setCsrfToken("initial-token");
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse(
        {
          account: { id: "acc-2", email: "new@example.com" },
          csrf_token: "post-register-token",
        },
        201,
      ),
    );

    const data = await registerAccount({
      email: "new@example.com",
      password: "secure-password-123!",
      passwordConfirmation: "secure-password-123!",
    });

    expect(data.account.id).toBe("acc-2");
    expect(getCsrfToken()).toBe("post-register-token");
  });

  it("clears the CSRF token and never auto-replays on 403 CSRF_FAILED", async () => {
    setCsrfToken("stale-token");
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse(
        {
          code: "CSRF_FAILED",
          message: "CSRF verification failed.",
        },
        403,
      ),
    );

    let caught;
    try {
      await loginAccount({
        email: "user@example.com",
        password: "secure-password-123!",
      });
    } catch (err) {
      caught = err;
    }

    expect(caught).toBeInstanceOf(ApiError);
    expect(isCsrfFailedError(caught)).toBe(true);
    expect(getCsrfToken()).toBeNull();
    // Critical security invariant: no automatic replay of unsafe POST.
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("preserves structured field errors, auth errors, and 429 Retry-After", async () => {
    setCsrfToken("valid-token");
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        jsonResponse(
          {
            code: "VALIDATION_ERROR",
            message: "Invalid input.",
            details: {
              password: ["Password must be at least 15 characters."],
            },
          },
          400,
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse(
          {
            code: "RATE_LIMIT_EXCEEDED",
            message: "Too many attempts.",
          },
          429,
          { "Retry-After": "90" },
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse(
          {
            code: "AUTHENTICATION_REQUIRED",
            message: "Authentication credentials were not provided.",
          },
          403,
        ),
      );

    await expect(
      apiRequest("/auth/register/", { method: "POST", body: {} }),
    ).rejects.toMatchObject({
      status: 400,
      code: "VALIDATION_ERROR",
      details: {
        password: ["Password must be at least 15 characters."],
      },
    });

    let rateErr;
    try {
      await apiRequest("/auth/login/", { method: "POST", body: {} });
    } catch (err) {
      rateErr = err;
    }
    expect(isRateLimitError(rateErr)).toBe(true);
    expect(rateErr.retryAfter).toBe(90);

    let authErr;
    try {
      await apiRequest("/account/");
    } catch (err) {
      authErr = err;
    }
    expect(isAuthenticationRequiredError(authErr)).toBe(true);
  });

  it("distinguishes network failures from request aborts", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockRejectedValueOnce(new DOMException("Aborted", "AbortError"));

    let netErr;
    try {
      await bootstrapCsrf();
    } catch (err) {
      netErr = err;
    }
    expect(isNetworkOrUnavailableError(netErr)).toBe(true);
    expect(netErr.kind).toBe("network");

    let abortErr;
    try {
      await apiRequest("/account/");
    } catch (err) {
      abortErr = err;
    }
    expect(isAbortError(abortErr)).toBe(true);
  });
});
