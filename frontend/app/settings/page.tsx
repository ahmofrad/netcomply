"use client";

import LoadingSkeleton from "@/components/LoadingSkeleton";
import NotificationPreferencesCard from "@/components/NotificationPreferences";
import { useSettingsIdentity } from "@/components/SettingsAccess";
import { useTheme } from "@/hooks/useTheme";

/** Personal preferences: appearance (browser-local) and notifications (server). */
export default function SettingsPage() {
  const identity = useSettingsIdentity();
  const { theme, setTheme } = useTheme();
  const dark = theme === "dark";

  if (identity === null) return <LoadingSkeleton />;

  return (
    <>
      <section className="card panel narrow" aria-labelledby="appearance-heading">
        <h2 className="card-title" id="appearance-heading">
          Appearance
        </h2>
        <p className="small muted settings-preference-intro">
          Customize the interface for your browser.
        </p>
        <div className="settings-preference-row">
          <div className="settings-preference-copy">
            <h3 id="dark-mode-label">Dark mode</h3>
            <p className="small muted" id="dark-mode-description">
              Use a darker color palette for the entire interface.
            </p>
          </div>
          <button
            className={`theme-switch${dark ? " is-on" : ""}`}
            type="button"
            role="switch"
            aria-checked={dark}
            aria-labelledby="dark-mode-label"
            aria-describedby="dark-mode-description"
            onClick={() => setTheme(dark ? "light" : "dark")}
          >
            <span className="theme-switch-track" aria-hidden="true">
              <span className="theme-switch-thumb" />
            </span>
            <span className="theme-switch-state">{dark ? "On" : "Off"}</span>
          </button>
        </div>
        <p className="small muted settings-preference-note">
          Your choice is saved in this browser and applies immediately.
        </p>
      </section>
      <NotificationPreferencesCard />
    </>
  );
}
