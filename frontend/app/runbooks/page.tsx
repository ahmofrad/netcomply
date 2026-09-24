"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type Runbook } from "@/lib/api";

const WRITE_CAPS = new Set(["interface.shutdown", "interface.no_shutdown", "interface.set_description"]);

export default function RunbooksPage() {
  const [runbooks, setRunbooks] = useState<Runbook[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [launching, setLaunching] = useState<Runbook | null>(null);
  const [vars, setVars] = useState<Record<string, string>>({});
  const [launchedTask, setLaunchedTask] = useState<string | null>(null);

  useEffect(() => {
    api
      .listRunbooks()
      .then((res) => setRunbooks(res.items))
      .catch((e) => setError(e instanceof Error ? e.message : "Failed to load runbooks"));
  }, []);

  async function launch() {
    if (!launching) return;
    setError(null);
    try {
      const result = await api.launchRunbook(launching.id, vars);
      setLaunchedTask(result.task_id);
      setLaunching(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Launch failed");
    }
  }

  return (
    <>
      <div className="topbar">
        <div className="title">
          <h1>Runbooks</h1>
          <p>Saved task templates. Launching creates a task through the same pipeline.</p>
        </div>
      </div>

      {launchedTask && (
        <div className="infobox">
          Runbook launched.{" "}
          <Link className="link" href={`/tasks/${launchedTask}`}>
            Track the task &rarr;
          </Link>
        </div>
      )}
      {error && (
        <div className="errorbox" role="alert">
          {error}
        </div>
      )}

      <section className="card panel">
        {runbooks === null && (
          <div className="loading-state" aria-busy="true">
            <div className="skeleton" style={{ height: 18, width: "40%", margin: "0 auto 10px" }} />
          </div>
        )}
        {runbooks !== null && runbooks.length === 0 && (
          <div className="empty">
            <h3>No runbooks yet</h3>
            <p>Save a task as a runbook from any task detail page, or create one here.</p>
          </div>
        )}
        {runbooks !== null && runbooks.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Actions</th>
                  <th>Variables</th>
                  <th>Type</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {runbooks.map((rb) => {
                  const isWrite = rb.actions.some((a) => WRITE_CAPS.has(a.capability));
                  return (
                    <tr key={rb.id}>
                      <td>
                        <b>{rb.name}</b>
                        {rb.description && <div className="small muted">{rb.description}</div>}
                      </td>
                      <td className="mono small">
                        {rb.actions.map((a) => a.capability).join(" → ")}
                      </td>
                      <td>
                        {rb.required_variables.length
                          ? rb.required_variables.map((v) => (
                              <span key={v} className="tagchip">
                                {v}
                              </span>
                            ))
                          : "—"}
                      </td>
                      <td>{isWrite ? <span className="status amber">Change</span> : <span className="status blue">Observe</span>}</td>
                      <td>
                        <button className="btn btn-primary" onClick={() => { setLaunching(rb); setVars({}); }}>
                          Launch
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {launching && (
        <div className="card panel" style={{ marginTop: 18, maxWidth: 560 }}>
          <h2 style={{ marginTop: 0, fontSize: 18 }}>Launch: {launching.name}</h2>
          {launching.required_variables.length === 0 && (
            <p className="small muted">This runbook has no variables. Launch it directly.</p>
          )}
          {launching.required_variables.map((v) => (
            <label className="field" key={v}>
              {v}
              <input
                className="input"
                value={vars[v] ?? ""}
                onChange={(e) => setVars({ ...vars, [v]: e.target.value })}
                placeholder={`Value for {{${v}}}`}
              />
            </label>
          ))}
          <div className="approval-actions">
            <button className="btn btn-secondary" onClick={() => setLaunching(null)}>
              Cancel
            </button>
            <button
              className="btn btn-primary"
              disabled={launching.required_variables.some((v) => !vars[v]?.trim())}
              onClick={launch}
            >
              Launch runbook
            </button>
          </div>
          {launching.actions.some((a) => WRITE_CAPS.has(a.capability)) && (
            <p className="small muted" style={{ marginTop: 10 }}>
              This runbook writes configuration. It will produce a change plan that still requires
              approval before any network change.
            </p>
          )}
        </div>
      )}
    </>
  );
}
