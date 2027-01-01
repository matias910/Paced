import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ThemeProvider } from "../../app/providers/ThemeProvider.jsx";
import LandingPage from "./LandingPage.jsx";

let mockAuthStatus = "signed_out";
vi.mock("../../app/providers/AuthProvider.jsx", () => ({
  AUTH_STATUS: {
    INITIALIZING: "initializing",
    AUTHENTICATED: "authenticated",
    SIGNED_OUT: "signed_out",
    UNAVAILABLE: "unavailable",
  },
  useAuth: () => ({
    status: mockAuthStatus,
    account:
      mockAuthStatus === "authenticated"
        ? { id: "private-user-id", email: "secret-owner@example.com" }
        : null,
  }),
}));

describe("LandingPage (Phase 06.5 M07)", () => {
  it("renders approved sections with isolated illustrative data and zero private account leakage", () => {
    mockAuthStatus = "signed_out";
    render(
      <ThemeProvider>
        <MemoryRouter initialEntries={["/"]}>
          <LandingPage />
        </MemoryRouter>
      </ThemeProvider>,
    );

    expect(
      screen.getByRole("heading", {
        name: "Make time for what really matters.",
        level: 1,
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Everything in its place." }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Explore more features." }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Frequently asked questions." }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Make today count." }),
    ).toBeInTheDocument();

    // Hero interactive demo tabs switch cleanly between Timeline, Tasks, Inbox & overdue
    fireEvent.click(screen.getByRole("tab", { name: "Tasks" }));
    expect(screen.getByText("Book annual dental checkup")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Inbox & overdue" }));
    expect(screen.getByText("Renew library books")).toBeInTheDocument();

    // FAQ accordion opens and explains honest reminder scope
    fireEvent.click(
      screen.getByRole("button", { name: "How do reminders work?" }),
    );
    expect(
      screen.getByText(/Closed-app delivery is not supported/i),
    ).toBeInTheDocument();

    // Private account info must never appear in demo data
    expect(document.body.textContent).not.toContain("secret-owner@example.com");
    expect(document.body.textContent).not.toContain("private-user-id");
  });

  it("shows Open timeline CTA when already authenticated without exposing private user data in demo", () => {
    mockAuthStatus = "authenticated";
    render(
      <ThemeProvider>
        <MemoryRouter initialEntries={["/"]}>
          <LandingPage />
        </MemoryRouter>
      </ThemeProvider>,
    );

    const openTimelineLinks = screen.getAllByRole("link", {
      name: "Open timeline",
    });
    expect(openTimelineLinks.length).toBeGreaterThanOrEqual(2);
    expect(openTimelineLinks[0]).toHaveAttribute("href", "/timeline");
    expect(document.body.textContent).not.toContain("secret-owner@example.com");
  });
});
