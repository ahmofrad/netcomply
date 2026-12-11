"use client";

import { useEffect, useRef, useState } from "react";
import { trapFocus } from "@/lib/focusTrap";
import type { UserRecord } from "@/lib/api";

const ROLES = ["viewer", "operator", "engineer", "approver", "admin"];

/** Edit an account: display name, roles, or a new password (admin only). */
export default function UserEditDialog({
  user,
  busy,
  error,
  onSave,
  onCancel,
}: {
  user: UserRecord | null;
  busy: boolean;
  error: string | null;
  onSave: (payload: { display_name: string; roles: string[]; password?: string }) => void;
  onCancel: () => void;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const [displayName, setDisplayName] = useState("");
  const [roles, setRoles] = useState<string[]>([]);
  const [password, setPassword] = useState("");

  useEffect(() => {
    if (!user) return;
    setDisplayName(user.display_name ?? "");
    setRoles(user.roles);
    setPassword("");
    cancelRef.current?.focus();
    const release = dialogRef.current ? trapFocus(dialogRef.current, onCancel) : () => {};
    return release;
  }, [user, onCancel]);

  if (!user) return null;

  return (
    <div
      className="app-dialog-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onCancel();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={`Edit ${user.username}`}
        className="app-dialog card panel narrow-dialog"
      >
        <h2 className="card-title">Edit {user.username}</h2>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            onSave({
              display_name: displayName,
              roles,
              ...(password ? { password } : {}),
            });
          }}
        >
          <label className="field">
            Display name
            <input
              className="input"
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
            />
          </label>
          <div className="field">
            <span>Roles</span>
            <div className="flex gap-3 wrap mt-15">
              {ROLES.map((role) => (
                <label key={role} className="flex gap-4 items-center">
                  <input
                    type="checkbox"
                    checked={roles.includes(role)}
                    onChange={(event) =>
                      setRoles((current) =>
                        event.target.checked
                          ? [...current, role]
                          : current.filter((item) => item !== role)
                      )
                    }
                  />
                  {role}
                </label>
              ))}
            </div>
          </div>
          <label className="field">
            New password (optional, min 8 chars)
            <input
              className="input"
              type="password"
              minLength={8}
              autoComplete="new-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          </label>
          {error && <p className="small" role="alert">{error}</p>}
          <div className="approval-actions">
            <button ref={cancelRef} type="button" className="btn btn-secondary" disabled={busy} onClick={onCancel}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? "Saving…" : "Save changes"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
