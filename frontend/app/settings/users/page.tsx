"use client";

import { useEffect, useState } from "react";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import { useSettingsIdentity } from "@/components/SettingsAccess";
import { api, type UserRecord } from "@/lib/api";

const ROLES = ["viewer", "operator", "engineer", "approver", "admin"];

export default function UsersSettingsPage() {
  const identity = useSettingsIdentity();
  const canManage = identity?.permissions.includes("user.manage") ?? false;
  const [users, setUsers] = useState<UserRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({
    username: "",
    password: "",
    display_name: "",
    roles: ["viewer"] as string[],
  });

  async function refresh() {
    try {
      setUsers(await api.listUsers());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load users");
    }
  }

  // Load only once the shared identity confirms the permission; the server
  // remains authoritative, so a request without it would be rejected anyway.
  useEffect(() => {
    if (canManage) void refresh();
  }, [canManage]);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await api.createUser(form);
      setShowCreate(false);
      setForm({ username: "", password: "", display_name: "", roles: ["viewer"] });
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function disable(user: UserRecord) {
    if (!window.confirm(`Disable ${user.username}? Their tokens stop working immediately.`)) return;
    try {
      await api.disableUser(user.id);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Disable failed");
    }
  }

  if (identity === null) return <LoadingSkeleton />;
  if (!canManage) return <ErrorAlert message="You need user.manage to view and manage users." />;

  return (
    <>
      <div className="settings-content-topbar">
        <p className="small muted mb-0">
          {users === null ? "Loading accounts…" : `${users.length} ${users.length === 1 ? "account" : "accounts"}`}
        </p>
        <button className="btn btn-primary" type="button" onClick={() => setShowCreate(!showCreate)}>
          {showCreate ? "Cancel" : "+ Add User"}
        </button>
      </div>

      {error && <ErrorAlert message={error} />}

      {showCreate && (
        <section className="card panel mb-6 narrow">
          <h2 className="card-title">New user</h2>
          <form onSubmit={create}>
            <div className="form-row">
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
                Display name
                <input
                  className="input"
                  value={form.display_name}
                  onChange={(e) => setForm({ ...form, display_name: e.target.value })}
                />
              </label>
            </div>
            <label className="field">
              Password (min 8 chars)
              <input
                className="input"
                type="password"
                required
                minLength={8}
                autoComplete="new-password"
                value={form.password}
                onChange={(e) => setForm({ ...form, password: e.target.value })}
              />
            </label>
            <div className="field">
              <span>Roles</span>
              <div className="flex gap-3 wrap mt-15">
                {ROLES.map((r) => (
                  <label key={r} className="flex gap-4 items-center">
                    <input
                      type="checkbox"
                      checked={form.roles.includes(r)}
                      onChange={(e) =>
                        setForm({
                          ...form,
                          roles: e.target.checked
                            ? [...form.roles, r]
                            : form.roles.filter((x) => x !== r),
                        })
                      }
                    />
                    {r}
                  </label>
                ))}
              </div>
            </div>
            <div className="approval-actions">
              <button className="btn btn-primary" type="submit" disabled={busy}>
                {busy ? "Creating…" : "Create user"}
              </button>
            </div>
          </form>
        </section>
      )}

      <section className="card panel">
        {users === null && !error && <LoadingSkeleton />}
        {users !== null && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Username</th>
                  <th>Name</th>
                  <th>Roles</th>
                  <th>Auth</th>
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {users.map((u) => (
                  <tr key={u.id}>
                    <td className="mono">{u.username}</td>
                    <td>{u.display_name || "—"}</td>
                    <td>
                      {u.roles.map((r) => (
                        <span key={r} className="tagchip">
                          {r}
                        </span>
                      ))}
                    </td>
                    <td>
                      <span className={`status ${u.auth_provider === "ldap" ? "blue" : "grey"}`}>
                        {u.auth_provider === "ldap" ? "LDAP" : "Local"}
                      </span>
                    </td>
                    <td>
                      <span className={u.enabled ? "status green" : "status grey"}>
                        {u.enabled ? "Active" : "Disabled"}
                      </span>
                    </td>
                    <td>
                      {u.enabled && (
                        <button className="btn btn-danger" onClick={() => disable(u)}>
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
