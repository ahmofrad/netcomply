"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type Task } from "@/lib/api";

export default function ApprovalsPage() {
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .listTasks({ status: "AWAITING_APPROVAL" })
      .then((res) => setTasks(res.items))
      .catch((e) => setError(e instanceof Error ? e.message : "Failed to load approvals"));
  }, []);

  return (
    <>
      <div className="topbar">
        <div className="title">
          <h1>Approvals</h1>
          <p>Write changes require explicit approval. Approval binds to an exact plan version.</p>
        </div>
      </div>
      <section className="card panel">
        {error && (
          <div className="errorbox" role="alert">
            {error}
          </div>
        )}
        {tasks === null && !error && (
          <div className="loading-state" aria-busy="true">
            <div className="skeleton" style={{ height: 18, width: "40%", margin: "0 auto 10px" }} />
          </div>
        )}
        {tasks !== null && tasks.length === 0 && (
          <div className="empty">
            <h3>Nothing awaiting approval</h3>
            <p>Change plans will appear here when write tasks are ready for review.</p>
          </div>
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
                </tr>
              </thead>
              <tbody>
                {tasks.map((t) => (
                  <tr key={t.id} className="rowlink">
                    <td>
                      <Link className="link" href={`/approvals/${t.id}`}>
                        {t.id.slice(0, 8)}
                      </Link>
                    </td>
                    <td>{t.task_type}</td>
                    <td>
                      <span className="status amber">Awaiting Approval</span>
                    </td>
                    <td className="small muted">{t.created_at?.slice(0, 19).replace("T", " ")}</td>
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
