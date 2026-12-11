"use client";

import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api";

type Candidate = {
  hostname: string;
  management_ip?: string | null;
  platform?: string;
  role?: string | null;
  site?: string | null;
  status: "new" | "existing" | "conflict" | "unsupported";
  reason: string;
};

type ImportResult = {
  preview_id: string;
  status?: string;
  new_count: number;
  existing_count: number;
  conflict_count: number;
  unsupported_count: number;
  created_count?: number;
  created?: { device_id: string; hostname: string; management_ip: string }[];
  skipped_count?: number;
  skipped?: Candidate[];
  failed_count?: number;
  failed?: Candidate[];
  candidates?: Candidate[];
  expires_at?: string;
  error_code?: string;
  message?: string;
};

export default function NetboxImportResult({ data }: { data: Record<string, unknown> }) {
  const result = data as unknown as ImportResult;
  const [busy, setBusy] = useState(false);
  const [accepted, setAccepted] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const isConfirmation = result.created_count !== undefined;

  async function confirmImport() {
    setBusy(true);
    setError(null);
    try {
      await api.confirmNetboxImport(result.preview_id);
      setAccepted(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not queue the import.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="netbox-import-result" aria-label="NetBox inventory import">
      <div className="netbox-import-heading">
        <h3>{isConfirmation ? "NetBox inventory import result" : "Review NetBox switches"}</h3>
        <span className="small muted">Inventory only · no device connections</span>
      </div>
      {isConfirmation ? (
        <>
          <p className="small">
            Added <strong>{result.created_count ?? 0}</strong> switches. Credentials remain unassigned.
            Existing inventory was not modified.
            {(result.skipped_count ?? 0) > 0 && ` ${result.skipped_count} skipped.`}
            {(result.failed_count ?? 0) > 0 && ` ${result.failed_count} failed.`}
          </p>
          {(result.created?.length ?? 0) > 0 && (
            <ul className="netbox-import-created">
              {result.created?.map((device) => (
                <li key={device.device_id}>
                  <Link className="link" href={`/devices/${device.device_id}`}>{device.hostname}</Link>
                  <span className="mono muted">{device.management_ip}</span>
                </li>
              ))}
            </ul>
          )}
          {[...(result.skipped ?? []), ...(result.failed ?? [])].length > 0 && (
            <ul className="netbox-import-skipped" aria-label="Rows not imported">
              {[...(result.skipped ?? []), ...(result.failed ?? [])].map((candidate, index) => (
                <li key={`${candidate.hostname}-${index}`}>
                  <strong>{candidate.hostname}</strong>
                  <span className="small muted">{candidate.reason}</span>
                </li>
              ))}
            </ul>
          )}
        </>
      ) : (
        <>
          <div className="netbox-import-counts">
            <span><strong>{result.new_count}</strong> new</span>
            <span><strong>{result.existing_count}</strong> existing</span>
            <span><strong>{result.conflict_count}</strong> conflicts</span>
            <span><strong>{result.unsupported_count}</strong> unsupported</span>
          </div>
          {(result.candidates?.length ?? 0) > 0 && (
            <div className="table-wrap netbox-import-table-wrap">
              <table className="table">
                <caption className="sr-only">NetBox switch import review</caption>
                <thead><tr><th>Switch</th><th>Management IP</th><th>Site</th><th>Status</th></tr></thead>
                <tbody>
                  {result.candidates?.map((candidate, index) => (
                    <tr key={`${candidate.hostname}-${candidate.management_ip ?? index}`}>
                      <td><strong>{candidate.hostname}</strong><small className="netbox-import-reason">{candidate.reason}</small></td>
                      <td className="mono">{candidate.management_ip ?? "Not provided"}</td>
                      <td>{candidate.site ?? "—"}</td>
                      <td><span className={`status ${candidate.status === "new" ? "blue" : candidate.status === "existing" ? "green" : "amber"}`}>{candidate.status}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="small muted">
            Only new, validated switches will be added. Credentials remain unassigned until you choose a profile.
            {result.expires_at && ` Preview expires ${new Date(result.expires_at).toLocaleString()}.`}
          </p>
          <button
            className="btn btn-primary"
            type="button"
            onClick={confirmImport}
            disabled={busy || accepted || result.new_count === 0}
          >
            {accepted ? "Import queued" : busy ? "Queueing import…" : `Import ${result.new_count} new switches`}
          </button>
        </>
      )}
      {accepted && <p className="small muted" role="status">The confirmed import is queued as an audited task.</p>}
      {error && <p className="errorbox" role="alert">{error}</p>}
    </section>
  );
}
