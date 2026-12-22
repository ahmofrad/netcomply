"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import DeviceForm, { type DeviceFormValues } from "@/components/DeviceForm";
import { api, type Device } from "@/lib/api";

function toFormValues(d: Device): DeviceFormValues {
  return {
    hostname: d.hostname,
    management_ip: d.management_ip,
    platform: d.platform,
    device_type: (d.device_type as DeviceFormValues["device_type"]) ?? "switch",
    nvr_vendor: d.vendor === "dahua" ? "dahua" : "hikvision",
    transport: d.transport.type as "ssh" | "https" | "netconf" | "restconf",
    role: d.role ?? "",
    vdom: d.vdom ?? "",
    site: d.site?.name ?? "",
    site_create: false,
    tags: d.tags.join(", "),
    ssh_port: d.transport.port,
    credential_profile_id: d.credential_profile_id ?? "",
    protected: d.protected,
    protected_reason: d.protected_reason ?? "",
  };
}

export default function EditDevicePage({ params }: { params: Promise<{ id: string }> }) {
  const router = useRouter();
  const [id, setId] = useState<string | null>(null);
  const [device, setDevice] = useState<Device | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    params.then((p) => setId(p.id));
  }, [params]);

  useEffect(() => {
    if (!id) return;
    api.getDevice(id).then(setDevice).catch((e) => setError(e.message));
  }, [id]);

  async function submit(values: DeviceFormValues) {
    if (!id) return;
    setBusy(true);
    setError(null);
    try {
      await api.updateDevice(id, {
        hostname: values.hostname,
        management_ip: values.management_ip,
        platform: values.platform,
        device_type: values.device_type,
        role: values.role || null,
        vdom: values.vdom.trim() || null,
        site: values.site ? { name: values.site, create: values.site_create } : null,
        tags: values.tags ? values.tags.split(",").map((t) => t.trim()).filter(Boolean) : [],
        transport: {
          type: values.transport,
          port: values.ssh_port,
        },
        credential_profile_id: values.credential_profile_id || null,
        protected: values.protected,
        protected_reason: values.protected_reason || null,
      });
      router.push(`/devices/${id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update device");
      setBusy(false);
    }
  }

  return (
    <>
      <Link href={id ? `/devices/${id}` : "/devices"} className="small muted">
        &larr; Back
      </Link>
      <div className="topbar mt-4">
        <div className="title">
          <h1>Edit Device</h1>
          <p>{device?.hostname}</p>
        </div>
      </div>
      <div className="card panel wide">
        {device ? (
          <DeviceForm
            initial={toFormValues(device)}
            busy={busy}
            error={error}
            submitLabel="Save changes"
            onSubmit={submit}
          />
        ) : (
          <div className="loading-state" aria-busy="true">
            <div className="skeleton" skl-row />
          </div>
        )}
      </div>
    </>
  );
}
