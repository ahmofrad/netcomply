"use client";

import { useEffect, useState } from "react";
import EmptyState from "@/components/EmptyState";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import PageHeader from "@/components/PageHeader";
import { api, type Finding, type Policy } from "@/lib/api";
import { statusBadge } from "@/lib/status";

const POLICY_PRESETS = [
  {
    id: "unused_ports",
    label: "Unused switch ports (IOS / NX-OS)",
    conditionCap: "interface.unused_ports",
    conditionParams: '{"min_days": 30}',
    remediationCap: "interface.shutdown",
  },
  {
    id: "waf_certs",
    label: "FortiWeb expiring SSL certificates (<= 30 days)",
    conditionCap: "waf.cert.list",
    conditionParams: '{"min_days_remaining": 30}',
    remediationCap: "",
  },
  {
    id: "waf_monitor",
    label: "FortiWeb policies in monitor-only mode",
    conditionCap: "waf.policy.list",
    conditionParams: '{"require_block_mode": true}',
    remediationCap: "",
  },
  {
    id: "fw_any_any",
    label: "FortiOS/ASA permissive any-to-any rules",
    conditionCap: "firewall.policy.list",
    conditionParams: '{"disallow_any_any": true}',
    remediationCap: "firewall.policy.set_status",
  },
  {
    id: "ntp_sync",
    label: "Missing NTP servers (IOS / NX-OS / FortiOS)",
    conditionCap: "ntp.get",
    conditionParams: "{}",
    remediationCap: "",
  },
  {
    id: "syslog_missing",
    label: "Missing Syslog servers (IOS / NX-OS / FortiOS)",
    conditionCap: "syslog.get_servers",
    conditionParams: "{}",
    remediationCap: "",
  },
  {
    id: "ha_sync",
    label: "HA cluster synchronization health (FortiOS / FortiWeb / ASA)",
    conditionCap: "ha.status",
    conditionParams: "{}",
    remediationCap: "",
  },
] as const;

export default function PoliciesPage() {
  const [policies, setPolicies] = useState<Policy[] | null>(null);
  const [canManage, setCanManage] = useState(false);
  const [selected, setSelected] = useState<Policy | null>(null);
  const [findings, setFindings] = useState<Finding[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [evaluating, setEvaluating] = useState<string | null>(null);
  const [lastEval, setLastEval] = useState<Record<string, string>>({});
  const [showCreate, setShowCreate] = useState(false);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [presetId, setPresetId] = useState<string>("waf_certs");
  const [conditionCap, setConditionCap] = useState("waf.cert.list");
  const [conditionParams, setConditionParams] = useState('{"min_days_remaining": 30}');
  const [remediationCap, setRemediationCap] = useState("");

  async function refresh() {
    try {
      const [res, me] = await Promise.all([api.listPolicies(), api.me().catch(() => null)]);
      setPolicies(res.items);
      if (me) setCanManage(me.permissions.includes("policy.manage"));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load policies");
    }
  }

  function applyPreset(id: string) {
    setPresetId(id);
    const p = POLICY_PRESETS.find((x) => x.id === id);
    if (!p) return;
    setConditionCap(p.conditionCap);
    setConditionParams(p.conditionParams);
    setRemediationCap(p.remediationCap);
  }

  async function createPolicy(e: React.FormEvent) {
    e.preventDefault();
    setCreating(true);
    setError(null);
    try {
      const parsedParams = conditionParams.trim() ? (JSON.parse(conditionParams) as Record<string, unknown>) : {};
      await api.createPolicy({
        name: name.trim(),
        description: description.trim(),
        target_selector: {},
        condition: { capability: conditionCap, parameters: parsedParams },
        remediation: remediationCap ? { capability: remediationCap } : null,
        enabled: true,
      });
      setName("");
      setDescription("");
      setShowCreate(false);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create policy");
    } finally {
      setCreating(false);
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
      <PageHeader
        title="Policies"
        subtitle="Multi-vendor desired state & compliance. Findings remediate through approval-gated tasks."
        actions={
          canManage ? (
            <button className="btn btn-primary" onClick={() => setShowCreate((s) => !s)}>
              {showCreate ? "Close form" : "New policy"}
            </button>
          ) : undefined
        }
      />

      {error && <ErrorAlert message={error} />}

      {showCreate && canManage && (
        <section className="card panel mb-6" aria-label="Create compliance policy">
          <h2 className="card-title">Create Multi-Vendor Compliance Policy</h2>
          <form onSubmit={createPolicy} className="stack mt-3">
            <label className="field">
              Preset template
              <select
                className="input"
                value={presetId}
                onChange={(e) => applyPreset(e.target.value)}
              >
                {POLICY_PRESETS.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              Policy name
              <input
                className="input"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. WAF Certificates Must Not Expire Soon"
              />
            </label>
            <label className="field">
              Description
              <input
                className="input"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Optional operational description"
              />
            </label>
            <div className="flex" style={{ gap: 12, flexWrap: "wrap" }}>
              <label className="field" style={{ flex: 1 }}>
                Condition capability
                <input
                  className="input mono"
                  required
                  value={conditionCap}
                  onChange={(e) => setConditionCap(e.target.value)}
                />
              </label>
              <label className="field" style={{ flex: 1 }}>
                Parameters (JSON)
                <input
                  className="input mono"
                  value={conditionParams}
                  onChange={(e) => setConditionParams(e.target.value)}
                />
              </label>
              <label className="field" style={{ flex: 1 }}>
                Optional remediation capability
                <input
                  className="input mono"
                  value={remediationCap}
                  onChange={(e) => setRemediationCap(e.target.value)}
                  placeholder="none (report findings only)"
                />
              </label>
            </div>
            <div className="approval-actions">
              <button className="btn btn-primary" type="submit" disabled={creating || !name.trim()}>
                {creating ? "Creating…" : "Create policy"}
              </button>
            </div>
          </form>
        </section>
      )}

      <section className="card panel">
        {policies === null && <LoadingSkeleton />}
        {policies !== null && policies.length === 0 && (
          <EmptyState
            title="No policies yet"
            hint='Create one to enforce desired state — for example, "unused access ports must be shut after 30 days."'
          />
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
                    <td className="nowrap">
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
        <section className="card panel mt-6">
          <div className="section-title mt-0">
            <h2>Findings: {selected.name}</h2>
          </div>
          {findings.length === 0 ? (
            <p className="small muted">No findings recorded for this policy.</p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Type</th>
                    <th>Resource</th>
                    <th>Status</th>
                    <th>Detail</th>
                    <th>First seen</th>
                    <th>Last seen</th>
                  </tr>
                </thead>
                <tbody>
                  {findings.map((f) => (
                    <tr key={f.id}>
                      <td>
                        <span className="badge">{f.resource_type}</span>
                      </td>
                      <td className="mono">{f.resource_id}</td>
                      <td>
                        <span className={statusBadge(f.status === "OPEN" ? "BLOCKED" : "SUCCESS")}>
                          {f.status}
                        </span>
                      </td>
                      <td className="small mono">
                        {f.detail.down_days !== undefined
                          ? `down ${f.detail.down_days}d`
                          : JSON.stringify(f.detail)}
                      </td>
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
