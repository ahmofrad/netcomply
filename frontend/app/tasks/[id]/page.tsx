"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import ConfirmDialog from "@/components/ConfirmDialog";
import PromptDialog from "@/components/PromptDialog";
import StatusBadge from "@/components/StatusBadge";
import { useToast } from "@/components/Toast";
import TaskResultView from "@/components/TaskResultView";
import {
  api,
  type Execution,
  type ExecutionStep,
  type Plan,
  type TaskDetail,
  type TaskResultsResponse,
} from "@/lib/api";

import { statusBadge, statusLabel } from "@/lib/status";
const STAGE_LABELS = ["CONNECT", "PRECHECK", "EXECUTION", "VERIFY", "DISCONNECT"];

export default function TaskDetailPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ execution?: string }>;
}) {
  const [id, setId] = useState<string | null>(null);
  const [executionId, setExecutionId] = useState<string | null>(null);
  const [task, setTask] = useState<TaskDetail | null>(null);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [execution, setExecution] = useState<Execution | null>(null);
  const [steps, setSteps] = useState<ExecutionStep[]>([]);
  const [results, setResults] = useState<TaskResultsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [savingRunbook, setSavingRunbook] = useState(false);
  const [rollingBack, setRollingBack] = useState(false);
  const [confirmRollbackOpen, setConfirmRollbackOpen] = useState(false);
  const [runbookPromptOpen, setRunbookPromptOpen] = useState(false);
  const { push } = useToast();
  const [nowTick, setNowTick] = useState(Date.now());

  useEffect(() => {
    const timer = setInterval(() => setNowTick(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    params.then((p) => setId(p.id));
    searchParams.then((s) => setExecutionId(s.execution ?? null));
  }, [params, searchParams]);

  useEffect(() => {
    if (!id) return;
    const taskId = id;
    let cancelled = false;

    async function load() {
      try {
        const t = await api.getTask(taskId);
        if (cancelled) return;
        setTask(t);
        if (t.task_type === "CHANGE" || t.task_type === "PLAN") {
          try {
            setPlan(await api.getTaskPlan(taskId));
          } catch {
            /* plan may not exist yet */
          }
        }
        if (executionId) {
          setExecution(await api.getExecution(executionId));
          setSteps(await api.getExecutionSteps(executionId));
        } else {
          // Auto-load the latest execution attempt so the timeline is always
          // visible after approval/execute, not only via retry links.
          try {
            const attempts = await api.listTaskExecutions(taskId);
            const latest = attempts[0];
            if (latest) {
              setExecutionId(latest.id);
              setExecution(latest);
              setSteps(await api.getExecutionSteps(latest.id));
            }
          } catch {
            /* no executions yet */
          }
        }
        if (["SUCCESS", "PARTIAL", "FAILED"].includes(t.status)) {
          try {
            setResults(await api.getTaskResults(taskId));
          } catch {
            /* results optional */
          }
        }
        const terminal = ["SUCCESS", "PARTIAL", "FAILED", "CANCELLED", "UNSUPPORTED", "REJECTED"];
        if (!terminal.includes(t.status)) setTimeout(load, 1000);
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : "Failed to load task");
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [id, executionId]);

  const changeItems = plan?.items ?? [];  const verified = changeItems.filter((i) => i.status === "VERIFIED").length;
  const failedItems = changeItems.filter((i) => i.status === "FAILED").length;
  const rollbackable = changeItems.filter((i) => i.status === "VERIFIED" && i.rollback).length;

  async function doRollback() {
    if (!id || rollingBack) return;
    setRollingBack(true);
    setError(null);
    try {
      const rb = await api.rollbackTask(id);
      push("Rollback task created. Review and approve it before execution.");
      window.location.href = `/tasks/${rb.id}`;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Rollback failed");
      setRollingBack(false);
      setConfirmRollbackOpen(false);
    }
  }

  async function doSaveRunbook(name: string) {
    if (!id) return;
    setSavingRunbook(true);
    setError(null);
    try {
      await api.saveTaskAsRunbook(id, name, "");
      push(`Saved runbook “${name}”.`);
      window.location.href = `/runbooks`;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Save failed");
      setSavingRunbook(false);
      setRunbookPromptOpen(false);
    }
  }

  return (
    <>
      <Link href="/tasks" className="small muted">
        &larr; Back to Tasks
      </Link>
      <div className="topbar mt-4">
        <div className="title">
          <h1>
            Task {id?.slice(0, 8)}{" "}
            {task && <StatusBadge status={task.status} />}
          </h1>
          <p>{task?.original_prompt}</p>
        </div>
        {task?.status === "AWAITING_APPROVAL" && (
          <Link className="btn btn-primary" href={`/approvals/${task.id}`}>
            Review plan &rarr;
          </Link>
        )}
        {task && ["SUCCESS", "PARTIAL", "FAILED"].includes(task.status) && (
          <button
            className="btn btn-secondary"
            disabled={savingRunbook}
            onClick={() => setRunbookPromptOpen(true)}
          >
            Save as runbook
          </button>
        )}
        {task && ["PARTIAL", "FAILED"].includes(task.status) && (
          <button
            className="btn btn-secondary"
            disabled={retrying}
            onClick={async () => {
              if (!id) return;
              setRetrying(true);
              setError(null);
              try {
                const exec = await api.retryTask(id);
                setExecutionId(exec.id);
                setExecution(await api.getExecution(exec.id));
                setSteps(await api.getExecutionSteps(exec.id));
              } catch (e) {
                setError(e instanceof Error ? e.message : "Retry failed to start");
              } finally {
                setRetrying(false);
              }
            }}
          >
            {retrying ? "Retrying…" : "Retry failed items"}
          </button>
        )}
        {task && ["SUCCESS", "PARTIAL"].includes(task.status) && rollbackable > 0 && (
          <button
            className="btn btn-secondary"
            disabled={rollingBack}
            title={`Create an inverse task for the ${rollbackable} verified change(s) with rollback support`}
            onClick={() => setConfirmRollbackOpen(true)}
          >
            {rollingBack ? "Rolling back…" : `Roll back (${rollbackable})`}
          </button>
        )}
      </div>

      {error && (
        <div className="errorbox" role="alert">
          {error}
        </div>
      )}
      {task?.error_message && (
        <div className="errorbox" role="alert">
          <b>{task.error_code}:</b> {task.error_message}
        </div>
      )}
      {task && (task.status === "INTERPRETING" || task.status === "PLANNING" || task.status === "CREATED" || task.status === "RESOLVING_TARGETS") && (
        <div className="infobox" role="status">Still planning... The AI and checks are finding the devices. This page updates on its own.</div>
      )}
      {task?.created_at && (
        <p className="small muted">Elapsed: {(() => { const end = task.completed_at ? new Date(task.completed_at).getTime() : nowTick; const secs = Math.max(0, Math.floor((end - new Date(task.created_at).getTime()) / 1000)); return secs < 60 ? `${secs}s` : `${Math.floor(secs/60)}m ${secs%60}s`; })()}</p>
      )}

      {execution && (
        <section className="card panel mb-6">
          <div className="section-title mt-0">
            <h2>Execution #{execution.attempt_number}</h2>
            <span className={statusBadge(execution.status)}>{statusLabel(execution.status)}</span>
          </div>
          <div className="timeline">
            {STAGE_LABELS.map((stage) => {
              const stageSteps = steps.filter((s) => s.stage === stage);
              const done = stageSteps.length > 0 && stageSteps.every((s) => s.status === "SUCCESS");
              const failed = stageSteps.some((s) => s.status === "FAILED");
              return (
                <div
                  key={stage}
                  className={`step ${done ? "done" : ""} ${failed ? "failed" : ""}`}
                >
                  <div className="step-dot">{done ? "\u2713" : failed ? "\u2717" : "\u25CB"}</div>
                  <div>
                    <h4>{stage}</h4>
                    <p>
                      {stageSteps.length
                        ? `${stageSteps.filter((s) => s.status === "SUCCESS").length}/${stageSteps.length} steps succeeded`
                        : "Pending"}
                    </p>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}

      {changeItems.length > 0 && (
        <section className="card panel">
          <div className="section-title mt-0">
            <h2>Change Results</h2>
            <b>
              {verified} verified &middot; {failedItems} failed
            </b>
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Interface</th>
                  <th>Capability</th>
                  <th>Before</th>
                  <th>Result</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                {changeItems.map((item) => (
                  <tr key={item.id}>
                    <td>{item.resource_id}</td>
                    <td className="mono">{item.capability}</td>
                    <td>
                      {item.before ? `admin ${item.before.admin_status}` : "—"}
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
        </section>
      )}

      {results && results.items.length > 0 && (
        <section className="card panel mt-6">
          <div className="section-title mt-0">
            <h2>Read Results</h2>
            <b>
              {results.summary.succeeded} succeeded &middot; {results.summary.failed} failed
            </b>
          </div>
          {results.items.map((item) => (
            <div key={item.id} className="mb-3">
              <p className="small muted mb-05">
                {item.result_type} &middot;{" "}
                <span className={statusBadge(item.status)}>{statusLabel(item.status)}</span>
              </p>
              <TaskResultView item={item} />
            </div>
          ))}
        </section>
      )}
      <PromptDialog
        open={runbookPromptOpen}
        title="Save as runbook"
        label="Runbook name"
        placeholder="e.g. Weekly interface check"
        confirmLabel="Save runbook"
        busy={savingRunbook}
        onSubmit={(name) => void doSaveRunbook(name)}
        onCancel={() => setRunbookPromptOpen(false)}
      />
      <ConfirmDialog
        open={confirmRollbackOpen}
        title={`Roll back ${rollbackable} verified change(s)?`}
        effect="A new task with the inverse actions is created. It still needs plan approval before execution."
        confirmLabel="Create rollback task"
        danger
        busy={rollingBack}
        onConfirm={() => void doRollback()}
        onCancel={() => setConfirmRollbackOpen(false)}
      />
    </>
  );
}
