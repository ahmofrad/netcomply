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
      const isFortinet =
        values.platform === "fortios" ||
        values.platform === "fortiweb" ||
        values.platform === "fortimanager" ||
        values.platform === "fortianalyzer";
      const isMgmt =
        values.platform === "fmc" ||
        values.platform === "fortimanager" ||
        values.platform === "fortianalyzer";
      const isWaf = values.platform === "fortiweb";
      const isServer = values.platform === "ilo";
      const isStorage = values.platform === "msa";
      const isFirewall =
        values.platform === "fortios" || values.platform === "ftd" || values.platform === "asa";
      const isMikroTik = values.platform === "routeros";
      const isHikvision = values.platform === "isapi";
      const isDahua = values.platform === "dahua";
      const isNvr = values.platform === "nvr";
      const isOnvif = values.platform === "onvif";
      const isCamera = isHikvision || isDahua || isOnvif;
      const device = await api.createDevice({
        hostname: values.hostname,
        management_ip: values.management_ip,
        vendor: values.platform === "fake" ? "fake" : isMikroTik ? "mikrotik" : isHikvision ? "hikvision" : isDahua ? "dahua" : isOnvif ? "generic" : isNvr ? values.nvr_vendor : isServer || isStorage ? "hpe" : isFortinet ? "fortinet" : "cisco",
        platform: values.platform,
        device_type: isCamera ? "camera" : isNvr ? "nvr" : isMikroTik ? "router" : isServer
          ? "server"
          : isStorage
            ? "storage"
          : isMgmt
            ? "management"
            : isWaf
              ? "waf"
              : isFirewall
                ? "firewall"
                : values.device_type === "router"
                  ? "router"
                  : "switch",
        role: values.role || null,
        vdom: values.vdom.trim() || null,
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
          <p>Register a Cisco IOS / IOS-XE switch, a Cisco Secure Firewall (FTD), a FortiGate firewall, an HPE ProLiant server, an HPE MSA storage array, a MikroTik RouterOS router, a Hikvision or Dahua camera or NVR, or an optional read-only ONVIF camera for management.</p>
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
