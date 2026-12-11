"use client";

import { useEffect, useState } from "react";

export type Theme = "light" | "dark";
export const THEME_CHANGE_EVENT = "netcomply:theme-changed";
export const THEME_STORAGE_KEY = "nc-theme";

/** Local appearance preference only; no account or network settings are involved. */
export function useTheme() {
  const [theme, setTheme] = useState<Theme>("light");

  useEffect(() => {
    const syncTheme = () => {
      setTheme(document.documentElement.dataset.theme === "dark" ? "dark" : "light");
    };
    syncTheme();
    // Native storage events cover other tabs; the local event keeps AppShell and
    // the General page in sync without adding a global state dependency.
    window.addEventListener("storage", syncTheme);
    window.addEventListener(THEME_CHANGE_EVENT, syncTheme);
    return () => {
      window.removeEventListener("storage", syncTheme);
      window.removeEventListener(THEME_CHANGE_EVENT, syncTheme);
    };
  }, []);

  function setThemePreference(next: Theme) {
    document.documentElement.dataset.theme = next;
    setTheme(next);
    try {
      localStorage.setItem(THEME_STORAGE_KEY, next);
    } catch {
      // Storage may be unavailable in private browsing. The in-memory choice still applies.
    }
    window.dispatchEvent(new Event(THEME_CHANGE_EVENT));
  }

  return { theme, setTheme: setThemePreference };
}
