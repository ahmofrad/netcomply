"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type Finding, type Policy } from "@/lib/api";
import { statusBadge } from "@/lib/status";

export default function PoliciesPage() {
  const [policies, setPolicies] = useState<Policy[] | null>(null);
  const [selected, setSelected] = useState<Policy | null>(null);
  const [findings, setFindings] = useState<Finding[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [evaluating, setEvaluating] = useState<string | null>(null);
  const [lastEval, setLastEval] = useState<Record<string, string>>({});

  async function refresh() {
    try {
      const res = await api.listPolicies();
      setPolicies(res.items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load policies");
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  async function showFindings(policy: Policy) {
    setSelected(policy);
    try {
      const res = await api.listFindings(policy.id);
      setFindings(res.items);
    } catch {
      setFindings([]);
    }
  }

  async function evaluate(policy: Policy) {
    setEvaluating(policy.id);
    setError(null);
    try {
      const result = await api.evaluatePolicy(policy.id);
      setLastEval({
        ...lastEval,
        [policy.id]: `${result.findings_count} finding(s)` + (result.task_id ? " — remediation task created" : ""),
      });
      if (selected?.id === policy.id) await showFindings(policy);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Evaluation failed");
    } finally {
      setEvaluating(null);
    }
  }

  async function toggle(policy: Policy) {
    try {
      await api.setPolicyEnabled(policy.id, !policy.enabled);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Update failed");
    }
  }

  return (
    <>
      <div className="topbar">
        <div className="title">
          <h1>Policies</h1>
          <p>Persistent desired state. Findings remediate through approval-gated tasks.</p>
        </div>
      </div>

      {error && (
        <div className="errorbox" role="alert">
          {error}
        </div>
      )}

      <section className="card panel">
        {policies === null && (
          <div className="loading-state" aria-busy="true">
            <div className="skeleton" style={{ height: 18, width: "40%", margin: "0 auto 10px" }} />
          </div>
        )}
        {policies !== null && policies.length === 0 && (
          <div className="empty">
            <h3>No policies yet</h3>
            <p>
              Create one to enforce desired state — for example, &ldquo;unused access ports must be
              shut after 30 days.&rdquo;
            </p>
          </div>
        )}
        {policies !== null && policies.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Policy</th>
                  <th>Condition</th>
                  <th>Remediation</th>
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {policies.map((p) => (
                  <tr key={p.id}>
                    <td>
                      <b>{p.name}</b>
                      {p.description && <div className="small muted">{p.description}</div>}
                      {lastEval[p.id] && <div className="small muted">{lastEval[p.id]}</div>}
                    </td>
                    <td className="mono small">
                      {String(p.condition.capability)}{" "}
                      {p.condition.parameters && Object.keys(p.condition.parameters).length > 0
                        ? JSON.stringify(p.condition.parameters)
                        : ""}
                    </td>
                    <td className="mono small">{p.remediation ? String(p.remediation.capability) : "—"}</td>
                    <td>
                      <span className={p.enabled ? "status green" : "status grey"}>
                        {p.enabled ? "Enabled" : "Disabled"}
                      </span>
                    </td>
                    <td style={{ whiteSpace: "nowrap" }}>
                      <button className="btn btn-secondary" onClick={() => showFindings(p)}>
                        Findings
                      </button>{" "}
                      <button
                        className="btn btn-secondary"
                        disabled={evaluating === p.id}
                        onClick={() => evaluate(p)}
                      >
                        {evaluating === p.id ? "Evaluating…" : "Evaluate now"}
                      </button>{" "}
                      <button className="btn btn-secondary" onClick={() => toggle(p)}>
                        {p.enabled ? "Disable" : "Enable"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {selected && (
        <section className="card panel" style={{ marginTop: 18 }}>
          <div className="section-title" style={{ marginTop: 0 }}>
            <h2>Findings: {selected.name}</h2>
          </div>
          {findings.length === 0 ? (
            <p className="small muted">No findings recorded for this policy.</p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Resource</th>
                    <th>Status</th>
                    <th>Down days</th>
                    <th>First seen</th>
                    <th>Last seen</th>
                  </tr>
                </thead>
                <tbody>
                  {findings.map((f) => (
                    <tr key={f.id}>
                      <td className="mono">{f.resource_id}</td>
                      <td>
                        <span className={statusBadge(f.status === "OPEN" ? "BLOCKED" : "SUCCESS")}>
                          {f.status}
                        </span>
                      </td>
                      <td>{String(f.detail.down_days ?? "—")}</td>
                      <td className="small muted">{f.first_seen_at.slice(0, 10)}</td>
                      <td className="small muted">{f.last_seen_at.slice(0, 10)}</td>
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
