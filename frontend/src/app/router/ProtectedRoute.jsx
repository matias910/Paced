import { useEffect, useState } from "react";
import { Navigate, useLocation } from "react-router-dom";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import PacedBrandMark from "../../components/ui/PacedBrandMark.jsx";
import ThemeSwitcher from "../../components/ui/ThemeSwitcher.jsx";
import { resolveSafeReturnPath } from "../../utils/safeRedirect.js";
import { AUTH_STATUS, useAuth } from "../providers/AuthProvider.jsx";

export const COLD_START_HINT_DELAY_MS = 4000;

export default function ProtectedRoute({ children }) {
  const { status, unavailableError, verifySession } = useAuth();
  const location = useLocation();
  const [showColdStartHint, setShowColdStartHint] = useState(false);

  useEffect(() => {
    if (status !== AUTH_STATUS.INITIALIZING) {
      return undefined;
    }

    const timerId = window.setTimeout(() => {
      setShowColdStartHint(true);
    }, COLD_START_HINT_DELAY_MS);

    return () => {
      window.clearTimeout(timerId);
      setShowColdStartHint(false);
    };
  }, [status]);

  if (status === AUTH_STATUS.INITIALIZING) {
    return (
      <main className="flex min-h-screen flex-col items-center justify-center gap-2 bg-[var(--color-bg-default)] px-6 text-center text-[var(--color-text-primary)]">
        <p
          role="status"
          className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]"
        >
          Verifying your session...
        </p>
        {showColdStartHint && (
          <p className="m-0 max-w-[360px] text-[13px] leading-[18px] text-[var(--color-text-muted)]">
            Waking up Paced&apos;s server. This can take up to a minute on the
            free hosting plan.
          </p>
        )}
      </main>
    );
  }

  if (status === AUTH_STATUS.UNAVAILABLE) {
    return (
      <div className="flex min-h-screen flex-col bg-[var(--color-bg-default)] text-[var(--color-text-primary)]">
        <header className="flex w-full items-center justify-between px-6 py-5 sm:px-8">
          <PacedBrandMark />
          <ThemeSwitcher />
        </header>
        <main className="flex flex-1 flex-col items-center justify-center px-6">
          <div className="flex w-full max-w-[400px] flex-col gap-4 rounded-[var(--radius-lg)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-low)]">
            <h1 className="m-0 text-[20px] leading-[28px] font-semibold text-[var(--color-text-primary)]">
              Unable to verify session
            </h1>
            <AlertBanner tone="error">
              {unavailableError?.message ||
                "The server could not be reached. Your session status is unknown."}
            </AlertBanner>
            <Button onClick={() => verifySession({ silent: false })} fullWidth>
              Retry verification
            </Button>
          </div>
        </main>
      </div>
    );
  }

  if (status !== AUTH_STATUS.AUTHENTICATED) {
    const safeReturnTo = resolveSafeReturnPath(location.pathname);
    return <Navigate to="/auth" replace state={{ returnTo: safeReturnTo }} />;
  }

  return children;
}
