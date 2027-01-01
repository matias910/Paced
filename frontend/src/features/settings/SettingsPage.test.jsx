import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ReminderSelector from "../../components/ui/ReminderSelector.jsx";
import { ThemeProvider } from "../../app/providers/ThemeProvider.jsx";
import SettingsPage from "./SettingsPage.jsx";
import {
  draftReminderFromDefaults,
  loadReminderDefaults,
  saveReminderDefaults,
} from "../../utils/reminderDefaults.js";

vi.mock("../../app/providers/AuthProvider.jsx", () => ({
  useAuth: () => ({
    account: { id: "acc-1", email: "m01@example.com" },
    logout: vi.fn(),
  }),
}));

describe("M01 SettingsPage & Figma ReminderSelector", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("renders Settings sections matching Figma and persists default reminders", () => {
    render(
      <ThemeProvider>
        <MemoryRouter initialEntries={["/settings"]}>
          <SettingsPage />
        </MemoryRouter>
      </ThemeProvider>,
    );

    expect(
      screen.getByRole("heading", { name: "Settings" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Appearance" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Reminders" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Account" }),
    ).toBeInTheDocument();

    const defaultSelect = screen.getByLabelText("Default reminder");
    expect(defaultSelect.value).toBe("30");

    fireEvent.change(defaultSelect, { target: { value: "15" } });
    expect(loadReminderDefaults("acc-1").timedDefault).toBe("15");

    const allDayMode = screen.getByLabelText("All-day default reminder");
    expect(allDayMode.value).toBe("off");
    fireEvent.change(allDayMode, { target: { value: "custom" } });
    expect(loadReminderDefaults("acc-1").allDayDefault).toBe("09:00");
  });

  it("applies defaults cleanly for timed and all-day schedules", () => {
    const prefs = saveReminderDefaults("acc-1", {
      timedDefault: "60",
      allDayDefault: "08:30",
    });
    expect(draftReminderFromDefaults("timed", prefs)).toMatchObject({
      reminderMode: "custom",
      reminderOffset: "60",
    });
    expect(draftReminderFromDefaults("all_day", prefs)).toMatchObject({
      reminderMode: "custom",
      reminderLocalTime: "08:30",
    });
    expect(draftReminderFromDefaults("unscheduled", prefs)).toMatchObject({
      reminderMode: "off",
    });
  });

  it("renders Figma ReminderSelector with H02 copy and inherit/off/custom support", () => {
    const onApply = vi.fn();
    const onCancel = vi.fn();

    render(
      <ReminderSelector
        scheduleKind="timed"
        allowInherit
        inheritedSummary="30 minutes before"
        initialMode="inherit"
        initialOffset="30"
        onApply={onApply}
        onCancel={onCancel}
      />,
    );

    expect(
      screen.getByText("Notify me before the task starts."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Reminders are shown while Paced is open."),
    ).toBeInTheDocument();

    const modeSelect = screen.getByLabelText("Reminder mode");
    expect(modeSelect.value).toBe("inherit");

    fireEvent.change(modeSelect, { target: { value: "custom" } });
    const offsetSelect = screen.getByLabelText("Reminder offset");
    fireEvent.change(offsetSelect, { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));

    expect(onApply).toHaveBeenCalledWith({
      mode: "custom",
      offset: "5",
      localTime: "09:00",
    });
  });

  it("exposes honest desktop notification permission states and only requests on explicit click (M05 / RT25)", async () => {
    const originalNotification = window.Notification;

    try {
      const requestPermission = vi.fn().mockResolvedValue("granted");
      function MockNotification() {}
      MockNotification.permission = "default";
      MockNotification.requestPermission = requestPermission;
      window.Notification = MockNotification;

      const { unmount } = render(
        <ThemeProvider>
          <MemoryRouter initialEntries={["/settings"]}>
            <SettingsPage />
          </MemoryRouter>
        </ThemeProvider>,
      );

      // Must NOT prompt on initial mount (RT25)
      expect(requestPermission).not.toHaveBeenCalled();
      const enableBtn = screen.getByRole("button", {
        name: "Enable notifications",
      });
      fireEvent.click(enableBtn);
      expect(requestPermission).toHaveBeenCalledTimes(1);
      expect(
        await screen.findByTestId("notification-permission-status"),
      ).toHaveTextContent("Enabled");
      expect(
        screen.getByText(/Closed-app delivery is not supported/i),
      ).toBeInTheDocument();
      unmount();

      // Denied state
      MockNotification.permission = "denied";
      const deniedView = render(
        <ThemeProvider>
          <MemoryRouter initialEntries={["/settings"]}>
            <SettingsPage />
          </MemoryRouter>
        </ThemeProvider>,
      );
      expect(
        screen.getByTestId("notification-permission-status"),
      ).toHaveTextContent("Blocked in browser");
      expect(
        screen.getByText(/In-app reminders still appear while Paced is open/i),
      ).toBeInTheDocument();
      deniedView.unmount();

      // Unsupported state
      delete window.Notification;
      render(
        <ThemeProvider>
          <MemoryRouter initialEntries={["/settings"]}>
            <SettingsPage />
          </MemoryRouter>
        </ThemeProvider>,
      );
      expect(
        screen.getByTestId("notification-permission-status"),
      ).toHaveTextContent("Not supported");
    } finally {
      window.Notification = originalNotification;
    }
  });
});
