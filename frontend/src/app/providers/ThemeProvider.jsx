import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

export const THEME_STORAGE_KEY = "paced-theme";

export const THEME_PREFERENCE = Object.freeze({
  SYSTEM: "system",
  LIGHT: "light",
  DARK: "dark",
});

const ThemeContext = createContext(null);

function readStoredPreference() {
  if (typeof window === "undefined") {
    return THEME_PREFERENCE.SYSTEM;
  }
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (stored === THEME_PREFERENCE.LIGHT || stored === THEME_PREFERENCE.DARK) {
      return stored;
    }
  } catch {
    // Ignore restricted storage environments.
  }
  return THEME_PREFERENCE.SYSTEM;
}

function getSystemTheme() {
  if (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function"
  ) {
    return window.matchMedia("(prefers-color-scheme: dark)").matches
      ? THEME_PREFERENCE.DARK
      : THEME_PREFERENCE.LIGHT;
  }
  return THEME_PREFERENCE.LIGHT;
}

export function ThemeProvider({ children }) {
  const [preference, setPreferenceState] = useState(readStoredPreference);
  const [systemTheme, setSystemTheme] = useState(getSystemTheme);

  const resolvedTheme =
    preference === THEME_PREFERENCE.SYSTEM ? systemTheme : preference;

  useEffect(() => {
    document.documentElement.dataset.theme = resolvedTheme;
    document.documentElement.style.colorScheme = resolvedTheme;
  }, [resolvedTheme]);

  useEffect(() => {
    if (
      typeof window === "undefined" ||
      typeof window.matchMedia !== "function"
    ) {
      return undefined;
    }
    const mediaQuery = window.matchMedia("(prefers-color-scheme: dark)");
    const handleChange = (event) => {
      setSystemTheme(
        event.matches ? THEME_PREFERENCE.DARK : THEME_PREFERENCE.LIGHT,
      );
    };
    const handleStorage = (event) => {
      if (event.key === THEME_STORAGE_KEY || event.key === null) {
        setPreferenceState(readStoredPreference());
      }
    };
    mediaQuery.addEventListener("change", handleChange);
    window.addEventListener("storage", handleStorage);
    return () => {
      mediaQuery.removeEventListener("change", handleChange);
      window.removeEventListener("storage", handleStorage);
    };
  }, []);

  const setPreference = useCallback((next) => {
    const valid =
      next === THEME_PREFERENCE.LIGHT ||
      next === THEME_PREFERENCE.DARK ||
      next === THEME_PREFERENCE.SYSTEM
        ? next
        : THEME_PREFERENCE.SYSTEM;

    setPreferenceState(valid);
    if (typeof document !== "undefined") {
      const root = document.documentElement;
      root.classList.add("paced-theme-transition");
      window.setTimeout(() => {
        root.classList.remove("paced-theme-transition");
      }, 300);
    }
    try {
      if (valid === THEME_PREFERENCE.SYSTEM) {
        window.localStorage.removeItem(THEME_STORAGE_KEY);
      } else {
        window.localStorage.setItem(THEME_STORAGE_KEY, valid);
      }
    } catch {
      // Ignore restricted storage environments.
    }
  }, []);

  const value = useMemo(
    () => ({
      preference,
      resolvedTheme,
      setPreference,
    }),
    [preference, resolvedTheme, setPreference],
  );

  return (
    <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
  );
}

export function useTheme() {
  const context = useContext(ThemeContext);
  if (!context) {
    throw new Error("useTheme must be used within a ThemeProvider.");
  }
  return context;
}
