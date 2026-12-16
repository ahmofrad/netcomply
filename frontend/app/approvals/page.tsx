"use client";

import Link from "next/link";
import { useCallback, useState } from "react";
import EmptyState from "@/components/EmptyState";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import PageHeader from "@/components/PageHeader";
import StatusBadge from "@/components/StatusBadge";
import { usePolling } from "@/hooks/usePolling";
import { api, type ApprovalRecord, type Task } from "@/lib/api";
import { statusBadge, statusLabel } from "@/lib/status";

export default function ApprovalsPage() {
  const [pending, setPending] = useState<Task[] | null>(null);
  const [history, setHistory] = useState<ApprovalRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [expires, setExpires] = useState<Record<string, string>>({});
  const [tab, setTab] = useState<"pending" | "history">("pending");

  function remainingLabel(iso: string | undefined) {
    if (!iso) return "\u2014";
    const ms = new Date(iso).getTime() - Date.now();
    if (ms <= 0) return "Expired";
    const minutes = Math.round(ms / 60000);
    return minutes < 1 ? "Under a minute" : `${minutes} min`;
  }

  function expiringSoon(iso: string | undefined): boolean {
    if (!iso) return false;
    const ms = new Date(iso).getTime() - Date.now();
    return ms > 0 && ms <= 5 * 60 * 1000;
  }

  const load = useCallback(async (): Promise<boolean> => {
    try {
      const [t, a] = await Promise.all([
        api.listTasks({ status: "AWAITING_APPROVAL", limit: "200" }),
        api.listApprovals(),
      ]);
      setPending(t.items);
      setHistory(a.items);
      // Plans carry the expiry; fetch them so a late approval is visible.
      const plans = await Promise.allSettled(t.items.map((task) => api.getTaskPlan(task.id)));
      const byTask: Record<string, string> = {};
      plans.forEach((plan, index) => {
        if (plan.status === "fulfilled") byTask[t.items[index].id] = plan.value.expires_at;
      });
      setExpires(byTask);
      setError(null);
      return t.items.length === 0;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load approvals");
      return false;
    }
  }, []);

  usePolling("approvals", load, 15000);

  return (
    <>
      <PageHeader
        title="Approvals"
        subtitle="Write changes require explicit approval bound to an exact plan version."
      />

      {error && <ErrorAlert message={error} onRetry={() => void load()} />}

      <div className="tabs mb-6" role="tablist" aria-label="Approval views">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "pending"}
          className={`tab ${tab === "pending" ? "active" : ""}`}
          onClick={() => setTab("pending")}
        >
          Pending ({pending?.length ?? "…"})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "history"}
          className={`tab ${tab === "history" ? "active" : ""}`}
          onClick={() => setTab("history")}
        >
          History ({history?.length ?? "…"})
        </button>
      </div>

      {tab === "pending" && (
        <section className="card panel" role="tabpanel">
          {pending === null && <LoadingSkeleton variant="form" />}
          {pending !== null && pending.length === 0 && (
            <EmptyState
              title="Nothing awaiting approval"
              hint="Change plans will appear here when write tasks are ready for review."
            />
          )}
          {pending !== null && pending.length > 0 && (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Task</th>
                    <th>Type</th>
                    <th>Status</th>
                    <th>Created</th>
                    <th>Expires</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {pending.map((t) => (
                    <tr key={t.id}>
                      <td className="mono">{t.id.slice(0, 8)}</td>
                      <td>{t.task_type}</td>
                      <td>
                        <StatusBadge status={t.status} />
                      </td>
                      <td className="small muted">{t.created_at?.slice(0, 19).replace("T", " ")}</td>
                      <td className="small muted">
                        {remainingLabel(expires[t.id])}
                        {expiringSoon(expires[t.id]) && (
                          <span className="warn-text"> — expiring soon!</span>
                        )}
                      </td>
                      <td>
                        <Link className="btn btn-primary" href={`/approvals/${t.id}`}>
                          Review
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {tab === "history" && (
        <section className="card panel" role="tabpanel">
          {history === null && <LoadingSkeleton variant="form" />}
          {history !== null && history.length === 0 && (
            <EmptyState title="No decisions yet" hint="Approval and rejection records will appear here." />
          )}
          {history !== null && history.length > 0 && (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>When</th>
                    <th>Task</th>
                    <th>Decision</th>
                    <th>Approver</th>
                    <th>Comment</th>
                  </tr>
                </thead>
                <tbody>
                  {history.map((a) => (
                    <tr key={a.id}>
                      <td className="small muted">{a.created_at.slice(0, 19).replace("T", " ")}</td>
                      <td>
                        <Link className="link" href={`/tasks/${a.task_id}`}>
                          {a.task_prompt.slice(0, 60)}
                        </Link>
                        <div className="small muted">plan v{a.plan_version}</div>
                      </td>
                      <td>
                        <span
                          className={statusBadge(a.decision)}
                          title={a.decision === "APPROVED" ? "Approved" : "Rejected"}
                        >
                          {a.decision === "APPROVED" ? "Approved" : statusLabel(a.decision)}
                        </span>
                      </td>
                      <td>
                        {a.approver ?? "—"}
                        {a.delegated_from && (
                          <span className="small muted"> for {a.delegated_from}</span>
                        )}
                      </td>
                      <td className="small">{a.comment ?? ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </>
  );
}
