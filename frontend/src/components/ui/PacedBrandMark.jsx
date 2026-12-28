import pacedLogoUrl from "../../assets/figma/paced-logo.svg";

export default function PacedBrandMark({ className = "" }) {
  return (
    <div
      className={["inline-flex items-center gap-3", className]
        .filter(Boolean)
        .join(" ")}
    >
      <img
        src={pacedLogoUrl}
        alt=""
        width={48}
        height={48}
        aria-hidden="true"
        className="block h-[48px] w-[48px] shrink-0"
      />
      <span className="text-[28px] leading-[36px] font-normal tracking-normal text-[var(--color-text-primary)]">
        Paced
      </span>
    </div>
  );
}
