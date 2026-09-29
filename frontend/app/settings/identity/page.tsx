"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type LdapConfigPayload, type LdapEntry } from "@/lib/api";

const EMPTY: LdapConfigPayload = {
  enabled: false,
  server_uri: "",
  bind_dn: "",
  bind_password: null,
  user_base_dn: "",
  group_base_dn: "",
  user_search_filter: "(&(objectClass=person)(sAMAccountName={query}))",
  group_search_filter: "(&(objectClass=group)(cn={query}))",
  member_of_attribute: "memberOf",
};

const ROLES = ["viewer", "operator", "engineer", "approver", "admin"];

export default function IdentitySettingsPage() {
  const [config, setConfig] = useState<LdapConfigPayload>(EMPTY);
  const [bindPasswordSet, setBindPasswordSet] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [searchKind, setSearchKind] = useState<"users" | "groups">("users");
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<LdapEntry[]>([]);
  const [roleFor, setRoleFor] = useState<Record<string, string>>({});
  const [mappings, setMappings] = useState<{ id: string; dn: string; cn: string; role_id: string }[]>([]);
  const [imported, setImported] = useState<Set<string>>(new Set());

  useEffect(() => {
    api
      .getLdapConfig()
      .then((c) => {
        if (c.server_uri) {
          setConfig({
            enabled: c.enabled,
            server_uri: c.server_uri,
            bind_dn: c.bind_dn,
            bind_password: null,
            user_base_dn: c.user_base_dn,
            group_base_dn: c.group_base_dn,
            user_search_filter: c.user_search_filter,
            group_search_filter: c.group_search_filter,
            member_of_attribute: c.member_of_attribute,
          });
          setBindPasswordSet(c.bind_password_set);
        }
      })
      .catch(() => {});
    api.listLdapGroupMappings().then((r) => setMappings(r.items)).catch(() => {});
  }, []);

  async function save() {
    setBusy(true);
    setError(null);
    setStatus(null);
    try {
      const out = await api.putLdapConfig(config);
      setBindPasswordSet(out.bind_password_set);
      setStatus("Saved.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Save failed");
    } finally {
      setBusy(false);
    }
  }

  async function testConnection() {
    setBusy(true);
    setError(null);
    setStatus(null);
    try {
      const r = await api.testLdap();
      if (r.success) setStatus("Connection succeeded.");
      else setError(r.error ?? "Connection failed");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Test failed");
    } finally {
      setBusy(false);
    }
  }

  async function search() {
    setBusy(true);
    setError(null);
    try {
      const r = await api.searchLdap(searchKind, query);
      setResults(r.items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Search failed");
    } finally {
      setBusy(false);
    }
  }

  async function importEntry(entry: LdapEntry) {
    const role = roleFor[entry.dn] ?? "viewer";
    setError(null);
    try {
      if (searchKind === "users") {
        await api.importLdapUser({
          dn: entry.dn,
          cn: entry.cn,
          username: entry.username,
          display_name: entry.display_name,
          role,
        });
      } else {
        await api.importLdapGroup({
          dn: entry.dn,
          cn: entry.cn,
          username: entry.cn,
          display_name: entry.cn,
          role,
        });
        setMappings((await api.listLdapGroupMappings()).items);
      }
      setImported((s) => new Set(s).add(entry.dn));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Import failed");
    }
  }

  return (
    <>
      <Link href="/settings" className="small muted">
        &larr; Back to Settings
      </Link>
      <div className="topbar" style={{ marginTop: 10 }}>
        <div className="title">
          <h1>Identity (LDAP)</h1>
          <p>Directory sign-in: import users or groups and assign Netcomply roles.</p>
        </div>
      </div>

      {error && (
        <div className="errorbox" role="alert">
          {error}
        </div>
      )}
      {status && (
        <div className="infobox" role="status">
          {status}
        </div>
      )}

      <section className="card panel">
        <h2 style={{ marginTop: 0, fontSize: 18 }}>Directory connection</h2>
        <div className="form-row">
          <label className="field">
            Server URI
            <input
              className="input"
              placeholder="ldap://dc01.example.com or ldaps://…"
              value={config.server_uri}
              onChange={(e) => setConfig({ ...config, server_uri: e.target.value })}
            />
          </label>
          <label className="field">
            Bind DN (service account)
            <input
              className="input"
              placeholder="CN=svc-netcomply,OU=Service Accounts,DC=example,DC=com"
              value={config.bind_dn}
              onChange={(e) => setConfig({ ...config, bind_dn: e.target.value })}
            />
          </label>
        </div>
        <div className="form-row">
          <label className="field">
            Bind password {bindPasswordSet && <span className="hint">(set — leave blank to keep)</span>}
            <input
              className="input"
              type="password"
              autoComplete="new-password"
              value={config.bind_password ?? ""}
              onChange={(e) => setConfig({ ...config, bind_password: e.target.value || null })}
            />
          </label>
          <label className="field">
            User search base DN
            <input
              className="input"
              placeholder="OU=Users,DC=example,DC=com"
              value={config.user_base_dn}
              onChange={(e) => setConfig({ ...config, user_base_dn: e.target.value })}
            />
          </label>
        </div>
        <div className="form-row">
          <label className="field">
            Group search base DN
            <input
              className="input"
              placeholder="OU=Groups,DC=example,DC=com"
              value={config.group_base_dn}
              onChange={(e) => setConfig({ ...config, group_base_dn: e.target.value })}
            />
          </label>
          <label className="field">
            Enabled
            <select
              className="select"
              value={config.enabled ? "yes" : "no"}
              onChange={(e) => setConfig({ ...config, enabled: e.target.value === "yes" })}
            >
              <option value="no">No (local accounts only)</option>
              <option value="yes">Yes (LDAP sign-in enabled)</option>
            </select>
          </label>
        </div>
        <div style={{ display: "flex", gap: 10 }}>
          <button className="btn btn-primary" onClick={save} disabled={busy}>
            Save
          </button>
          <button className="btn btn-secondary" onClick={testConnection} disabled={busy}>
            Test connection
          </button>
        </div>
      </section>

      <section className="card panel" style={{ marginTop: 18 }}>
        <h2 style={{ marginTop: 0, fontSize: 18 }}>Import users or groups</h2>
        <p className="small muted">
          Imported <b>users</b> sign in with their directory password. Imported{" "}
          <b>groups</b> authorize every directory member at the assigned role — their account is
          created on first login.
        </p>
        <div style={{ display: "flex", gap: 10, marginBottom: 14 }}>
          <select
            className="select"
            style={{ width: 140 }}
            value={searchKind}
            onChange={(e) => setSearchKind(e.target.value as "users" | "groups")}
          >
            <option value="users">Users</option>
            <option value="groups">Groups</option>
          </select>
          <input
            className="input"
            style={{ flex: 1 }}
            placeholder={searchKind === "users" ? "Search by name or username…" : "Search groups…"}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && search()}
          />
          <button className="btn btn-secondary" onClick={search} disabled={busy}>
            Search
          </button>
        </div>
        {results.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>{searchKind === "users" ? "User" : "Group"}</th>
                  <th>Distinguished name</th>
                  <th>Role</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {results.map((entry) => (
                  <tr key={entry.dn}>
                    <td>
                      <b>{entry.display_name || entry.cn}</b>
                      {entry.username && searchKind === "users" && (
                        <span className="muted small"> ({entry.username})</span>
                      )}
                    </td>
                    <td className="mono small">{entry.dn}</td>
                    <td>
                      <select
                        className="select"
                        style={{ width: 130 }}
                        value={roleFor[entry.dn] ?? "viewer"}
                        onChange={(e) =>
                          setRoleFor({ ...roleFor, [entry.dn]: e.target.value })
                        }
                      >
                        {ROLES.map((r) => (
                          <option key={r} value={r}>
                            {r}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <button
                        className="btn btn-secondary"
                        disabled={imported.has(entry.dn)}
                        onClick={() => importEntry(entry)}
                      >
                        {imported.has(entry.dn) ? "Imported ✓" : "Import"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {mappings.length > 0 && (
        <section className="card panel" style={{ marginTop: 18 }}>
          <h2 style={{ marginTop: 0, fontSize: 18 }}>Group role mappings</h2>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Group</th>
                  <th>Distinguished name</th>
                  <th>Role</th>
                </tr>
              </thead>
              <tbody>
                {mappings.map((m) => (
                  <tr key={m.id}>
                    <td>{m.cn}</td>
                    <td className="mono small">{m.dn}</td>
                    <td className="mono small">{m.role_id.slice(0, 8)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>
  );
}
