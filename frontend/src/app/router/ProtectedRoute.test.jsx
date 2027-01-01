import { act, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AUTH_STATUS } from "../providers/AuthProvider.jsx";
import ProtectedRoute, { COLD_START_HINT_DELAY_MS } from "./ProtectedRoute.jsx";

let mockAuthState = {
  status: AUTH_STATUS.INITIALIZING,
  unavailableError: null,
  verifySession: vi.fn(),
};

vi.mock("../providers/AuthProvider.jsx", async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    useAuth: () => mockAuthState,
  };
});

function renderProtected(initialEntry = "/timeline") {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route
          path="/timeline"
          element={
            <ProtectedRoute>
              <div>Protected Timeline</div>
            </ProtectedRoute>
          }
        />
        <Route path="/auth" element={<div>Auth Page</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("ProtectedRoute cold-start experience", () => {
  afterEach(() => {
    vi.useRealTimers();
    mockAuthState = {
      status: AUTH_STATUS.INITIALIZING,
      unavailableError: null,
      verifySession: vi.fn(),
    };
  });

  it("does not display cold-start warning during fast initialization and shows it after 4 seconds", () => {
    vi.useFakeTimers();
    renderProtected();

    expect(screen.getByText("Verifying your session...")).toBeInTheDocument();
    expect(
      screen.queryByText(/Waking up Paced's server/i),
    ).not.toBeInTheDocument();

    act(() => {
      vi.advanceTimersByTime(COLD_START_HINT_DELAY_MS - 100);
    });
    expect(
      screen.queryByText(/Waking up Paced's server/i),
    ).not.toBeInTheDocument();

    act(() => {
      vi.advanceTimersByTime(100);
    });
    expect(
      screen.getByText(
        "Waking up Paced's server. This can take up to a minute on the free hosting plan.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText("Auth Page")).not.toBeInTheDocument();
  });

  it("cleans up the cold-start timer on unmount and hides the warning once authenticated", () => {
    vi.useFakeTimers();
    const clearTimeoutSpy = vi.spyOn(window, "clearTimeout");

    const { rerender, unmount } = renderProtected();
    act(() => {
      vi.advanceTimersByTime(COLD_START_HINT_DELAY_MS);
    });
    expect(screen.getByText(/Waking up Paced's server/i)).toBeInTheDocument();

    mockAuthState = {
      status: AUTH_STATUS.AUTHENTICATED,
      unavailableError: null,
      verifySession: vi.fn(),
    };
    rerender(
      <MemoryRouter initialEntries={["/timeline"]}>
        <Routes>
          <Route
            path="/timeline"
            element={
              <ProtectedRoute>
                <div>Protected Timeline</div>
              </ProtectedRoute>
            }
          />
          <Route path="/auth" element={<div>Auth Page</div>} />
        </Routes>
      </MemoryRouter>,
    );

    expect(screen.getByText("Protected Timeline")).toBeInTheDocument();
    expect(
      screen.queryByText(/Waking up Paced's server/i),
    ).not.toBeInTheDocument();
    expect(clearTimeoutSpy).toHaveBeenCalled();

    unmount();
  });
});
