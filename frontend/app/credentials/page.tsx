"use client";

import { useEffect, useState } from "react";
import { api, type CredentialProfile } from "@/lib/api";

interface FormState {
  name: string;
  username: string;
  password: string;
  enable_secret: string;
}

const EMPTY_FORM: FormState = { name: "", username: "", password: "", enable_secret: "" };

export default function CredentialsPage() {
  const [profiles, setProfiles] = useState<CredentialProfile[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<CredentialProfile | null>(null);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [showForm, setShowForm] = useState(false);

  async function refresh() {
    try {
      const res = await api.listCredentialProfiles();
      setProfiles(res.items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load credential profiles");
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  function startCreate() {
    setEditing(null);
    setForm(EMPTY_FORM);
    setShowForm(true);
    setNotice(null);
  }

  function startEdit(profile: CredentialProfile) {
    setEditing(profile);
    setForm({
      name: profile.name,
      username: profile.username_hint ?? "",
      password: "",
      enable_secret: "",
    });
    setShowForm(true);
    setNotice(null);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      if (editing) {
        await api.updateCredentialProfile(editing.id, {
          name: form.name !== editing.name ? form.name : undefined,
          secret: {
            username: form.username || editing.username_hint || "",
            password: form.password || null,
            enable_secret: form.enable_secret || null,
          },
        });
        setNotice(`Updated "${form.name}". Secrets you left blank were kept unchanged.`);
      } else {
        await api.createCredentialProfile({
          name: form.name,
          secret: {
            username: form.username,
            password: form.password,
            enable_secret: form.enable_secret || null,
          },
        });
        setNotice(`Created "${form.name}".`);
      }
      setShowForm(false);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Save failed");
    } finally {
      setBusy(false);
    }
  }

  async function disable(profile: CredentialProfile) {
    if (
      !window.confirm(
        `Disable "${profile.name}"? Devices using it will fail to connect until re-enabled.`
      )
    )
      return;
    setError(null);
    try {
      await api.disableCredentialProfile(profile.id);
      setNotice(`Disabled "${profile.name}".`);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Disable failed");
    }
  }

  return (
    <>
      <div className="topbar">
        <div className="title">
          <h1>Credential Profiles</h1>
          <p>Secrets are encrypted at rest and never shown after creation.</p>
        </div>
        <button className="btn btn-primary" onClick={startCreate}>
          + New Profile
        </button>
      </div>

      {error && (
        <div className="errorbox" role="alert">
          {error}
        </div>
      )}
      {notice && <div className="infobox">{notice}</div>}

      {showForm && (
        <section className="card panel" style={{ marginBottom: 18, maxWidth: 560 }}>
          <h2 style={{ marginTop: 0, fontSize: 18 }}>
            {editing ? `Edit: ${editing.name}` : "New credential profile"}
          </h2>
          <form onSubmit={submit}>
            <label className="field">
              Profile name
              <input
                className="input"
                required
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </label>
            <label className="field">
              Username
              <input
                className="input"
                required
                value={form.username}
                onChange={(e) => setForm({ ...form, username: e.target.value })}
              />
            </label>
            <label className="field">
              Password {editing && <span className="hint">(leave blank to keep current)</span>}
              <input
                className="input"
                type="password"
                required={!editing}
                value={form.password}
                onChange={(e) => setForm({ ...form, password: e.target.value })}
                autoComplete="new-password"
              />
            </label>
            <label className="field">
              Enable secret{" "}
              <span className="hint">
                (optional — Cisco privilege escalation; blank keeps current when editing)
              </span>
              <input
                className="input"
                type="password"
                value={form.enable_secret}
                onChange={(e) => setForm({ ...form, enable_secret: e.target.value })}
                autoComplete="new-password"
              />
            </label>
            <div className="approval-actions">
              <button
                className="btn btn-secondary"
                type="button"
                onClick={() => setShowForm(false)}
              >
                Cancel
              </button>
              <button className="btn btn-primary" type="submit" disabled={busy}>
                {busy ? "Saving…" : editing ? "Save changes" : "Create profile"}
              </button>
            </div>
          </form>
        </section>
      )}

      <section className="card panel">
        {profiles === null && (
          <div className="loading-state" aria-busy="true">
            <div className="skeleton" style={{ height: 18, width: "40%", margin: "0 auto 10px" }} />
          </div>
        )}
        {profiles !== null && profiles.length === 0 && (
          <div className="empty">
            <h3>No credential profiles</h3>
            <p>Create one before adding devices.</p>
          </div>
        )}
        {profiles !== null && profiles.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Username</th>
                  <th>Enable secret</th>
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {profiles.map((p) => (
                  <tr key={p.id}>
                    <td>
                      <b>{p.name}</b>
                    </td>
                    <td className="mono">{p.username_hint ?? "—"}</td>
                    <td>{p.has_enable_secret ? "set" : "—"}</td>
                    <td>
                      <span className={p.enabled ? "status green" : "status grey"}>
                        {p.enabled ? "Active" : "Disabled"}
                      </span>
                    </td>
                    <td style={{ whiteSpace: "nowrap" }}>
                      <button className="btn btn-secondary" onClick={() => startEdit(p)}>
                        Edit
                      </button>{" "}
                      {p.enabled && (
                        <button className="btn btn-danger" onClick={() => disable(p)}>
                          Disable
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
