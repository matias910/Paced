import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import PacedBrandMark from "../../components/ui/PacedBrandMark.jsx";
import TextLink from "../../components/ui/TextLink.jsx";
import ThemeSwitcher from "../../components/ui/ThemeSwitcher.jsx";
import { isCsrfFailedError } from "../../services/api/errors.js";

export default function TimelineShellPage() {
  const { account, logout } = useAuth();
  const navigate = useNavigate();
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState(null);

  const handleLogout = async () => {
    if (isLoggingOut) {
      return;
    }
    setIsLoggingOut(true);
    setLogoutError(null);
    try {
      await logout();
      navigate("/auth", { replace: true });
    } catch (error) {
      if (isCsrfFailedError(error)) {
        setLogoutError(
          "Your security token expired and has been refreshed. Please click Sign out again.",
        );
      } else {
        setLogoutError(error?.message || "Unable to complete sign-out.");
      }
    } finally {
      setIsLoggingOut(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col bg-[var(--color-bg-default)] text-[var(--color-text-primary)]">
      <header className="flex w-full flex-wrap items-center justify-between gap-3 border-b border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-6 py-4 sm:px-8">
        <div className="flex items-center gap-6">
          <PacedBrandMark />
          <nav
            aria-label="Workspace navigation"
            className="flex items-center gap-4"
          >
            <TextLink to="/tasks">Tasks</TextLink>
            <TextLink to="/account">My account</TextLink>
          </nav>
        </div>
        <div className="flex items-center gap-3">
          <ThemeSwitcher />
          <Button
            variant="secondary"
            onClick={handleLogout}
            disabled={isLoggingOut}
          >
            {isLoggingOut ? "Signing out..." : "Sign out"}
          </Button>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-[640px] flex-1 flex-col gap-6 px-6 py-10 sm:px-8">
        <div className="flex flex-col gap-2">
          <h1 className="m-0 text-[28px] leading-[36px] font-semibold text-[var(--color-text-primary)]">
            Timeline
          </h1>
          <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
            Authenticated workspace shell (tasks will arrive in Phase 06.3).
          </p>
        </div>

        <section
          aria-label="Account identity"
          className="flex flex-col gap-2 rounded-[var(--radius-lg)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-5 shadow-[var(--shadow-low)]"
        >
          <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-primary)]">
            Signed in as <strong>{account?.email}</strong>
          </p>
          <p className="m-0 text-[12px] leading-[16px] font-medium text-[var(--color-text-muted)]">
            Account ID: {account?.id}
          </p>
        </section>

        {logoutError ? (
          <AlertBanner tone="error">{logoutError}</AlertBanner>
        ) : null}
      </main>
    </div>
  );
}
