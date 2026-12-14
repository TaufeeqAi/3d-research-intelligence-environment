import { createContext, useContext } from "react";

/** What the person chose; "system" follows the operating system's setting. */
export type ThemePreference = "system" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";

/** Also read by public/theme-init.js before the app starts; keep the two in step. */
export const THEME_KEY = "ri.theme";

export interface ThemeState {
  preference: ThemePreference;
  resolved: ResolvedTheme;
  setPreference(preference: ThemePreference): void;
}

export const ThemeContext = createContext<ThemeState>({
  preference: "system",
  resolved: "light",
  setPreference: () => undefined,
});

export function useTheme(): ThemeState {
  return useContext(ThemeContext);
}

export function parsePreference(value: string | null): ThemePreference {
  return value === "light" || value === "dark" ? value : "system";
}
