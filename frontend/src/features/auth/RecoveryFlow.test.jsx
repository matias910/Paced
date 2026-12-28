import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../../app/providers/AuthProvider.jsx";
import {
  THEME_STORAGE_KEY,
  ThemeProvider,
} from "../../app/providers/ThemeProvider.jsx";
import AppRouter from "../../app/router/AppRouter.jsx";
import { clearCsrfToken } from "../../services/api/csrfStore.js";
import { createAppQueryClient } from "../../services/queries/queryClient.js";

function jsonResponse(body, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...extraHeaders },
  });
}

function renderAtAuth() {
  const queryClient = createAppQueryClient();
  return render(
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <MemoryRouter initialEntries={["/auth"]}>
            <AppRouter />
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>
    </ThemeProvider>,
  );
}

describe("Password recovery UI flow (A08c)", () => {
  beforeEach(() => {
    clearCsrfToken();
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    clearCsrfToken();
  });

  it("completes request -> verify -> reset -> success with memory-only grant header", async () => {
    let capturedResetHeaders = null;
    let capturedResetBody = null;

    vi.spyOn(globalThis, "fetch").mockImplementation((url, init) => {
      if (url === "/api/v1/account/") {
        return Promise.resolve(
          jsonResponse(
            { code: "AUTHENTICATION_REQUIRED", message: "Auth required" },
            403,
          ),
        );
      }
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "csrf-rec-1" }));
      }
      if (url === "/api/v1/auth/recovery/request/") {
        return Promise.resolve(
          jsonResponse(
            {
              challenge_id: "11111111-1111-4111-8111-111111111111",
              expires_in_seconds: 600,
              resend_after_seconds: 60,
              message:
                "If the account is eligible, a recovery code will be sent.",
            },
            202,
          ),
        );
      }
      if (url === "/api/v1/auth/recovery/verify/") {
        const body = JSON.parse(init.body);
        if (body.code === "000000") {
          return Promise.resolve(
            jsonResponse(
              {
                code: "RECOVERY_INVALID",
                message: "Recovery code is invalid or has expired.",
              },
              403,
            ),
          );
        }
        return Promise.resolve(
          jsonResponse({
            reset_grant: "ephemeral-secret-grant-xyz",
            expires_in_seconds: 600,
          }),
        );
      }
      if (url === "/api/v1/auth/recovery/reset/") {
        capturedResetHeaders = init.headers;
        capturedResetBody = JSON.parse(init.body);
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    renderAtAuth();

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Forgot password?" }),
      ).toBeVisible();
    });
    fireEvent.click(screen.getByRole("button", { name: "Forgot password?" }));

    // Step 1: Request code
    expect(
      screen.getByRole("heading", { name: "Forgot your password?", level: 1 }),
    ).toBeVisible();
    fireEvent.change(screen.getByLabelText("Email address"), {
      target: { value: "matias@example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send code" }));

    // Step 2: Wrong code shows error, valid code advances to Step 3
    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Check your email.", level: 1 }),
      ).toBeVisible();
    });
    fireEvent.change(screen.getByLabelText("Recovery code"), {
      target: { value: "000000" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Verify code" }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Recovery code is invalid or has expired.",
      );
    });

    fireEvent.change(screen.getByLabelText("Recovery code"), {
      target: { value: "654321" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Verify code" }));

    // Step 3: Set new password (grant never in web storage or URL)
    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Set a new password.", level: 1 }),
      ).toBeVisible();
    });
    const localKeys = Object.keys(window.localStorage).filter(
      (k) => k !== THEME_STORAGE_KEY,
    );
    expect(localKeys).toHaveLength(0);
    expect(window.sessionStorage.length).toBe(0);

    fireEvent.change(screen.getByLabelText("New password"), {
      target: { value: "  Recovered-Pass!@#2026  " },
    });
    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "  Recovered-Pass!@#2026  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Set new password" }));

    // Step 4: Success screen
    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "You're all set.", level: 1 }),
      ).toBeVisible();
    });
    expect(capturedResetHeaders["X-Reset-Grant"]).toBe(
      "ephemeral-secret-grant-xyz",
    );
    expect(capturedResetBody).toEqual({
      new_password: "  Recovered-Pass!@#2026  ",
      password_confirmation: "  Recovered-Pass!@#2026  ",
    });

    fireEvent.click(screen.getByRole("button", { name: "Back to log in" }));
    expect(
      screen.getByRole("heading", { name: "Welcome back.", level: 1 }),
    ).toBeVisible();
  });

  it("cancels active recovery and handles unknown reset network outcome without fake success", async () => {
    const canceledIds = [];
    let resetCalls = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation((url, init) => {
      if (url === "/api/v1/account/") {
        return Promise.resolve(
          jsonResponse(
            { code: "AUTHENTICATION_REQUIRED", message: "Auth required" },
            403,
          ),
        );
      }
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "csrf-rec-2" }));
      }
      if (url === "/api/v1/auth/recovery/request/") {
        return Promise.resolve(
          jsonResponse(
            {
              challenge_id: "22222222-2222-4222-8222-222222222222",
              expires_in_seconds: 600,
              resend_after_seconds: 60,
              message:
                "If the account is eligible, a recovery code will be sent.",
            },
            202,
          ),
        );
      }
      if (url === "/api/v1/auth/recovery/cancel/") {
        canceledIds.push(JSON.parse(init.body).challenge_id);
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      if (url === "/api/v1/auth/recovery/verify/") {
        return Promise.resolve(
          jsonResponse({
            reset_grant: "ephemeral-net-grant",
            expires_in_seconds: 600,
          }),
        );
      }
      if (url === "/api/v1/auth/recovery/reset/") {
        resetCalls += 1;
        return Promise.reject(new TypeError("Failed to fetch"));
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    renderAtAuth();

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Forgot password?" }),
      ).toBeVisible();
    });
    fireEvent.click(screen.getByRole("button", { name: "Forgot password?" }));
    fireEvent.change(screen.getByLabelText("Email address"), {
      target: { value: "cancel@example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send code" }));

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Cancel recovery" }),
      ).toBeVisible();
    });
    fireEvent.click(screen.getByRole("button", { name: "Cancel recovery" }));

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Welcome back.", level: 1 }),
      ).toBeVisible();
    });
    expect(canceledIds).toEqual(["22222222-2222-4222-8222-222222222222"]);

    // Unknown network outcome during reset -> NO fake success, NO auto-replay
    fireEvent.click(screen.getByRole("button", { name: "Forgot password?" }));
    fireEvent.change(screen.getByLabelText("Email address"), {
      target: { value: "cancel@example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send code" }));
    await waitFor(() => {
      expect(screen.getByLabelText("Recovery code")).toBeVisible();
    });
    fireEvent.change(screen.getByLabelText("Recovery code"), {
      target: { value: "123456" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Verify code" }));
    await waitFor(() => {
      expect(screen.getByLabelText("New password")).toBeVisible();
    });
    fireEvent.change(screen.getByLabelText("New password"), {
      target: { value: "network-unknown-pass-123!" },
    });
    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "network-unknown-pass-123!" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Set new password" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        /Could not confirm whether your password was updated/i,
      );
    });
    expect(
      screen.queryByRole("heading", { name: "You're all set.", level: 1 }),
    ).not.toBeInTheDocument();
    expect(resetCalls).toBe(1);
  });
});
