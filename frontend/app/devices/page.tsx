"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, type Device } from "@/lib/api";

function statusClass(status: Device["connectivity_status"]): string {
  switch (status) {
    case "REACHABLE":
      return "status green";
    case "UNREACHABLE":
    case "AUTH_FAILED":
      return "status red";
    default:
      return "status grey";
  }
}

export default function DevicesPage() {
  const [devices, setDevices] = useState<Device[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [testingId, setTestingId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await api.listDevices(search ? { search } : undefined);
      setDevices(res.items);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load devices");
    }
  }, [search]);

  useEffect(() => {
    const t = setTimeout(load, 250);
    return () => clearTimeout(t);
  }, [load]);

  async function testDevice(id: string) {
    setTestingId(id);
    try {
      await api.testDevice(id);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Connectivity test failed to start");
    } finally {
      setTestingId(null);
    }
  }

  return (
    <>
      <div className="topbar">
        <div className="title">
          <h1>Devices</h1>
          <p>Manage your network inventory.</p>
        </div>
        <Link href="/devices/new" className="btn btn-primary">
          + Add Device
        </Link>
      </div>
      <section className="card panel">
        <div className="toolbar">
          <input
            className="input"
            placeholder="Search devices..."
            aria-label="Search devices"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        {error && (
          <div className="errorbox" role="alert">
            <b>Could not load devices.</b> {error}
          </div>
        )}

        {devices === null && !error && (
          <div className="loading-state" aria-busy="true">
            <div className="skeleton" style={{ height: 18, width: "40%", margin: "0 auto 10px" }} />
            <div className="skeleton" style={{ height: 14, width: "65%", margin: "0 auto" }} />
          </div>
        )}

        {devices !== null && devices.length === 0 && (
          <div className="empty">
            <h3>No devices found</h3>
            <p>Add your first Cisco switch to start running tasks.</p>
          </div>
        )}

        {devices !== null && devices.length > 0 && (
          <div className="table-wrap" style={{ marginTop: 16 }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Hostname</th>
                  <th>IP Address</th>
                  <th>Vendor</th>
                  <th>Type</th>
                  <th>Site</th>
                  <th>Role</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {devices.map((d) => (
                  <tr key={d.id}>
                    <td>
                      <Link className="link" href={`/devices/${d.id}`}>
                        {d.hostname}
                      </Link>
                      {d.protected && <span className="tagchip">protected</span>}
                    </td>
                    <td className="mono">{d.management_ip}</td>
                    <td>{d.vendor}</td>
                    <td>{d.device_type}</td>
                    <td>{d.site ?? "—"}</td>
                    <td>{d.role ?? "—"}</td>
                    <td>
                      <span className={statusClass(d.connectivity_status)}>
                        {d.connectivity_status}
                      </span>
                    </td>
                    <td>
                      <button
                        className="btn btn-secondary"
                        disabled={testingId === d.id || !d.enabled}
                        onClick={() => testDevice(d.id)}
                      >
                        {testingId === d.id ? "Testing…" : "Test"}
                      </button>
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
