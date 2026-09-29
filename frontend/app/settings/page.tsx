"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type CollectionStatus } from "@/lib/api";

interface Me {
  id: string | null;
  username: string;
  permissions: string[];
}

export default function SettingsPage() {
  const [me, setMe] = useState<Me | null>(null);
  const [collection, setCollection] = useState<CollectionStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [caps, setCaps] = useState<{ name: string; access: string; risk: string }[]>([]);

  useEffect(() => {
    api.me().then(setMe).catch((e) => setError(e.message));
    api.collectionStatus().then(setCollection).catch(() => setCollection(null));
    api
      .listCapabilities()
      .then((res) => setCaps(res.items))
      .catch(() => setCaps([]));
  }, []);

  const isAdmin = me?.permissions.includes("user.manage") ?? false;

  return (
    <>
      <div className="topbar">
        <div className="title">
          <h1>Settings</h1>
          <p>System status and administration.</p>
        </div>
      </div>

      {error && (
        <div className="errorbox" role="alert">
          {error}
        </div>
      )}

      <div className="grid" style={{ gridTemplateColumns: "1fr 1fr" }}>
        <section className="card panel">
          <h2 style={{ marginTop: 0, fontSize: 18 }}>Account</h2>
          {me ? (
            <dl className="kv">
              <dt>Signed in as</dt>
              <dd className="mono">{me.username}</dd>
              <dt>Permissions</dt>
              <dd>{me.permissions.length} granted</dd>
            </dl>
          ) : (
            <div className="loading-state" aria-busy="true">
              <div className="skeleton" style={{ height: 14, width: "60%" }} />
            </div>
          )}
        </section>

        <section className="card panel">
          <h2 style={{ marginTop: 0, fontSize: 18 }}>State collection</h2>
          {collection?.status === "ok" && collection.last_run ? (
            <dl className="kv">
              <dt>Last sweep</dt>
              <dd>{collection.last_run.finished_at?.slice(0, 19).replace("T", " ") ?? "—"}</dd>
              <dt>Devices</dt>
              <dd>
                {collection.last_run.devices_succeeded} ok / {collection.last_run.devices_failed} failed
              </dd>
            </dl>
          ) : (
            <p className="small muted">No collection sweep has run yet.</p>
          )}
        </section>
      </div>

      <section className="card panel" style={{ marginTop: 18 }}>
        <h2 style={{ marginTop: 0, fontSize: 18 }}>Capabilities</h2>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Capability</th>
                <th>Access</th>
                <th>Risk</th>
              </tr>
            </thead>
            <tbody>
              {caps.map((c) => (
                <tr key={c.name}>
                  <td className="mono">{c.name}</td>
                  <td>{c.access}</td>
                  <td>{c.risk}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {isAdmin && (
        <section className="card panel" style={{ marginTop: 18 }}>
          <h2 style={{ marginTop: 0, fontSize: 18 }}>Administration</h2>
          <p className="small muted">Manage Netcomply accounts, roles, and device credentials.</p>
          <div style={{ display: "flex", gap: 10 }}>
            <Link className="btn btn-primary" href="/users">
              Manage users
            </Link>
            <Link className="btn btn-secondary" href="/credentials">
              Credential profiles
            </Link>
            <Link className="btn btn-secondary" href="/settings/identity">
              Identity (LDAP)
            </Link>
          </div>
        </section>
      )}
    </>
  );
}
