"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import EmptyState from "@/components/EmptyState";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import PageHeader from "@/components/PageHeader";
import { api, type ApprovalRecord, type Task } from "@/lib/api";

export default function ApprovalsPage() {
  const [pending, setPending] = useState<Task[] | null>(null);
  const [history, setHistory] = useState<ApprovalRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<"pending" | "history">("pending");

  useEffect(() => {
    Promise.all([api.listTasks({ status: "AWAITING_APPROVAL" }), api.listApprovals()])
      .then(([t, a]) => {
        setPending(t.items);
        setHistory(a.items);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Failed to load approvals"));
  }, []);

  return (
    <>
      <PageHeader
        title="Approvals"
        subtitle="Write changes require explicit approval bound to an exact plan version."
      />

      {error && <ErrorAlert message={error} />}

      <div className="tabs mb-6">
        <span
          className={`tab ${tab === "pending" ? "active" : ""}`}
          onClick={() => setTab("pending")}
          role="button"
          tabIndex={0}
        >
          Pending ({pending?.length ?? "…"})
        </span>
        <span
          className={`tab ${tab === "history" ? "active" : ""}`}
          onClick={() => setTab("history")}
          role="button"
          tabIndex={0}
        >
          History ({history?.length ?? "…"})
        </span>
      </div>

      {tab === "pending" && (
        <section className="card panel">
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
                    <th>Created</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {pending.map((t) => (
                    <tr key={t.id}>
                      <td className="mono">{t.id.slice(0, 8)}</td>
                      <td>{t.task_type}</td>
                      <td className="small muted">{t.created_at?.slice(0, 19).replace("T", " ")}</td>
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
        <section className="card panel">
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
                        <span className={a.decision === "APPROVED" ? "status green" : "status red"}>
                          {a.decision}
                        </span>
                      </td>
                      <td>{a.approver ?? "—"}</td>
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
