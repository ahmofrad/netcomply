"use client";

import { useEffect, useState } from "react";
import { api, type UserRecord } from "@/lib/api";

const ROLES = ["viewer", "operator", "engineer", "approver", "admin"];

export default function UsersPage() {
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

  useEffect(() => {
    refresh();
  }, []);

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

  return (
    <>
      <div className="topbar">
        <div className="title">
          <h1>Users</h1>
          <p>Accounts and roles. Passwords are Argon2id-hashed; tokens die with the account.</p>
        </div>
        <button className="btn btn-primary" onClick={() => setShowCreate(!showCreate)}>
          {showCreate ? "Cancel" : "+ Add User"}
        </button>
      </div>

      {error && (
        <div className="errorbox" role="alert">
          {error}
        </div>
      )}

      {showCreate && (
        <section className="card panel" style={{ marginBottom: 18, maxWidth: 560 }}>
          <h2 style={{ marginTop: 0, fontSize: 18 }}>New user</h2>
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
                value={form.password}
                onChange={(e) => setForm({ ...form, password: e.target.value })}
              />
            </label>
            <div className="field">
              <span>Roles</span>
              <div style={{ display: "flex", gap: 12, flexWrap: "wrap", marginTop: 6 }}>
                {ROLES.map((r) => (
                  <label key={r} style={{ display: "flex", gap: 4, alignItems: "center" }}>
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
        {users === null && (
          <div className="loading-state" aria-busy="true">
            <div className="skeleton" style={{ height: 18, width: "40%", margin: "0 auto 10px" }} />
          </div>
        )}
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
