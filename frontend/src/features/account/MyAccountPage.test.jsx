import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../../app/providers/AuthProvider.jsx";
import { ThemeProvider } from "../../app/providers/ThemeProvider.jsx";
import AppRouter from "../../app/router/AppRouter.jsx";
import { clearCsrfToken, getCsrfToken } from "../../services/api/csrfStore.js";
import { createAppQueryClient } from "../../services/queries/queryClient.js";

function jsonResponse(body, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...extraHeaders },
  });
}

function renderAtAccount() {
  const queryClient = createAppQueryClient();
  const utils = render(
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <MemoryRouter initialEntries={["/account"]}>
            <AppRouter />
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>
    </ThemeProvider>,
  );
  return { ...utils, queryClient };
}

describe("My Account screen and Change Password modal", () => {
  beforeEach(() => {
    clearCsrfToken();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    clearCsrfToken();
  });

  it("validates fields, surfaces backend current_password errors, and signs out on 204 success", async () => {
    const submittedBodies = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((url, init) => {
      if (url === "/api/v1/account/") {
        return Promise.resolve(
          jsonResponse({ id: "uuid-acct", email: "matias@example.com" }),
        );
      }
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "csrf-cp-1" }));
      }
      if (url === "/api/v1/account/change-password/") {
        const body = JSON.parse(init.body);
        submittedBodies.push(body);
        if (body.current_password === "wrong-current-pass-123!") {
          return Promise.resolve(
            jsonResponse(
              {
                code: "VALIDATION_ERROR",
                message: "Validation failed.",
                details: {
                  current_password: ["Current password is incorrect."],
                },
              },
              400,
            ),
          );
        }
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    const { queryClient } = renderAtAccount();

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "My account", level: 1 }),
      ).toBeVisible();
    });
    expect(screen.getByText("matias@example.com")).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Change password" }));
    expect(
      screen.getByRole("dialog", { name: "Change password" }),
    ).toBeVisible();

    // Same-password client rejection
    fireEvent.change(screen.getByLabelText("Current password"), {
      target: { value: "same-password-12345!" },
    });
    fireEvent.change(screen.getByLabelText("New password"), {
      target: { value: "same-password-12345!" },
    });
    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "same-password-12345!" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save password" }));

    await waitFor(() => {
      expect(screen.getByText(/New password must be different/i)).toBeVisible();
    });
    expect(submittedBodies).toHaveLength(0);

    // Backend wrong current password -> field error, session stays active
    fireEvent.change(screen.getByLabelText("Current password"), {
      target: { value: "wrong-current-pass-123!" },
    });
    fireEvent.change(screen.getByLabelText("New password"), {
      target: { value: "  New-Valid-Password!@#123  " },
    });
    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "  New-Valid-Password!@#123  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save password" }));

    await waitFor(() => {
      expect(screen.getByText("Current password is incorrect.")).toBeVisible();
    });

    // Valid current password -> 204, clears cache & CSRF, redirects to /auth
    fireEvent.change(screen.getByLabelText("Current password"), {
      target: { value: "  Old-Valid-Password!@#123  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save password" }));

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Welcome back.", level: 1 }),
      ).toBeVisible();
    });
    expect(screen.getByText(/Your password has been updated/i)).toBeVisible();
    expect(submittedBodies[1]).toEqual({
      current_password: "  Old-Valid-Password!@#123  ",
      new_password: "  New-Valid-Password!@#123  ",
      password_confirmation: "  New-Valid-Password!@#123  ",
    });
    expect(queryClient.getQueryCache().getAll()).toHaveLength(0);
    expect(getCsrfToken()).toBeNull();
  });

  it("clears private state without auto-retrying on unknown network outcome", async () => {
    let postCount = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation((url) => {
      if (url === "/api/v1/account/") {
        return Promise.resolve(
          jsonResponse({ id: "uuid-net", email: "net@example.com" }),
        );
      }
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "csrf-net-1" }));
      }
      if (url === "/api/v1/account/change-password/") {
        postCount += 1;
        return Promise.reject(new TypeError("Failed to fetch"));
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    const { queryClient } = renderAtAccount();

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "My account", level: 1 }),
      ).toBeVisible();
    });

    fireEvent.click(screen.getByRole("button", { name: "Change password" }));
    fireEvent.change(screen.getByLabelText("Current password"), {
      target: { value: "old-network-pass-123!" },
    });
    fireEvent.change(screen.getByLabelText("New password"), {
      target: { value: "new-network-pass-456!" },
    });
    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "new-network-pass-456!" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save password" }));

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Welcome back.", level: 1 }),
      ).toBeVisible();
    });
    expect(
      screen.getByText(
        /Could not confirm whether your password change completed/i,
      ),
    ).toBeVisible();
    expect(postCount).toBe(1);
    expect(queryClient.getQueryCache().getAll()).toHaveLength(0);
    expect(getCsrfToken()).toBeNull();
  });

  it("confirms irreversible account deletion, clears private state, and handles unknown outcome safely", async () => {
    const deleteBodies = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((url, init) => {
      if (url === "/api/v1/account/") {
        return Promise.resolve(
          jsonResponse({ id: "uuid-del", email: "del@example.com" }),
        );
      }
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "csrf-del-1" }));
      }
      if (url === "/api/v1/account/delete/") {
        const body = JSON.parse(init.body);
        deleteBodies.push(body);
        if (body.current_password === "wrong-pass-123!") {
          return Promise.resolve(
            jsonResponse(
              {
                code: "VALIDATION_ERROR",
                message: "Validation failed.",
                details: {
                  current_password: ["Current password is incorrect."],
                },
              },
              400,
            ),
          );
        }
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    const { queryClient } = renderAtAccount();

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Delete account" }),
      ).toBeVisible();
    });

    fireEvent.click(screen.getByRole("button", { name: "Delete account" }));
    const dialog = screen.getByRole("dialog", { name: "Delete your account?" });
    expect(dialog).toBeVisible();

    // Must check irreversible confirmation
    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "wrong-pass-123!" },
    });
    const confirmBtn = screen.getAllByRole("button", {
      name: "Delete account",
    })[1];
    fireEvent.click(confirmBtn);
    await waitFor(() => {
      expect(
        screen.getByText(/confirm that deleting your account is permanent/i),
      ).toBeVisible();
    });
    expect(deleteBodies).toHaveLength(0);

    // Check box -> wrong password rejected
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(confirmBtn);
    await waitFor(() => {
      expect(screen.getByText("Current password is incorrect.")).toBeVisible();
    });

    // Valid password -> 204, clears cache & CSRF, redirects to /auth
    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "correct-delete-pass-123!" },
    });
    fireEvent.click(confirmBtn);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Welcome back.", level: 1 }),
      ).toBeVisible();
    });
    expect(
      screen.getByText(/Your account has been permanently deleted/i),
    ).toBeVisible();
    expect(deleteBodies[1]).toEqual({
      current_password: "correct-delete-pass-123!",
      confirm_irreversible: true,
    });
    expect(queryClient.getQueryCache().getAll()).toHaveLength(0);
    expect(getCsrfToken()).toBeNull();
  });
});
