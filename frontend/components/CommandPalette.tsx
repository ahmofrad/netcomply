"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { api, type GlobalSearchResults } from "@/lib/api";
import { trapFocus } from "@/lib/focusTrap";

/**
 * Cross-page quick search (Ctrl+K / Cmd+K). Results come from the typed API
 * client; the server remains authoritative for what the caller may see.
 */
export default function CommandPalette() {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<GlobalSearchResults | null>(null);
  const [loading, setLoading] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setOpen(true);
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (!open) return;
    inputRef.current?.focus();
    const release = panelRef.current ? trapFocus(panelRef.current, () => setOpen(false)) : () => {};
    return release;
  }, [open]);

  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      setResults(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    const timer = setTimeout(() => {
      api
        .globalSearch(trimmed)
        .then(setResults)
        .catch(() => setResults({ devices: [], tasks: [], chats: [] }))
        .finally(() => setLoading(false));
    }, 250);
    return () => clearTimeout(timer);
  }, [query]);

  function moveFocus(delta: number) {
    const links = Array.from(
      panelRef.current?.querySelectorAll<HTMLAnchorElement>("a") ?? []
    );
    if (links.length === 0) return;
    const current = links.indexOf(document.activeElement as HTMLAnchorElement);
    const next = current === -1 ? 0 : (current + delta + links.length) % links.length;
    links[next].focus();
  }

  function close() {
    setOpen(false);
    setQuery("");
    setResults(null);
  }

  const empty =
    results !== null &&
    results.devices.length === 0 &&
    results.tasks.length === 0 &&
    results.chats.length === 0;

  if (!open) return null;

  return (
    <div
      className="app-dialog-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) close();
      }}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label="Search Netcomply"
        className="app-dialog card panel command-palette"
      >
        <div className="command-palette-head">
          <input
            ref={inputRef}
            className="input"
            aria-label="Search devices, tasks, and chats"
            placeholder="Search devices, tasks, chats, and messages…"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Escape") close();
              else if (event.key === "ArrowDown") {
                event.preventDefault();
                moveFocus(1);
              } else if (event.key === "ArrowUp") {
                event.preventDefault();
                moveFocus(-1);
              }
            }}
          />
          <button type="button" className="btn btn-secondary" onClick={close}>
            Close
          </button>
        </div>
        <div
          className="command-palette-results"
          role="listbox"
          aria-label="Search results"
          onKeyDown={(event) => {
            if (event.key === "ArrowDown") {
              event.preventDefault();
              moveFocus(1);
            } else if (event.key === "ArrowUp") {
              event.preventDefault();
              moveFocus(-1);
            } else if (event.key === "Escape") {
              close();
            }
          }}
        >
          {!query.trim() && <p className="small muted">Type a hostname, IP, task id, or chat title.</p>}
          {loading && <p className="small muted">Searching…</p>}
          {!loading && empty && <p className="small muted">No matches for “{query.trim()}”.</p>}
          {results && results.devices.length > 0 && (
            <>
              <p className="small muted command-palette-heading">Devices</p>
              {results.devices.map((d) => (
                <Link key={d.id} href={d.href} className="command-palette-item" onClick={close}>
                  <strong>{d.name}</strong>
                  <span className="small muted">{d.detail}</span>
                </Link>
              ))}
            </>
          )}
          {results && results.tasks.length > 0 && (
            <>
              <p className="small muted command-palette-heading">Tasks</p>
              {results.tasks.map((t) => (
                <Link key={t.id} href={t.href} className="command-palette-item" onClick={close}>
                  <strong>{t.name}</strong>
                  <span className="small muted">{t.detail}</span>
                </Link>
              ))}
            </>
          )}
          {results && results.chats.length > 0 && (
            <>
              <p className="small muted command-palette-heading">Chats</p>
              {results.chats.map((c) => (
                <Link key={c.id} href={c.href} className="command-palette-item" onClick={close}>
                  <strong>{c.title}</strong>
                  {c.detail && <span className="small muted">{c.detail}</span>}
                </Link>
              ))}
            </>
          )}
        </div>
        <p className="small muted mb-0">Press Esc to close. Open again with Ctrl+K.</p>
      </div>
    </div>
  );
}
