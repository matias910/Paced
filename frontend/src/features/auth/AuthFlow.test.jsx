import { QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../../app/providers/AuthProvider.jsx";
import AppRouter from "../../app/router/AppRouter.jsx";
import { clearCsrfToken, getCsrfToken } from "../../services/api/csrfStore.js";
import { createAppQueryClient } from "../../services/queries/queryClient.js";

function jsonResponse(body, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...extraHeaders },
  });
}

function unauthenticatedResponse() {
  return jsonResponse(
    {
      code: "AUTHENTICATION_REQUIRED",
      message: "Authentication credentials were not provided.",
    },
    403,
  );
}

function renderAppAt(initialEntries = ["/"]) {
  const queryClient = createAppQueryClient();
  const utils = render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <MemoryRouter initialEntries={initialEntries}>
          <AppRouter />
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );
  return { ...utils, queryClient };
}

describe("React authentication lifecycle and routing", () => {
  beforeEach(() => {
    clearCsrfToken();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    clearCsrfToken();
  });

  it("blocks unverified users on /timeline and redirects to /auth", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(unauthenticatedResponse());

    renderAppAt(["/timeline"]);

    expect(screen.getByText(/Verifying your session/i)).toBeVisible();

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Sign in to Paced", level: 1 }),
      ).toBeVisible();
    });
    expect(
      screen.queryByRole("heading", { name: "Timeline", level: 1 }),
    ).not.toBeInTheDocument();
  });

  it("treats backend/network outage as unavailable, not signed out", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(
        jsonResponse({ id: "acc-1", email: "user@example.com" }),
      );

    renderAppAt(["/timeline"]);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", {
          name: /Unable to verify session/i,
          level: 1,
        }),
      ).toBeVisible();
    });
    expect(
      screen.queryByRole("heading", { name: "Sign in to Paced", level: 1 }),
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Retry verification" }));

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Timeline", level: 1 }),
      ).toBeVisible();
    });
    expect(screen.getByText("user@example.com")).toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("revalidates session on direct /timeline load and renders verified identity", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse({ id: "uuid-direct", email: "direct@example.com" }),
    );

    renderAppAt(["/timeline"]);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Timeline", level: 1 }),
      ).toBeVisible();
    });
    expect(screen.getByText("direct@example.com")).toBeVisible();
    expect(screen.getByText(/uuid-direct/)).toBeVisible();
  });

  it("handles login rejection neutrally and authenticates on valid login", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((url, init) => {
      if (url === "/api/v1/account/") {
        return Promise.resolve(unauthenticatedResponse());
      }
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "csrf-login-1" }));
      }
      if (url === "/api/v1/auth/login/") {
        const body = JSON.parse(init.body);
        if (body.password === "wrong-password-12345") {
          return Promise.resolve(
            jsonResponse(
              {
                code: "INVALID_CREDENTIALS",
                message: "Invalid email or password.",
              },
              403,
            ),
          );
        }
        return Promise.resolve(
          jsonResponse({
            account: { id: "uuid-login", email: body.email },
            csrf_token: "csrf-login-rotated",
          }),
        );
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    renderAppAt(["/auth"]);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Sign in to Paced", level: 1 }),
      ).toBeVisible();
    });

    fireEvent.change(screen.getByLabelText("Email"), {
      target: { value: "matias@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "wrong-password-12345" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Invalid email or password.",
      );
    });

    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "  correct-pass!@#123  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Timeline", level: 1 }),
      ).toBeVisible();
    });
    expect(screen.getByText("matias@example.com")).toBeVisible();
    expect(getCsrfToken()).toBe("csrf-login-rotated");
  });

  it("validates registration password confirmation, preserves whitespace/symbols, and prevents duplicate submission", async () => {
    let resolveRegister;
    const registerPayloads = [];

    vi.spyOn(globalThis, "fetch").mockImplementation((url, init) => {
      if (url === "/api/v1/account/") {
        return Promise.resolve(unauthenticatedResponse());
      }
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "csrf-reg-1" }));
      }
      if (url === "/api/v1/auth/register/") {
        registerPayloads.push(JSON.parse(init.body));
        return new Promise((resolve) => {
          resolveRegister = resolve;
        });
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    renderAppAt(["/auth"]);

    await waitFor(() => {
      expect(screen.getByRole("tab", { name: "Register" })).toBeVisible();
    });
    fireEvent.click(screen.getByRole("tab", { name: "Register" }));

    fireEvent.change(screen.getByLabelText("Email"), {
      target: { value: "new@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "  Keep Spaces & $ymbols!  " },
    });
    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "mismatch-password-123!" },
    });

    const submitButton = screen.getByRole("button", { name: "Create account" });
    fireEvent.click(submitButton);

    await waitFor(() => {
      expect(screen.getByText(/Passwords do not match/i)).toBeVisible();
    });
    expect(registerPayloads).toHaveLength(0);

    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "  Keep Spaces & $ymbols!  " },
    });
    fireEvent.click(submitButton);
    // Immediate second click while in-flight must not trigger a duplicate POST.
    fireEvent.click(submitButton);

    await waitFor(() => {
      expect(registerPayloads).toHaveLength(1);
    });
    expect(registerPayloads[0]).toEqual({
      email: "new@example.com",
      password: "  Keep Spaces & $ymbols!  ",
      password_confirmation: "  Keep Spaces & $ymbols!  ",
    });

    await act(async () => {
      resolveRegister(
        jsonResponse(
          {
            account: { id: "uuid-new", email: "new@example.com" },
            csrf_token: "csrf-reg-rotated",
          },
          201,
        ),
      );
    });

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Timeline", level: 1 }),
      ).toBeVisible();
    });
    expect(screen.getByText("new@example.com")).toBeVisible();
  });

  it("clears private query cache and CSRF token on logout", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((url) => {
      if (url === "/api/v1/account/") {
        return Promise.resolve(
          jsonResponse({ id: "uuid-a", email: "alpha@example.com" }),
        );
      }
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "csrf-logout-1" }));
      }
      if (url === "/api/v1/auth/logout/") {
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    const { queryClient } = renderAppAt(["/timeline"]);

    await waitFor(() => {
      expect(screen.getByText("alpha@example.com")).toBeVisible();
    });
    expect(queryClient.getQueryCache().getAll().length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Sign in to Paced", level: 1 }),
      ).toBeVisible();
    });
    expect(queryClient.getQueryCache().getAll()).toHaveLength(0);
    expect(getCsrfToken()).toBeNull();
  });

  it("prevents a stale late account response from restoring previous account state after logout", async () => {
    let resolveStaleVerify;
    let accountCalls = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation((url) => {
      if (url === "/api/v1/account/") {
        accountCalls += 1;
        if (accountCalls === 1) {
          return Promise.resolve(
            jsonResponse({ id: "uuid-old", email: "old@example.com" }),
          );
        }
        // Simulate a slow focus revalidation that ignores AbortSignal and resolves late.
        return new Promise((resolve) => {
          resolveStaleVerify = resolve;
        });
      }
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "csrf-stale-test" }));
      }
      if (url === "/api/v1/auth/logout/") {
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    const { queryClient } = renderAppAt(["/timeline"]);

    await waitFor(() => {
      expect(screen.getByText("old@example.com")).toBeVisible();
    });

    // Trigger background focus revalidation (starts second GET /api/v1/account/).
    fireEvent(window, new Event("focus"));
    await waitFor(() => {
      expect(accountCalls).toBe(2);
    });

    // User logs out before the second GET /api/v1/account/ resolves.
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Sign in to Paced", level: 1 }),
      ).toBeVisible();
    });

    // Now the stale response from the old generation resolves anyway.
    await act(async () => {
      resolveStaleVerify(
        jsonResponse({ id: "uuid-old", email: "old@example.com" }),
      );
    });

    // User must remain signed out and old account data must NOT repopulate cache.
    expect(
      screen.getByRole("heading", { name: "Sign in to Paced", level: 1 }),
    ).toBeVisible();
    expect(screen.queryByText("old@example.com")).not.toBeInTheDocument();
    expect(queryClient.getQueryCache().getAll()).toHaveLength(0);
  });
});
