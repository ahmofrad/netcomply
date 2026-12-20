"use client";

/**
 * Sites & Roles management (v0.10).
 *
 * Sites are first-class objects: create, rename, edit description, delete
 * (devices are unassigned, never deleted). Roles are a fixed vocabulary —
 * the panel is read-only reference showing what each role means and which
 * devices currently carry it.
 */

import { useCallback, useEffect, useState } from "react";
import { useSettingsIdentity } from "@/components/SettingsAccess";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import { api, type Device, type Site } from "@/lib/api";

const ROLE_META: { value: string; label: string; hint: string }[] = [
  { value: "core", label: "Core", hint: "Backbone; escalates risk to HIGH on interface writes" },
  { value: "distribution", label: "Distribution", hint: "Aggregation layer" },
  { value: "access", label: "Access", hint: "User/endpoint switches (default)" },
  { value: "edge", label: "Edge", hint: "WAN edge or DMZ" },
  { value: "firewall", label: "Firewall", hint: "FortiGate family" },
  {
    value: "wireless_controller",
    label: "Wireless Controller",
    hint: "WLC / wireless management",
  },
  { value: "load_balancer", label: "Load Balancer", hint: "Traffic distribution" },
  { value: "storage", label: "Storage", hint: "Storage arrays (for example HPE MSA)" },
  { value: "server", label: "Server", hint: "Servers with a management controller" },
  { value: "out_of_band", label: "Out-of-Band", hint: "OOB management devices" },
];

interface RoleUsage {
  [role: string]: number;
}

export default function SitesSettingsPage() {
  const identity = useSettingsIdentity();
  const canRead = identity?.permissions.includes("device.read") ?? false;
  const canCreate = identity?.permissions.includes("device.create") ?? false;
  const canUpdate = identity?.permissions.includes("device.update") ?? false;
  const [sites, setSites] = useState<Site[] | null>(null);
  const [devices, setDevices] = useState<Device[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // create form
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");
  // editing state
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [editDesc, setEditDesc] = useState("");
  // delete confirmation
  const [confirmId, setConfirmId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [s, d] = await Promise.all([api.listSites(), api.listDevices()]);
      setSites(s);
      setDevices(d.items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load sites");
    }
  }, []);

  useEffect(() => {
    if (canRead) void load();
  }, [canRead, load]);

  const roleUsage: RoleUsage = {};
  for (const d of devices) {
    if (d.role) roleUsage[d.role] = (roleUsage[d.role] ?? 0) + 1;
  }

  async function createSite() {
    if (!canCreate || !newName.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await api.createSite(newName.trim(), newDesc.trim() || undefined);
      setNewName("");
      setNewDesc("");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function saveEdit(id: string) {
    if (!canUpdate) return;
    setBusy(true);
    setError(null);
    try {
      await api.updateSite(id, editName.trim(), editDesc.trim() || undefined);
      setEditingId(null);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Update failed");
    } finally {
      setBusy(false);
    }
  }

  async function deleteSite(id: string) {
    if (!canUpdate) return;
    setBusy(true);
    setError(null);
    try {
      await api.deleteSite(id);
      setConfirmId(null);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Delete failed");
    } finally {
      setBusy(false);
    }
  }

  if (identity === null || (sites === null && !error)) return <LoadingSkeleton />;
  if (!canRead) return <ErrorAlert message="You need device.read to view sites and roles." />;

  return (
    <>
      {error && <ErrorAlert message={error} />}

      <div className="section-title">
        <h2>Sites</h2>
      </div>

      {canCreate && <div className="card panel">
        <div className="form-row">
          <label className="field">
            New site name
            <input
              className="input"
              placeholder="e.g. HQ"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && createSite()}
              aria-label="New site name"
            />
          </label>
          <label className="field">
            Description (optional)
            <input
              className="input"
              placeholder="e.g. Headquarters campus"
              value={newDesc}
              onChange={(e) => setNewDesc(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && createSite()}
              aria-label="New site description"
            />
          </label>
        </div>
        <button className="btn btn-primary" onClick={createSite} disabled={busy || !newName.trim()}>
          Add site
        </button>
      </div>}

      {sites !== null && sites.length === 0 && (
        <p className="small muted mt-4">No sites yet. Devices created before v0.10 had none.</p>
      )}

      {sites !== null && sites.length > 0 && (
        <div className="table-wrap mt-4">
          <table className="table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Description</th>
                <th>Devices</th>
                {canUpdate && <th style={{ width: 220 }} aria-label="Actions"></th>}
              </tr>
            </thead>
            <tbody>
              {sites.map((s) =>
                editingId === s.id ? (
                  <tr key={s.id}>
                    <td>
                      <input
                        className="input input-compact"
                        value={editName}
                        onChange={(e) => setEditName(e.target.value)}
                        aria-label="Site name"
                      />
                    </td>
                    <td>
                      <input
                        className="input input-compact"
                        value={editDesc}
                        onChange={(e) => setEditDesc(e.target.value)}
                        aria-label="Site description"
                      />
                    </td>
                    <td>{s.device_count}</td>
                    {canUpdate && <td>
                      <div className="flex">
                        <button
                          className="btn btn-primary btn-compact"
                          disabled={busy || !editName.trim()}
                          onClick={() => saveEdit(s.id)}
                        >
                          Save
                        </button>
                        <button className="btn btn-secondary" onClick={() => setEditingId(null)}>
                          Cancel
                        </button>
                      </div>
                    </td>}
                  </tr>
                ) : (
                  <tr key={s.id}>
                    <td>
                      <b>{s.name}</b>
                    </td>
                    <td className="muted small">{s.description ?? "—"}</td>
                    <td>{s.device_count}</td>
                    {canUpdate && <td>
                      {confirmId === s.id ? (
                        <div className="flex">
                          <button
                            className="btn btn-danger"
                            disabled={busy}
                            onClick={() => deleteSite(s.id)}
                          >
                            Confirm delete
                          </button>
                          <button className="btn btn-secondary" onClick={() => setConfirmId(null)}>
                            Keep
                          </button>
                        </div>
                      ) : (
                        <div className="flex">
                          <button
                            className="btn btn-secondary"
                            onClick={() => {
                              setEditingId(s.id);
                              setEditName(s.name);
                              setEditDesc(s.description ?? "");
                            }}
                          >
                            Edit
                          </button>
                          <button className="btn btn-danger" onClick={() => setConfirmId(s.id)}>
                            Delete
                          </button>
                        </div>
                      )}
                    </td>}
                  </tr>
                )
              )}
            </tbody>
          </table>
        </div>
      )}

      <div className="section-title">
        <h2>Roles</h2>
      </div>

      <div className="infobox">
        Roles are a fixed vocabulary — they cannot be created or deleted. Assign a role when
        adding or editing a device. <b>Core</b> devices escalate write-task risk to HIGH.
      </div>

      <div className="table-wrap mt-4">
        <table className="table">
          <thead>
            <tr>
              <th>Role</th>
              <th>Meaning</th>
              <th>Devices using it</th>
            </tr>
          </thead>
          <tbody>
            {ROLE_META.map((r) => (
              <tr key={r.value}>
                <td>
                  <b>{r.label}</b> <span className="code-inline small">{r.value}</span>
                </td>
                <td className="muted small">{r.hint}</td>
                <td>{roleUsage[r.value] ?? 0}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="small muted mt-4">
        Tip: when adding or editing a device you can create a new site inline via the
        “create this site if missing” checkbox.
      </p>
    </>
  );
}
