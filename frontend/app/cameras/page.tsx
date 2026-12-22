"use client";

import { useEffect, useMemo, useState } from "react";
import EmptyState from "@/components/EmptyState";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import PageHeader from "@/components/PageHeader";
import {
  api,
  type CameraCooldown,
  type CameraHealthItem,
  type CameraHealthResponse,
  type CameraLinksResponse,
  type CameraThresholds,
  type CameraUnreadReport,
  type Site,
} from "@/lib/api";

const THRESHOLD_FIELDS: { key: string; label: string }[] = [
  { key: "cert_warning_days", label: "Certificate warning days" },
  { key: "storage_min_free_percent", label: "Minimum free storage %" },
  { key: "clock_drift_seconds", label: "Clock drift limit (seconds)" },
  { key: "cpu_warn_percent", label: "CPU warning %" },
  { key: "memory_warn_percent", label: "Memory warning %" },
  { key: "retention_warn_days", label: "Retention warning days" },
];

function statusClass(status: string): string {
  if (status === "ok") return "status green";
  if (status === "warning") return "status amber";
  if (status === "critical") return "status red";
  return "status grey";
}

function fmtBytes(value: unknown): string {
  if (typeof value !== "number") return "—";
  if (value >= 1024 ** 3) return `${(value / 1024 ** 3).toFixed(1)} GiB`;
  if (value >= 1024 ** 2) return `${(value / 1024 ** 2).toFixed(1)} MiB`;
  return `${value} B`;
}

function fmtTimestamp(value: string | null): string {
  if (!value) return "—";
  return value.slice(0, 19).replace("T", " ");
}

function fmtRemaining(seconds: number): string {
  if (seconds <= 0) return "—";
  const minutes = Math.floor(seconds / 60);
  return `${minutes}m ${seconds % 60}s`;
}

function csvEscape(value: unknown): string {
  const text = value === null || value === undefined ? "" : String(value);
  return `"${text.replaceAll('"', '""')}"`;
}

