"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/lib/api";

type DeviceKind = "switch" | "firewall" | "server" | "storage" | "router" | "camera" | "nvr";

/** Starts a NetBox import preview for switches, firewalls, servers, storage, routers, cameras, or NVRs. */
export default function NetboxImportButton() {
  const router = useRouter();
  const [kind, setKind] = useState<DeviceKind>("switch");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function startPreview() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const task = await api.previewNetboxImport(kind);
      router.push(`/tasks/${task.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start the NetBox import preview.");
      setBusy(false);
    }
  }

  return (
    <div className="netbox-import-start">
      <label className="sr-only" htmlFor="netbox-import-kind">
        NetBox import device type
      </label>
      <select
        id="netbox-import-kind"
        className="select"
        value={kind}
        onChange={(e) => setKind(e.target.value as DeviceKind)}
        disabled={busy}
      >
        <option value="switch">Switches</option>
        <option value="firewall">Firewalls</option>
        <option value="server">Servers</option>
        <option value="storage">Storage</option>
        <option value="router">Routers</option>
        <option value="camera">Cameras</option>
        <option value="nvr">NVRs (recorders)</option>
      </select>
      <button className="btn btn-secondary" type="button" onClick={startPreview} disabled={busy}>
        {busy ? "Starting preview…" : "Import from NetBox"}
      </button>
      {error && (
        <span className="errorbox" role="alert">
          {error}
        </span>
      )}
    </div>
  );
}
