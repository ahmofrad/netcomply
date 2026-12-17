"use client";

import { useEffect, useState } from "react";
import ConfirmDialog from "@/components/ConfirmDialog";
import EmptyState from "@/components/EmptyState";
import { useToast } from "@/components/Toast";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import { useSettingsIdentity } from "@/components/SettingsAccess";
import { api, type CredentialProfile } from "@/lib/api";

interface FormState {
  name: string;
  provider: "database_encrypted" | "vault";
  secret_reference: string;
  username: string;
  password: string;
  enable_secret: string;
}

const EMPTY_FORM: FormState = {
  name: "",
  provider: "database_encrypted",
  secret_reference: "",
  username: "",
  password: "",
  enable_secret: "",
};

export default function CredentialsSettingsPage() {
  const { push } = useToast();
  const identity = useSettingsIdentity();
  const permissions = identity?.permissions ?? [];
  const canRead = identity?.permissions.includes("credential.read") ?? false;
  const canCreate = permissions.includes("credential.create");
  const [profiles, setProfiles] = useState<CredentialProfile[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<CredentialProfile | null>(null);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [showForm, setShowForm] = useState(false);
  const [disableTarget, setDisableTarget] = useState<CredentialProfile | null>(null);
  const [disabling, setDisabling] = useState(false);

  async function refresh() {
    try {
      const res = await api.listCredentialProfiles();
      setProfiles(res.items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load credential profiles");
    }
  }

  useEffect(() => {
    if (canRead) void refresh();
  }, [canRead]);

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
      provider: profile.provider === "vault" ? "vault" : "database_encrypted",
      secret_reference: profile.secret_reference ?? "",
      username: profile.username_hint ?? "",
      password: "",
      enable_secret: "",
    });
    setShowForm(true);
    setNotice(null);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy || !canCreate) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      if (editing) {
        await api.updateCredentialProfile(editing.id, {
          name: form.name !== editing.name ? form.name : undefined,
          secret_reference:
            form.provider === "vault" ? form.secret_reference.trim() || null : undefined,
          username_hint: form.username || null,
          secret:
            form.provider === "vault"
              ? undefined
              : {
                  username: form.username || editing.username_hint || "",
                  password: form.password || null,
                  enable_secret: form.enable_secret || null,
                },
        });
        setNotice(`Updated "${form.name}".`);
      } else if (form.provider === "vault") {
        await api.createCredentialProfile({
          name: form.name,
          provider: "vault",
          secret_reference: form.secret_reference.trim(),
          username_hint: form.username || null,
        });
        setNotice(`Created Vault reference "${form.name}".`);
      } else {
        await api.createCredentialProfile({
          name: form.name,
          provider: "database_encrypted",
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
    if (!canCreate) return;
    setDisabling(true);
    setError(null);
    try {
      await api.disableCredentialProfile(profile.id);
      setNotice(`Disabled "${profile.name}".`);
      await refresh();
      push(`Disabled credential profile “${profile.name}”. Devices that use it will fail to connect.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Disable failed");
    } finally {
      setDisabling(false);
      setDisableTarget(null);
    }
  }

  if (identity === null) return <LoadingSkeleton />;
  if (!canRead) return <ErrorAlert message="You need credential.read to view credential profiles." />;

  return (
    <>
      <div className="settings-content-topbar">
        <p className="small muted mb-0">
          {profiles === null
            ? "Loading profiles…"
            : `${profiles.length} ${profiles.length === 1 ? "profile" : "profiles"} · secrets are never displayed`}
        </p>
        {canCreate && (
          <button className="btn btn-primary" type="button" onClick={startCreate}>
            + New Profile
          </button>
        )}
      </div>

      {error && <ErrorAlert message={error} />}
      {notice && <div className="infobox" role="status">{notice}</div>}

      {showForm && canCreate && (
        <section className="card panel mb-6 narrow">
          <h2 className="card-title">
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
            {!editing && (
              <label className="field">
                Provider
                <select
                  className="input"
                  value={form.provider}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      provider: e.target.value === "vault" ? "vault" : "database_encrypted",
                    })
                  }
                >
                  <option value="database_encrypted">Database Encrypted (Fernet)</option>
                  <option value="vault">HashiCorp Vault (KV secret path)</option>
                </select>
              </label>
            )}
            {form.provider === "vault" && (
              <label className="field">
                Vault secret path{" "}
                <span className="hint">(e.g. network/fortigate-hq)</span>
                <input
                  className="input"
                  required
                  value={form.secret_reference}
                  onChange={(e) => setForm({ ...form, secret_reference: e.target.value })}
                />
              </label>
            )}
            <label className="field">
              Username {form.provider === "vault" && <span className="hint">(optional hint)</span>}
              <input
                className="input"
                required={form.provider !== "vault"}
                value={form.username}
                autoComplete="off"
                onChange={(e) => setForm({ ...form, username: e.target.value })}
              />
            </label>
            {form.provider !== "vault" && (
              <>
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
              </>
            )}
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
        {profiles === null && !error && <LoadingSkeleton />}
        {profiles !== null && profiles.length === 0 && (
          <EmptyState
            title="No credential profiles"
            hint={canCreate ? "Create one before adding devices." : "Ask an administrator to create one before adding devices."}
          />
        )}
        {profiles !== null && profiles.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Provider</th>
                  <th>Username</th>
                  <th>Reference / Secret</th>
                  <th>Status</th>
                  {canCreate && <th aria-label="Actions"></th>}
                </tr>
              </thead>
              <tbody>
                {profiles.map((p) => (
                  <tr key={p.id}>
                    <td>
                      <b>{p.name}</b>
                    </td>
                    <td>
                      <span className="badge">{p.provider}</span>
                    </td>
                    <td className="mono">{p.username_hint ?? "—"}</td>
                    <td className="mono small">
                      {p.provider === "vault"
                        ? p.secret_reference ?? "—"
                        : p.has_enable_secret
                          ? "encrypted + enable"
                          : "encrypted"}
                    </td>
                    <td>
                      <span className={p.enabled ? "status green" : "status grey"}>
                        {p.enabled ? "Active" : "Disabled"}
                      </span>
                    </td>
                    {canCreate && (
                      <td className="nowrap">
                        <button className="btn btn-secondary" onClick={() => startEdit(p)}>
                          Edit
                        </button>{" "}
                        {p.enabled && (
                          <button className="btn btn-danger" onClick={() => setDisableTarget(p)}>
                            Disable
                          </button>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <ConfirmDialog
        open={disableTarget !== null}
        title={disableTarget ? `Disable "${disableTarget.name}"?` : "Disable credential profile"}
        effect="Devices that use this profile will fail to connect until it is re-enabled."
        confirmLabel="Disable profile"
        danger
        busy={disabling}
        onConfirm={() => { if (disableTarget) void disable(disableTarget); }}
        onCancel={() => setDisableTarget(null)}
      />
    </>
  );
}
