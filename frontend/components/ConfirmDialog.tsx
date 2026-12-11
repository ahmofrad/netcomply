"use client";

import { useEffect, useRef } from "react";
import { trapFocus } from "@/lib/focusTrap";

/**
 * App-styled confirmation dialog (replaces window.confirm).
 * Focus moves to the cancel button on open so Enter never confirms a
 * destructive action by accident. Esc cancels; the backdrop click cancels.
 */
export default function ConfirmDialog({
  open,
  title,
  effect,
  confirmLabel = "Confirm",
  danger = false,
  busy = false,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  effect?: string;
  confirmLabel?: string;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const cancelRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    cancelRef.current?.focus();
    const release = dialogRef.current ? trapFocus(dialogRef.current, onCancel) : () => {};
    return release;
  }, [open, onCancel]);

  if (!open) return null;

  return (
    <div
      className="app-dialog-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onCancel();
      }}
    >
      <div
        ref={dialogRef}
        role="alertdialog"
        aria-modal="true"
        aria-label={title}
        className="app-dialog card panel"
      >
        <h2 className="card-title">{title}</h2>
        {effect && <p className="muted">{effect}</p>}
        <div className="approval-actions">
          <button
            ref={cancelRef}
            type="button"
            className="btn btn-secondary"
            disabled={busy}
            onClick={onCancel}
          >
            Cancel
          </button>
          <button
            type="button"
            className={`btn ${danger ? "btn-danger" : "btn-primary"}`}
            disabled={busy}
            onClick={onConfirm}
          >
            {busy ? "Working…" : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
