"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { api, type GlobalSearchResults } from "@/lib/api";
import NavIcon from "@/components/NavIcon";

/** Sidebar search across devices, tasks, and chats. Press "/" anywhere to focus. */
export default function GlobalSearch() {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<GlobalSearchResults | null>(null);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const target = e.target as HTMLElement | null;
      const typing =
        target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.tagName === "SELECT" || target.isContentEditable);
      if (e.key === "/" && !typing) {
        e.preventDefault();
        inputRef.current?.focus();
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    function onClick(e: MouseEvent) {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", onClick);
    return () => document.removeEventListener("mousedown", onClick);
  }, []);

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
        .then((res) => setResults(res))
        .catch(() => setResults({ devices: [], tasks: [], chats: [] }))
        .finally(() => setLoading(false));
    }, 250);
    return () => clearTimeout(timer);
  }, [query]);

  const empty =
    results !== null &&
    results.devices.length === 0 &&
    results.tasks.length === 0 &&
    results.chats.length === 0;

  return (
    <div ref={rootRef} className="global-search">
      <label className="sr-only" htmlFor="global-search-input">
        Search devices, tasks, and chats
      </label>
      <span className="global-search-icon" aria-hidden="true">
        <NavIcon name="search" />
      </span>
      <input
        id="global-search-input"
        ref={inputRef}
        className="input global-search-input"
        placeholder="Search…  ( / )"
        value={query}
        onChange={(e) => {
          setQuery(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            setOpen(false);
            (e.target as HTMLInputElement).blur();
          }
        }}
      />
      {open && query.trim() && (
        <div className="global-search-results card panel" role="listbox" aria-label="Search results">
          {loading && <p className="small muted">Searching…</p>}
          {!loading && empty && <p className="small muted">No matches for “{query.trim()}”.</p>}
          {results && results.devices.length > 0 && (
            <>
              <p className="small muted global-search-heading">Devices</p>
              {results.devices.map((d) => (
                <Link key={d.id} href={d.href} className="global-search-item" onClick={() => setOpen(false)}>
                  <strong>{d.name}</strong>
                  <span className="small muted">{d.detail}</span>
                </Link>
              ))}
            </>
          )}
          {results && results.tasks.length > 0 && (
            <>
              <p className="small muted global-search-heading">Tasks</p>
              {results.tasks.map((t) => (
                <Link key={t.id} href={t.href} className="global-search-item" onClick={() => setOpen(false)}>
                  <strong>{t.name}</strong>
                  <span className="small muted">{t.detail}</span>
                </Link>
              ))}
            </>
          )}
          {results && results.chats.length > 0 && (
            <>
              <p className="small muted global-search-heading">Chats</p>
              {results.chats.map((c) => (
                <Link key={c.id} href={c.href} className="global-search-item" onClick={() => setOpen(false)}>
                  <strong>{c.title}</strong>
                </Link>
              ))}
            </>
          )}
        </div>
      )}
    </div>
  );
}
