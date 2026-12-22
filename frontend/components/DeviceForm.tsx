"use client";

import { useEffect, useState } from "react";
import { api, type CredentialProfile, type Site } from "@/lib/api";

/** Predefined device roles (mirrors backend DeviceRole enum). */
export const DEVICE_ROLES: { value: string; label: string }[] = [
  { value: "core", label: "Core" },
  { value: "distribution", label: "Distribution" },
  { value: "access", label: "Access" },
  { value: "edge", label: "Edge" },
  { value: "firewall", label: "Firewall" },
  { value: "wireless_controller", label: "Wireless Controller" },
  { value: "load_balancer", label: "Load Balancer" },
  { value: "storage", label: "Storage" },
  { value: "server", label: "Server" },
  { value: "camera", label: "Camera" },
  { value: "nvr", label: "NVR (recorder)" },
  { value: "out_of_band", label: "Out-of-Band Management" },
];

export interface DeviceFormValues {
  hostname: string;
  management_ip: string;
  platform: string;
  device_type: "switch" | "firewall" | "router" | "waf" | "management" | "server" | "storage" | "camera" | "nvr";
  nvr_vendor: "hikvision" | "dahua";
  transport: "ssh" | "https" | "netconf" | "restconf";
  role: string;
  vdom: string;
  site: string;
  site_create: boolean;
  tags: string;
  ssh_port: number;
  credential_profile_id: string;
  protected: boolean;
  protected_reason: string;
}

export const EMPTY_DEVICE_FORM: DeviceFormValues = {
  hostname: "",
  management_ip: "",
  platform: "iosxe",
  device_type: "switch",
  nvr_vendor: "hikvision",
  transport: "ssh",
  role: "access",
  vdom: "",
  site: "",
  site_create: false,
  tags: "",
  ssh_port: 22,
  credential_profile_id: "",
  protected: false,
  protected_reason: "",
};

