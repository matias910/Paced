import { Link } from "react-router-dom";

export default function TextLink({
  children,
  to,
  onClick,
  className = "",
  ...props
}) {
  const baseClasses =
    "inline-flex items-center gap-1 border-0 bg-transparent p-0 text-[14px] leading-[20px] font-medium text-[var(--color-action-link)] no-underline transition-colors duration-150 hover:underline cursor-pointer";

  if (to) {
    return (
      <Link
        to={to}
        className={[baseClasses, className].filter(Boolean).join(" ")}
        {...props}
      >
        {children}
      </Link>
    );
  }

  return (
    <button
      type="button"
      onClick={onClick}
      className={[baseClasses, className].filter(Boolean).join(" ")}
      {...props}
    >
      {children}
    </button>
  );
}