export default function CamerasPage() {
  const [health, setHealth] = useState<CameraHealthResponse | null>(null);
  const [links, setLinks] = useState<CameraLinksResponse | null>(null);
  const [unread, setUnread] = useState<CameraUnreadReport | null>(null);
  const [cooldowns, setCooldowns] = useState<CameraCooldown[] | null>(null);
  const [clearingCooldown, setClearingCooldown] = useState<string | null>(null);
  const [sites, setSites] = useState<Site[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState("");
  const [site, setSite] = useState("");
  const [search, setSearch] = useState("");
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [permissions, setPermissions] = useState<string[]>([]);
  const [sweeping, setSweeping] = useState(false);
  const [thresholdScope, setThresholdScope] = useState("global");
  const [thresholds, setThresholds] = useState<CameraThresholds | null>(null);
  const [thresholdValues, setThresholdValues] = useState<Record<string, string>>({});
  const [savingThresholds, setSavingThresholds] = useState(false);

  const canTest = permissions.includes("device.test");
  const canUpdate = permissions.includes("device.update");

  async function refreshHealth() {
    setLoading(true);
    setError(null);
    try {
      const params: Record<string, string> = { limit: "200" };
      if (status) params.status = status;
      if (site) params.site = site;
      if (search.trim()) params.search = search.trim();
      if (unreadOnly) params.unread_only = "true";
      const [res, linkRes, unreadRes, cooldownRes] = await Promise.all([
        api.listCameraHealth(params),
        api.listCameraLinks().catch(() => null),
        api.getCameraUnreadReport().catch(() => null),
        api.listCameraCooldowns().catch(() => null),
      ]);
      setHealth(res);
      if (linkRes) setLinks(linkRes);
      if (unreadRes) setUnread(unreadRes);
      if (cooldownRes) setCooldowns(cooldownRes.items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load camera health");
    } finally {
      setLoading(false);
    }
  }

  async function loadThresholds(scope: string) {
    try {
      const res = await api.getCameraThresholds(
        scope === "global" ? undefined : { device_id: scope }
      );
      setThresholds(res);
      const values: Record<string, string> = {};
      for (const field of THRESHOLD_FIELDS) {
        values[field.key] = String(res.thresholds[field.key] ?? "");
      }
      setThresholdValues(values);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load thresholds");
    }
  }

  useEffect(() => {
    api
      .me()
      .then((me) => setPermissions(me.permissions))
      .catch(() => setPermissions([]));
    api
      .listSites()
      .then(setSites)
      .catch(() => setSites([]));
    void refreshHealth();
    void loadThresholds("global");
    // Initial load only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function runSweep() {
    setSweeping(true);
    setError(null);
    setNotice(null);
    try {
      const ids = Array.from(selected);
      const result = await api.runCameraSweep(
        ids.length > 0
          ? { device_ids: ids }
          : { ...(site ? { site } : {}), device_types: ["camera", "nvr"] }
      );
      setNotice(`Sweep queued (${result.id.slice(0, 8)}). Refresh after it completes.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to queue camera sweep");
    } finally {
      setSweeping(false);
    }
  }

  async function decideLink(id: string, action: "confirm" | "dismiss") {
    setError(null);
    try {
      if (action === "confirm") await api.confirmCameraLink(id);
      else await api.dismissCameraLink(id);
      await refreshHealth();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to update camera link");
    }
  }

  async function clearCooldown(host: string) {
    setClearingCooldown(host);
    setError(null);
    setNotice(null);
    try {
      await api.clearCameraCooldown(host);
      setNotice(`Cooldown cleared for ${host}.`);
      await refreshHealth();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to clear camera cooldown");
    } finally {
      setClearingCooldown(null);
    }
  }

  async function saveThresholds() {
    setSavingThresholds(true);
    setError(null);
    setNotice(null);
    try {
      const payload: Record<string, number | string | null> = {};
      for (const field of THRESHOLD_FIELDS) {
        const raw = thresholdValues[field.key];
        if (raw !== undefined && raw !== "") payload[field.key] = Number(raw);
      }
      if (thresholdScope !== "global") payload.device_id = thresholdScope;
      const res = await api.putCameraThresholds(payload);
      setThresholds(res);
      setNotice(`Thresholds saved for ${res.scope_key}.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save thresholds");
    } finally {
      setSavingThresholds(false);
    }
  }

  function exportCsv() {
    if (!health) return;
    const header = [
      "hostname",
      "ip",
      "type",
      "site",
      "status",
      "observed_at",
      "unread",
      "changes",
      "upstream",
      "checks",
    ];
    const rows = health.items.map((item) => [
      item.device.hostname,
      item.device.management_ip,
      item.device.device_type,
      item.device.site ?? "",
      item.status,
      item.observed_at ?? "",
      item.unread.join(";"),
      item.changes.map((c) => `${c.field}: ${String(c.from)} -> ${String(c.to)}`).join(";"),
      item.network_context?.message ?? "",
      item.checks
        .map((c) => `${c.id}=${c.status}:${c.message}`)
        .join(";"),
    ]);
    const csv = [header, ...rows]
      .map((row) => row.map(csvEscape).join(","))
      .join("\r\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "camera-health.csv";
    anchor.click();
    URL.revokeObjectURL(url);
  }

  function toggleSelected(id: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  const allSelected = useMemo(() => {
    if (!health || health.items.length === 0) return false;
    return health.items.every((item) => selected.has(item.device.id));
  }, [health, selected]);

  function toggleAll() {
    if (!health) return;
    setSelected(allSelected ? new Set() : new Set(health.items.map((i) => i.device.id)));
  }

  function renderAlerts(item: CameraHealthItem) {
    const issues = item.checks.filter(
      (c) => c.status === "warning" || c.status === "critical"
    );
    return issues.slice(0, 3).map((check) => (
      <div key={check.id} className="small">
        <span className={statusClass(check.status)}>{check.status}</span>{" "}
        {check.message}
      </div>
    ));
  }

  return (
    <>
      <PageHeader
        title="Cameras"
        subtitle="Fleet camera and NVR health, recording retention, changes, and read-only link discovery."
        actions={
          <div className="flex" style={{ gap: 8 }}>
            <button className="btn btn-secondary" onClick={exportCsv} disabled={!health}>
              Export CSV
            </button>
            {canTest && (
              <button className="btn btn-primary" onClick={runSweep} disabled={sweeping}>
                {sweeping ? "Queueing…" : selected.size ? `Sweep selected (${selected.size})` : "Sweep cameras"}
              </button>
            )}
          </div>
        }
      />

      {error && <ErrorAlert message={error} />}
      {notice && <div className="card panel mb-4 small">{notice}</div>}

      {health && (
        <section className="card panel mb-6" aria-label="Camera fleet filters">
          <div className="flex" style={{ gap: 12, flexWrap: "wrap", alignItems: "end" }}>
            <label className="field">
              Status
              <select className="select" value={status} onChange={(e) => setStatus(e.target.value)}>
                <option value="">All statuses</option>
                <option value="ok">OK</option>
                <option value="warning">Warning</option>
                <option value="critical">Critical</option>
                <option value="unknown">Unknown</option>
              </select>
            </label>
            <label className="field">
              Site
              <select className="select" value={site} onChange={(e) => setSite(e.target.value)}>
                <option value="">All sites</option>
                {sites.map((s) => (
                  <option key={s.id} value={s.name}>
                    {s.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="field" style={{ minWidth: 200 }}>
              Search
              <input
                className="input"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Hostname, vendor, or model"
              />
            </label>
            <label className="field">
              <span>
                <input
                  type="checkbox"
                  className="mr-2"
                  checked={unreadOnly}
                  onChange={(e) => setUnreadOnly(e.target.checked)}
                />
                Unread only
              </span>
            </label>
            <button className="btn btn-secondary" onClick={() => void refreshHealth()}>
              Apply filters
            </button>
          </div>
          <div className="flex mt-4" style={{ gap: 16, flexWrap: "wrap" }}>
            <span className="status green">OK {health.summary.ok}</span>
            <span className="status amber">Warning {health.summary.warning}</span>
            <span className="status red">Critical {health.summary.critical}</span>
            <span className="status grey">Unknown {health.summary.unknown}</span>
            <span className="badge">Unread {health.summary.with_unread}</span>
            <span className="badge">Never observed {health.summary.never_observed}</span>
            <span className="badge">Proposed links {health.proposed_links}</span>
            <span className="small muted">Showing {health.items.length} of {health.total}</span>
          </div>
        </section>
      )}

      <section className="card panel">
        {loading && health === null && <LoadingSkeleton />}
        {health !== null && health.items.length === 0 && (
          <EmptyState
            title="No cameras match"
            hint="Add a camera or NVR, or clear the filters. Run a sweep to collect health evidence."
          />
        )}
        {health !== null && health.items.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>
                    <input
                      type="checkbox"
                      aria-label="Select all cameras"
                      checked={allSelected}
                      onChange={toggleAll}
                    />
                  </th>
                  <th>Device</th>
                  <th>Status</th>
                  <th>Streams / storage</th>
                  <th>Recording / retention</th>
                  <th>Changes / upstream</th>
                  <th>Issues</th>
                </tr>
              </thead>
              <tbody>
                {health.items.map((item) => (
                  <tr key={item.device.id}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`Select ${item.device.hostname}`}
                        checked={selected.has(item.device.id)}
                        onChange={() => toggleSelected(item.device.id)}
                      />
                    </td>
                    <td>
                      <b>{item.device.hostname}</b>
                      <div className="small muted mono">
                        {item.device.management_ip} · {item.device.device_type} ·{" "}
                        {item.device.platform}
                      </div>
                      <div className="small muted">
                        {item.device.site || "No site"} · {item.device.vendor}
                      </div>
                    </td>
                    <td>
                      <span className={statusClass(item.status)}>{item.status}</span>
                      <div className="small muted">
                        {item.observed_at ? item.observed_at.slice(0, 19).replace("T", " ") : "Never observed"}
                      </div>
                      <div className="small muted">
                        Health: {item.health_status || "unknown"}
                      </div>
                    </td>
                    <td className="small">
                      <div>
                        Streams: {item.enabled_stream_count}/{item.stream_count} enabled
                      </div>
                      <div>
                        Storage: {item.storage_total} device(s), {item.storage_problems} problem(s)
                      </div>
                      <div>
                        CPU: {item.cpu_usage_percent ?? "—"}% · Memory:{" "}
                        {item.memory_usage_percent ?? "—"}%
                      </div>
                    </td>
                    <td className="small">
                      <div>
                        Recording:{" "}
                        {item.recording?.available
                          ? item.recording.recording === true
                            ? "active"
                            : item.recording.recording === false
                              ? "inactive"
                              : "reported"
                          : item.recording?.message || "not available"}
                      </div>
                      <div>
                        Retention:{" "}
                        {item.retention?.available &&
                        item.retention.estimated_days_left !== null &&
                        item.retention.estimated_days_left !== undefined
                          ? `${item.retention.estimated_days_left} day(s) left`
                          : item.retention?.message || "not available"}
                      </div>
                    </td>
                    <td className="small">
                      {item.changes.length === 0 ? (
                        <div className="muted">No change from previous sweep</div>
                      ) : (
                        item.changes.slice(0, 4).map((change) => (
                          <div key={change.field}>
                            {change.field}: {String(change.from)} → {String(change.to)}
                          </div>
                        ))
                      )}
                      <div className="muted mt-2">{item.network_context?.message}</div>
                    </td>
                    <td className="small">
                      {item.unread.length > 0 && (
                        <div className="flex wrap mb-2" style={{ gap: 6 }}>
                          {item.unread.map((field) => (
                            <span key={field} className="badge">
                              unread: {field}
                            </span>
                          ))}
                        </div>
                      )}
                      {renderAlerts(item)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {links &&
        (links.proposed.length > 0 ||
          links.orphan_channels.length > 0 ||
          (links.drift_channels?.length ?? 0) > 0) && (
        <section className="card panel mt-6">
          <h2 className="card-title">NVR link discovery</h2>
          {links.proposed.filter((p) => p.id).length > 0 && (
            <div className="table-wrap mt-3">
              <table className="table">
                <thead>
                  <tr>
                    <th>NVR</th>
                    <th>Proposed camera</th>
                    <th>Channel</th>
                    <th>Evidence</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {links.proposed
                    .filter((p) => p.id)
                    .map((proposal) => (
                      <tr key={proposal.id}>
                        <td>{proposal.nvr.hostname}</td>
                        <td>{proposal.camera.hostname}</td>
                        <td className="mono">{proposal.channel_id || "—"}</td>
                        <td className="small mono">
                          {String(proposal.evidence?.matched_by || "")}{" "}
                          {String(proposal.evidence?.source_ip || "")}
                        </td>
                        <td className="nowrap">
                          {canUpdate && (
                            <>
                              <button
                                className="btn btn-primary"
                                onClick={() => void decideLink(proposal.id, "confirm")}
                              >
                                Confirm
                              </button>{" "}
                              <button
                                className="btn btn-secondary"
                                onClick={() => void decideLink(proposal.id, "dismiss")}
                              >
                                Dismiss
                              </button>
                            </>
                          )}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )}
          {links.orphan_channels.length > 0 && (
            <div className="mt-4">
              <h3 className="small">Orphan NVR channels</h3>
              <div className="small muted">
                {links.orphan_channels
                  .slice(0, 20)
                  .map(
                    (row) =>
                      `${row.nvr.hostname} ch ${String(row.channel.channel_id || "?")}: ${
                        String(row.channel.name || row.channel.source_ip || "unmatched")
                      }`
                  )
                  .join(" · ")}
              </div>
            </div>
          )}
          {(links.drift_channels?.length ?? 0) > 0 && (
            <div className="mt-4">
              <h3 className="small">Channel link drift</h3>
              <div className="small muted">
                {links.drift_channels
                  ?.slice(0, 20)
                  .map(
                    (row) =>
                      `${row.nvr.hostname} camera now on ch ${String(
                        row.channel.channel_id || "?"
                      )} (linked ch ${String(row.channel.expected_channel_id || "?")})`
                  )
                  .join(" · ")}
              </div>
            </div>
          )}
        </section>
      )}

      {unread && (
        <section className="card panel mt-6">
          <h2 className="card-title">Fleet unread and unsupported report</h2>
          <p className="small muted">
            Devices covered: {unread.summary.devices_covered} · with unread data:{" "}
            {unread.summary.devices_with_unread} · unsupported devices:{" "}
            {unread.summary.unsupported_device_count}
          </p>
          {unread.unread_fields.length > 0 && (
            <div className="table-wrap mt-3">
              <table className="table">
                <thead>
                  <tr>
                    <th>Unread field</th>
                    <th>Devices</th>
                    <th>Device names</th>
                  </tr>
                </thead>
                <tbody>
                  {unread.unread_fields.map((field) => (
                    <tr key={field.field}>
                      <td className="mono">{field.field}</td>
                      <td>{field.device_count}</td>
                      <td className="small">{field.devices.join(", ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {unread.unsupported_devices.length > 0 && (
            <div className="mt-4 small">
              {unread.unsupported_devices.map((row) => (
                <div key={row.device.id}>
                  <b>{row.device.hostname}</b> ({row.device.platform}):{" "}
                  {row.missing_capabilities.join(", ")}
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {cooldowns !== null && (
        <section className="card panel mt-6" aria-label="Camera login cooldowns">
          <h2 className="card-title">Camera login cooldowns</h2>
          <p className="small muted">
            Shared login cooldowns from failed camera or NVR authentication. Active entries
            block new requests until the time shown.
          </p>
          {cooldowns.length === 0 ? (
            <p className="small muted mt-3">No camera login cooldowns.</p>
          ) : (
            <div className="table-wrap mt-3">
              <table className="table">
                <thead>
                  <tr>
                    <th>Host</th>
                    <th>State</th>
                    <th>Blocked until</th>
                    <th>Remaining</th>
                    <th>Failures</th>
                    <th>Last failure</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {cooldowns.map((row) => (
                    <tr key={row.host}>
                      <td className="mono">{row.host}</td>
                      <td>
                        <span className={row.active ? "status amber" : "status grey"}>
                          {row.active ? "active" : "expired"}
                        </span>
                      </td>
                      <td className="small">{fmtTimestamp(row.blocked_until)}</td>
                      <td className="small">
                        {row.active ? fmtRemaining(row.remaining_seconds) : "—"}
                      </td>
                      <td>{row.failure_count}</td>
                      <td className="small">{fmtTimestamp(row.last_failure_at)}</td>
                      <td className="nowrap">
                        <button
                          className="btn btn-danger btn-compact"
                          onClick={() => void clearCooldown(row.host)}
                          disabled={!canUpdate || clearingCooldown === row.host}
                        >
                          {clearingCooldown === row.host ? "Clearing…" : "Clear"}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      <section className="card panel mt-6">
        <h2 className="card-title">Check thresholds</h2>
        <p className="small muted">
          Global defaults can be overridden per device here or per site through the API.
          Overrides apply on the next camera sweep.
        </p>
        <div className="flex mt-3" style={{ gap: 12, flexWrap: "wrap", alignItems: "end" }}>
          <label className="field" style={{ minWidth: 260 }}>
            Scope
            <select
              className="select"
              value={thresholdScope}
              onChange={(e) => {
                setThresholdScope(e.target.value);
                void loadThresholds(e.target.value);
              }}
            >
              <option value="global">Global defaults</option>
              {health?.items.map((item) => (
                <option key={item.device.id} value={item.device.id}>
                  Device: {item.device.hostname}
                </option>
              ))}
            </select>
          </label>
          {THRESHOLD_FIELDS.map((field) => (
            <label key={field.key} className="field" style={{ width: 170 }}>
              {field.label}
              <input
                className="input"
                type="number"
                min={0}
                step="any"
                value={thresholdValues[field.key] ?? ""}
                onChange={(e) =>
                  setThresholdValues((prev) => ({ ...prev, [field.key]: e.target.value }))
                }
              />
            </label>
          ))}
        </div>
        {thresholds && (
          <p className="small muted mt-2">
            Effective:{" "}
            {THRESHOLD_FIELDS.map((f) => `${f.key}=${thresholds.thresholds[f.key]}`).join(" · ")}
          </p>
        )}
        <div className="approval-actions">
          <button
            className="btn btn-primary"
            onClick={() => void saveThresholds()}
            disabled={!canUpdate || savingThresholds}
          >
            {savingThresholds ? "Saving…" : "Save thresholds"}
          </button>
        </div>
      </section>
    </>
  );
}
