import { Desktop, Moon, Sun } from "@phosphor-icons/react";
import {
  THEME_PREFERENCE,
  useTheme,
} from "../../app/providers/ThemeProvider.jsx";

const THEME_OPTIONS = [
  { value: THEME_PREFERENCE.LIGHT, label: "Light", Icon: Sun },
  { value: THEME_PREFERENCE.SYSTEM, label: "System", Icon: Desktop },
  { value: THEME_PREFERENCE.DARK, label: "Dark", Icon: Moon },
];

export default function ThemeSwitcher({ className = "" }) {
  const { preference, setPreference } = useTheme();

  return (
    <div
      role="group"
      aria-label="Theme preference"
      className={[
        "inline-flex items-center gap-0.5 rounded-full border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-1 shadow-[var(--shadow-low)]",
        className,
      ]
        .filter(Boolean)
        .join(" ")}
    >
      {THEME_OPTIONS.map((option) => {
        const OptionIcon = option.Icon;
        const active = preference === option.value;
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={active}
            onClick={() => setPreference(option.value)}
            className={[
              "inline-flex h-[28px] cursor-pointer items-center gap-1.5 rounded-full border-0 px-2.5 text-[12px] leading-[16px] font-medium transition-colors duration-150",
              active
                ? "bg-[var(--color-action-primary)] text-[var(--color-action-on-primary)]"
                : "bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)]",
            ].join(" ")}
          >
            <OptionIcon size={14} weight="regular" aria-hidden="true" />
            <span>{option.label}</span>
          </button>
        );
      })}
    </div>
  );
}
