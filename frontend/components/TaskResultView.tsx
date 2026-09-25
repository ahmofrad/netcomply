"use client";

import { useState } from "react";
import type { TaskResultItem } from "@/lib/api";

type AnyRow = Record<string, unknown>;

export default function TaskResultView({ item }: { item: TaskResultItem }) {
  if (item.status === "FAILED" || item.result_type === "error") {
    return (
      <div className="errorbox" style={{ marginTop: 8 }}>
        {(item.data.message as string) ?? (item.data.error_code as string) ?? "Failed"}
      </div>
    );
  }
  switch (item.result_type) {
    case "interface_errors":
      return <InterfaceErrorsTable rows={(item.data.interfaces as AnyRow[]) ?? []} />;
    case "interfaces":
      return <InterfacesTable rows={(item.data.interfaces as AnyRow[]) ?? []} />;
    case "users":
      return <UsersTable rows={(item.data.users as AnyRow[]) ?? []} />;
    case "facts":
      return <FactsCard facts={(item.data.facts as AnyRow) ?? {}} />;
    case "cli_output":
      return <CliOutput command={(item.data.command as string) ?? ""} output={(item.data.output as string) ?? ""} />;
    case "config":
      return <CliOutput command="show running-config" output={(item.data.config as string) ?? ""} />;
    case "backup":
      return (
        <div className="infobox" style={{ marginTop: 8 }}>
          Config backed up &middot; snapshot <span className="mono">{String(item.data.snapshot_id).slice(0, 8)}</span>
          {" "}&middot; hash <span className="mono">{String(item.data.config_hash).slice(0, 12)}…</span>
        </div>
      );
    default:
      return null;
  }
}

function InterfaceErrorsTable({ rows }: { rows: AnyRow[] }) {
  const withErrors = rows.filter((r) => Number(r.total_errors ?? 0) > 0);
  const clean = rows.length - withErrors.length;
  return (
    <div style={{ marginTop: 8 }}>
      <p className="small muted" style={{ margin: "0 0 6px" }}>
        <b>{rows.length}</b> interfaces checked &middot;{" "}
        <span className={withErrors.length ? "danger-text" : ""}>
          {withErrors.length} with errors
        </span>{" "}
        &middot; {clean} clean
      </p>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Interface</th>
              <th>Description</th>
              <th>Input errors</th>
              <th>CRC</th>
              <th>Output errors</th>
              <th>Total</th>
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, 15).map((iface) => (
              <tr key={String(iface.short_name)}>
                <td>{String(iface.short_name)}</td>
                <td>{iface.description ? String(iface.description) : "—"}</td>
                <td>{String(iface.input_errors)}</td>
                <td>{String(iface.crc_errors)}</td>
                <td>{String(iface.output_errors)}</td>
                <td>
                  <b className={Number(iface.total_errors) > 0 ? "danger-text" : ""}>
                    {String(iface.total_errors)}
                  </b>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function InterfacesTable({ rows }: { rows: AnyRow[] }) {
  const [showAll, setShowAll] = useState(false);
  const hasDownSince = rows.some((r) => r.state_since);
  const PREVIEW = 10;
  const visible = showAll ? rows : rows.slice(0, PREVIEW);
  const downCount = rows.filter((r) => r.oper_status === "down").length;
  const upCount = rows.filter((r) => r.oper_status === "up").length;
  return (
    <div style={{ marginTop: 8 }}>
      <p className="small muted" style={{ margin: "0 0 6px" }}>
        <b>{rows.length}</b> interface{rows.length === 1 ? "" : "s"} &middot;{" "}
        <span className="danger-text">{downCount} down</span> &middot; {upCount} up
      </p>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Interface</th>
              <th>Description</th>
              <th>Admin</th>
              <th>Oper</th>
              <th>VLAN</th>
              {hasDownSince && <th>Down since</th>}
            </tr>
          </thead>
          <tbody>
            {visible.map((iface) => (
              <tr key={String(iface.short_name)}>
                <td>{String(iface.short_name)}</td>
                <td>{iface.description ? String(iface.description) : "—"}</td>
                <td>{String(iface.admin_status)}</td>
                <td>{String(iface.oper_status)}</td>
                <td>{iface.access_vlan ? String(iface.access_vlan) : "—"}</td>
                {hasDownSince && (
                  <td className="small muted">
                    {iface.state_since
                      ? `${Math.floor((Date.now() - Date.parse(String(iface.state_since))) / 86400000)}d`
                      : "—"}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length > PREVIEW && (
        <button
          className="small link"
          style={{ background: "none", border: 0, cursor: "pointer", padding: "6px 0 0" }}
          onClick={() => setShowAll(!showAll)}
        >
          {showAll ? "Show fewer ▴" : `Show all ${rows.length} rows ▾`}
        </button>
      )}
    </div>
  );
}

function UsersTable({ rows }: { rows: AnyRow[] }) {
  return (
    <div className="table-wrap" style={{ marginTop: 8 }}>
      <table className="table">
        <thead>
          <tr>
            <th>Username</th>
            <th>Privilege</th>
            <th>Credential</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((u) => (
            <tr key={String(u.username)}>
              <td>{String(u.username)}</td>
              <td>{String(u.privilege)}</td>
              <td>{u.secret_type ? `type ${u.secret_type}` : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FactsCard({ facts }: { facts: AnyRow }) {
  return (
    <div className="grid grid-4" style={{ marginTop: 8 }}>
      <div className="summary-box">
        <strong>{String(facts.model ?? "—")}</strong>
        <small>Model</small>
      </div>
      <div className="summary-box">
        <strong>{String(facts.os_version ?? "—")}</strong>
        <small>Software</small>
      </div>
      <div className="summary-box">
        <strong className="mono" style={{ fontSize: 14 }}>{String(facts.serial_number ?? "—")}</strong>
        <small>Serial</small>
      </div>
      <div className="summary-box">
        <strong>
          {facts.uptime_seconds
            ? `${Math.floor(Number(facts.uptime_seconds) / 86400)}d`
            : "—"}
        </strong>
        <small>Uptime</small>
      </div>
    </div>
  );
}

function CliOutput({ command, output }: { command: string; output: string }) {
  return (
    <div className="console" style={{ marginTop: 8 }}>
      {command && <div className="small muted" style={{ marginBottom: 6 }}>$ {command}</div>}
      {output}
    </div>
  );
}
