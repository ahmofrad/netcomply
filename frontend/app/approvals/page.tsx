"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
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
      <div className="topbar">
        <div className="title">
          <h1>Approvals</h1>
          <p>Write changes require explicit approval bound to an exact plan version.</p>
        </div>
      </div>

      {error && (
        <div className="errorbox" role="alert">
          {error}
        </div>
      )}

      <div className="tabs" style={{ marginBottom: 18 }}>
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
          {pending === null && (
            <div className="loading-state" aria-busy="true">
              <div className="skeleton" style={{ height: 18, width: "40%", margin: "0 auto 10px" }} />
            </div>
          )}
          {pending !== null && pending.length === 0 && (
            <div className="empty">
              <h3>Nothing awaiting approval</h3>
              <p>Change plans will appear here when write tasks are ready for review.</p>
            </div>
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
          {history === null && (
            <div className="loading-state" aria-busy="true">
              <div className="skeleton" style={{ height: 18, width: "40%", margin: "0 auto 10px" }} />
            </div>
          )}
          {history !== null && history.length === 0 && (
            <div className="empty">
              <h3>No decisions yet</h3>
              <p>Approval and rejection records will appear here.</p>
            </div>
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
