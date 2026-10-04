"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import EmptyState from "@/components/EmptyState";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import PageHeader from "@/components/PageHeader";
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
      <PageHeader
        title="Runbooks"
        subtitle="Saved task templates. Launching creates a task through the same pipeline."
      />

      {launchedTask && (
        <div className="infobox">
          Runbook launched.{" "}
          <Link className="link" href={`/tasks/${launchedTask}`}>
            Track the task &rarr;
          </Link>
        </div>
      )}
      {error && <ErrorAlert message={error} />}

      <section className="card panel">
        {runbooks === null && <LoadingSkeleton />}
        {runbooks !== null && runbooks.length === 0 && (
          <EmptyState
            title="No runbooks yet"
            hint="Save a task as a runbook from any task detail page, or create one here."
          />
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
        <div className="card panel mt-6 narrow">
          <h2 className="card-title">Launch: {launching.name}</h2>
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
            <p className="small muted mt-4">
              This runbook writes configuration. It will produce a change plan that still requires
              approval before any network change.
            </p>
          )}
        </div>
      )}
    </>
  );
}
