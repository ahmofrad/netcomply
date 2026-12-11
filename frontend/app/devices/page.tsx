"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import BulkConnectivityTest from "@/components/BulkConnectivityTest";
import EmptyState from "@/components/EmptyState";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import PageHeader from "@/components/PageHeader";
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

  const applyConnectivityResult = useCallback(
    (deviceId: string, outcome: "REACHABLE" | "UNREACHABLE" | "AUTH_FAILED") => {
      setDevices((current) => current?.map((device) =>
        device.id === deviceId
          ? { ...device, connectivity_status: outcome, last_seen_at: outcome === "REACHABLE" ? new Date().toISOString() : device.last_seen_at }
          : device,
      ) ?? current);
    },
    [],
  );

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
      <PageHeader
        title="Devices"
        subtitle="Manage your network inventory."
        actions={
          <div className="device-page-actions">
            <BulkConnectivityTest onTaskFinished={applyConnectivityResult} />
            <Link href="/devices/new" className="btn btn-primary">
              + Add Device
            </Link>
          </div>
        }
      />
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

        {error && <ErrorAlert lead="Could not load devices." message={error} />}

        {devices === null && !error && <LoadingSkeleton />}

        {devices !== null && devices.length === 0 && (
          <EmptyState title="No devices found" hint="Add your first Cisco switch to start running tasks." />
        )}

        {devices !== null && devices.length > 0 && (
          <div className="table-wrap mt-4">
            <table className="table">
              <caption className="sr-only">Network device inventory and connectivity status</caption>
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
                    <td>{d.site?.name ?? "—"}</td>
                    <td>{d.role ?? "—"}</td>
                    <td>
                      <span className={statusClass(d.connectivity_status)}>
                        {d.connectivity_status}
                      </span>
                    </td>
                    <td>
                      <button
                        className="btn btn-secondary"
                        disabled={testingId === d.id || !d.enabled || !d.credential_profile_id}
                        title={
                          !d.enabled
                            ? "Disabled devices cannot be tested"
                            : !d.credential_profile_id
                              ? "Assign a credential profile before testing"
                              : "Queue a read-only connectivity test"
                        }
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
