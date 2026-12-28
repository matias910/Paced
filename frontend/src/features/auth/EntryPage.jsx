import { Link } from "react-router-dom";
import { AUTH_STATUS, useAuth } from "../../app/providers/AuthProvider.jsx";
import PacedBrandMark from "../../components/ui/PacedBrandMark.jsx";
import ThemeSwitcher from "../../components/ui/ThemeSwitcher.jsx";

export default function EntryPage() {
  const { status } = useAuth();
  const isAuthenticated = status === AUTH_STATUS.AUTHENTICATED;

  return (
    <div className="flex min-h-screen flex-col bg-[var(--color-bg-default)] text-[var(--color-text-primary)]">
      <header className="flex w-full items-center justify-between px-6 py-5 sm:px-8">
        <PacedBrandMark />
        <ThemeSwitcher />
      </header>

      <main className="flex flex-1 flex-col items-center justify-center px-6 py-12 text-center">
        <div className="flex max-w-[480px] flex-col items-center gap-4">
          <h1 className="m-0 text-[40px] leading-[48px] font-semibold tracking-tight text-[var(--color-text-primary)]">
            Paced
          </h1>
          <p className="m-0 text-[16px] leading-[24px] text-[var(--color-text-secondary)]">
            Personal task planner with scheduling, recurrence, and cloud sync.
          </p>
          <nav aria-label="Primary navigation" className="mt-2">
            {isAuthenticated ? (
              <Link
                to="/timeline"
                className="inline-flex h-[40px] items-center justify-center rounded-[var(--radius-md)] bg-[var(--color-action-primary)] px-5 text-[14px] leading-[20px] font-medium text-[var(--color-action-on-primary)] no-underline transition-colors duration-150 hover:bg-[var(--color-action-hover)]"
              >
                Open timeline
              </Link>
            ) : (
              <Link
                to="/auth"
                className="inline-flex h-[40px] items-center justify-center rounded-[var(--radius-md)] bg-[var(--color-action-primary)] px-5 text-[14px] leading-[20px] font-medium text-[var(--color-action-on-primary)] no-underline transition-colors duration-150 hover:bg-[var(--color-action-hover)]"
              >
                Sign in or create an account
              </Link>
            )}
          </nav>
        </div>
      </main>
    </div>
  );
}
