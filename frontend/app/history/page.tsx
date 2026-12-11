"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import EmptyState from "@/components/EmptyState";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import PageHeader from "@/components/PageHeader";
import { api, type AuditEvent } from "@/lib/api";

export default function HistoryPage() {
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [eventType, setEventType] = useState("");

  useEffect(() => {
    api
      .listAuditEvents(eventType ? { event_type: eventType } : undefined)
      .then((res) => setEvents(res.items))
      .catch((e) => setError(e instanceof Error ? e.message : "Failed to load history"));
  }, [eventType]);

  return (
    <>
      <PageHeader title="History" subtitle="Append-only audit trail of all activity in Netcomply." />
      <section className="card panel">
        <div className="toolbar grid-2">
          <select
            className="select"
            aria-label="Event type filter"
            value={eventType}
            onChange={(e) => setEventType(e.target.value)}
          >
            <option value="">All Events</option>
            <option value="task.created">task.created</option>
            <option value="task.plan_created">task.plan_created</option>
            <option value="task.approved">task.approved</option>
            <option value="task.rejected">task.rejected</option>
            <option value="execution.started">execution.started</option>
            <option value="execution.completed">execution.completed</option>
            <option value="change.verified">change.verified</option>
            <option value="change.failed">change.failed</option>
            <option value="device.added">device.added</option>
            <option value="device.connection_tested">device.connection_tested</option>
            <option value="device.host_key_enrolled">device.host_key_enrolled</option>
          </select>
        </div>

        {error && <ErrorAlert message={error} onRetry={() => { setEvents(null); }} />}
        {events === null && !error && <LoadingSkeleton />}
        {events !== null && events.length === 0 && (
          <EmptyState title="No events yet" hint="Actions across Netcomply will appear here." />
        )}
        {events !== null && events.length > 0 && (
          <div className="table-wrap mt-4">
            <table className="table">
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Event</th>
                  <th>Task</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                {events.map((e) => (
                  <tr key={e.id}>
                    <td className="small muted">{e.created_at.slice(0, 19).replace("T", " ")}</td>
                    <td className="mono">{e.event_type}</td>
                    <td>
                      {e.task_id ? (
                        <Link className="link" href={`/tasks/${e.task_id}`}>
                          {e.task_id.slice(0, 8)}
                        </Link>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="small">{JSON.stringify(e.metadata).slice(0, 120)}</td>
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
