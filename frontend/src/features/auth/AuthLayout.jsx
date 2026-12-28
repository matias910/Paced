import PacedBrandMark from "../../components/ui/PacedBrandMark.jsx";
import ThemeSwitcher from "../../components/ui/ThemeSwitcher.jsx";
import AuthPreviewCard from "./AuthPreviewCard.jsx";

export default function AuthLayout({ children }) {
  return (
    <div className="flex min-h-screen w-full bg-[var(--color-bg-default)] text-[var(--color-text-primary)]">
      {/* Desktop & tablet landscape split brand panel */}
      <aside
        aria-label="Paced product preview"
        className="hidden lg:flex lg:w-1/2 lg:flex-col lg:items-center lg:justify-center lg:gap-8 bg-[var(--color-status-success-bg)] px-10 py-12 xl:p-16"
      >
        <div className="flex w-full max-w-[560px] flex-col items-start gap-3">
          <PacedBrandMark />
          <p className="m-0 text-[36px] leading-[44px] font-semibold tracking-tight text-[var(--color-text-primary)] xl:text-[40px] xl:leading-[48px]">
            Make time for what really matters.
          </p>
          <p className="m-0 text-[16px] leading-[24px] font-normal text-[var(--color-text-secondary)]">
            A little more clarity in every day.
          </p>
        </div>

        <AuthPreviewCard />
      </aside>

      {/* Form panel (full width on portrait/mobile, right half on desktop/landscape) */}
      <main className="relative flex min-h-screen w-full flex-col bg-[var(--color-bg-default)] lg:w-1/2">
        <div className="flex w-full items-center justify-end px-6 pt-5 sm:px-8 sm:pt-6">
          <ThemeSwitcher />
        </div>

        <div className="flex flex-1 flex-col items-center justify-center px-6 py-10 sm:px-8 lg:px-12">
          {/* Portrait tablet & mobile compact brand header */}
          <div className="mb-8 flex flex-col items-center gap-3 text-center lg:hidden">
            <PacedBrandMark />
            <p className="m-0 text-[14px] leading-[20px] font-normal text-[var(--color-text-secondary)]">
              A little more clarity in every day.
            </p>
          </div>

          <div className="w-full max-w-[342px] sm:max-w-[320px]">
            {children}
          </div>
        </div>
      </main>
    </div>
  );
}
