"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import DeviceForm, { EMPTY_DEVICE_FORM, type DeviceFormValues } from "@/components/DeviceForm";
import { api } from "@/lib/api";

export default function AddDevicePage() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(values: DeviceFormValues) {
    setBusy(true);
    setError(null);
    try {
      const isFortios = values.platform === "fortios";
      const isFirewall = isFortios || values.platform === "ftd";
      const device = await api.createDevice({
        hostname: values.hostname,
        management_ip: values.management_ip,
        vendor: values.platform === "fake" ? "fake" : isFortios ? "fortinet" : "cisco",
        platform: values.platform,
        device_type: isFirewall ? "firewall" : "switch",
        role: values.role || null,
        site: values.site ? { name: values.site, create: values.site_create } : null,
        tags: values.tags ? values.tags.split(",").map((t) => t.trim()).filter(Boolean) : [],
        transport: { type: values.transport, port: values.ssh_port },
        credential_profile_id: values.credential_profile_id || null,
        enabled: true,
        protected: values.protected,
        protected_reason: values.protected_reason || null,
      });
      router.push(`/devices/${device.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create device");
      setBusy(false);
    }
  }

  return (
    <>
      <Link href="/devices" className="small muted">
        &larr; Back to Devices
      </Link>
      <div className="topbar mt-4">
        <div className="title">
          <h1>Add Device</h1>
          <p>Register a Cisco IOS / IOS-XE switch, a Cisco Secure Firewall (FTD), or a FortiGate firewall for management.</p>
        </div>
      </div>
      <div className="card panel wide">
        <div className="infobox">
          On first connection, Netcomply records the device&rsquo;s SSH host key fingerprint
          (trust on first use). Later key changes stop connectivity and require explicit
          re-enrollment.
        </div>
        <DeviceForm
          initial={EMPTY_DEVICE_FORM}
          busy={busy}
          error={error}
          submitLabel="Save device"
          onSubmit={submit}
        />
      </div>
    </>
  );
}
