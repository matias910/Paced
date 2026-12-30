import { useState } from "react";
import { User } from "@phosphor-icons/react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import PacedBrandMark from "../../components/ui/PacedBrandMark.jsx";
import TextLink from "../../components/ui/TextLink.jsx";
import ThemeSwitcher from "../../components/ui/ThemeSwitcher.jsx";
import { isCsrfFailedError } from "../../services/api/errors.js";
import ChangePasswordModal from "./ChangePasswordModal.jsx";
import DeleteAccountModal from "./DeleteAccountModal.jsx";

export default function MyAccountPage() {
  const { account, logout } = useAuth();
  const navigate = useNavigate();
  const [isChangePasswordOpen, setIsChangePasswordOpen] = useState(false);
  const [isDeleteAccountOpen, setIsDeleteAccountOpen] = useState(false);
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
          "Your security token expired and has been refreshed. Please click Log out again.",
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
            <TextLink to="/timeline">Timeline</TextLink>
            <TextLink to="/tasks">Tasks</TextLink>
          </nav>
        </div>
        <ThemeSwitcher />
      </header>

      <main className="mx-auto flex w-full max-w-[920px] flex-1 flex-col gap-6 px-6 py-8 sm:px-8">
        <header className="flex flex-col gap-1">
          <h1 className="m-0 text-[28px] leading-[36px] font-semibold text-[var(--color-text-primary)]">
            My account
          </h1>
          <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
            Your profile and account security.
          </p>
        </header>

        {logoutError ? (
          <AlertBanner tone="error">{logoutError}</AlertBanner>
        ) : null}

        {/* Profile Card */}
        <section
          aria-labelledby="profile-heading"
          className="flex flex-col gap-4 rounded-[var(--radius-lg)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-low)]"
        >
          <div className="flex flex-col gap-1">
            <h2
              id="profile-heading"
              className="m-0 text-[16px] leading-[24px] font-semibold text-[var(--color-text-primary)]"
            >
              Profile
            </h2>
            <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
              Your account information.
            </p>
          </div>

          <div className="flex items-center gap-4">
            <div
              aria-hidden="true"
              className="flex h-[48px] w-[48px] shrink-0 items-center justify-center rounded-full bg-[var(--color-status-success-bg)] text-[var(--color-status-success-text)]"
            >
              <User size={24} weight="regular" />
            </div>
            <div className="flex min-w-0 flex-col gap-0.5">
              <p className="m-0 truncate text-[16px] leading-[24px] font-semibold text-[var(--color-text-primary)]">
                {account?.email}
              </p>
              <p className="m-0 truncate text-[12px] leading-[16px] font-medium text-[var(--color-text-muted)]">
                Account ID: {account?.id}
              </p>
            </div>
          </div>
        </section>

        {/* Security Card */}
        <section
          aria-labelledby="security-heading"
          className="flex flex-col gap-5 rounded-[var(--radius-lg)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-low)]"
        >
          <div className="flex flex-col gap-1">
            <h2
              id="security-heading"
              className="m-0 text-[16px] leading-[24px] font-semibold text-[var(--color-text-primary)]"
            >
              Security
            </h2>
            <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
              Protect access to your account.
            </p>
          </div>

          <div className="flex flex-col gap-4 divide-y divide-[var(--color-border-default)]">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="flex flex-col gap-1">
                <h3 className="m-0 text-[14px] leading-[20px] font-semibold text-[var(--color-text-primary)]">
                  Password
                </h3>
                <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
                  Update your current password. Changing your password signs out
                  all active sessions.
                </p>
              </div>
              <Button
                variant="secondary"
                onClick={() => setIsChangePasswordOpen(true)}
              >
                Change password
              </Button>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-4 pt-4">
              <div className="flex flex-col gap-1">
                <h3 className="m-0 text-[14px] leading-[20px] font-semibold text-[var(--color-text-primary)]">
                  Session
                </h3>
                <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
                  Sign out of Paced on this device.
                </p>
              </div>
              <Button
                variant="secondary"
                onClick={handleLogout}
                disabled={isLoggingOut}
              >
                {isLoggingOut ? "Logging out..." : "Log out"}
              </Button>
            </div>
          </div>
        </section>

        {/* Delete account */}
        <section
          aria-labelledby="delete-account-heading"
          className="flex flex-col gap-3 rounded-[var(--radius-lg)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-low)]"
        >
          <div className="flex flex-col gap-1">
            <h2
              id="delete-account-heading"
              className="m-0 text-[16px] leading-[24px] font-semibold text-[var(--color-text-primary)]"
            >
              Delete account
            </h2>
            <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
              Permanently delete your account and its associated data.
            </p>
          </div>
          <div>
            <button
              type="button"
              onClick={() => setIsDeleteAccountOpen(true)}
              className="inline-flex h-[40px] cursor-pointer items-center justify-center rounded-[var(--radius-md)] border-0 bg-[var(--color-status-error-bg)] px-4 text-[14px] leading-[20px] font-medium text-[var(--color-status-error-text)] transition-opacity duration-150 hover:opacity-90"
            >
              Delete account
            </button>
          </div>
        </section>
      </main>

      <ChangePasswordModal
        isOpen={isChangePasswordOpen}
        onClose={() => setIsChangePasswordOpen(false)}
      />
      <DeleteAccountModal
        isOpen={isDeleteAccountOpen}
        onClose={() => setIsDeleteAccountOpen(false)}
      />
    </div>
  );
}
