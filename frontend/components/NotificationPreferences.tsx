"use client";

import { useEffect, useState, type FormEvent } from "react";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import { useToast } from "@/components/Toast";
import { api, type NotificationPreferences } from "@/lib/api";

/** Per-user external notification delivery settings (email + webhook). */
export default function NotificationPreferencesCard() {
  const { push } = useToast();
  const [prefs, setPrefs] = useState<NotificationPreferences | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let active = true;
    api
      .getNotificationPreferences()
      .then((value) => {
        if (active) setPrefs(value);
      })
      .catch((e) => {
        if (active) setError(e instanceof Error ? e.message : "Failed to load preferences");
      });
    return () => {
      active = false;
    };
  }, []);

  async function onSave(event: FormEvent) {
    event.preventDefault();
    if (!prefs || saving) return;
    setSaving(true);
    setError(null);
    try {
      const saved = await api.updateNotificationPreferences({
        email: prefs.email?.trim() || null,
        email_enabled: prefs.email_enabled,
        webhook_url: prefs.webhook_url?.trim() || null,
      });
      setPrefs(saved);
      push("Notification preferences saved.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save preferences");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card panel narrow" aria-labelledby="notifications-heading">
      <h2 className="card-title" id="notifications-heading">
        Notifications
      </h2>
      <p className="small muted">
        Approval notifications always show in the bell. Add email or a webhook URL to get them
        outside the app.
      </p>
      {error && <ErrorAlert message={error} />}
      {prefs === null && !error && <LoadingSkeleton />}
      {prefs !== null && (
        <form onSubmit={(e) => void onSave(e)} className="mt-4">
          <label className="field">
            <span>Email address</span>
            <input
              className="input"
              type="email"
              value={prefs.email ?? ""}
              onChange={(e) => setPrefs({ ...prefs, email: e.target.value || null })}
              placeholder="you@example.com"
              autoComplete="email"
            />
          </label>
          <label className="checkbox-row mt-2">
            <input
              type="checkbox"
              checked={prefs.email_enabled}
              onChange={(e) => setPrefs({ ...prefs, email_enabled: e.target.checked })}
            />
            <span>Send approval notifications by email</span>
          </label>
          <label className="field mt-4">
            <span>Webhook URL</span>
            <input
              className="input"
              type="url"
              value={prefs.webhook_url ?? ""}
              onChange={(e) => setPrefs({ ...prefs, webhook_url: e.target.value || null })}
              placeholder="https://hooks.example.com/netcomply"
            />
          </label>
          <p className="small muted mt-2">
            Email needs a configured SMTP server. Webhooks receive a small JSON message with no
            device output or secrets.
          </p>
          <div className="mt-4">
            <button className="btn btn-primary" type="submit" disabled={saving}>
              {saving ? "Saving…" : "Save notification preferences"}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
