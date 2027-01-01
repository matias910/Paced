import pacedLogoUrl from "../../assets/figma/paced-logo.svg";

export default function PacedBrandMark({ className = "", iconOnly = false }) {
  return (
    <div
      className={["inline-flex items-center gap-3", className]
        .filter(Boolean)
        .join(" ")}
    >
      <img
        src={pacedLogoUrl}
        alt="Paced"
        width={iconOnly ? 36 : 40}
        height={iconOnly ? 36 : 40}
        aria-hidden={!iconOnly}
        className={
          iconOnly
            ? "block h-[36px] w-[36px] shrink-0"
            : "block h-[40px] w-[40px] shrink-0"
        }
      />
      {!iconOnly ? (
        <span className="text-[24px] leading-[32px] font-medium tracking-normal text-[var(--color-text-primary)]">
          Paced
        </span>
      ) : null}
    </div>
  );
}
