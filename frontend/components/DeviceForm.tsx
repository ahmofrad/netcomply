"use client";

import { useEffect, useState } from "react";
import { api, type CredentialProfile } from "@/lib/api";

export interface DeviceFormValues {
  hostname: string;
  management_ip: string;
  platform: string;
  role: string;
  site: string;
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
  role: "access",
  site: "",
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

  useEffect(() => {
    setForm(initial);
  }, [initial]);

  useEffect(() => {
    api
      .listCredentialProfiles()
      .then((res) => setProfiles(res.items))
      .catch(() => setProfiles([]));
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
              setForm({
                ...form,
                platform,
                ssh_port: platform === "fortios" ? 443 : form.ssh_port === 443 ? 22 : form.ssh_port,
              });
            }}
          >
            <option value="iosxe">Cisco IOS-XE</option>
            <option value="ios">Cisco IOS</option>
            <option value="fortios">FortiGate (FortiOS, REST)</option>
            <option value="fake">Fake (development)</option>
          </select>
        </label>
        <label className="field">
          {form.platform === "fortios" ? "HTTPS port" : "SSH port"}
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
          <input
            className="input"
            value={form.site}
            onChange={(e) => setForm({ ...form, site: e.target.value })}
          />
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
            <option value="access">Access</option>
            <option value="distribution">Distribution</option>
            <option value="core">Core</option>
          </select>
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
      <label className="field">
        <span>
          <input
            type="checkbox"
            style={{ marginRight: 8 }}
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
