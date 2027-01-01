import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  THEME_PREFERENCE,
  THEME_STORAGE_KEY,
  ThemeProvider,
  useTheme,
} from "./ThemeProvider.jsx";

function ThemeHarness() {
  const { preference, resolvedTheme, setPreference } = useTheme();
  return (
    <div>
      <span data-testid="pref">{preference}</span>
      <span data-testid="resolved">{resolvedTheme}</span>
      <button type="button" onClick={() => setPreference("dark")}>
        Set Dark
      </button>
      <button type="button" onClick={() => setPreference("light")}>
        Set Light
      </button>
      <button type="button" onClick={() => setPreference("system")}>
        Set System
      </button>
      <button type="button" onClick={() => setPreference("invalid-value")}>
        Set Invalid
      </button>
    </div>
  );
}

describe("ThemeProvider (Phase 06.5 M06)", () => {
  let mediaListeners = [];
  let matchesDark = false;

  beforeEach(() => {
    window.localStorage.clear();
    mediaListeners = [];
    matchesDark = false;
    window.matchMedia = vi.fn().mockImplementation(() => ({
      get matches() {
        return matchesDark;
      },
      addEventListener: (_event, cb) => mediaListeners.push(cb),
      removeEventListener: (_event, cb) => {
        mediaListeners = mediaListeners.filter((fn) => fn !== cb);
      },
    }));
  });

  it("defaults to System, persists Light/Dark locally, rejects invalid values, and follows OS theme", () => {
    render(
      <ThemeProvider>
        <ThemeHarness />
      </ThemeProvider>,
    );

    expect(screen.getByTestId("pref")).toHaveTextContent(
      THEME_PREFERENCE.SYSTEM,
    );
    expect(screen.getByTestId("resolved")).toHaveTextContent("light");
    expect(document.documentElement.dataset.theme).toBe("light");

    // OS changes to dark while in System mode
    act(() => {
      matchesDark = true;
      mediaListeners.forEach((cb) => cb({ matches: true }));
    });
    expect(screen.getByTestId("resolved")).toHaveTextContent("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(document.documentElement.style.colorScheme).toBe("dark");

    // Explicit Light persists to localStorage
    fireEvent.click(screen.getByRole("button", { name: "Set Light" }));
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
    expect(document.documentElement.dataset.theme).toBe("light");

    // Explicit Dark persists to localStorage
    fireEvent.click(screen.getByRole("button", { name: "Set Dark" }));
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");

    // Invalid selection safely falls back to System and clears stored override
    fireEvent.click(screen.getByRole("button", { name: "Set Invalid" }));
    expect(screen.getByTestId("pref")).toHaveTextContent("system");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();
  });
});
