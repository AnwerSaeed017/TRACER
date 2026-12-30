import { useCallback, useState } from "react";

/** Day and night colours, as on a ship's chart display. Unset follows the computer. */
export type Theme = "day" | "night";
const KEY = "tracer-theme";
const system = (): Theme => (matchMedia("(prefers-color-scheme: dark)").matches ? "night" : "day");
const stored = () => localStorage.getItem(KEY) as Theme | null;

export function applyTheme(theme = stored()) {
  if (theme) document.documentElement.dataset.theme = theme;
}

export function useTheme() {
  const [theme, set] = useState<Theme>(() => stored() ?? system());
  const toggle = useCallback(() => {
    const next = theme === "day" ? "night" : "day";
    localStorage.setItem(KEY, next);
    applyTheme(next);
    set(next);
  }, [theme]);
  return { theme, toggle };
}
