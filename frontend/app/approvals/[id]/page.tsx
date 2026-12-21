"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import ErrorAlert from "@/components/ErrorAlert";
import StatusBadge from "@/components/StatusBadge";
import { useToast } from "@/components/Toast";
import { api, type Plan, type TaskDetail } from "@/lib/api";
import { statusBadge, statusLabel } from "@/lib/status";

export default function ApprovalDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { push } = useToast();
  const [taskId, setTaskId] = useState<string | null>(null);
  const [task, setTask] = useState<TaskDetail | null>(null);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [decision, setDecision] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [replanning, setReplanning] = useState(false);

  useEffect(() => {
    params.then((p) => setTaskId(p.id));
  }, [params]);

  async function reload() {
    if (!taskId) return;
    setError(null);
    try {
      const [t, p] = await Promise.all([api.getTask(taskId), api.getTaskPlan(taskId)]);
      setTask(t);
      setPlan(p);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load plan");
    }
  }

  useEffect(() => {
    if (!taskId) return;
    void reload();
    // reload reads taskId from state; effect runs when it is set.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taskId]);

  async function decide(action: "approve" | "reject") {
    if (!taskId || !plan || busy) return;
    setBusy(true);
    setError(null);
    try {
      const fn = action === "approve" ? api.approveTask : api.rejectTask;
      const result = await fn(taskId, plan.version, comment || undefined);
      setDecision(action);
      const t = await api.getTask(taskId);
      setTask(t);
      const delegated = Boolean(result?.delegated_from_user_id);
      push(
        (action === "approve"
          ? "Plan approved. Execute it when ready."
          : "Plan rejected. No change was made.") +
          (delegated ? " Recorded as a delegated decision." : "")
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Action failed");
    } finally {
      setBusy(false);
    }
  }

  const blocked = plan?.items.filter((i) => i.status === "BLOCKED") ?? [];
  const actionable = plan?.items.filter((i) => i.status === "PLANNED") ?? [];
  const expired = plan ? new Date(plan.expires_at) < new Date() : false;

  return (
    <>
      <Link href="/approvals" className="small muted">
        &larr; Back to Approvals
      </Link>
      <div className="topbar mt-4">
        <div className="title">
          <h1>
            Task {taskId?.slice(0, 8)}{" "}
            {task && <StatusBadge status={task.status} />}
          </h1>
        </div>
      </div>

      {error && <ErrorAlert message={error} onRetry={() => void reload()} />}

      {task && plan && (
        <div className="card panel">
          <div className="task-prompt">{task.original_prompt}</div>
          <div className="plan-meta">
            <span>
              Plan version <b>v{plan.version}</b>
            </span>
            <span>
              Expires <b>{new Date(plan.expires_at).toLocaleTimeString()}</b>
            </span>
            <span>
              Capability{" "}
              <b className="mono">
                {plan.items.length > 0
                  ? Array.from(new Set(plan.items.map((i) => i.capability))).join(", ")
                  : "—"}
              </b>
            </span>
          </div>

          <div className="section-title">
            <div>
              <h2>Proposed Changes</h2>
              <div className="small muted">
                Approval applies to plan version v{plan.version} only.
              </div>
            </div>
          </div>

          <div className="summary-row">
            <div className="summary-box">
              <strong>{plan.summary.devices}</strong>
              <small>Devices affected</small>
            </div>
            <div className="summary-box">
              <strong>{plan.summary.changes}</strong>
              <small>Interface changes</small>
            </div>
            <div className="summary-box">
              <strong className="danger-text">{plan.summary.blocked}</strong>
              <small>Blocked items</small>
            </div>
            <div className="summary-box">
              <strong className="warn-text">{plan.risk}</strong>
              <small>Overall risk</small>
            </div>
          </div>

          {blocked.length > 0 && (
            <div className="warnbox">
              <b>Safety checks blocked {blocked.length} item(s).</b> Blocked items never execute —
              there is no override in this release. Approving executes only the{" "}
              {actionable.length} item(s) that passed.
            </div>
          )}
          {expired && (
            <div className="errorbox">
              <b>Plan expired.</b> This plan can no longer be approved.{" "}
              <button
                className="btn btn-primary"
                disabled={replanning || busy}
                onClick={async () => {
                  if (!taskId) return;
                  setReplanning(true);
                  setError(null);
                  try {
                    const created = await api.replanTask(taskId);
                    const newId = (created as { id: string }).id;
                    push("New plan requested. Review the fresh plan when it is ready.");
                    window.location.href = `/approvals/${newId}`;
                  } catch (e) {
                    setError(e instanceof Error ? e.message : "Replan failed");
                    setReplanning(false);
                  }
                }}
              >
                {replanning ? "Requesting new plan..." : "Request a replan"}
              </button>
            </div>
          )}
          {!expired && plan && (() => {
            const msLeft = new Date(plan.expires_at).getTime() - Date.now();
            return msLeft > 0 && msLeft <= 5 * 60 * 1000 ? (
              <div className="warnbox"><b>Expiring soon:</b> this plan expires in under 5 minutes.</div>
            ) : null;
          })()}
          {decision === "approve" && (
            <div className="infobox">
              Plan v{plan.version} approved.{" "}
              <button
                className="btn btn-primary ml-3"
                
                disabled={busy}
                onClick={async () => {
                  if (!taskId) return;
                  setBusy(true);
                  try {
                    const exec = await api.executeTask(taskId);
                    window.location.href = `/tasks/${taskId}?execution=${exec.id}`;
                  } catch (e) {
                    setError(e instanceof Error ? e.message : "Execute failed");
                    setBusy(false);
                  }
                }}
              >
                Execute now
              </button>
            </div>
          )}
          {decision === "reject" && (
            <div className="infobox">Plan v{plan.version} rejected. No network change was made.</div>
          )}

          <div className="table-wrap mt-6">
            <table className="table">
              <thead>
                <tr>
                  <th>Device</th>
                  <th>Interface</th>
                  <th>Current State</th>
                  <th>Proposed State</th>
                  <th>Rollback</th>
                  <th>Checks</th>
                  <th>Reason</th>
                </tr>
              </thead>
              <tbody>
                {plan.items.map((item) => (
                  <tr key={item.id}>
                    <td className="mono">{item.device_id.slice(0, 8)}</td>
                    <td>{item.resource_id}</td>
                    <td>
                      {item.before
                        ? `admin ${item.before.admin_status} / oper ${item.before.oper_status}`
                        : "—"}
                      {item.before?.shutdown_block_reason ? (
                        <div className="small warn-text">
                          {String(item.before.shutdown_block_reason)}
                        </div>
                      ) : null}
                    </td>
                    <td>
                      <b>admin {String(item.proposed.admin_status)}</b>
                    </td>
                    <td className="small">
                      {item.rollback
                        ? String(item.rollback.capability ?? "Inverse capability")
                        : "No reliable inverse"}
                    </td>
                    <td>
                      <span className={statusBadge(item.status)}>{statusLabel(item.status)}</span>
                    </td>
                    <td className="small">{item.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <label className="field mt-4">
            Comment (optional)
            <input
              className="input"
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              placeholder="Approved for the Tuesday change window"
            />
          </label>

          <div className="approval-sticky">
          <div className="approval-actions">
            <button
              className="btn btn-danger"
              disabled={busy || !!decision || expired}
              onClick={() => decide("reject")}
            >
              Reject plan
            </button>
            <button
              className="btn btn-primary"
              disabled={busy || !!decision || expired || actionable.length === 0}
              onClick={() => decide("approve")}
            >
              Approve plan v{plan.version} ({actionable.length} change
              {actionable.length === 1 ? "" : "s"})
            </button>
          </div>
          </div>
        </div>
      )}
    </>
  );
}
