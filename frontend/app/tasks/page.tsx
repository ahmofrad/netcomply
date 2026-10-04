"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import EmptyState from "@/components/EmptyState";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import PageHeader from "@/components/PageHeader";
import { api, type Task } from "@/lib/api";

function statusBadge(status: string): string {
  const map: Record<string, string> = {
    SUCCESS: "status green",
    PARTIAL: "status amber",
    FAILED: "status red",
    EXECUTING: "status blue",
    READY: "status blue",
    AWAITING_APPROVAL: "status amber",
    UNSUPPORTED: "status red",
    CANCELLED: "status grey",
  };
  return map[status] ?? "status grey";
}

export default function TasksPage() {
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .listTasks()
      .then((res) => setTasks(res.items))
      .catch((e) => setError(e instanceof Error ? e.message : "Failed to load tasks"));
  }, []);

  return (
    <>
      <PageHeader title="Tasks" subtitle="Every request becomes an auditable task." />
      <section className="card panel">
        {error && <ErrorAlert message={error} />}
        {tasks === null && !error && <LoadingSkeleton />}
        {tasks !== null && tasks.length === 0 && (
          <EmptyState title="No tasks yet" hint="Ask something in Chat to create your first task.">
            <Link href="/chat" className="btn btn-primary">
              Open Chat
            </Link>
          </EmptyState>
        )}
        {tasks !== null && tasks.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Task</th>
                  <th>Type</th>
                  <th>Status</th>
                  <th>Created</th>
                  <th>Completed</th>
                </tr>
              </thead>
              <tbody>
                {tasks.map((t) => (
                  <tr key={t.id} className="rowlink">
                    <td>
                      <Link className="link" href={`/tasks/${t.id}`}>
                        {t.id.slice(0, 8)}
                      </Link>
                    </td>
                    <td>{t.task_type}</td>
                    <td>
                      <span className={statusBadge(t.status)}>{t.status}</span>
                    </td>
                    <td className="small muted">{t.created_at?.slice(0, 19).replace("T", " ")}</td>
                    <td className="small muted">
                      {t.completed_at?.slice(0, 19).replace("T", " ") ?? "—"}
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
