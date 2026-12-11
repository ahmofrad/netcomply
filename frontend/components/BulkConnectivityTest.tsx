"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { api, type Device, type Task } from "@/lib/api";

export const CONNECTIVITY_TEST_INTERVAL_MS = 2400;
export const TASK_POLL_INTERVAL_MS = 3000;

export const TERMINAL_TASK_STATES = new Set([
  "SUCCESS",
  "PARTIAL",
  "FAILED",
  "CANCELLED",
  "UNSUPPORTED",
  "REJECTED",
]);

export type TestableDevice = Pick<
  Device,
  "id" | "hostname" | "enabled" | "credential_profile_id"
>;

export type BulkTestStatus =
  | "pending"
  | "queueing"
  | "queued"
  | "testing"
  | "success"
  | "failed"
  | "partial"
  | "cancelled"
  | "skipped"
  | "not_queued"
  | "poll_error";

export interface BulkTestRow {
  device: TestableDevice;
  status: BulkTestStatus;
  taskId?: string;
  message?: string;
  detail?: string;
  updatedAt?: number;
}

export type ConnectivityTestApi = Pick<typeof api, "testDevice" | "getTask">;

export interface BulkTestDependencies {
  client?: ConnectivityTestApi;
  queueIntervalMs?: number;
  pollIntervalMs?: number;
  sleep?: (milliseconds: number) => Promise<void>;
  onQueueWait?: (milliseconds: number) => void;
  onTaskFinished?: (deviceId: string, outcome: Exclude<Device["connectivity_status"], "UNKNOWN">) => void | Promise<void>;
}

export const bulkTestTiming = { lastQueueStartedAt: 0 };

