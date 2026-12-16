"use client";

import { useEffect, useState, type FormEvent } from "react";
import EmptyState from "@/components/EmptyState";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import { useSettingsIdentity } from "@/components/SettingsAccess";
import { useToast } from "@/components/Toast";
import { api, type DelegationRecord } from "@/lib/api";

function isActive(row: DelegationRecord): boolean {
  const now = Date.now();
  return new Date(row.starts_at).getTime() <= now && new Date(row.ends_at).getTime() > now;
}

/** Approval delegation: name a backup approver for a date range (Item 11). */
export default function ApprovalsSettingsPage() {
  const identity = useSettingsIdentity();
  const { push } = useToast();
  const canDelegate = identity?.permissions.includes("task.approve") ?? false;
  const [rows, setRows] = useState<DelegationRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [delegateUsername, setDelegateUsername] = useState("");
  const [startsAt, setStartsAt] = useState("");
  const [endsAt, setEndsAt] = useState("");
  const [busy, setBusy] = useState(false);

  async function refresh() {
    try {
      setRows(await api.listDelegations());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load delegations");
    }
  }

  const ready = identity !== null;
  // refresh only needs to run when the identity has loaded.
  useEffect(() => {
    if (ready) void refresh();
  }, [ready]);

  async function onCreate(event: FormEvent) {
    event.preventDefault();
    if (busy || !delegateUsername.trim() || !endsAt) return;
    setBusy(true);
    setError(null);
    try {
      await api.createDelegation({
        delegate_username: delegateUsername.trim(),
        starts_at: startsAt ? new Date(startsAt).toISOString() : null,
        ends_at: new Date(endsAt).toISOString(),
      });
      setDelegateUsername("");
      setStartsAt("");
      setEndsAt("");
      push("Delegation saved.");
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save delegation");
    } finally {
      setBusy(false);
    }
  }

  async function onRevoke(id: string) {
    setError(null);
    try {
      await api.deleteDelegation(id);
      push("Delegation revoked.");
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to revoke delegation");
    }
  }

  return (
    <>
      <section className="card panel" aria-labelledby="delegation-form-heading">
        <h2 className="card-title" id="delegation-form-heading">
          Name a backup approver
        </h2>
        <p className="small muted">
          During the window the delegate can approve or reject plans for you. Their decisions show
          your name in the audit trail. The delegate does not need the approver role.
        </p>
        {error && <ErrorAlert message={error} />}
        {canDelegate ? (
          <form className="mt-4" onSubmit={(e) => void onCreate(e)}>
            <div className="grid-3">
              <label className="field">
                <span>Delegate username</span>
                <input
                  className="input"
                  value={delegateUsername}
                  onChange={(e) => setDelegateUsername(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span>Starts (optional, default now)</span>
                <input
                  className="input"
                  type="datetime-local"
                  value={startsAt}
                  onChange={(e) => setStartsAt(e.target.value)}
                />
              </label>
              <label className="field">
                <span>Ends</span>
                <input
                  className="input"
                  type="datetime-local"
                  value={endsAt}
                  onChange={(e) => setEndsAt(e.target.value)}
                  required
                />
              </label>
            </div>
            <div className="mt-4">
              <button className="btn btn-primary" type="submit" disabled={busy}>
                {busy ? "Saving…" : "Create delegation"}
              </button>
            </div>
          </form>
        ) : (
          <p className="small muted mt-4">
            Only approvers can create delegations. You can see windows where you are the delegate.
          </p>
        )}
      </section>

      <section className="card panel mt-4" aria-labelledby="delegation-list-heading">
        <h2 className="card-title" id="delegation-list-heading">
          Delegations
        </h2>
        {rows === null && !error && <LoadingSkeleton />}
        {rows !== null && rows.length === 0 && (
          <EmptyState
            title="No delegations yet"
            hint="Create one above before you go away so approvals do not wait."
          />
        )}
        {rows !== null && rows.length > 0 && (
          <div className="table-wrap mt-2">
            <table className="table">
              <thead>
                <tr>
                  <th>Approver</th>
                  <th>Delegate</th>
                  <th>Starts</th>
                  <th>Ends</th>
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id}>
                    <td>{row.delegator_username ?? row.delegator_id.slice(0, 8)}</td>
                    <td>{row.delegate_username ?? row.delegate_id.slice(0, 8)}</td>
                    <td className="small muted">
                      {row.starts_at.slice(0, 16).replace("T", " ")}
                    </td>
                    <td className="small muted">{row.ends_at.slice(0, 16).replace("T", " ")}</td>
                    <td>{isActive(row) ? "Active" : "Inactive"}</td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-ghost"
                        onClick={() => void onRevoke(row.id)}
                      >
                        Revoke
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
