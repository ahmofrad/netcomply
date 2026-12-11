"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import ConfirmDialog from "@/components/ConfirmDialog";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import { useSettingsIdentity } from "@/components/SettingsAccess";
import { api, type CapabilityRecord, type CapabilityRisk } from "@/lib/api";
import {
  CAPABILITY_RISKS,
  NO_CAPABILITY_FILTERS,
  canManageCapabilities,
  capabilityChanges,
  capabilityRestorePayload,
  filterCapabilities,
  isCapabilityCustomized,
  riskBadge,
  type CapabilityFilters,
} from "@/lib/capabilities";

const DESCRIPTION_MAX = 500;

interface Draft {
  description: string;
  risk: CapabilityRisk;
}

function draftOf(capability: CapabilityRecord): Draft {
  return {
    description: capability.description,
    risk: capability.risk,
  };
}

function errorMessage(error: unknown, fallback: string) {
  return error instanceof Error ? error.message : fallback;
}

export default function CapabilitiesSettingsPage() {
  const identity = useSettingsIdentity();
  const permissions = identity?.permissions ?? [];
  const canRead = permissions.includes("task.read");
  const canManage = canManageCapabilities(permissions);
  const [capabilities, setCapabilities] = useState<CapabilityRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [filters, setFilters] = useState<CapabilityFilters>(NO_CAPABILITY_FILTERS);
  const [editingName, setEditingName] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  /** Name of the capability with an in-flight request, or "*" for a page-level request. */
  const [confirmRestoreAll, setConfirmRestoreAll] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setCapabilities((await api.listCapabilities()).items);
    } catch (e) {
      setError(errorMessage(e, "Failed to load capabilities"));
    }
  }, []);

  useEffect(() => {
    if (canRead) void load();
  }, [canRead, load]);

  const visible = useMemo(
    () => (capabilities === null ? [] : filterCapabilities(capabilities, filters)),
    [capabilities, filters]
  );
  const customizedCount = capabilities?.filter(isCapabilityCustomized).length ?? 0;

  function startEditing(capability: CapabilityRecord) {
    if (!canManage || busy) return;
    setEditingName(capability.name);
    setDraft(draftOf(capability));
    setNotice(null);
  }

  function cancelEditing() {
    setEditingName(null);
    setDraft(null);
  }

  function updateDraft(patch: Partial<Draft>) {
    setDraft((current) => (current === null ? current : { ...current, ...patch }));
  }

  async function save() {
    if (!canManage || !draft || editingName === null || busy) return;
    const saved = capabilities?.find((capability) => capability.name === editingName);
    if (!saved) return;
    const changes = capabilityChanges(saved, draft);
    if (!draft.description.trim()) {
      setError("Description cannot be blank.");
      return;
    }
    // Nothing changed: leave edit mode without sending a request.
    if (Object.keys(changes).length === 0) {
      cancelEditing();
      return;
    }
    setBusy(editingName);
    setError(null);
    setNotice(null);
    try {
      const updated = await api.updateCapability(saved.name, { ...changes, updated_at: saved.updated_at });
      setCapabilities((current) => current?.map((c) => (c.name === updated.name ? updated : c)) ?? current);
      cancelEditing();
      setNotice(`Saved "${updated.name}".`);
    } catch (e) {
      setError(errorMessage(e, "Failed to save capability"));
    } finally {
      setBusy(null);
    }
  }

  async function restore(capability: CapabilityRecord) {
    if (!canManage || busy) return;
    setBusy(capability.name);
    setError(null);
    setNotice(null);
    try {
      const updated = await api.updateCapability(
        capability.name,
        { ...capabilityRestorePayload(capability), updated_at: capability.updated_at }
      );
      setCapabilities((current) => current?.map((c) => (c.name === updated.name ? updated : c)) ?? current);
      if (editingName === capability.name) cancelEditing();
      setNotice(`Restored "${updated.name}" to its code default.`);
    } catch (e) {
      setError(errorMessage(e, "Failed to restore capability"));
    } finally {
      setBusy(null);
    }
  }

  async function restoreAll() {
    if (!canManage || busy) return;
    setBusy("*");
    setError(null);
    setNotice(null);
    try {
      const result = await api.restoreCapabilityDefaults();
      setCapabilities(result.items);
      cancelEditing();
      setNotice("All capabilities restored to their code defaults.");
    } catch (e) {
      setError(errorMessage(e, "Failed to restore defaults"));
    } finally {
      setBusy(null);
    }
  }

  if (identity === null) return <LoadingSkeleton />;
  if (!canRead) return <ErrorAlert message="You need task.read to view capabilities." />;

  return (
    <>
      <div className="settings-content-topbar">
        <p className="small muted mb-0">
          {capabilities === null
            ? "Loading capabilities…"
            : `${visible.length} of ${capabilities.length} shown · ${customizedCount} customized`}
        </p>
        {canManage && (
          <button
            type="button"
            className="btn btn-secondary"
            disabled={busy !== null || customizedCount === 0}
            onClick={() => setConfirmRestoreAll(true)}
          >
            {busy === "*" ? "Restoring…" : "Restore all defaults"}
          </button>
        )}
      </div>

      {error && <ErrorAlert message={error} />}
      {notice && <div className="infobox" role="status">{notice}</div>}

      <div className="capabilities-toolbar">
        <label className="field capabilities-search">
          Search
          <input
            type="search"
            className="input"
            placeholder="Filter by name, description, or permission…"
            value={filters.query}
            onChange={(e) => setFilters({ ...filters, query: e.target.value })}
          />
        </label>
        <label className="field capabilities-filter">
          Risk
          <select
            className="select"
            value={filters.risk}
            onChange={(e) => setFilters({ ...filters, risk: e.target.value as CapabilityFilters["risk"] })}
          >
            <option value="all">All risks</option>
            {CAPABILITY_RISKS.map((risk) => (
              <option key={risk} value={risk}>{risk}</option>
            ))}
          </select>
        </label>
        <label className="field capabilities-filter">
          Access
          <select
            className="select"
            value={filters.access}
            onChange={(e) => setFilters({ ...filters, access: e.target.value as CapabilityFilters["access"] })}
          >
            <option value="all">All access</option>
            <option value="read">read</option>
            <option value="write">write</option>
          </select>
        </label>
      </div>

      <section className="card panel">
        {capabilities === null && !error && <LoadingSkeleton />}
        {capabilities !== null && capabilities.length === 0 && (
          <p className="small muted">No capabilities are registered.</p>
        )}
        {capabilities !== null && capabilities.length > 0 && visible.length === 0 && (
          <p className="small muted">No capabilities match the current filters.</p>
        )}
        {visible.length > 0 && (
          <div className="table-wrap">
            <table className="table capabilities-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Description</th>
                  <th>Access</th>
                  <th>Risk</th>
                  <th>Approval</th>
                  {canManage && <th className="capabilities-actions" aria-label="Actions"></th>}
                </tr>
              </thead>
              <tbody>
                {visible.map((capability) => {
                  const editing = editingName === capability.name && draft !== null;
                  const customized = isCapabilityCustomized(capability);
                  if (editing) {
                    const changes = capabilityChanges(capability, draft);
                    return (
                      <tr key={capability.name} className="capabilities-editing">
                        <td className="capabilities-name">
                          <span className="mono">{capability.name}</span>
                          <span className="small muted capabilities-name-meta">v{capability.version}</span>
                        </td>
                        <td>
                          <label className="sr-only" htmlFor={`capability-description-${capability.name}`}>
                            Description
                          </label>
                          <textarea
                            id={`capability-description-${capability.name}`}
                            className="input capabilities-description"
                            value={draft.description}
                            rows={3}
                            maxLength={DESCRIPTION_MAX}
                            disabled={busy !== null}
                            onChange={(e) => updateDraft({ description: e.target.value })}
                          />
                          <span className="small muted">
                            {draft.description.length}/{DESCRIPTION_MAX}
                          </span>
                        </td>
                        <td>
                          <span className={`status ${capability.access === "write" ? "amber" : "grey"}`}>
                            {capability.access}
                          </span>
                        </td>
                        <td>
                          <label className="sr-only" htmlFor={`capability-risk-${capability.name}`}>Risk</label>
                          <select
                            id={`capability-risk-${capability.name}`}
                            className="select capabilities-select"
                            value={draft.risk}
                            disabled={busy !== null}
                            onChange={(e) => updateDraft({ risk: e.target.value as CapabilityRisk })}
                          >
                            {CAPABILITY_RISKS.map((risk) => (
                              <option key={risk} value={risk}>{risk}</option>
                            ))}
                          </select>
                        </td>
                        <td>
                          <span className={capability.approval_required ? "status blue" : "status grey"}>
                            {capability.approval_required ? "Required" : "Not required"}
                          </span>
                          <span className="small muted capabilities-name-meta">Fixed by safety policy</span>
                        </td>
                        {canManage && (
                          <td className="nowrap capabilities-actions">
                            <button
                              type="button"
                              className="btn btn-primary btn-compact"
                              disabled={busy !== null || Object.keys(changes).length === 0}
                              onClick={() => void save()}
                            >
                              {busy === capability.name ? "Saving…" : "Save"}
                            </button>{" "}
                            <button
                              type="button"
                              className="btn btn-secondary btn-compact"
                              disabled={busy !== null}
                              onClick={cancelEditing}
                            >
                              Cancel
                            </button>
                          </td>
                        )}
                      </tr>
                    );
                  }
                  return (
                    <tr key={capability.name} className={customized ? "capabilities-customized" : undefined}>
                      <td className="capabilities-name">
                        <span className="mono">{capability.name}</span>
                        <span className="small muted capabilities-name-meta">
                          v{capability.version} · {capability.permission}
                        </span>
                        <span className="small muted capabilities-name-meta">
                          {capability.supported_platforms.join(", ") || "—"}
                        </span>
                      </td>
                      <td className="capabilities-description-cell">{capability.description}</td>
                      <td>
                        <span className={`status ${capability.access === "write" ? "amber" : "grey"}`}>
                          {capability.access}
                        </span>
                      </td>
                      <td>
                        <span className={riskBadge(capability.risk)}>{capability.risk}</span>
                      </td>
                      <td>
                        <span className={capability.approval_required ? "status blue" : "status grey"}>
                          {capability.approval_required ? "Required" : "Not required"}
                        </span>
                        {customized && (
                          <span className="tagchip capabilities-customized-tag" title="Differs from the code default">
                            Customized
                          </span>
                        )}
                      </td>
                      {canManage && (
                        <td className="nowrap capabilities-actions">
                          <button
                            type="button"
                            className="btn btn-secondary btn-compact"
                            disabled={busy !== null}
                            onClick={() => startEditing(capability)}
                          >
                            Edit
                          </button>{" "}
                          <button
                            type="button"
                            className="btn btn-secondary btn-compact"
                            disabled={busy !== null || !customized}
                            title={customized ? "Restore the code default" : "Already at the code default"}
                            onClick={() => void restore(capability)}
                          >
                            Restore
                          </button>
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <ConfirmDialog
        open={confirmRestoreAll}
        title="Restore every capability to its code default?"
        effect="Customized descriptions and base-risk labels will be reset. Approval rules will not change, and historical plans keep their values."
        confirmLabel="Restore all defaults"
        busy={busy === "*"}
        onConfirm={() => void restoreAll().then(() => setConfirmRestoreAll(false))}
        onCancel={() => setConfirmRestoreAll(false)}
      />
      <p className="small muted mt-4">
        Administrators can edit descriptions and base-risk labels for new plans. Names, access, permissions,
        supported platforms, parameter schemas, and approval requirements stay code-defined. Restoring defaults
        never changes historical plans or approvals. Administrator descriptions are not sent to the AI as instructions.
      </p>
    </>
  );
}
