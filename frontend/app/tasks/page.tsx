"use client";

import Link from "next/link";
import { Suspense, useCallback, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import DensityToggle from "@/components/DensityToggle";
import EmptyState from "@/components/EmptyState";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import PageHeader from "@/components/PageHeader";
import StatusBadge from "@/components/StatusBadge";
import { useTableDensity } from "@/hooks/useTablePreferences";
import { usePolling } from "@/hooks/usePolling";
import { api, type Task } from "@/lib/api";
import { RUNNING_STATUSES } from "@/lib/status";

function TasksPageInner() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const { density, setDensity } = useTableDensity();
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState(searchParams.get("search") ?? "");

  const load = useCallback(async (): Promise<boolean> => {
    try {
      const res = await api.listTasks({ limit: "200" });
      setTasks(res.items);
      setError(null);
      return !res.items.some((t) => RUNNING_STATUSES.includes(t.status));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load tasks");
      return false;
    }
  }, []);

  usePolling("tasks", load, 15000);

  function onSearchChange(value: string) {
    setSearch(value);
    const next = new URLSearchParams(searchParams.toString());
    if (value) next.set("search", value);
    else next.delete("search");
    router.replace(`${pathname}?${next.toString()}`, { scroll: false });
  }

  const needle = search.trim().toLowerCase();
  const visible =
    tasks === null
      ? null
      : needle
        ? tasks.filter(
            (t) =>
              t.id.toLowerCase().includes(needle) ||
              t.task_type.toLowerCase().includes(needle) ||
              t.status.toLowerCase().includes(needle)
          )
        : tasks;

  return (
    <>
      <PageHeader title="Tasks" subtitle="Every request becomes an auditable task." />
      <section className="card panel">
        <div className="flex items-center" style={{ justifyContent: "space-between" }}>
          <label className="field" style={{ margin: 0, minWidth: 260 }}>
            <span className="sr-only">Search tasks</span>
            <input
              className="input"
              placeholder="Search by task ID, type, or status…"
              aria-label="Search tasks"
              value={search}
              onChange={(e) => onSearchChange(e.target.value)}
            />
          </label>
          <DensityToggle density={density} onChange={setDensity} />
        </div>

        {error && <ErrorAlert message={error} onRetry={() => void load()} />}
        {tasks === null && !error && <LoadingSkeleton />}
        {visible !== null && visible.length === 0 && (
          <EmptyState
            title={needle ? "No matching tasks" : "No tasks yet"}
            hint={
              needle
                ? "Try a different search term."
                : "Ask something in Chat to create your first task."
            }
          >
            {!needle && (
              <Link href="/chat" className="btn btn-primary">
                Open Chat
              </Link>
            )}
          </EmptyState>
        )}
        {visible !== null && visible.length > 0 && (
          <>
            <p className="small muted mt-4" aria-live="polite">
              Showing {visible.length} of {tasks?.length ?? 0} tasks
            </p>
            <div className="table-wrap mt-2">
              <table className={`table ${density === "compact" ? "table-compact" : ""}`}>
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
                  {visible.map((t) => (
                    <tr key={t.id} className="rowlink">
                      <td>
                        <Link className="link" href={`/tasks/${t.id}`}>
                          {t.id.slice(0, 8)}
                        </Link>
                      </td>
                      <td>{t.task_type}</td>
                      <td>
                        <StatusBadge status={t.status} />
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
          </>
        )}
      </section>
    </>
  );
}

export default function TasksPage() {
  return (
    <Suspense fallback={<LoadingSkeleton />}>
      <TasksPageInner />
    </Suspense>
  );
}
