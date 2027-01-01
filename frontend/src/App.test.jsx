import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App.jsx";
import { clearCsrfToken } from "./services/api/csrfStore.js";

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("frontend foundation", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    clearCsrfToken();
    window.history.pushState({}, "", "/");
  });

  it("mounts the React application shell and public landing navigation", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse(
        {
          code: "AUTHENTICATION_REQUIRED",
          message: "Authentication credentials were not provided.",
        },
        403,
      ),
    );

    render(<App />);

    expect(
      screen.getByRole("heading", {
        name: /Make time for what really matters/i,
        level: 1,
      }),
    ).toBeVisible();

    await waitFor(() => {
      expect(
        screen.getByRole("link", { name: /Get started free/i }),
      ).toHaveAttribute("href", "/auth");
    });
  });
});
