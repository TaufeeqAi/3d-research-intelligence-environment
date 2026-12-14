import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import {
  parsePreference,
  THEME_KEY,
  ThemeContext,
  type ResolvedTheme,
  type ThemePreference,
} from "./lib/theme";
import { browserStore, type KeyValueStore } from "./session";

const DARK_QUERY = "(prefers-color-scheme: dark)";

function systemTheme(): ResolvedTheme {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return "light";
  return window.matchMedia(DARK_QUERY).matches ? "dark" : "light";
}

/** Light, dark or the system's setting, remembered between visits and applied to <html>. */
export function ThemeProvider({
  children,
  store = browserStore,
}: {
  children: ReactNode;
  store?: KeyValueStore;
}) {
  const [preference, setPreferenceState] = useState(() => parsePreference(store.get(THEME_KEY)));
  const [system, setSystem] = useState<ResolvedTheme>(systemTheme);

  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia(DARK_QUERY);
    const changed = () => setSystem(media.matches ? "dark" : "light");
    media.addEventListener("change", changed);
    return () => media.removeEventListener("change", changed);
  }, []);

  const resolved: ResolvedTheme = preference === "system" ? system : preference;

  useEffect(() => {
    document.documentElement.classList.toggle("dark", resolved === "dark");
  }, [resolved]);

  const setPreference = useCallback(
    (next: ThemePreference) => {
      store.set(THEME_KEY, next === "system" ? null : next);
      setPreferenceState(next);
    },
    [store],
  );

  const value = useMemo(
    () => ({ preference, resolved, setPreference }),
    [preference, resolved, setPreference],
  );
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}
