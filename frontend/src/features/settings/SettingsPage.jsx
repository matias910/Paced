import { useEffect, useState } from "react";
import { ArrowLeft } from "@phosphor-icons/react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import { useTheme } from "../../app/providers/ThemeProvider.jsx";
import { useWorkspaceContext } from "../../app/providers/WorkspaceContextProvider.jsx";
import Button from "../../components/ui/Button.jsx";
import WorkspaceSidebar from "../../components/ui/WorkspaceSidebar.jsx";
import {
  NOTIFICATION_PERMISSION_STATE,
  getDesktopNotificationPermission,
  requestDesktopNotificationPermission,
} from "../../utils/notificationPermission.js";
import {
  SUGGESTED_ALL_DAY_TIME,
  TIMED_REMINDER_PRESETS,
  loadReminderDefaults,
  saveReminderDefaults,
} from "../../utils/reminderDefaults.js";

/**
 * Figma-faithful Settings page (node-id=52:2291).
 *
 * Sections:
 * 1. Appearance — Theme (System / Light / Dark), device-local persistence (H05).
 * 2. Reminders — Default timed reminder (anchored to start, H02) and all-day default.
 * 3. Account — Link to Profile and security (/account).
 */
export default function SettingsPage() {
  const navigate = useNavigate();
  const { account, logout } = useAuth();
  const { preference: themePreference, setPreference: setThemePreference } =
    useTheme();
  const { getOriginRoute } = useWorkspaceContext();
  const origin = getOriginRoute();
  const [isLoggingOut, setIsLoggingOut] = useState(false);

  const [prefs, setPrefs] = useState(() => loadReminderDefaults(account?.id));
  const [permissionState, setPermissionState] = useState(() =>
    getDesktopNotificationPermission(),
  );
  const [isRequestingPermission, setIsRequestingPermission] = useState(false);

  useEffect(() => {
    const syncPermission = () => {
      setPermissionState(getDesktopNotificationPermission());
    };
    window.addEventListener("focus", syncPermission);
    document.addEventListener("visibilitychange", syncPermission);
    return () => {
      window.removeEventListener("focus", syncPermission);
      document.removeEventListener("visibilitychange", syncPermission);
    };
  }, []);

  const handleEnableDesktopNotifications = async () => {
    if (isRequestingPermission) return;
    setIsRequestingPermission(true);
    try {
      const next = await requestDesktopNotificationPermission();
      setPermissionState(next);
    } finally {
      setIsRequestingPermission(false);
    }
  };

  const updatePrefs = (nextPartial) => {
    const merged = { ...prefs, ...nextPartial };
    const saved = saveReminderDefaults(account?.id, merged);
    setPrefs(saved);
  };

  const handleLogout = async () => {
    if (isLoggingOut) return;
    setIsLoggingOut(true);
    try {
      await logout();
      navigate("/auth", { replace: true });
    } finally {
      setIsLoggingOut(false);
    }
  };

  const allDayEnabled = prefs.allDayDefault !== "off";

  return (
    <div className="flex min-h-screen flex-col bg-[var(--color-bg-default)] text-[var(--color-text-primary)] lg:flex-row">
      <WorkspaceSidebar
        activeNav="settings"
        onLogout={handleLogout}
        isLoggingOut={isLoggingOut}
      />

      <main className="flex-1 px-5 py-6 sm:px-8 sm:py-8 lg:px-10 lg:py-8">
        <div className="flex w-full flex-col gap-6">
          {/* Header with return-to-origin navigation (M06 / H06) */}
          <header className="flex flex-col gap-2">
            <div>
              <Link
                to={`${origin.pathname}${origin.search}`}
                data-testid="settings-back-link"
                className="inline-flex items-center gap-1.5 rounded-[8px] px-1.5 py-1 text-[13px] leading-[18px] font-medium text-[var(--color-text-secondary)] no-underline transition-colors hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)] focus-visible:outline-2 focus-visible:outline-[var(--color-border-focus)]"
              >
                <ArrowLeft size={15} weight="regular" aria-hidden="true" />
                <span>Back to {origin.label}</span>
              </Link>
            </div>
            <div className="flex flex-col gap-1">
              <h1 className="m-0 text-[28px] leading-[36px] font-normal tracking-[-0.01em] text-[var(--color-text-primary)]">
                Settings
              </h1>
              <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
                Make Paced work the way you do.
              </p>
            </div>
          </header>

          {/* Appearance card */}
          <section
            aria-labelledby="settings-appearance-heading"
            className="flex flex-col gap-5 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6"
          >
            <div className="flex flex-col gap-1">
              <h2
                id="settings-appearance-heading"
                className="m-0 text-[20px] leading-[28px] font-medium text-[var(--color-text-primary)]"
              >
                Appearance
              </h2>
              <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
                Choose the look and feel of your workspace.
              </p>
            </div>

            <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
              <div className="flex flex-col gap-0.5">
                <label
                  htmlFor="settings-theme-select"
                  className="text-[14px] leading-[20px] font-medium text-[var(--color-text-primary)]"
                >
                  Theme
                </label>
                <p className="m-0 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
                  Switch between System, Light, and Dark Paced themes.
                </p>
              </div>
              <select
                id="settings-theme-select"
                aria-label="Theme"
                value={themePreference}
                onChange={(e) => setThemePreference(e.target.value)}
                className="h-[44px] w-full cursor-pointer rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-0 text-[14px] leading-none text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none sm:w-[220px]"
              >
                <option value="system">System</option>
                <option value="light">Light</option>
                <option value="dark">Dark</option>
              </select>
            </div>
          </section>

          {/* Reminders card */}
          <section
            aria-labelledby="settings-reminders-heading"
            className="flex flex-col gap-5 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6"
          >
            <div className="flex flex-col gap-1">
              <h2
                id="settings-reminders-heading"
                className="m-0 text-[20px] leading-[28px] font-medium text-[var(--color-text-primary)]"
              >
                Reminders
              </h2>
              <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
                Stay on top of your schedule while Paced is open.
              </p>
            </div>

            {/* Default timed reminder */}
            <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
              <div className="flex flex-col gap-0.5">
                <label
                  htmlFor="settings-default-reminder"
                  className="text-[14px] leading-[20px] font-medium text-[var(--color-text-primary)]"
                >
                  Default reminder
                </label>
                <p className="m-0 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
                  Default time before a timed task starts.
                </p>
              </div>
              <select
                id="settings-default-reminder"
                aria-label="Default reminder"
                value={prefs.timedDefault}
                onChange={(e) => updatePrefs({ timedDefault: e.target.value })}
                className="h-[44px] w-full cursor-pointer rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-0 text-[14px] leading-none text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none sm:w-[220px]"
              >
                <option value="off">Off</option>
                {TIMED_REMINDER_PRESETS.map((preset) => (
                  <option key={preset.value} value={preset.value}>
                    {preset.label}
                  </option>
                ))}
              </select>
            </div>

            {/* All-day default reminder */}
            <div className="flex flex-col justify-between gap-3 border-t border-[var(--color-border-default)] pt-4 sm:flex-row sm:items-center">
              <div className="flex flex-col gap-0.5">
                <label
                  htmlFor="settings-allday-reminder-mode"
                  className="text-[14px] leading-[20px] font-medium text-[var(--color-text-primary)]"
                >
                  All-day default reminder
                </label>
                <p className="m-0 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
                  Default local reminder time for new all-day tasks.
                </p>
              </div>
              <div className="flex items-center gap-2">
                <select
                  id="settings-allday-reminder-mode"
                  aria-label="All-day default reminder"
                  value={allDayEnabled ? "custom" : "off"}
                  onChange={(e) =>
                    updatePrefs({
                      allDayDefault:
                        e.target.value === "custom"
                          ? SUGGESTED_ALL_DAY_TIME
                          : "off",
                    })
                  }
                  className="h-[44px] w-full cursor-pointer rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-0 text-[14px] leading-none text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none sm:w-[220px]"
                >
                  <option value="off">Off</option>
                  <option value="custom">On the day</option>
                </select>
                {allDayEnabled ? (
                  <input
                    id="settings-allday-reminder-time"
                    aria-label="All-day default reminder time"
                    type="time"
                    value={prefs.allDayDefault}
                    onChange={(e) =>
                      updatePrefs({
                        allDayDefault: e.target.value || SUGGESTED_ALL_DAY_TIME,
                      })
                    }
                    className="h-[44px] rounded-[8px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 text-[14px] leading-[20px] text-[var(--color-text-primary)] focus:border-[var(--color-border-focus)] focus:outline-none"
                  />
                ) : null}
              </div>
            </div>

            {/* Browser / Desktop notifications permission (M05 — H02, RT25, RT43) */}
            <div className="flex flex-col justify-between gap-3 border-t border-[var(--color-border-default)] pt-4 sm:flex-row sm:items-center">
              <div className="flex flex-col gap-0.5">
                <p className="m-0 text-[14px] leading-[20px] font-medium text-[var(--color-text-primary)]">
                  Desktop notifications
                </p>
                {permissionState === NOTIFICATION_PERMISSION_STATE.GRANTED ? (
                  <p className="m-0 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
                    Desktop notifications are enabled while Paced is open in a
                    background tab. Closed-app delivery is not supported.
                  </p>
                ) : permissionState === NOTIFICATION_PERMISSION_STATE.DENIED ? (
                  <p className="m-0 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
                    Desktop notifications are blocked in your browser settings.
                    In-app reminders still appear while Paced is open and
                    focused.
                  </p>
                ) : permissionState ===
                  NOTIFICATION_PERMISSION_STATE.UNSUPPORTED ? (
                  <p className="m-0 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
                    This browser does not support desktop notifications. In-app
                    reminders still appear while Paced is open and focused.
                  </p>
                ) : (
                  <p className="m-0 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
                    Allow desktop alerts while Paced is open in a background
                    tab. In-app reminders always work in the active tab.
                  </p>
                )}
              </div>

              <div className="flex shrink-0 items-center gap-2">
                {permissionState === NOTIFICATION_PERMISSION_STATE.DEFAULT ? (
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={handleEnableDesktopNotifications}
                    disabled={isRequestingPermission}
                  >
                    {isRequestingPermission
                      ? "Requesting..."
                      : "Enable notifications"}
                  </Button>
                ) : permissionState ===
                  NOTIFICATION_PERMISSION_STATE.GRANTED ? (
                  <span
                    data-testid="notification-permission-status"
                    className="inline-flex h-[32px] items-center rounded-full bg-[var(--color-status-success-bg)] px-3 text-[13px] font-medium text-[var(--color-status-success-text)]"
                  >
                    Enabled
                  </span>
                ) : permissionState === NOTIFICATION_PERMISSION_STATE.DENIED ? (
                  <span
                    data-testid="notification-permission-status"
                    className="inline-flex h-[32px] items-center rounded-full bg-[var(--color-status-warning-bg)] px-3 text-[13px] font-medium text-[var(--color-status-warning-text)]"
                  >
                    Blocked in browser
                  </span>
                ) : (
                  <span
                    data-testid="notification-permission-status"
                    className="inline-flex h-[32px] items-center rounded-full bg-[var(--color-bg-subtle)] px-3 text-[13px] font-medium text-[var(--color-text-secondary)]"
                  >
                    Not supported
                  </span>
                )}
              </div>
            </div>
          </section>

          {/* Account card */}
          <section
            aria-labelledby="settings-account-heading"
            className="flex flex-col gap-5 rounded-[16px] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6"
          >
            <div className="flex flex-col gap-1">
              <h2
                id="settings-account-heading"
                className="m-0 text-[20px] leading-[28px] font-medium text-[var(--color-text-primary)]"
              >
                Account
              </h2>
              <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
                Manage your personal information and account security.
              </p>
            </div>

            <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
              <div className="flex flex-col gap-0.5">
                <p className="m-0 text-[14px] leading-[20px] font-medium text-[var(--color-text-primary)]">
                  Profile and security
                </p>
                <p className="m-0 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
                  View your profile, update your password or manage your
                  account.
                </p>
              </div>
              <Link to="/account" className="no-underline">
                <Button type="button" variant="secondary">
                  My account
                </Button>
              </Link>
            </div>
          </section>
        </div>
      </main>
    </div>
  );
}
