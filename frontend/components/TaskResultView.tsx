"use client";

import { useState } from "react";
import type { TaskResultItem } from "@/lib/api";
import NetboxImportResult from "@/components/NetboxImportResult";

type AnyRow = Record<string, unknown>;

export default function TaskResultView({ item }: { item: TaskResultItem }) {
  if (item.status === "FAILED" || item.result_type === "error") {
    return (
      <div className="errorbox mt-2">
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
    case "diagnostic_session":
      return <DiagnosticSessionView data={item.data} />;
    case "config":
      return <CliOutput command="show running-config" output={(item.data.config as string) ?? ""} />;
    case "backup":
      return (
        <div className="infobox mt-2">
          Config backed up &middot; snapshot <span className="mono">{String(item.data.snapshot_id).slice(0, 8)}</span>
          {" "}&middot; hash <span className="mono">{String(item.data.config_hash).slice(0, 12)}…</span>
        </div>
      );
    // Wave-1 reads render through a shared column-driven table.
    case "neighbors":
      return <GenericTable rows={item.data.neighbors} columns={NEIGHBOR_COLUMNS} />;
    case "vlans":
      return <GenericTable rows={item.data.vlans} columns={VLAN_COLUMNS} />;
    case "mac_entries":
      return <GenericTable rows={item.data.mac_entries} columns={MAC_COLUMNS} />;
    case "arp_entries":
      return <GenericTable rows={item.data.arp_entries} columns={ARP_COLUMNS} />;
    case "spanning_tree":
      return <GenericTable rows={item.data.ports} columns={STP_COLUMNS} />;
    case "resources":
      return <ResourcesCard resources={item.data.resources} />;
    case "environment":
      return <EnvironmentCard environment={item.data.environment} />;
    case "logs":
      return <GenericTable rows={item.data.logs} columns={LOG_COLUMNS} mono />;
    case "inventory":
      return <GenericTable rows={item.data.items} columns={INVENTORY_COLUMNS} />;
    case "stack":
      return <GenericTable rows={item.data.members} columns={STACK_COLUMNS} />;
    case "err_disabled":
      return <GenericTable rows={item.data.interfaces} columns={ERRDIS_COLUMNS} />;
    case "power":
      return <GenericTable rows={item.data.interfaces} columns={POWER_COLUMNS} />;
    case "interfaces":
      return <HealthSummaryTable rows={(item.data.interfaces as AnyRow[]) ?? []} />;
    case "clock":
      return <ClockCard clock={(item.data.clock as AnyRow) ?? {}} />;
    case "routes":
      return <GenericTable rows={item.data.routes} columns={ROUTE_COLUMNS} mono />;
    case "routing_neighbors":
      return <GenericTable rows={item.data.neighbors} columns={RN_COLUMNS} />;
    case "dhcp_bindings":
      return <GenericTable rows={item.data.bindings} columns={DHCP_COLUMNS} />;
    case "redundancy":
      return <GenericTable rows={item.data.groups} columns={REDUN_COLUMNS} />;
    case "config_diff":
      return <ConfigDiffView data={item.data} />;
    case "config_drift":
      return <ConfigDriftView data={item.data} />;
    case "ip_addresses":
      return <GenericTable rows={item.data.ip_addresses} columns={IP_ADDRESS_COLUMNS} mono />;
    case "firewall_filter_rules":
      return <GenericTable rows={item.data.filter_rules} columns={FIREWALL_FILTER_COLUMNS} />;
    case "firewall_nat_rules":
      return <GenericTable rows={item.data.nat_rules} columns={FIREWALL_NAT_COLUMNS} />;
    case "bridge_hosts":
      return <GenericTable rows={item.data.bridge_hosts} columns={BRIDGE_HOST_COLUMNS} mono />;
    case "ip_services":
      return <GenericTable rows={item.data.services} columns={IP_SERVICE_COLUMNS} />;
    case "camera_health":
      return (
        <>
          <GenericTable
            rows={[(item.data.camera_health as AnyRow) ?? {}]}
            columns={CAMERA_HEALTH_COLUMNS}
          />
          <UnreadNotice unread={item.data.unread} />
        </>
      );
    case "camera_streams":
      return (
        <>
          <GenericTable rows={item.data.camera_streams} columns={CAMERA_STREAM_COLUMNS} />
          <UnreadNotice unread={item.data.unread} />
        </>
      );
    case "camera_storage":
      return (
        <>
          <GenericTable rows={item.data.camera_storage} columns={CAMERA_STORAGE_COLUMNS} />
          <UnreadNotice unread={item.data.unread} />
        </>
      );
    case "camera_checks":
      return <CameraChecksView data={item.data} />;
    case "services":
      return <ServicesCard services={(item.data.services as AnyRow) ?? {}} />;
    case "port_security":
      return <GenericTable rows={item.data.port_security} columns={PORTSEC_COLUMNS} />;
    case "policies":
      return <GenericTable rows={item.data.policies} columns={POLICY_COLUMNS} />;
    case "aaa":
      return <AaaCard aaa={(item.data.aaa as AnyRow) ?? {}} />;
    case "span_sessions":
      return <GenericTable rows={item.data.sessions} columns={SPAN_COLUMNS} />;
    case "dot1x_sessions":
      return <GenericTable rows={item.data.sessions} columns={DOT1X_COLUMNS} mono />;
    case "transceivers":
      return <GenericTable rows={item.data.transceivers} columns={TRANSCEIVER_COLUMNS} />;
    case "vtp":
      return <VtpCard vtp={(item.data.vtp as AnyRow) ?? {}} />;
    case "bundles":
      return <BundlesTable rows={(item.data.bundles as AnyRow[]) ?? []} />;
    case "acls":
      return <AclsView acls={(item.data.acls as AnyRow[]) ?? []} />;
    case "vrfs":
      return <GenericTable rows={item.data.vrfs} columns={VRF_COLUMNS} />;
    case "license":
      return <LicenseCard license={(item.data.license as AnyRow) ?? {}} />;
    case "netbox_import":
      return <NetboxImportResult data={item.data} />;
    case "mcp_observation":
      return <McpObservationView data={item.data} />;
    case "firewall_policies":
      return <FirewallPoliciesTable rows={(item.data.firewall_policies as AnyRow[]) ?? []} />;
    case "ha_status":
      return <HaStatusCard ha={(item.data.ha_status as AnyRow) ?? {}} />;
    case "firewall_sessions":
      return <GenericTable rows={item.data.firewall_sessions} columns={SESSION_COLUMNS} mono />;
    case "policy_lookup":
      return <PolicyLookupCard lookup={(item.data.policy_lookup as AnyRow) ?? {}} />;
    case "vpn_tunnels":
      return <GenericTable rows={item.data.vpn_tunnels} columns={VPN_COLUMNS} />;
    case "vdoms":
      return <GenericTable rows={item.data.vdoms} columns={VDOM_COLUMNS} />;
    case "vips":
      return <GenericTable rows={item.data.vips} columns={VIP_COLUMNS} mono />;
    case "firewall_services":
      return <GenericTable rows={item.data.firewall_services} columns={FW_SERVICE_COLUMNS} mono />;
    case "fmg_adoms":
      return <GenericTable rows={item.data.fmg_adoms} columns={FMG_ADOM_COLUMNS} />;
    case "fmg_devices":
      return <GenericTable rows={item.data.fmg_devices} columns={FMG_DEVICE_COLUMNS} />;
    case "fmg_packages":
      return <GenericTable rows={item.data.fmg_packages} columns={FMG_PKG_COLUMNS} />;
    case "fmg_install_preview":
      return (
        <CliOutput
          command={`install preview ${String((item.data.fmg_install_preview as AnyRow)?.device ?? "")}`}
          output={String((item.data.fmg_install_preview as AnyRow)?.preview_text ?? "")}
        />
      );
    case "faz_devices":
      return <GenericTable rows={item.data.faz_devices} columns={FAZ_DEVICE_COLUMNS} />;
    case "faz_logs":
      return <GenericTable rows={item.data.faz_logs} columns={FAZ_LOG_COLUMNS} mono />;
    case "waf_virtual_servers":
      return <GenericTable rows={item.data.waf_virtual_servers} columns={WAF_VS_COLUMNS} />;
    case "waf_server_pools":
      return <WafPoolsView pools={(item.data.waf_server_pools as AnyRow[]) ?? []} />;
    case "waf_policies":
      return <GenericTable rows={item.data.waf_policies} columns={WAF_POLICY_COLUMNS} />;
    case "waf_certs":
      return <WafCertsTable rows={(item.data.waf_certs as AnyRow[]) ?? []} />;
    case "waf_attack_logs":
      return <GenericTable rows={item.data.waf_attack_logs} columns={WAF_ATTACK_LOG_COLUMNS} mono />;
    case "waf_traffic_logs":
      return <GenericTable rows={item.data.waf_traffic_logs} columns={WAF_TRAFFIC_LOG_COLUMNS} mono />;
    case "waf_ip_lists":
      return <GenericTable rows={item.data.waf_ip_lists} columns={WAF_IPLIST_COLUMNS} mono />;
    default:
      return null;
  }
}

function UnreadNotice({ unread }: { unread: unknown }) {
  const values = Array.isArray(unread) ? unread.map(String).filter(Boolean) : [];
  if (values.length === 0) return null;
  return (
    <div className="warnbox mt-2">
      Not reported: <span className="mono">{values.join(", ")}</span>. Unknown data is not shown as healthy.
    </div>
  );
}

function CameraChecksView({ data }: { data: Record<string, unknown> }) {
  const impact = (data.impact as AnyRow | undefined) ?? {};
  const available = data.available !== false;
  const checks = (Array.isArray(data.checks) ? data.checks : []) as AnyRow[];
  return (
    <div className="mt-2">
      {!available && (
        <p className="small muted">
          {String(data.message ?? "No camera observation is stored yet. Run a collection sweep first.")}
        </p>
      )}
      {available && (
        <p className="small muted mb-2">
          Latest observation: <span className="mono">{String(data.observed_at ?? "unknown")}</span>
        </p>
      )}
      {impact.message ? (
        <div className="infobox mb-2">
          <b>NVR impact:</b> {String(impact.message)}
        </div>
      ) : null}
      {checks.length > 0 && (
        <GenericTable rows={checks} columns={CAMERA_CHECK_COLUMNS} />
      )}
      <UnreadNotice unread={data.unread} />
    </div>
  );
}

function McpObservationView({ data }: { data: Record<string, unknown> }) {
  const envelope = data.data as Record<string, unknown> | undefined;
  const value = envelope?.structured ?? envelope ?? data;
  return (
    <div className="mt-2">
      <p className="small muted">
        External observation from <b className="mono">{String(data.server_name ?? "MCP")}</b>
        {" / "}<span className="mono">{String(data.tool ?? "tool")}</span>.
        Remote evidence is untrusted and was not executed as device instructions.
      </p>
      {data.tool === "netbox_rack_inventory" && isRecord(value) ? (
        <NetboxRackInventory rack={value} />
      ) : (
        <pre className="code-block whitespace-pre-wrap">{JSON.stringify(value, null, 2)}</pre>
      )}
      <p className="small muted">Responses are redacted and bounded before persistence.</p>
    </div>
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function NetboxRackInventory({ rack }: { rack: Record<string, unknown> }) {
  const meta = isRecord(rack.rack) ? rack.rack : {};
  const devices = Array.isArray(rack.devices) ? rack.devices.filter(isRecord) : [];
  const feeds = Array.isArray(rack.power_feeds) ? rack.power_feeds.filter(isRecord) : [];
  const sorted = [...devices].sort((a, b) => Number(b.position ?? 0) - Number(a.position ?? 0));
  return (
    <div className="mt-3">
      <div className="flex wrap gap-3 items-center">
        <h3 className="mb-0">{String(meta.name ?? "Rack")}</h3>
        <span className="status blue">{String(meta.site ?? "Unknown site")}</span>
        <span className="small muted">{String(meta.u_height ?? "—")}U · {devices.length} recorded items</span>
      </div>
      {feeds.map((feed, index) => {
        const description = String(feed.description ?? "No power measurement available");
        const utilization = description.match(/utilization\s+([\d.]+)%/i);
        const overCapacity = utilization !== null && Number(utilization[1]) > 100;
        return (
          <div key={index} className={overCapacity ? "errorbox mt-3" : "infobox mt-3"}>
            <strong>{overCapacity ? "Power capacity exceeded" : `Power feed ${String(feed.name ?? "")}`}</strong>
            <div className="small mt-1">{description}</div>
          </div>
        );
      })}
      <div className="table-wrap mt-3">
        <table className="table">
          <thead><tr><th>U</th><th>Device / resource</th><th>Role</th><th>Model</th><th>Serial</th></tr></thead>
          <tbody>
            {sorted.map((device, index) => (
              <tr key={`${String(device.name)}-${index}`}>
                <td className="mono">{device.position == null ? "—" : String(device.position)}</td>
                <td>{String(device.name ?? "—")}</td>
                <td>{String(device.role ?? "—")}</td>
                <td>{String(device.model ?? "—")}</td>
                <td className="mono">{String(device.serial || "—")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function FirewallPoliciesTable({ rows }: { rows: AnyRow[] }) {
  if (rows.length === 0) {
    return <p className="small muted mt-2">No firewall policies.</p>;
  }
  const join = (v: unknown) => (Array.isArray(v) ? v.join(", ") : String(v ?? "—"));
  return (
    <div className="mt-2">
      <p className="small muted mb-2">
        <b>{rows.length}</b> policies
      </p>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>ID</th>
              <th>Name</th>
              <th>Action</th>
              <th>From → To</th>
              <th>Src → Dst</th>
              <th>Services</th>
              <th>Security profiles</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, 25).map((p) => (
              <tr key={String(p.policy_id)}>
                <td className="mono">{String(p.policy_id)}</td>
                <td>{p.name ? String(p.name) : "—"}</td>
                <td>
                  <b className={p.action === "accept" ? "success-text" : "danger-text"}>
                    {String(p.action)}
                  </b>
                </td>
                <td className="mono">
                  {join(p.src_interfaces)} → {join(p.dst_interfaces)}
                </td>
                <td className="mono truncate-260">
                  {join(p.src_addresses)} → {join(p.dst_addresses)}
                </td>
                <td className="mono">{join(p.services)}</td>
                <td className="mono">
                  {p.utm_status ? (
                    p.av_profile ? (
                      <span className="success-text">AV: {String(p.av_profile)}</span>
                    ) : (
                      <span className="danger-text">No AV profile</span>
                    )
                  ) : (
                    <span className="muted">UTM off</span>
                  )}
                </td>
                <td>{String(p.status)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length > 25 && (
        <p className="small muted mt-15">Showing 25 of {rows.length}.</p>
      )}
    </div>
  );
}

function AclsView({ acls }: { acls: AnyRow[] }) {
  if (acls.length === 0) {
    return <p className="small muted mt-2">No access lists.</p>;
  }
  return (
    <div className="mt-2">
      {acls.map((acl) => (
        <div key={String(acl.name)} className="mb-3">
          <p className="small mb-1">
            <b>{String(acl.name)}</b>{" "}
            <span className="muted">({String(acl.acl_type)})</span>
          </p>
          <GenericTable
            rows={(acl.entries as AnyRow[]) ?? []}
            columns={ACL_ENTRY_COLUMNS}
            mono
          />
        </div>
      ))}
    </div>
  );
}

function LicenseCard({ license }: { license: AnyRow }) {
  const fields: [string, keyof AnyRow | string][] = [
    ["Smart Licensing", "smart_licensing_enabled"],
    ["Registration", "registration_status"],
    ["Authorization", "authorization_status"],
    ["Smart Account", "smart_account"],
    ["Virtual Account", "virtual_account"],
    ["Transport", "transport_type"],
  ];
  return (
    <div className="mt-2">
      {fields.map(([label, key]) =>
        license[key] !== undefined && license[key] !== null ? (
          <p className="small mb-1" key={String(key)}>
            <b>{label}:</b>{" "}
            {typeof license[key] === "boolean"
              ? license[key]
                ? "Enabled"
                : "Disabled"
              : String(license[key])}
          </p>
        ) : null
      )}
    </div>
  );
}

function VtpCard({ vtp }: { vtp: AnyRow }) {
  const fields: [string, string][] = [
    ["Domain", "domain"],
    ["Mode", "mode"],
    ["Version", "version"],
    ["Revision", "revision_number"],
    ["Existing VLANs", "existing_vlan_count"],
    ["Pruning", "pruning"],
  ];
  return (
    <div className="mt-2">
      {fields.map(([label, key]) =>
        vtp[key] !== undefined ? (
          <p className="small mb-1" key={key}>
            <b>{label}:</b> {String(vtp[key])}
          </p>
        ) : null
      )}
    </div>
  );
}

function BundlesTable({ rows }: { rows: AnyRow[] }) {
  if (rows.length === 0) {
    return <p className="small muted mt-2">No port-channel bundles.</p>;
  }
  return (
    <div className="table-wrap mt-2">
      <table className="table">
        <thead>
          <tr>
            <th>Bundle</th>
            <th>Status</th>
            <th>Protocol</th>
            <th>Members</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((b) => (
            <tr key={String(b.bundle)}>
              <td>{String(b.bundle)}</td>
              <td>{String(b.status)}</td>
              <td>{String(b.protocol)}</td>
              <td className="mono">
                {((b.members as AnyRow[]) ?? [])
                  .map((m) => `${String(m.interface)}(${String(m.status)})`)
                  .join(" ")}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ServicesCard({ services }: { services: AnyRow }) {
  const groups: [string, string][] = [
    ["NTP servers", "ntp_servers"],
    ["DNS servers", "dns_servers"],
    ["Syslog hosts", "syslog_servers"],
  ];
  const communities = (services.snmp_communities as AnyRow[]) ?? [];
  return (
    <div className="mt-2">
      {groups.map(([label, key]) => {
        const values = (services[key] as string[]) ?? [];
        return (
          <p className="small mb-1" key={key}>
            <b>{label}:</b>{" "}
            {values.length ? <span className="mono">{values.join(", ")}</span> : <span className="muted">none</span>}
          </p>
        );
      })}
      {communities.length > 0 && (
        <p className="small mb-1">
          <b>SNMP communities:</b>{" "}
          {communities.map((c) => `[REDACTED] (${String(c.access)})`).join(", ")}
        </p>
      )}
    </div>
  );
}

function AaaCard({ aaa }: { aaa: AnyRow }) {
  const renderServers = (rows: AnyRow[]) =>
    rows.length ? (
      <GenericTable rows={rows} columns={AAA_COLUMNS} />
    ) : (
      <p className="small muted my-1">None configured.</p>
    );
  return (
    <div className="mt-2">
      <p className="small mb-2">
        <b>aaa new-model:</b> {aaa.aaa_new_model ? "enabled" : "disabled"}
      </p>
      <p className="small mb-05"><b>TACACS+ servers</b></p>
      {renderServers((aaa.tacacs_servers as AnyRow[]) ?? [])}
      <p className="small mb-05 mt-2"><b>RADIUS servers</b></p>
      {renderServers((aaa.radius_servers as AnyRow[]) ?? [])}
    </div>
  );
}

function InterfaceErrorsTable({ rows }: { rows: AnyRow[] }) {
  const withErrors = rows.filter((r) => Number(r.total_errors ?? 0) > 0);
  const clean = rows.length - withErrors.length;
  return (
    <div className="mt-2">
      <p className="small muted mb-2">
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
  const hasBlockReason = rows.some((r) => r.shutdown_block_reason);
  const PREVIEW = 10;
  const visible = showAll ? rows : rows.slice(0, PREVIEW);
  const downCount = rows.filter((r) => r.oper_status === "down").length;
  const upCount = rows.filter((r) => r.oper_status === "up").length;
  return (
    <div className="mt-2">
      <p className="small muted mb-2">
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
              {hasBlockReason && <th>Shutdown block</th>}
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
                {hasBlockReason && (
                  <td className="small">
                    {iface.shutdown_block_reason ? String(iface.shutdown_block_reason) : "—"}
                  </td>
                )}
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
          className="small link link-btn pt-2"
          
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
    <div className="table-wrap mt-2">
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
    <div className="grid grid-4 mt-2">
      <div className="summary-box">
        <strong>{String(facts.model ?? "—")}</strong>
        <small>Model</small>
      </div>
      <div className="summary-box">
        <strong>{String(facts.os_version ?? "—")}</strong>
        <small>Software</small>
      </div>
      <div className="summary-box">
        <strong className="mono text-14">{String(facts.serial_number ?? "—")}</strong>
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
    <div className="console mt-2">
      {command && <div className="small muted mb-15">$ {command}</div>}
      {output}
    </div>
  );
}

/* ---------- interface.summary: worst-first health rows ---------- */

function HealthSummaryTable({ rows }: { rows: AnyRow[] }) {
  if (rows.length === 0) {
    return <p className="small muted mt-2">No ports with errors — clean.</p>;
  }
  const total = (r: AnyRow) =>
    Number(r.input_errors ?? 0) + Number(r.output_errors ?? 0) + Number(r.crc_errors ?? 0);
  return (
    <div className="mt-2">
      <p className="small muted mb-2">
        <b>{rows.length}</b> port{rows.length === 1 ? "" : "s"} listed, worst first
      </p>
      <div className="table-wrap">
        <table className="table mono">
          <thead>
            <tr>
              <th>Port</th>
              <th>Description</th>
              <th>Admin</th>
              <th>Oper</th>
              <th>Mode</th>
              <th>VLAN</th>
              <th>In</th>
              <th>Out</th>
              <th>CRC</th>
              <th>Total</th>
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, 25).map((r, i) => (
              <tr key={i}>
                <td>{String(r.short_name ?? r.name)}</td>
                <td className="truncate-260">{r.description ? String(r.description) : "—"}</td>
                <td>{String(r.admin_status)}</td>
                <td>{String(r.oper_status)}</td>
                <td>{r.mode ? String(r.mode) : "—"}</td>
                <td>{r.access_vlan != null ? String(r.access_vlan) : "—"}</td>
                <td className={Number(r.input_errors) > 0 ? "warn-text" : ""}>
                  {String(r.input_errors ?? 0)}
                </td>
                <td className={Number(r.output_errors) > 0 ? "warn-text" : ""}>
                  {String(r.output_errors ?? 0)}
                </td>
                <td className={Number(r.crc_errors) > 0 ? "danger-text" : ""}>
                  {String(r.crc_errors ?? 0)}
                </td>
                <td>
                  <b>{total(r)}</b>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length > 25 && (
        <p className="small muted mt-2">Showing 25 of {rows.length}.</p>
      )}
    </div>
  );
}

/* ---------- system.get_clock ---------- */

function ClockCard({ clock }: { clock: AnyRow }) {
  const synced = clock.ntp_synced === true;
  return (
    <div className="infobox mt-2">
      <div>
        <b>{String(clock.time ?? "unknown")}</b>{" "}
        <span className="muted">{String(clock.timezone ?? "")}</span>
      </div>
      <div className="small">
        {synced ? (
          <span className="success-text">NTP synchronized</span>
        ) : (
          <span className="warn-text">NOT NTP synchronized</span>
        )}
        {clock.time_source ? <span className="muted"> · source: {String(clock.time_source)}</span> : null}
        {clock.summer_time ? <span className="muted"> · summer time {String(clock.summer_time)}</span> : null}
      </div>
    </div>
  );
}

interface DiagnosticCommand {
  command?: string;
  output?: string;
  failed?: string;
}

function DiagnosticSessionView({ data }: { data: Record<string, unknown> }) {
  const commands = (data.commands as AnyRow) ?? {};
  const list = ((commands.list as DiagnosticCommand[]) ?? []) as DiagnosticCommand[];
  const count = Number(commands.command_count ?? list.length);
  const failed = Number(commands.failed_commands ?? 0);
  const truncated = commands.truncated === true;
  if (list.length === 0) {
    return <p className="small muted mt-2">No diagnostic commands recorded.</p>;
  }
  return (
    <div className="mt-2">
      <p className="small muted mb-2">
        Diagnostic session &middot; <b>{count}</b> command{count === 1 ? "" : "s"}
        {failed > 0 && (
          <span className="danger-text"> &middot; {failed} failed</span>
        )}
        {truncated && <span className="muted"> &middot; output truncated</span>}
      </p>
      {list.map((c, i) => (
        <div key={i} className="console mb-15">
          <div className={`small mb-15 ${c.failed === "True" ? "danger-text" : "muted"}`}>
            $ {c.command ?? ""}
            {c.failed === "True" ? " (rejected)" : ""}
          </div>
          <pre className="mono" style={{ whiteSpace: "pre-wrap", margin: 0 }}>
            {c.output ?? ""}
          </pre>
        </div>
      ))}
    </div>
  );
}

/* ---------- Shared table for Wave-1 normalized reads ---------- */

interface Column {
  key: string;
  label: string;
  mono?: boolean;
}

function GenericTable({
  rows,
  columns,
  mono = false,
}: {
  rows: unknown;
  columns: Column[];
  mono?: boolean;
}) {
  const data = (Array.isArray(rows) ? rows : []) as AnyRow[];
  if (data.length === 0) {
    return <p className="small muted mt-2">No entries.</p>;
  }
  return (
    <div className="table-wrap mt-2">
      <table className={`table ${mono ? "mono" : ""}`}>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.key}>{c.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.slice(0, 25).map((row, i) => (
            <tr key={i}>
              {columns.map((c) => (
                <td key={c.key} className={c.mono ? "mono" : ""}>
                  {row[c.key] === null || row[c.key] === undefined ? "—" : String(row[c.key])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {data.length > 25 && (
        <p className="small muted mt-15">
          Showing 25 of {data.length}.
        </p>
      )}
    </div>
  );
}

const NEIGHBOR_COLUMNS: Column[] = [
  { key: "local_interface", label: "Local Port" },
  { key: "neighbor_hostname", label: "Neighbor" },
  { key: "neighbor_interface", label: "Neighbor Port" },
  { key: "platform", label: "Platform" },
  { key: "protocol", label: "Protocol" },
];
const VLAN_COLUMNS: Column[] = [
  { key: "vlan_id", label: "VLAN" },
  { key: "name", label: "Name" },
  { key: "status", label: "Status" },
  { key: "interfaces", label: "Ports" },
];
const MAC_COLUMNS: Column[] = [
  { key: "mac_address", label: "MAC", mono: true },
  { key: "vlan_id", label: "VLAN" },
  { key: "port", label: "Port" },
  { key: "entry_type", label: "Type" },
];
const ARP_COLUMNS: Column[] = [
  { key: "ip_address", label: "IP", mono: true },
  { key: "mac_address", label: "MAC", mono: true },
  { key: "age_minutes", label: "Age (min)" },
  { key: "interface", label: "Interface" },
];
const STP_COLUMNS: Column[] = [
  { key: "vlan_id", label: "VLAN" },
  { key: "interface", label: "Port" },
  { key: "role", label: "Role" },
  { key: "status", label: "State" },
  { key: "cost", label: "Cost" },
];
const LOG_COLUMNS: Column[] = [
  { key: "timestamp", label: "Time" },
  { key: "facility", label: "Facility" },
  { key: "mnemonic", label: "Mnemonic" },
  { key: "message", label: "Message" },
];
const INVENTORY_COLUMNS: Column[] = [
  { key: "name", label: "Name" },
  { key: "pid", label: "PID" },
  { key: "vid", label: "VID" },
  { key: "serial_number", label: "Serial" },
];
const STACK_COLUMNS: Column[] = [
  { key: "switch_number", label: "Switch #" },
  { key: "role", label: "Role" },
  { key: "mac_address", label: "MAC", mono: true },
  { key: "priority", label: "Priority" },
  { key: "state", label: "State" },
];
const ERRDIS_COLUMNS: Column[] = [
  { key: "interface", label: "Interface" },
  { key: "name", label: "Name" },
  { key: "reason", label: "Reason" },
];
const PORTSEC_COLUMNS: Column[] = [
  { key: "interface", label: "Interface" },
  { key: "port_status", label: "Status" },
  { key: "violation_mode", label: "Violation" },
  { key: "maximum", label: "Max MACs" },
  { key: "current_count", label: "Current" },
  { key: "violation_count", label: "Violations" },
];
const POLICY_COLUMNS: Column[] = [
  { key: "policy_map", label: "Policy Map" },
  { key: "class_map", label: "Class Map" },
  { key: "match", label: "Match" },
];
const AAA_COLUMNS: Column[] = [
  { key: "name", label: "Name" },
  { key: "address", label: "Address", mono: true },
  { key: "key_configured", label: "Key Configured" },
];
const SPAN_COLUMNS: Column[] = [
  { key: "session_id", label: "Session" },
  { key: "session_type", label: "Type" },
  { key: "source_interfaces", label: "Sources" },
  { key: "destination_interface", label: "Destination" },
];
const DOT1X_COLUMNS: Column[] = [
  { key: "interface", label: "Interface" },
  { key: "mac_address", label: "MAC" },
  { key: "method", label: "Method" },
  { key: "domain", label: "Domain" },
  { key: "status", label: "Status" },
];
const TRANSCEIVER_COLUMNS: Column[] = [
  { key: "interface", label: "Interface" },
  { key: "temperature_c", label: "Temp (°C)" },
  { key: "voltage_v", label: "Voltage (V)" },
  { key: "current_ma", label: "Current (mA)" },
  { key: "tx_power_dbm", label: "Tx (dBm)" },
  { key: "rx_power_dbm", label: "Rx (dBm)" },
];
const VRF_COLUMNS: Column[] = [
  { key: "name", label: "VRF" },
  { key: "default_rd", label: "RD", mono: true },
  { key: "protocols", label: "Protocols" },
  { key: "interfaces", label: "Interfaces" },
];
const ACL_ENTRY_COLUMNS: Column[] = [
  { key: "line", label: "Seq" },
  { key: "action", label: "Action" },
  { key: "protocol", label: "Proto" },
  { key: "source", label: "Source" },
  { key: "destination", label: "Destination" },
  { key: "log", label: "Log" },
  { key: "matches", label: "Matches" },
];
const POWER_COLUMNS: Column[] = [
  { key: "interface", label: "Port" },
  { key: "operational_status", label: "Oper" },
  { key: "power_watts", label: "Power (W)" },
  { key: "device", label: "Device" },
  { key: "max_watts", label: "Max (W)" },
];
const ROUTE_COLUMNS: Column[] = [
  { key: "network", label: "Network" },
  { key: "prefix_length", label: "Prefix" },
  { key: "protocol", label: "Protocol" },
  { key: "nexthop_ip", label: "Next hop" },
  { key: "nexthop_if", label: "Interface" },
];
const RN_COLUMNS: Column[] = [
  { key: "protocol", label: "Protocol" },
  { key: "neighbor", label: "Neighbor" },
  { key: "state", label: "State" },
  { key: "interface", label: "Interface" },
  { key: "up_down", label: "Up/Down" },
];
const DHCP_COLUMNS: Column[] = [
  { key: "ip_address", label: "IP", mono: true },
  { key: "client_id", label: "Client", mono: true },
  { key: "lease_expiration", label: "Lease expires" },
  { key: "state", label: "State" },
];
const REDUN_COLUMNS: Column[] = [
  { key: "interface", label: "Interface" },
  { key: "group", label: "Group" },
  { key: "protocol", label: "Protocol" },
  { key: "state", label: "State" },
  { key: "virtual_ip", label: "Virtual IP", mono: true },
  { key: "active_router", label: "Active" },
  { key: "standby_router", label: "Standby" },
];
const VDOM_COLUMNS: Column[] = [
  { key: "name", label: "VDOM", mono: true },
  { key: "short_name", label: "Short name" },
  { key: "opmode", label: "Op Mode" },
  { key: "comments", label: "Comments" },
];
const SESSION_COLUMNS: Column[] = [
  { key: "src_ip", label: "Src IP", mono: true },
  { key: "src_port", label: "Src Port" },
  { key: "dst_ip", label: "Dst IP", mono: true },
  { key: "dst_port", label: "Dst Port" },
  { key: "protocol", label: "Proto" },
  { key: "policy_id", label: "Policy ID" },
  { key: "src_interface", label: "From" },
  { key: "dst_interface", label: "To" },
  { key: "bytes", label: "Bytes" },
];
const IP_ADDRESS_COLUMNS: Column[] = [
  { key: "address", label: "Address", mono: true },
  { key: "network", label: "Network", mono: true },
  { key: "interface", label: "Interface" },
  { key: "family", label: "Family" },
  { key: "dynamic", label: "Dynamic" },
  { key: "disabled", label: "Disabled" },
  { key: "comment", label: "Comment" },
];
const FIREWALL_FILTER_COLUMNS: Column[] = [
  { key: "chain", label: "Chain" },
  { key: "action", label: "Action" },
  { key: "protocol", label: "Proto" },
  { key: "src_address", label: "Source", mono: true },
  { key: "dst_address", label: "Destination", mono: true },
  { key: "dst_port", label: "Dst Port" },
  { key: "in_interface", label: "In" },
  { key: "out_interface", label: "Out" },
  { key: "disabled", label: "Disabled" },
  { key: "comment", label: "Comment" },
];
const FIREWALL_NAT_COLUMNS: Column[] = [
  { key: "chain", label: "Chain" },
  { key: "action", label: "Action" },
  { key: "protocol", label: "Proto" },
  { key: "src_address", label: "Source", mono: true },
  { key: "dst_address", label: "Destination", mono: true },
  { key: "to_addresses", label: "To Address", mono: true },
  { key: "to_ports", label: "To Ports" },
  { key: "out_interface", label: "Out" },
  { key: "disabled", label: "Disabled" },
  { key: "comment", label: "Comment" },
];
const BRIDGE_HOST_COLUMNS: Column[] = [
  { key: "mac_address", label: "MAC", mono: true },
  { key: "bridge", label: "Bridge" },
  { key: "port", label: "Port" },
  { key: "vlan_id", label: "VLAN" },
  { key: "local", label: "Local" },
  { key: "dynamic", label: "Dynamic" },
];
const IP_SERVICE_COLUMNS: Column[] = [
  { key: "name", label: "Service" },
  { key: "port", label: "Port" },
  { key: "address", label: "Address", mono: true },
  { key: "disabled", label: "Disabled" },
];
const CAMERA_HEALTH_COLUMNS: Column[] = [
  { key: "health", label: "Health" },
  { key: "uptime_seconds", label: "Uptime (s)" },
  { key: "current_time", label: "Device time" },
  { key: "cpu_usage_percent", label: "CPU %" },
  { key: "memory_usage_percent", label: "Memory %" },
  { key: "storage_total", label: "Storage" },
  { key: "storage_problems", label: "Storage issues" },
];
const CAMERA_STREAM_COLUMNS: Column[] = [
  { key: "channel_id", label: "Channel" },
  { key: "name", label: "Name" },
  { key: "stream_type", label: "Stream" },
  { key: "enabled", label: "Enabled" },
  { key: "resolution", label: "Resolution" },
  { key: "codec", label: "Codec" },
  { key: "frame_rate", label: "FPS" },
  { key: "bitrate_kbps", label: "Bitrate (kbps)" },
];
const CAMERA_CHECK_COLUMNS: Column[] = [
  { key: "label", label: "Check" },
  { key: "status", label: "Status" },
  { key: "message", label: "Result" },
];
const CAMERA_STORAGE_COLUMNS: Column[] = [
  { key: "name", label: "Storage" },
  { key: "type", label: "Type" },
  { key: "status", label: "Status" },
  { key: "health", label: "Health" },
  { key: "total_bytes", label: "Total (bytes)" },
  { key: "used_bytes", label: "Used (bytes)" },
  { key: "free_bytes", label: "Free (bytes)" },
];
const VPN_COLUMNS: Column[] = [
  { key: "name", label: "Tunnel" },
  { key: "phase1_name", label: "Phase 1" },
  { key: "remote_gateway", label: "Remote GW", mono: true },
  { key: "status", label: "Status" },
  { key: "incoming_bytes", label: "In Bytes" },
  { key: "outgoing_bytes", label: "Out Bytes" },
];
const VIP_COLUMNS: Column[] = [
  { key: "name", label: "Name" },
  { key: "extip", label: "External IP", mono: true },
  { key: "mappedip", label: "Mapped IP", mono: true },
  { key: "extintf", label: "Interface" },
  { key: "extport", label: "Ext Port" },
  { key: "mappedport", label: "Mapped Port" },
];
const FW_SERVICE_COLUMNS: Column[] = [
  { key: "name", label: "Service" },
  { key: "category", label: "Category" },
  { key: "protocol", label: "Protocol" },
  { key: "tcp_portrange", label: "TCP Ports", mono: true },
  { key: "udp_portrange", label: "UDP Ports", mono: true },
];
const FMG_ADOM_COLUMNS: Column[] = [
  { key: "name", label: "ADOM" },
  { key: "os_ver", label: "OS Ver" },
  { key: "mr", label: "MR" },
  { key: "state", label: "State" },
  { key: "desc", label: "Description" },
];
const FMG_DEVICE_COLUMNS: Column[] = [
  { key: "name", label: "Name" },
  { key: "ip", label: "IP", mono: true },
  { key: "platform", label: "Platform" },
  { key: "os_version", label: "OS Version" },
  { key: "conn_status", label: "Conn Status" },
  { key: "conf_status", label: "Config Sync" },
];
const FMG_PKG_COLUMNS: Column[] = [
  { key: "name", label: "Package" },
  { key: "type", label: "Type" },
  { key: "scope_targets", label: "Targets" },
  { key: "adom", label: "ADOM" },
];
const FAZ_DEVICE_COLUMNS: Column[] = [
  { key: "name", label: "Device" },
  { key: "ip", label: "IP", mono: true },
  { key: "serial_number", label: "Serial", mono: true },
  { key: "conn_status", label: "Conn Status" },
  { key: "log_status", label: "Log Status" },
];
const FAZ_LOG_COLUMNS: Column[] = [
  { key: "timestamp", label: "Time", mono: true },
  { key: "logtype", label: "Type" },
  { key: "devname", label: "Device" },
  { key: "srcip", label: "Src IP", mono: true },
  { key: "dstip", label: "Dst IP", mono: true },
  { key: "action", label: "Action" },
  { key: "message", label: "Message" },
];

function HaStatusCard({ ha }: { ha: AnyRow }) {
  const members = (Array.isArray(ha.members) ? ha.members : []) as AnyRow[];
  const sync = String(ha.sync_status ?? "unknown");
  return (
    <div className="mt-2">
      <div className={sync === "out-of-sync" ? "warnbox mb-2" : "infobox mb-2"}>
        <b>HA Mode:</b> {String(ha.mode ?? "standalone")}
        {ha.group_name ? ` (${String(ha.group_name)})` : ""} · <b>Sync:</b> {sync}
      </div>
      {members.length > 0 && (
        <GenericTable
          rows={members}
          columns={[
            { key: "hostname", label: "Member" },
            { key: "serial", label: "Serial", mono: true },
            { key: "role", label: "Role" },
            { key: "state", label: "State" },
          ]}
        />
      )}
    </div>
  );
}

function PolicyLookupCard({ lookup }: { lookup: AnyRow }) {
  const matched = lookup.matched === true;
  return (
    <div className={`${matched ? "infobox" : "warnbox"} mt-2`}>
      <div>
        <b>{matched ? `Matched Policy ${String(lookup.policy_id ?? "")}` : "No explicit match (deny)"}</b>
        {lookup.policy_name ? ` — ${String(lookup.policy_name)}` : ""} ·{" "}
        <b>Action:</b> {String(lookup.action ?? "deny")}
      </div>
      <div className="small muted mt-1 mono">
        {String(lookup.src_ip ?? "?")} → {String(lookup.dst_ip ?? "?")}
        {lookup.dst_port ? `:${String(lookup.dst_port)}` : ""} ({String(lookup.protocol ?? "tcp")})
      </div>
    </div>
  );
}

const WAF_VS_COLUMNS: Column[] = [
  { key: "name", label: "Virtual Server" },
  { key: "ip", label: "VIP", mono: true },
  { key: "interface", label: "Interface" },
  { key: "status", label: "Status" },
  { key: "ssl", label: "SSL" },
];
const WAF_POLICY_COLUMNS: Column[] = [
  { key: "name", label: "WAF Policy" },
  { key: "status", label: "Status" },
  { key: "virtual_server", label: "Virtual Server" },
  { key: "server_pool", label: "Server Pool" },
  { key: "protection_profile", label: "Protection Profile" },
  { key: "monitor_mode", label: "Monitor Mode" },
];
const WAF_ATTACK_LOG_COLUMNS: Column[] = [
  { key: "timestamp", label: "Time", mono: true },
  { key: "src_ip", label: "Src IP", mono: true },
  { key: "http_host", label: "Host" },
  { key: "http_url", label: "URL", mono: true },
  { key: "attack_type", label: "Attack" },
  { key: "action", label: "Action" },
  { key: "threat_level", label: "Severity" },
];
const WAF_TRAFFIC_LOG_COLUMNS: Column[] = [
  { key: "timestamp", label: "Time", mono: true },
  { key: "src_ip", label: "Src IP", mono: true },
  { key: "http_method", label: "Method" },
  { key: "http_host", label: "Host" },
  { key: "http_url", label: "URL", mono: true },
  { key: "http_retcode", label: "Code" },
  { key: "action", label: "Action" },
];
const WAF_IPLIST_COLUMNS: Column[] = [
  { key: "list_name", label: "List" },
  { key: "ip", label: "IP / CIDR", mono: true },
  { key: "type", label: "Type" },
];

function WafPoolsView({ pools }: { pools: AnyRow[] }) {
  if (pools.length === 0) return <p className="small muted mt-2">No WAF server pools.</p>;
  return (
    <div className="mt-2">
      {pools.map((pool) => (
        <div key={String(pool.name)} className="mb-3">
          <p className="small mb-1">
            <b>{String(pool.name)}</b> · {String(pool.lb_algo ?? "round-robin")} ·{" "}
            <span className={Number(pool.healthy_count ?? 0) < Number(pool.member_count ?? 0) ? "warn-text" : "success-text"}>
              {String(pool.healthy_count ?? 0)}/{String(pool.member_count ?? 0)} healthy
            </span>
          </p>
          <GenericTable
            rows={pool.members}
            columns={[
              { key: "ip", label: "Member IP", mono: true },
              { key: "port", label: "Port" },
              { key: "status", label: "Admin" },
              { key: "health", label: "Health" },
            ]}
          />
        </div>
      ))}
    </div>
  );
}

function WafCertsTable({ rows }: { rows: AnyRow[] }) {
  if (rows.length === 0) return <p className="small muted mt-2">No certificates.</p>;
  return (
    <div className="table-wrap mt-2">
      <table className="table">
        <thead>
          <tr><th>Certificate</th><th>Subject</th><th>Valid To</th><th>Days Left</th><th>Status</th></tr>
        </thead>
        <tbody>
          {rows.map((c) => (
            <tr key={String(c.name)}>
              <td className="mono">{String(c.name)}</td>
              <td>{String(c.subject ?? "—")}</td>
              <td className="mono">{String(c.valid_to ?? "—")}</td>
              <td className="mono">{String(c.days_remaining ?? "—")}</td>
              <td>
                <span className={c.status === "expired" ? "danger-text" : c.status === "expiring_soon" ? "warn-text" : "success-text"}>
                  {String(c.status ?? "unknown")}
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ResourcesCard({ resources }: { resources: unknown }) {
  const r = (resources ?? {}) as AnyRow;
  const pct = (v: unknown) => (v === null || v === undefined ? "—" : `${String(v)}%`);
  const mb = (v: unknown) =>
    v === null || v === undefined ? "—" : `${Math.round(Number(v) / 1048576)} MB`;
  return (
    <div className="grid grid-4 mt-2">
      <div className="summary-box"><strong>{pct(r.cpu_5_sec_pct)}</strong><small>CPU 5s</small></div>
      <div className="summary-box"><strong>{pct(r.cpu_1_min_pct)}</strong><small>CPU 1m</small></div>
      <div className="summary-box"><strong>{pct(r.cpu_5_min_pct)}</strong><small>CPU 5m</small></div>
      <div className="summary-box">
        <strong>{mb(r.memory_used_bytes)} / {mb(r.memory_total_bytes)}</strong>
        <small>Memory used</small>
      </div>
    </div>
  );
}

function EnvironmentCard({ environment }: { environment: unknown }) {
  const e = (environment ?? {}) as AnyRow;
  const supplies = (Array.isArray(e.power_supplies) ? e.power_supplies : []) as AnyRow[];
  return (
    <div className="mt-2">
      <div className="grid grid-4">
        <div className="summary-box">
          <strong>{e.inlet_temperature_c !== null && e.inlet_temperature_c !== undefined ? `${String(e.inlet_temperature_c)}°C` : "—"}</strong>
          <small>Inlet temp</small>
        </div>
        <div className="summary-box">
          <strong>{e.hotspot_temperature_c !== null && e.hotspot_temperature_c !== undefined ? `${String(e.hotspot_temperature_c)}°C` : "—"}</strong>
          <small>Hotspot temp</small>
        </div>
        <div className="summary-box">
          <strong>{String(e.inlet_state ?? "—")}</strong>
          <small>Temp state</small>
        </div>
        <div className="summary-box">
          <strong>{supplies.length}</strong>
          <small>Power supplies</small>
        </div>
      </div>
      {supplies.length > 0 && (
        <GenericTable rows={supplies} columns={[
          { key: "module", label: "Module" },
          { key: "pid", label: "PID" },
          { key: "status", label: "Status" },
          { key: "watts", label: "Watts" },
        ]} />
      )}
    </div>
  );
}

function ConfigDiffView({ data }: { data: AnyRow }) {
  const sample = (Array.isArray(data.sample) ? data.sample : []) as string[];
  return (
    <div className="mt-2">
      <div className={data.has_unsaved_changes ? "warnbox" : "infobox"}>
        {data.has_unsaved_changes
          ? `${String(data.changed_lines)} unsaved line(s) differ from startup config.`
          : "Running config matches startup config."}
      </div>
      {sample.length > 0 && (
        <div className="console mt-2">{sample.join("\n")}</div>
      )}
    </div>
  );
}

function ConfigDriftView({ data }: { data: AnyRow }) {
  const diff = typeof data.diff === "string" ? data.diff : "";
  let message = "Configuration matches the previous snapshot.";
  if (data.available === false) {
    message = String(data.message ?? "No configuration snapshots stored yet.");
  } else if (data.baseline) {
    message = "First configuration snapshot stored. No earlier snapshot to compare.";
  } else if (data.changed) {
    message = `Configuration changed: +${String(data.added_lines ?? 0)} / -${String(data.removed_lines ?? 0)} line(s).`;
  }
  return (
    <div className="mt-2">
      <div className={data.changed ? "warnbox" : "infobox"}>{message}</div>
      {diff && <div className="console mt-2">{diff}</div>}
    </div>
  );
}
