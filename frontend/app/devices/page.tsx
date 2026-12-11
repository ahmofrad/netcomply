"use client";

import Link from "next/link";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import BulkConnectivityTest from "@/components/BulkConnectivityTest";
import DensityToggle from "@/components/DensityToggle";
import EmptyState from "@/components/EmptyState";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import PageHeader from "@/components/PageHeader";
import StatusBadge from "@/components/StatusBadge";
import { useTableDensity } from "@/hooks/useTablePreferences";
import { api, type Device, type Site } from "@/lib/api";

type SortKey = "hostname" | "management_ip" | "vendor" | "site" | "status";

const STATUS_OPTIONS = ["REACHABLE", "UNREACHABLE", "AUTH_FAILED", "UNKNOWN"];

function DevicesPageInner() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const { density, setDensity } = useTableDensity();

  const [devices, setDevices] = useState<Device[] | null>(null);
  const [total, setTotal] = useState<number | null>(null);
  const [sites, setSites] = useState<Site[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [sortKey, setSortKey] = useState<SortKey>("hostname");
  const [sortDir, setSortDir] = useState<1 | -1>(1);
  const [collapsedSites, setCollapsedSites] = useState<Set<string>>(new Set());

  const search = searchParams.get("search") ?? "";
  const vendor = searchParams.get("vendor") ?? "";
  const site = searchParams.get("site") ?? "";
  const role = searchParams.get("role") ?? "";
  const status = searchParams.get("status") ?? "";

  const setParam = useCallback(
    (key: string, value: string) => {
      const next = new URLSearchParams(searchParams.toString());
      if (value) next.set(key, value);
      else next.delete(key);
      router.replace(`${pathname}?${next.toString()}`, { scroll: false });
    },
    [pathname, router, searchParams]
  );

  const filterParams = useMemo(() => {
    const params: Record<string, string> = {};
    if (search) params.search = search;
    if (vendor) params.vendor = vendor;
    if (site) params.site = site;
    if (role) params.role = role;
    params.limit = "200";
    return params;
  }, [role, search, site, vendor]);

  const load = useCallback(async () => {
    try {
      const res = await api.listDevices(filterParams);
      setDevices(res.items);
      setTotal(res.page.total);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load devices");
    }
  }, [filterParams]);

  useEffect(() => {
    const t = setTimeout(load, 250);
    return () => clearTimeout(t);
  }, [load]);

  useEffect(() => {
    api.listSites().then(setSites).catch(() => setSites([]));
  }, []);

  const visible = useMemo(() => {
    if (devices === null) return null;
    const filtered = status
      ? devices.filter((d) => d.connectivity_status === status)
      : devices;
    const keyOf = (d: Device): string => {
      switch (sortKey) {
        case "management_ip":
          return d.management_ip;
        case "vendor":
          return d.vendor;
        case "site":
          return d.site?.name ?? "";
        case "status":
          return d.connectivity_status;
        default:
          return d.hostname;
      }
    };
    return [...filtered].sort((a, b) => keyOf(a).localeCompare(keyOf(b)) * sortDir);
  }, [devices, status, sortKey, sortDir]);

  const groups = useMemo(() => {
    if (visible === null) return null;
    const map = new Map<string, Device[]>();
    for (const d of visible) {
      const name = d.site?.name ?? "No site";
      const list = map.get(name) ?? [];
      list.push(d);
      map.set(name, list);
    }
    return [...map.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [visible]);

  function toggleSort(key: SortKey) {
    if (sortKey === key) setSortDir((d) => (d === 1 ? -1 : 1));
    else {
      setSortKey(key);
      setSortDir(1);
    }
  }

  function sortHeader(key: SortKey, label: string) {
    const active = sortKey === key;
    return (
      <th>
        <button type="button" className="link-btn" onClick={() => toggleSort(key)}>
          {label} {active ? (sortDir === 1 ? "↑" : "↓") : ""}
        </button>
      </th>
    );
  }

  function toggleGroup(name: string) {
    setCollapsedSites((current) => {
      const next = new Set(current);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }

  const applyConnectivityResult = useCallback(
    (deviceId: string, outcome: "REACHABLE" | "UNREACHABLE" | "AUTH_FAILED") => {
      setDevices((current) =>
        current?.map((device) =>
          device.id === deviceId
            ? {
                ...device,
                connectivity_status: outcome,
                last_seen_at: outcome === "REACHABLE" ? new Date().toISOString() : device.last_seen_at,
              }
            : device
        ) ?? current
      );
    },
    []
  );

  async function testDevice(id: string) {
    setTestingId(id);
    try {
      await api.testDevice(id);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Connectivity test failed to start");
    } finally {
      setTestingId(null);
    }
  }

  function renderRow(d: Device) {
    return (
      <tr key={d.id}>
        <td>
          <Link className="link" href={`/devices/${d.id}`}>
            {d.hostname}
          </Link>
          {d.protected && <span className="tagchip">protected</span>}
        </td>
        <td className="mono">{d.management_ip}</td>
        <td>{d.vendor}</td>
        <td>{d.device_type}</td>
        <td>{d.site?.name ?? "—"}</td>
        <td>{d.role ?? "—"}</td>
        <td>
          <StatusBadge status={d.connectivity_status} />
        </td>
        <td>
          <button
            className="btn btn-secondary"
            disabled={testingId === d.id || !d.enabled || !d.credential_profile_id}
            title={
              !d.enabled
                ? "Disabled devices cannot be tested"
                : !d.credential_profile_id
                  ? "Assign a credential profile before testing"
                  : "Queue a read-only connectivity test"
            }
            onClick={() => testDevice(d.id)}
          >
            {testingId === d.id ? "Testing…" : "Test"}
          </button>
        </td>
      </tr>
    );
  }

  const shownCount = visible === null ? null : visible.length;

  return (
    <>
      <PageHeader
        title="Devices"
        subtitle="Manage your network inventory."
        actions={
          <div className="device-page-actions">
            <BulkConnectivityTest onTaskFinished={applyConnectivityResult} />
            <Link href="/devices/new" className="btn btn-primary">
              + Add Device
            </Link>
          </div>
        }
      />
      <section className="card panel">
        <div className="device-filters">
          <label className="field" style={{ margin: 0 }}>
            Search
            <input
              className="input"
              placeholder="Hostname or IP…"
              aria-label="Search devices"
              value={search}
              onChange={(e) => setParam("search", e.target.value)}
            />
          </label>
          <label className="field" style={{ margin: 0 }}>
            Site
            <select className="select" aria-label="Filter by site" value={site} onChange={(e) => setParam("site", e.target.value)}>
              <option value="">All sites</option>
              {sites.map((s) => (
                <option key={s.id} value={s.name}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field" style={{ margin: 0 }}>
            Vendor
            <select className="select" aria-label="Filter by vendor" value={vendor} onChange={(e) => setParam("vendor", e.target.value)}>
              <option value="">All vendors</option>
              <option value="cisco">Cisco</option>
              <option value="fortinet">Fortinet</option>
            </select>
          </label>
          <label className="field" style={{ margin: 0 }}>
            Role
            <input
              className="input"
              placeholder="access, core…"
              aria-label="Filter by role"
              value={role}
              onChange={(e) => setParam("role", e.target.value)}
            />
          </label>
          <label className="field" style={{ margin: 0 }}>
            Status
            <select className="select" aria-label="Filter by status" value={status} onChange={(e) => setParam("status", e.target.value)}>
              <option value="">All statuses</option>
              {STATUS_OPTIONS.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="flex items-center" style={{ justifyContent: "space-between" }}>
          <p className="small muted mb-0" aria-live="polite">
            {shownCount === null || total === null
              ? "Loading devices…"
              : `Showing ${shownCount} of ${total} devices`}
          </p>
          <DensityToggle density={density} onChange={setDensity} />
        </div>

        {error && <ErrorAlert lead="Could not load devices." message={error} onRetry={() => void load()} />}

        {devices === null && !error && <LoadingSkeleton />}

        {visible !== null && visible.length === 0 && (
          <EmptyState
            title="No devices found"
            hint="Try a different search or filter. Or add a device to start running tasks."
          >
            <Link href="/devices/new" className="btn btn-primary">
              + Add Device
            </Link>
          </EmptyState>
        )}

        {groups !== null &&
          groups.map(([name, rows]) => {
            const collapsed = collapsedSites.has(name);
            return (
              <div key={name} className="mt-4">
                <button
                  type="button"
                  className="section-toggle"
                  aria-expanded={!collapsed}
                  onClick={() => toggleGroup(name)}
                >
                  <span aria-hidden="true">{collapsed ? "▸" : "▾"}</span>
                  {name} <span className="tagchip">{rows.length}</span>
                </button>
                {!collapsed && (
                  <div className="table-wrap mt-2">
                    <table className={`table ${density === "compact" ? "table-compact" : ""}`}>
                      <caption className="sr-only">
                        Devices in {name} with connectivity status
                      </caption>
                      <thead>
                        <tr>
                          {sortHeader("hostname", "Hostname")}
                          {sortHeader("management_ip", "IP Address")}
                          {sortHeader("vendor", "Vendor")}
                          <th>Type</th>
                          {sortHeader("site", "Site")}
                          <th>Role</th>
                          {sortHeader("status", "Status")}
                          <th>Actions</th>
                        </tr>
                      </thead>
                      <tbody>{rows.map(renderRow)}</tbody>
                    </table>
                  </div>
                )}
              </div>
            );
          })}
      </section>
    </>
  );
}

export default function DevicesPage() {
  return (
    <Suspense fallback={<LoadingSkeleton />}>
      <DevicesPageInner />
    </Suspense>
  );
}
