"use client";

import Link from "next/link";
import { useState } from "react";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import PageHeader from "@/components/PageHeader";
import StatusBadge from "@/components/StatusBadge";
import { api, type Device, type Task } from "@/lib/api";
import { RUNNING_STATUSES } from "@/lib/status";
import { statusBadge } from "@/lib/status";
import { usePolling } from "@/hooks/usePolling";

interface DashboardData {
  approvals: Task[];
  running: Task[];
  failed: Task[];
  unreachable: Device[];
  totalDevices: number;
}

export default function Home() {
  const [data, setData] = useState<DashboardData | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load(): Promise<boolean> {
    try {
      const [approvals, runningLists, failed, devices] = await Promise.all([
        api.listTasks({ status: "AWAITING_APPROVAL", limit: "5" }),
        Promise.all(RUNNING_STATUSES.map((s) => api.listTasks({ status: s, limit: "5" }))),
        api.listTasks({ status: "FAILED", limit: "5" }),
        api.listDevices({ limit: "200" }),
      ]);
      const running = runningLists.flatMap((r) => r.items);
      const unreachable = devices.items.filter(
        (d) => d.connectivity_status === "UNREACHABLE" || d.connectivity_status === "AUTH_FAILED"
      );
      setData({
        approvals: approvals.items,
        running,
        failed: failed.items,
        unreachable,
        totalDevices: devices.page.total,
      });
      setError(null);
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load the dashboard");
      return false;
    }
  }

  usePolling("dashboard", load, 30000);

  return (
    <>
      <PageHeader
        title="Overview"
        subtitle="What needs your attention right now."
        actions={
          <Link href="/chat" className="btn btn-primary">
            Open Chat
          </Link>
        }
      />
      {error && <ErrorAlert lead="Could not load the overview." message={error} onRetry={() => void load()} />}
      {data === null && !error && <LoadingSkeleton />}

      {data && (
        <div className="grid grid-3 dashboard-grid">
          <section className="card panel" aria-labelledby="dash-approvals">
            <h2 id="dash-approvals" className="card-title">
              Waiting for approval{" "}
              <span className="tagchip">{data.approvals.length}</span>
            </h2>
            {data.approvals.length === 0 ? (
              <p className="small muted">Nothing waits for a decision.</p>
            ) : (
              <ul className="dashboard-list">
                {data.approvals.map((t) => (
                  <li key={t.id}>
                    <Link className="link" href={`/approvals/${t.id}`}>
                      Task {t.id.slice(0, 8)} · {t.task_type}
                    </Link>{" "}
                    <span className={statusBadge(t.status)}>{t.status}</span>
                  </li>
                ))}
              </ul>
            )}
            <Link href="/approvals" className="link small">
              Open Approvals →
            </Link>
          </section>

          <section className="card panel" aria-labelledby="dash-running">
            <h2 id="dash-running" className="card-title">
              Running now <span className="tagchip">{data.running.length}</span>
            </h2>
            {data.running.length === 0 ? (
              <p className="small muted">No task runs at this moment.</p>
            ) : (
              <ul className="dashboard-list">
                {data.running.map((t) => (
                  <li key={t.id}>
                    <Link className="link" href={`/tasks/${t.id}`}>
                      Task {t.id.slice(0, 8)} · {t.task_type}
                    </Link>{" "}
                    <StatusBadge status={t.status} />
                  </li>
                ))}
              </ul>
            )}
            <Link href="/tasks" className="link small">
              Open Tasks →
            </Link>
          </section>

          <section className="card panel" aria-labelledby="dash-failed">
            <h2 id="dash-failed" className="card-title">
              Recently failed <span className="tagchip">{data.failed.length}</span>
            </h2>
            {data.failed.length === 0 ? (
              <p className="small muted">No failed tasks in the recent list.</p>
            ) : (
              <ul className="dashboard-list">
                {data.failed.map((t) => (
                  <li key={t.id}>
                    <Link className="link" href={`/tasks/${t.id}`}>
                      Task {t.id.slice(0, 8)} · {t.task_type}
                    </Link>{" "}
                    <StatusBadge status={t.status} />
                  </li>
                ))}
              </ul>
            )}
            <Link href="/tasks" className="link small">
              Open Tasks →
            </Link>
          </section>

          <section className="card panel" aria-labelledby="dash-devices">
            <h2 id="dash-devices" className="card-title">
              Devices not reachable{" "}
              <span className="tagchip">{data.unreachable.length}</span>
              <span className="small muted"> of {data.totalDevices}</span>
            </h2>
            {data.unreachable.length === 0 ? (
              <p className="small muted">Every tested device answered.</p>
            ) : (
              <ul className="dashboard-list">
                {data.unreachable.map((d) => (
                  <li key={d.id}>
                    <Link className="link" href={`/devices/${d.id}`}>
                      {d.hostname}
                    </Link>{" "}
                    <StatusBadge status={d.connectivity_status} />
                    <span className="small muted"> · {d.management_ip}</span>
                  </li>
                ))}
              </ul>
            )}
            <Link href="/devices" className="link small">
              Open Devices →
            </Link>
          </section>
        </div>
      )}
    </>
  );
}
