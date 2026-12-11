"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type Device, type HostKey, type Task } from "@/lib/api";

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

export default function DeviceDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const [id, setId] = useState<string | null>(null);
  const [device, setDevice] = useState<Device | null>(null);
  const [hostKeys, setHostKeys] = useState<HostKey[]>([]);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [testing, setTesting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);

  useEffect(() => {
    params.then((p) => setId(p.id));
  }, [params]);

  useEffect(() => {
    if (!id) return;
    Promise.all([
      api.getDevice(id),
      api.listHostKeys(id).catch(() => [] as HostKey[]),
      api.listTasks({ device_id: id, limit: "5" }).catch(() => ({ items: [] as Task[] })),
    ])
      .then(([d, keys, t]) => {
        setDevice(d);
        setHostKeys(keys);
        setTasks(t.items ?? []);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Failed to load device"));
  }, [id]);

  async function test() {
    if (!id || testing) return;
    setTesting(true);
    try {
      await api.testDevice(id);
      setDevice(await api.getDevice(id));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Test failed");
    } finally {
      setTesting(false);
    }
  }

  async function remove() {
    if (!id || deleting) return;
    setDeleting(true);
    setError(null);
    try {
      await api.deleteDevice(id);
      window.location.href = "/devices";
    } catch (e) {
      setError(e instanceof Error ? e.message : "Delete failed");
      setConfirmingDelete(false);
    } finally {
      setDeleting(false);
    }
  }

  return (
    <>
      <Link href="/devices" className="small muted">
        &larr; Back to Devices
      </Link>
      {error && (
        <div className="errorbox mt-4" role="alert">
          {error}
        </div>
      )}
      {device && (
        <>
          <div className="topbar mt-4">
            <div className="title">
              <h1>
                {device.hostname}{" "}
                <span className={statusClass(device.connectivity_status)}>
                  {device.connectivity_status}
                </span>
                {device.protected && <span className="status violet">Protected</span>}
              </h1>
              <p>
                {device.vendor} {device.platform} &middot; {device.site?.name ?? "—"} &middot;{" "}
                {device.role ?? "—"}
              </p>
            </div>
            <div className="flex">
              <button className="btn btn-secondary" onClick={test} disabled={testing || !device.enabled}>
                {testing ? "Testing…" : "Test connectivity"}
              </button>
              <Link className="btn btn-primary" href={`/devices/${device.id}/edit`}>
                Edit
              </Link>
            </div>
          </div>

          <div className="grid grid-4">
            <div className="card metric">
              <div className="value">{device.model ?? "—"}</div>
              <div className="label">Model</div>
            </div>
            <div className="card metric">
              <div className="value">{device.os_version ?? "—"}</div>
              <div className="label">Software</div>
            </div>
            <div className="card metric">
              <div className="value">{device.serial_number ?? "—"}</div>
              <div className="label">Serial</div>
            </div>
            <div className="card metric">
              <div className="value">{device.transport.port}</div>
              <div className="label">SSH Port</div>
            </div>
          </div>

          <div className="grid grid-2 mt-6">
            <section className="card panel">
              <h2 className="card-title">Inventory</h2>
              <dl className="kv">
                <dt>Management IP</dt>
                <dd className="mono">{device.management_ip}</dd>
                <dt>Tags</dt>
                <dd>
                  {device.tags.length
                    ? device.tags.map((t) => (
                        <span key={t} className="tagchip">
                          {t}
                        </span>
                      ))
                    : "—"}
                </dd>
                <dt>Enabled</dt>
                <dd>{device.enabled ? "Yes" : "No"}</dd>
                {device.protected && (
                  <>
                    <dt>Protection reason</dt>
                    <dd>{device.protected_reason ?? "—"}</dd>
                  </>
                )}
                <dt>Last facts refresh</dt>
                <dd>{device.last_seen_at?.slice(0, 19).replace("T", " ") ?? "Never"}</dd>
              </dl>
            </section>
            <section className="card panel">
              <h2 className="card-title">SSH Host Keys</h2>
              {hostKeys.length === 0 && (
                <p className="small muted">
                  No fingerprint enrolled yet. The first successful connection records it (TOFU).
                </p>
              )}
              {hostKeys.map((k) => (
                <dl className="kv" key={k.id}>
                  <dt>Key type</dt>
                  <dd className="mono">{k.key_type}</dd>
                  <dt>Fingerprint</dt>
                  <dd className="mono">{k.fingerprint}</dd>
                  <dt>Enrolled</dt>
                  <dd>{k.first_seen_at?.slice(0, 19).replace("T", " ")}</dd>
                </dl>
              ))}
              <div className="infobox mt-2">
                Connections verify against this fingerprint. If the device presents a different
                key, Netcomply stops and raises <span className="mono">HOST_KEY_MISMATCH</span>.
              </div>
              {hostKeys.length > 0 && (
                <button
                  className="btn btn-danger mt-3"
                  
                  onClick={async () => {
                    if (!id) return;
                    if (
                      !window.confirm(
                        "Reset the enrolled host key? The next connection re-enrolls whatever key the device presents (TOFU)."
                      )
                    ) {
                      return;
                    }
                    setError(null);
                    try {
                      await api.resetHostKeys(id);
                      setHostKeys(await api.listHostKeys(id));
                    } catch (e) {
                      setError(e instanceof Error ? e.message : "Host key reset failed");
                    }
                  }}
                >
                  Reset host key (re-enroll)
                </button>
              )}
            </section>
          </div>

          <section className="card panel mt-6">
            <div className="section-title mt-0">
              <h2>Danger zone</h2>
            </div>
            {device.enabled && (
              <p className="small muted">
                Disable this device to stop Netcomply from targeting it (chat, plans, tasks),
                while keeping its inventory record and history.
              </p>
            )}
            {!device.enabled && (
              <p className="small muted">
                This device is disabled and no longer targetable. It can only be
                <b> deleted</b> if no task or change plan has ever named it — history is never
                erased (you would see <span className="mono">DEVICE_HAS_HISTORY</span>).
              </p>
            )}
            {!confirmingDelete ? (
              <button
                className="btn btn-danger"
                disabled={deleting || device.enabled}
                title={
                  device.enabled
                    ? "Disable the device first — deletion is for history-free devices only."
                    : undefined
                }
                onClick={() => setConfirmingDelete(true)}
              >
                Delete device…
              </button>
            ) : (
              <div className="flex">
                <button className="btn btn-danger" disabled={deleting} onClick={remove}>
                  {deleting ? "Deleting…" : "Confirm delete"}
                </button>
                <button
                  className="btn btn-secondary"
                  onClick={() => setConfirmingDelete(false)}
                  disabled={deleting}
                >
                  Keep device
                </button>
              </div>
            )}
          </section>

          <section className="card panel mt-6">
            <div className="section-title mt-0">
              <h2>Recent Tasks</h2>
            </div>
            {tasks.length === 0 ? (
              <p className="small muted">No tasks for this device yet.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Task</th>
                      <th>Type</th>
                      <th>Status</th>
                      <th>Created</th>
                    </tr>
                  </thead>
                  <tbody>
                    {tasks.map((t) => (
                      <tr key={t.id}>
                        <td>
                          <Link className="link" href={`/tasks/${t.id}`}>
                            {t.id.slice(0, 8)}
                          </Link>
                        </td>
                        <td>{t.task_type}</td>
                        <td>{t.status}</td>
                        <td className="small muted">
                          {t.created_at?.slice(0, 19).replace("T", " ")}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </>
  );
}
