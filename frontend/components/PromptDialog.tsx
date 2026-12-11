"use client";

import { useEffect, useRef, useState } from "react";
import { trapFocus } from "@/lib/focusTrap";

/**
 * App-styled text prompt (replaces window.prompt).
 * Enter submits, Esc cancels. Initial focus sits in the input.
 */
export default function PromptDialog({
  open,
  title,
  label = "Name",
  placeholder,
  confirmLabel = "Save",
  busy = false,
  onSubmit,
  onCancel,
}: {
  open: boolean;
  title: string;
  label?: string;
  placeholder?: string;
  confirmLabel?: string;
  busy?: boolean;
  onSubmit: (value: string) => void;
  onCancel: () => void;
}) {
  const [value, setValue] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const formRef = useRef<HTMLFormElement>(null);

  useEffect(() => {
    if (!open) return;
    setValue("");
    inputRef.current?.focus();
    const release = formRef.current ? trapFocus(formRef.current, onCancel) : () => {};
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
      <form
        ref={formRef}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="app-dialog card panel"
        onSubmit={(e) => {
          e.preventDefault();
          const trimmed = value.trim();
          if (trimmed) onSubmit(trimmed);
        }}
      >
        <h2 className="card-title">{title}</h2>
        <label className="field">
          {label}
          <input
            ref={inputRef}
            className="input"
            value={value}
            placeholder={placeholder}
            onChange={(e) => setValue(e.target.value)}
          />
        </label>
        <div className="approval-actions">
          <button
            type="button"
            className="btn btn-secondary"
            disabled={busy}
            onClick={onCancel}
          >
            Cancel
          </button>
          <button
            type="submit"
            className="btn btn-primary"
            disabled={busy || !value.trim()}
          >
            {busy ? "Saving…" : confirmLabel}
          </button>
        </div>
      </form>
    </div>
  );
}