export default function DeviceForm({
  initial,
  busy,
  error,
  submitLabel,
  onSubmit,
}: {
  initial: DeviceFormValues;
  busy: boolean;
  error: string | null;
  submitLabel: string;
  onSubmit: (values: DeviceFormValues, profiles: CredentialProfile[]) => void;
}) {
  const [form, setForm] = useState(initial);
  const [profiles, setProfiles] = useState<CredentialProfile[]>([]);
  const [sites, setSites] = useState<Site[]>([]);

  useEffect(() => {
    setForm(initial);
  }, [initial]);

  useEffect(() => {
    api
      .listCredentialProfiles()
      .then((res) => setProfiles(res.items))
      .catch(() => setProfiles([]));
    api
      .listSites()
      .then(setSites)
      .catch(() => setSites([]));
  }, []);

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit(form, profiles);
      }}
    >
      {error && (
        <div className="errorbox" role="alert">
          {error}
        </div>
      )}
      <div className="form-row">
        <label className="field">
          Hostname
          <input
            className="input"
            required
            value={form.hostname}
            onChange={(e) => setForm({ ...form, hostname: e.target.value })}
          />
          <span className="hint">Unique (case-insensitive).</span>
        </label>
        <label className="field">
          Management IP / FQDN
          <input
            className="input"
            required
            value={form.management_ip}
            onChange={(e) => setForm({ ...form, management_ip: e.target.value })}
          />
          <span className="hint">Unique in this environment.</span>
        </label>
      </div>
      <div className="form-row">
        <label className="field">
          Platform
          <select
            className="select"
            value={form.platform}
            onChange={(e) => {
              const platform = e.target.value;
              const isHttps =
                platform === "fortios" ||
                platform === "fortiweb" ||
                platform === "fmc" ||
                platform === "fortimanager" ||
                platform === "fortianalyzer" ||
                platform === "ilo" ||
                platform === "msa" ||
                platform === "isapi" ||
                platform === "dahua" ||
                platform === "nvr" ||
                platform === "onvif";
              const isSshOnly = platform === "routeros";
              const isCameraPlatform =
                platform === "isapi" || platform === "dahua" || platform === "onvif";
              const isNvrPlatform = platform === "nvr";
              const nextDeviceType: DeviceFormValues["device_type"] =
                platform === "fmc" || platform === "fortimanager" || platform === "fortianalyzer"
                  ? "management"
                  : platform === "fortiweb"
                    ? "waf"
                    : platform === "fortios" || platform === "ftd" || platform === "asa"
                      ? "firewall"
                      : platform === "ilo"
                        ? "server"
                        : platform === "msa"
                          ? "storage"
                        : isCameraPlatform
                          ? "camera"
                        : isNvrPlatform
                          ? "nvr"
                        : platform === "routeros"
                          ? "router"
                        : platform === "nxos"
                          ? "switch"
                          : form.device_type === "router"
                            ? "router"
                            : "switch";
              setForm({
                ...form,
                platform,
                role: isCameraPlatform ? "camera" : isNvrPlatform ? "nvr" : form.role,
                device_type: nextDeviceType,
                transport: isHttps
                  ? "https"
                  : isSshOnly
                    ? "ssh"
                    : form.transport === "https"
                      ? "ssh"
                      : form.transport,
                ssh_port: isHttps
                  ? 443
                  : isSshOnly
                    ? 22
                    : form.ssh_port === 443
                      ? form.transport === "netconf"
                        ? 830
                        : 22
                      : form.ssh_port,
              });
            }}
          >
            <option value="iosxe">Cisco IOS-XE (Switch / Router)</option>
            <option value="ios">Cisco IOS (Switch / Router)</option>
            <option value="nxos">Cisco NX-OS (Nexus Switch)</option>
            <option value="asa">Cisco ASA (Firewall)</option>
            <option value="fortios">FortiGate (FortiOS, REST)</option>
            <option value="fortiweb">FortiWeb (WAF, REST)</option>
            <option value="fortimanager">FortiManager (JSON-RPC)</option>
            <option value="fortianalyzer">FortiAnalyzer (JSON-RPC)</option>
            <option value="ftd">Cisco Secure Firewall (FTD, SSH)</option>
            <option value="fmc">Cisco FMC (Firepower Management Center, REST)</option>
            <option value="ilo">HPE ProLiant (iLO Redfish)</option>
            <option value="msa">HPE MSA (XML API)</option>
            <option value="isapi">Hikvision Camera (ISAPI HTTPS)</option>
            <option value="dahua">Dahua Camera (CGI HTTPS)</option>
            <option value="nvr">Hikvision / Dahua NVR (HTTPS)</option>
            <option value="onvif">ONVIF Camera (Read-only, HTTPS)</option>
            <option value="routeros">MikroTik RouterOS (SSH)</option>
            <option value="fake">Fake (development)</option>
          </select>
        </label>
        {(form.platform === "iosxe" || form.platform === "ios") && (
          <label className="field">
            Device type
            <select
              className="select"
              value={form.device_type}
              onChange={(e) =>
                setForm({ ...form, device_type: e.target.value as "switch" | "router" })
              }
            >
              <option value="switch">Switch</option>
              <option value="router">Router</option>
            </select>
          </label>
        )}
        <label className="field">
          {form.platform === "fortios" || form.platform === "fortiweb" || form.platform === "fmc" || form.platform === "fortimanager" || form.platform === "fortianalyzer" || form.platform === "ilo" || form.platform === "msa" || form.platform === "isapi" || form.platform === "dahua" || form.platform === "nvr" || form.platform === "onvif" ? "HTTPS port" : form.transport === "netconf" ? "NETCONF port" : form.transport === "restconf" ? "RESTCONF port" : "SSH port"}
          <input
            className="input"
            type="number"
            min={1}
            max={65535}
            value={form.ssh_port}
            onChange={(e) => setForm({ ...form, ssh_port: Number(e.target.value) })}
          />
        </label>
      </div>
      <div className="form-row">
        <label className="field">
          Transport
          <select
            className="select"
            value={form.platform === "fortios" || form.platform === "fortiweb" || form.platform === "fmc" || form.platform === "fortimanager" || form.platform === "fortianalyzer" || form.platform === "ilo" || form.platform === "msa" || form.platform === "isapi" || form.platform === "dahua" || form.platform === "nvr" || form.platform === "onvif" ? "https" : form.platform === "routeros" ? "ssh" : form.transport}
            disabled={form.platform === "fortios" || form.platform === "fortiweb" || form.platform === "fmc" || form.platform === "fortimanager" || form.platform === "fortianalyzer" || form.platform === "ilo" || form.platform === "msa" || form.platform === "isapi" || form.platform === "dahua" || form.platform === "nvr" || form.platform === "onvif" || form.platform === "routeros"}
            onChange={(e) => {
              const transport = e.target.value as "ssh" | "https" | "netconf" | "restconf";
              setForm({
                ...form,
                transport,
                ssh_port:
                  transport === "netconf"
                    ? 830
                    : transport === "https" || transport === "restconf"
                      ? 443
                      : form.ssh_port,
              });
            }}
          >
            <option value="ssh">SSH (CLI)</option>
            <option value="netconf">NETCONF (YANG, 830)</option>
            <option value="restconf">RESTCONF (YANG/JSON, 443)</option>
            {(form.platform === "fortios" || form.platform === "fortiweb" || form.platform === "fmc" || form.platform === "fortimanager" || form.platform === "fortianalyzer") && <option value="https">HTTPS (REST)</option>}
            {form.platform === "ftd" && <option value="https">HTTPS (FMC REST)</option>}
            {form.platform === "ilo" && <option value="https">HTTPS (Redfish)</option>}
            {form.platform === "msa" && <option value="https">HTTPS (XML API)</option>}
            {form.platform === "isapi" && <option value="https">HTTPS (ISAPI)</option>}
            {form.platform === "dahua" && <option value="https">HTTPS (CGI API)</option>}
            {form.platform === "nvr" && <option value="https">HTTPS (ISAPI / CGI API)</option>}
            {form.platform === "onvif" && <option value="https">HTTPS (ONVIF SOAP)</option>}
          </select>
        </label>
        {form.platform === "nvr" && (
          <label className="field">
            NVR vendor
            <select
              className="select"
              value={form.nvr_vendor}
              onChange={(e) =>
                setForm({ ...form, nvr_vendor: e.target.value as "hikvision" | "dahua" })
              }
            >
              <option value="hikvision">Hikvision</option>
              <option value="dahua">Dahua</option>
            </select>
          </label>
        )}
        <label className="field">
          Credential profile
          <select
            className="select"
            value={form.credential_profile_id}
            onChange={(e) => setForm({ ...form, credential_profile_id: e.target.value })}
          >
            <option value="">Select…</option>
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          Site
          <select
            className="select"
            value={form.site}
            onChange={(e) => setForm({ ...form, site: e.target.value })}
          >
            <option value="">No site</option>
            {sites.map((s) => (
              <option key={s.id} value={s.name}>
                {s.name}
              </option>
            ))}
            {form.site && !sites.some((s) => s.name === form.site) && (
              <option value={form.site}>{form.site}</option>
            )}
          </select>
          <span className="hint">Sites are managed objects; create new ones on the Sites page or inline.</span>
        </label>
        <label className="field">
          <span>
            <input
              type="checkbox"
              className="mr-2"
              checked={form.site_create}
              onChange={(e) => setForm({ ...form, site_create: e.target.checked })}
            />
            Create this site if missing
          </span>
        </label>
      </div>
      <div className="form-row">
        <label className="field">
          Role
          <select
            className="select"
            value={form.role}
            onChange={(e) => setForm({ ...form, role: e.target.value })}
          >
            {DEVICE_ROLES.map((r) => (
              <option key={r.value} value={r.value}>
                {r.label}
              </option>
            ))}
          </select>
          <span className="hint">Roles are predefined and drive risk classification.</span>
        </label>
        <label className="field">
          Tags
          <input
            className="input"
            placeholder="production, building-a"
            value={form.tags}
            onChange={(e) => setForm({ ...form, tags: e.target.value })}
          />
        </label>
      </div>
      {(form.platform === "fortios" || form.vdom) && (
        <label className="field">
          Default VDOM (optional)
          <input
            className="input"
            placeholder="root"
            value={form.vdom}
            onChange={(e) => setForm({ ...form, vdom: e.target.value })}
          />
          <span className="hint">Optional Virtual Domain for multi-VDOM FortiGate targets.</span>
        </label>
      )}
      <label className="field">
        <span>
          <input
            type="checkbox"
            className="mr-2"
            checked={form.protected}
            onChange={(e) => setForm({ ...form, protected: e.target.checked })}
          />
          Protected device
        </span>
        <span className="hint">
          Protected devices are never modified by write tasks in this release.
        </span>
      </label>
      {form.protected && (
        <label className="field">
          Protection reason
          <input
            className="input"
            value={form.protected_reason}
            onChange={(e) => setForm({ ...form, protected_reason: e.target.value })}
          />
        </label>
      )}
      <div className="approval-actions">
        <button className="btn btn-primary" type="submit" disabled={busy}>
          {busy ? "Saving…" : submitLabel}
        </button>
      </div>
    </form>
  );
}