export function delay(milliseconds: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

export function partitionConnectivityTargets(devices: readonly TestableDevice[]): {
  eligible: TestableDevice[];
  skipped: TestableDevice[];
} {
  const eligible: TestableDevice[] = [];
  const skipped: TestableDevice[] = [];
  for (const device of devices) {
    if (device.enabled && device.credential_profile_id) eligible.push(device);
    else skipped.push(device);
  }
  return { eligible, skipped };
}

export function isTerminalTaskState(status: string): boolean {
  return TERMINAL_TASK_STATES.has(status);
}

export function rowForTask(device: TestableDevice, task: Task): BulkTestRow {
  return {
    device,
    taskId: task.id,
    status:
      task.status === "SUCCESS"
        ? "success"
        : task.status === "PARTIAL"
          ? "partial"
          : task.status === "CANCELLED"
            ? "cancelled"
            : "failed",
    message: task.status === "SUCCESS" ? "Connected and read device facts" : task.status,
    detail: task.error_message ?? undefined,
    updatedAt: Date.now(),
  };
}

/**
 * Queue each independent read-only task with enough spacing to respect the
 * existing 30-request/minute endpoint limit. The browser never opens a device
 * connection or chooses a command; the backend owns drivers and host-key policy.
 */
export async function runBulkConnectivityTests(
  devices: readonly TestableDevice[],
  update: (row: BulkTestRow) => void,
  shouldStop: () => boolean,
  {
    client = api,
    queueIntervalMs = CONNECTIVITY_TEST_INTERVAL_MS,
    pollIntervalMs = TASK_POLL_INTERVAL_MS,
    sleep = delay,
    onQueueWait,
    onTaskFinished,
  }: BulkTestDependencies = {},
): Promise<void> {
  const { eligible, skipped } = partitionConnectivityTargets(devices);
  for (const device of skipped) {
    update({
      device,
      status: "skipped",
      message: !device.enabled ? "Disabled device" : "No credential profile assigned",
      updatedAt: Date.now(),
    });
  }

  const pending = new Map<string, TestableDevice>();
  const polling = new Map<string, Promise<void>>();

  function watchTask(device: TestableDevice, taskId: string): Promise<void> {
    const watcher = (async () => {
      while (pending.has(taskId)) {
        await sleep(pollIntervalMs);
        try {
          const task = await client.getTask(taskId);
          if (!pending.has(taskId)) return;
          if (!isTerminalTaskState(task.status)) {
            update({ device, status: "testing", taskId, message: "Test in progress", detail: task.status });
            continue;
          }
          pending.delete(taskId);
          update(rowForTask(device, task));
          try {
            await onTaskFinished?.(device.id, task.status === "SUCCESS" ? "REACHABLE" : task.error_code === "AUTH_FAILED" ? "AUTH_FAILED" : "UNREACHABLE");
          } catch {
            // A refresh failure must not change the authoritative task result.
          }
        } catch (error) {
          pending.delete(taskId);
          update({
            device,
            status: "poll_error",
            taskId,
            message: "Task status could not be refreshed",
            detail: `${error instanceof Error ? error.message : "Could not read task status"}. The task may still be running; open it to check.`,
            updatedAt: Date.now(),
          });
        }
      }
    })();
    polling.set(taskId, watcher);
    return watcher;
  }

  for (const device of eligible) {
    onQueueWait?.(0);
    if (shouldStop()) {
      update({ device, status: "cancelled", message: "Not started", detail: "Stopped by user", updatedAt: Date.now() });
      continue;
    }
    const waitNeeded = Math.max(0, queueIntervalMs - (Date.now() - bulkTestTiming.lastQueueStartedAt));
    if (waitNeeded > 0) {
      onQueueWait?.(waitNeeded);
      let waited = 0;
      while (waited < waitNeeded && !shouldStop()) {
        const step = Math.min(200, waitNeeded - waited);
        await sleep(step);
        waited += step;
      }
      if (shouldStop()) {
        update({ device, status: "cancelled", message: "Not started", detail: "Stopped by user", updatedAt: Date.now() });
        continue;
      }
    }
    onQueueWait?.(0);

    // The existing endpoint performs the test before returning its task. Show
    // connection activity immediately and apply a returned terminal state now,
    // rather than hiding all results until the whole inventory is queued.
    update({ device, status: "queueing", message: "Connecting to device", detail: "Read-only connectivity and facts check", updatedAt: Date.now() });
    try {
      const queuedAt = Date.now();
      const task: Task = await client.testDevice(device.id);
      bulkTestTiming.lastQueueStartedAt = queuedAt;
      if (isTerminalTaskState(task.status)) {
        update(rowForTask(device, task));
        try {
          await onTaskFinished?.(device.id, task.status === "SUCCESS" ? "REACHABLE" : task.error_code === "AUTH_FAILED" ? "AUTH_FAILED" : "UNREACHABLE");
        } catch {
          // A refresh failure must not change the authoritative task result.
        }
      } else {
        pending.set(task.id, device);
        update({ device, status: "testing", taskId: task.id, message: "Test in progress", detail: task.status });
        void watchTask(device, task.id);
      }
    } catch (error) {
      update({
        device,
        status: "not_queued",
        message: "Test could not be started",
        detail: error instanceof Error ? error.message : "Could not queue connectivity test",
        updatedAt: Date.now(),
      });
    }
  }
  await Promise.all(polling.values());
}

export function isActiveBulkTestRow(row: BulkTestRow): boolean {
  return ["queueing", "queued", "testing"].includes(row.status);
}

export function isFinishedBulkTestRow(row: BulkTestRow): boolean {
  return ["success", "failed", "partial", "cancelled", "skipped", "not_queued", "poll_error"].includes(row.status);
}

export function liveRowOrder(rows: readonly BulkTestRow[], running: boolean): BulkTestRow[] {
  return [...rows].sort((a, b) => {
    if (!running) return a.device.hostname.localeCompare(b.device.hostname);
    const aActive = isActiveBulkTestRow(a) ? 1 : 0;
    const bActive = isActiveBulkTestRow(b) ? 1 : 0;
    return bActive - aActive || (b.updatedAt ?? 0) - (a.updatedAt ?? 0);
  });
}

function ActivityIcon({ active = false }: { active?: boolean }) {
  return (
    <svg className={active ? "bulk-test-spinner" : ""} viewBox="0 0 20 20" fill="none" aria-hidden="true">
      <circle cx="10" cy="10" r="7.5" stroke="currentColor" strokeWidth="1.5" opacity=".3" />
      <path d="M10 2.5a7.5 7.5 0 0 1 7.5 7.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

export const BULK_TEST_STATUS_LABELS: Record<BulkTestStatus, string> = {
  pending: "Waiting",
  queueing: "Testing",
  queued: "Queued",
  testing: "Testing",
  success: "Connected",
  failed: "Failed",
  partial: "Partial",
  cancelled: "Not started",
  skipped: "Skipped",
  not_queued: "Could not start",
  poll_error: "Status unknown",
};

export function summarizeBulkTestRows(rows: readonly BulkTestRow[]) {
  return {
    succeeded: rows.filter((row) => row.status === "success").length,
    failed: rows.filter((row) => ["failed", "partial", "not_queued", "poll_error"].includes(row.status)).length,
    started: rows.filter((row) => !["pending", "cancelled", "skipped"].includes(row.status)).length,
    active: rows.filter(isActiveBulkTestRow).length,
    finished: rows.filter(isFinishedBulkTestRow).length,
  };
}

export default function BulkConnectivityTest({
  onTaskFinished,
  run = runBulkConnectivityTests,
}: Pick<BulkTestDependencies, "onTaskFinished"> & {
  run?: typeof runBulkConnectivityTests;
}) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [canTest, setCanTest] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [devices, setDevices] = useState<TestableDevice[]>([]);
  const [rows, setRows] = useState<BulkTestRow[]>([]);
  const [running, setRunning] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [queueWaitMs, setQueueWaitMs] = useState(0);
  const [queueDeadline, setQueueDeadline] = useState<number | null>(null);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [clock, setClock] = useState(() => Date.now());
  const [showAll, setShowAll] = useState(false);
  const stopRef = useRef(false);
  const activeRef = useRef(false);
  const dialogRef = useRef<HTMLDivElement>(null);
  const confirmRef = useRef<HTMLButtonElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    let active = true;
    void api.me().then((identity) => {
      if (active) setCanTest(identity.permissions.includes("device.test"));
    }).catch(() => {
      if (active) setCanTest(false);
    });
    return () => {
      active = false;
      activeRef.current = false;
      stopRef.current = true;
    };
  }, []);

  useEffect(() => {
    if (!open) return;
    const previousFocus = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const focusTarget = running ? cancelRef.current : confirmRef.current;
    focusTarget?.focus();
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
        return;
      }
      if (event.key !== "Tab") return;
      const focusable = dialogRef.current?.querySelectorAll<HTMLElement>(
        'button:not(:disabled), a[href], [tabindex="0"]',
      );
      if (!focusable?.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previousOverflow;
      previousFocus?.focus();
    };
  }, [open, running]);

  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => {
      const now = Date.now();
      setClock(now);
      setQueueWaitMs(queueDeadline ? Math.max(0, queueDeadline - now) : 0);
    }, 200);
    return () => window.clearInterval(timer);
  }, [running, queueDeadline]);

  function updateRow(next: BulkTestRow) {
    if (!activeRef.current) return;
    setRows((current) => {
      const found = current.some((row) => row.device.id === next.device.id);
      return found
        ? current.map((row) => (row.device.id === next.device.id ? next : row))
        : [...current, next];
    });
  }

  async function prepare() {
    if (loading) return;
    if (running) {
      setOpen(true);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const inventory: TestableDevice[] = [];
      let offset = 0;
      let total = 0;
      do {
        const response = await api.listDevices({ limit: "200", offset: String(offset) });
        inventory.push(...response.items);
        total = response.page.total;
        offset += response.items.length;
      } while (inventory.length < total && offset < total);
      setDevices(inventory);
      setRows(inventory.map((device) => ({ device, status: "pending" })));
      activeRef.current = true;
      stopRef.current = false;
      setStopping(false);
      setShowAll(false);
      setQueueWaitMs(0);
      setQueueDeadline(null);
      setOpen(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load the device inventory");
    } finally {
      setLoading(false);
    }
  }

  async function start() {
    if (running || activeRef.current === false) return;
    setRunning(true);
    setStartedAt(Date.now());
    setClock(Date.now());
    setQueueWaitMs(0);
    setError(null);
    try {
      await run(devices, updateRow, () => stopRef.current, {
        onQueueWait: (milliseconds) => {
          setQueueWaitMs(milliseconds);
          setQueueDeadline(milliseconds > 0 ? Date.now() + milliseconds : null);
        },
        onTaskFinished,
      });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The connectivity test run stopped unexpectedly");
    } finally {
      if (activeRef.current) {
        setRunning(false);
        setStopping(false);
      }
    }
  }

  const eligibleCount = partitionConnectivityTargets(devices).eligible.length;
  const summary = summarizeBulkTestRows(rows);
  const isSettled = !running && rows.some((row) => row.status !== "pending");
  const activeRow = liveRowOrder(rows, true).find(isActiveBulkTestRow);
  const displayedRows = showAll || !running ? rows : liveRowOrder(rows.filter((row) => row.status !== "pending"), running);
  const progressPercent = devices.length ? Math.round((summary.finished / devices.length) * 100) : 0;
  const queuePercent = eligibleCount ? Math.round((summary.started / eligibleCount) * 100) : 0;
  const elapsedSeconds = startedAt ? Math.max(0, Math.floor((clock - startedAt) / 1000)) : 0;
  const elapsedLabel = `${Math.floor(elapsedSeconds / 60)}:${String(elapsedSeconds % 60).padStart(2, "0")}`;

  return (
    <>
      <button
        className="btn btn-secondary"
        type="button"
        onClick={prepare}
        disabled={loading || !canTest}
        title={!canTest ? "Requires the device.test permission" : running ? "View live connectivity test progress" : "Test all eligible inventory devices"}
      >
        {loading ? "Loading inventory…" : running ? `View live test · ${summary.finished}/${devices.length}` : "Test all connectivity"}
      </button>
      {error && !open && <span className="errorbox bulk-test-page-error" role="alert">{error}</span>}

      {open && (
        <div className="bulk-test-backdrop" onClick={() => setOpen(false)}>
          <div
            ref={dialogRef}
            className="card bulk-test-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="bulk-test-title"
            aria-describedby="bulk-test-description"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="bulk-test-heading">
              <div>
                <h2 id="bulk-test-title">Test all device connectivity</h2>
                <p id="bulk-test-description" className="small muted">
                  Read-only connectivity and facts checks using each device’s existing credential profile.
                  No configuration changes.
                </p>
              </div>
              <button className="bulk-test-close" type="button" aria-label={running ? "Minimize connectivity test; tests continue" : "Close connectivity test results"} title={running ? "Minimize; tests continue in the background" : "Close"} onClick={() => setOpen(false)}>×</button>
            </div>

            <div className="bulk-test-summary" aria-label="Connectivity result summary">
              <span className="bulk-test-metric"><strong>{eligibleCount}</strong> to test</span>
              <span className="bulk-test-metric bulk-test-metric-success"><strong>{summary.succeeded}</strong> connected</span>
              <span className="bulk-test-metric bulk-test-metric-failed"><strong>{summary.failed}</strong> failed / attention</span>
              <span className="bulk-test-metric"><strong>{devices.length - eligibleCount}</strong> skipped</span>
            </div>

            {running ? (
              <div className="bulk-test-live-panel">
                <div className="bulk-test-live-heading">
                  <div className="bulk-test-live-state">
                    <ActivityIcon active />
                    <div>
                      <span className="bulk-test-live-label">{stopping ? "Finishing started tests" : activeRow ? "Testing now" : "Waiting to start next test"}</span>
                      <strong className="bulk-test-current-device" aria-live="polite">
                        {stopping && !activeRow ? "No new device tests will start" : activeRow?.device.hostname ?? "Rate-limit spacing between devices"}
                      </strong>
                    </div>
                  </div>
                  <div className="bulk-test-elapsed"><span className="bulk-test-live-dot" />Live <span className="mono">{elapsedLabel}</span></div>
                </div>
                <div className="bulk-test-progress">
                  <div className="bulk-test-progress-label">
                    <span>Tested</span>
                    <strong>{summary.started} of {eligibleCount} <span>{queuePercent}%</span></strong>
                  </div>
                  <div className="progress" role="progressbar" aria-label="Device tests started" aria-valuemin={0} aria-valuemax={eligibleCount} aria-valuenow={summary.started}>
                    <span style={{ width: `${queuePercent}%` }} />
                  </div>
                  <div className="bulk-test-progress-label">
                    <span>Checked</span>
                    <strong>{summary.finished} of {devices.length} <span>{progressPercent}%</span></strong>
                  </div>
                  <div className="progress bulk-test-checked-progress" role="progressbar" aria-label="Connectivity test results received" aria-valuemin={0} aria-valuemax={devices.length} aria-valuenow={summary.finished}>
                    <span style={{ width: `${progressPercent}%` }} />
                  </div>
                </div>
                <p className="small muted bulk-test-next-action" role="status">
                  {stopping
                    ? "New tests stopped. Started tasks continue to their final result."
                    : queueWaitMs > 0
                      ? `Next device in ${(queueWaitMs / 1000).toFixed(1)}s · paced to stay within 30 tests/minute`
                      : activeRow
                        ? `${activeRow.message}. Results appear as soon as each test completes.`
                        : "Preparing the next read-only test…"}
                </p>
              </div>
            ) : (
              <p className="small muted">
                {isSettled
                  ? `${summary.succeeded} connected, ${summary.failed} failed or need attention, and ${devices.length - eligibleCount} skipped. Open a task for detailed evidence.`
                  : `About ${Math.max(1, Math.ceil(((eligibleCount - 1) * CONNECTIVITY_TEST_INTERVAL_MS) / 60000))} minutes to start all tests, plus connection time. You can minimize this window during the run.`}
              </p>
            )}

            {error && <div className="errorbox" role="alert">{error}</div>}
            <div className="bulk-test-results-heading">
              <h3>{running && !showAll ? "Live activity" : "Device results"}</h3>
              {running && <button className="bulk-test-view-toggle" type="button" onClick={() => setShowAll((value) => !value)}>{showAll ? "Show live activity" : `View all ${devices.length} devices`}</button>}
            </div>
            <div className="bulk-test-results">
              {running && !showAll && displayedRows.length === 0 ? (
                <div className="bulk-test-waiting"><ActivityIcon active /><strong>Starting the first device test…</strong><span>Live activity will appear here.</span></div>
              ) : (
                <table className="table">
                  <caption className="sr-only">Per-device connectivity test status</caption>
                  <thead><tr><th>Device</th><th>Status</th><th>Result / details</th></tr></thead>
                  <tbody>
                    {displayedRows.map((row) => {
                      const active = isActiveBulkTestRow(row);
                      const failed = ["failed", "partial", "not_queued", "poll_error"].includes(row.status);
                      return (
                        <tr key={row.device.id} className={active ? "bulk-test-active-row" : row.status === "success" ? "bulk-test-success-row" : failed ? "bulk-test-failed-row" : ""}>
                          <td><Link className="link bulk-test-device-name" href={`/devices/${row.device.id}`}>{row.device.hostname}</Link></td>
                          <td><span className={`status bulk-test-row-status ${row.status === "success" ? "green" : failed ? "red" : active ? "blue" : "grey"}`}>{active && <ActivityIcon active />}{BULK_TEST_STATUS_LABELS[row.status]}</span></td>
                          <td className="small">
                            <span className="bulk-test-row-message">{row.message}</span>
                            {row.detail && <span className="bulk-test-row-detail">{row.detail}</span>}
                            {row.taskId && <Link className="link bulk-test-task-link" href={`/tasks/${row.taskId}`}>View task <span aria-hidden="true">↗</span></Link>}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>

            <div className="bulk-test-actions">
              {!running && !isSettled && (
                <button ref={cancelRef} className="btn btn-secondary" type="button" onClick={() => setOpen(false)}>Cancel</button>
              )}
              {running ? (
                <button
                  ref={cancelRef}
                  className="btn btn-secondary"
                  type="button"
                  disabled={stopping}
                  onClick={() => {
                    stopRef.current = true;
                    setStopping(true);
                  }}
                >
                  {stopping ? "Stopping…" : "Stop new tests"}
                </button>
              ) : isSettled || eligibleCount === 0 ? (
                <button ref={confirmRef} className="btn btn-primary" type="button" onClick={() => setOpen(false)}>Done</button>
              ) : (
                <button ref={confirmRef} className="btn btn-primary" type="button" disabled={eligibleCount === 0} onClick={start}>
                  Test {eligibleCount} devices
                </button>
              )}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
