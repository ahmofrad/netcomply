"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type McpServer } from "@/lib/api";

interface McpNavMenuProps {
  collapsed: boolean;
  canManage: boolean;
}

interface PendingPreference {
  enabled: boolean;
  requestId: number;
}

export function mcpEndpointHost(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return "Invalid endpoint URL";
  }
}

/** A disclosure menu for the caller's authorized MCP objects; never a route link. */
export default function McpNavMenu({ collapsed, canManage }: McpNavMenuProps) {
  const pathname = usePathname();
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const latestPreference = useRef(new Map<string, PendingPreference>());
  const requestSequence = useRef(0);
  const loadSequence = useRef(0);
  const loadRegistry = useRef<((showLoading?: boolean) => Promise<void>) | null>(null);
  const pathnameRef = useRef(pathname);
  const [open, setOpen] = useState(false);
  const [servers, setServers] = useState<McpServer[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [pendingIds, setPendingIds] = useState<Set<string>>(new Set());
  const [focusFirstControl, setFocusFirstControl] = useState(0);
  const openFromKeyboard = useRef(false);
  const suppressFocusOpen = useRef(false);

  const load = useCallback(async (showLoading = true) => {
    const sequence = ++loadSequence.current;
    if (showLoading) setLoading(true);
    setError(null);
    try {
      const result = await api.listMcpServers();
      if (sequence !== loadSequence.current) return;
      setServers(result.items);
      setLoaded(true);
      // Reconcile completed preference writes with the fresh server response
      // without allowing an older in-flight response to undo a newer toggle.
      for (const [id, pending] of latestPreference.current) {
        const server = result.items.find((item) => item.id === id);
        if (server?.user_enabled === pending.enabled) latestPreference.current.delete(id);
      }
    } catch (err) {
      if (sequence !== loadSequence.current) return;
      setError(err instanceof Error ? err.message : "Could not load MCP servers.");
    } finally {
      if (sequence === loadSequence.current) setLoading(false);
    }
  }, []);
  loadRegistry.current = load;

  // Open on the trigger's hover/focus/click, but keep the panel open while the
  // pointer or focus moves into it. An empty registry still opens the menu.
  function show() {
    const moveFocus = openFromKeyboard.current;
    setOpen(true);
    if (moveFocus) setFocusFirstControl((current) => current + 1);
    if (!loaded && !loading) void load();
  }

  useEffect(() => {
    if (!open || focusFirstControl === 0) return;
    const frame = window.requestAnimationFrame(() => {
      panelRef.current?.querySelector<HTMLElement>("button:not(:disabled), a[href]")?.focus();
      openFromKeyboard.current = false;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [open, focusFirstControl]);

  function hideIfOutside(relatedTarget: EventTarget | null) {
    if (!(relatedTarget instanceof Node) || !rootRef.current?.contains(relatedTarget)) setOpen(false);
  }

  useEffect(() => {
    if (!open) return;
    function onOutside(event: PointerEvent) {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    }
    function onEscape(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      event.preventDefault();
      setOpen(false);
      triggerRef.current?.focus();
    }
    document.addEventListener("pointerdown", onOutside);
    document.addEventListener("keydown", onEscape);
    return () => {
      document.removeEventListener("pointerdown", onOutside);
      document.removeEventListener("keydown", onEscape);
    };
  }, [open]);

  useEffect(() => {
    if (pathnameRef.current === pathname) return;
    pathnameRef.current = pathname;
    setOpen(false);
    setLoaded(false);
    setServers(null);
  }, [pathname]);

  // Refresh after turnover in another part of the settings page. The event
  // carries no data: the registry response remains the source of truth.
  useEffect(() => {
    function onRegistryChanged() {
      setLoaded(false);
      if (rootRef.current?.contains(document.activeElement) || open) void load(false);
    }
    window.addEventListener("netcomply:mcp-registry-changed", onRegistryChanged);
    return () => window.removeEventListener("netcomply:mcp-registry-changed", onRegistryChanged);
  }, [load, open]);

  function onTriggerKeyDown(event: React.KeyboardEvent<HTMLButtonElement>) {
    if (event.key === "ArrowDown" || event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      openFromKeyboard.current = true;
      show();
    }
  }

  function onMenuKeyDown(event: React.KeyboardEvent<HTMLDivElement>) {
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    const controls = Array.from(panelRef.current?.querySelectorAll<HTMLElement>("button:not(:disabled), a[href]") ?? []);
    if (controls.length === 0) return;
    event.preventDefault();
    const current = controls.indexOf(document.activeElement as HTMLElement);
    if (event.key === "ArrowUp" && current <= 0) {
      openFromKeyboard.current = false;
      suppressFocusOpen.current = true;
      triggerRef.current?.focus();
    } else if (event.key === "Home") controls[0].focus();
    else if (event.key === "End") controls.at(-1)?.focus();
    else if (event.key === "ArrowDown") controls[(current + 1 + controls.length) % controls.length].focus();
    else controls[(current - 1 + controls.length) % controls.length].focus();
  }

  async function togglePreference(server: McpServer) {
    if (pendingIds.has(server.id)) return;
    const enabled = !server.user_enabled;
    const requestId = ++requestSequence.current;
    latestPreference.current.set(server.id, { enabled, requestId });
    setPendingIds((current) => new Set(current).add(server.id));
    setError(null);
    setNotice(null);
    try {
      await api.setMcpPreference(server.id, enabled);
      if (latestPreference.current.get(server.id)?.requestId === requestId) {
        latestPreference.current.delete(server.id);
        setNotice(`${server.name} ${enabled ? "enabled" : "disabled"} for you. Refreshing authorized servers…`);
      }
      // Reload on every successful preference change so access, newly granted
      // objects, and modifications from another administrator are reconciled.
      await loadRegistry.current?.(false);
    } catch (err) {
      if (latestPreference.current.get(server.id)?.requestId === requestId) {
        latestPreference.current.delete(server.id);
        setError(err instanceof Error ? err.message : "Could not update your MCP preference.");
      }
    } finally {
      setPendingIds((current) => {
        const next = new Set(current);
        next.delete(server.id);
        return next;
      });
    }
  }

  const active = pathname === "/settings/mcp" || pathname.startsWith("/settings/mcp/");
  return (
    <div
      ref={rootRef}
      className="mcp-nav"
      onMouseEnter={show}
      onMouseLeave={(event) => hideIfOutside(event.relatedTarget)}
      onFocus={(event) => {
        if ((event.target as Node) !== triggerRef.current || !suppressFocusOpen.current) show();
      }}
      onBlur={(event) => {
        if ((event.target as Node) === triggerRef.current) suppressFocusOpen.current = false;
        hideIfOutside(event.relatedTarget);
      }}
    >
      <button
        ref={triggerRef}
        className={`mcp-nav-trigger nav-item${active ? " active" : ""}${open ? " expanded" : ""}`}
        type="button"
        title={collapsed ? "MCP connections" : undefined}
        aria-label="MCP connections"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls="mcp-nav-menu"
        aria-current={undefined}
        onClick={() => {
          if (open) setOpen(false);
          else show();
        }}
        onKeyDown={onTriggerKeyDown}
      >
        <span className="ico mcp-plug-icon" aria-hidden="true"><i /><i /></span>
        <span className="label">MCP</span>
        <span className="mcp-nav-chevron" aria-hidden="true">›</span>
      </button>
      {open && (
        <div
          ref={panelRef}
          id="mcp-nav-menu"
          className="mcp-nav-menu"
          role="menu"
          aria-label="Authorized MCP servers"
          onKeyDown={onMenuKeyDown}
        >
          <div className="mcp-nav-menu-head">
            <div>
              <strong>MCP connections</strong>
              <span>Your authorized external tools</span>
            </div>
            <button type="button" className="mcp-icon-button" onClick={() => void load()} disabled={loading} aria-label="Refresh MCP server list" title="Refresh server list">↻</button>
          </div>
          {loading && servers === null && <div className="mcp-nav-state" role="status">Loading authorized servers…</div>}
          {error && (
            <div className="mcp-nav-state mcp-nav-error" role="alert">
              <span>{error}</span>
              <button type="button" className="link-btn" onClick={() => void load()}>Try again</button>
            </div>
          )}
          {notice && <div className="mcp-nav-notice" role="status">{notice}</div>}
          {servers !== null && servers.length === 0 && !error && (
            <div className="mcp-nav-state">No authorized MCP servers. Contact an administrator to request access.</div>
          )}
          {servers && servers.length > 0 && (
            <ul className="mcp-nav-server-list">
              {servers.map((server) => {
                const pending = latestPreference.current.get(server.id);
                const shownPreference = pending?.enabled ?? server.user_enabled;
                const globallyAvailable = server.enabled && server.accessible;
                const busy = pendingIds.has(server.id);
                const reason = !server.accessible
                  ? "Your group access no longer includes this server."
                  : !server.enabled
                    ? "Disabled globally by an administrator."
                    : shownPreference ? "Enabled for you" : "Disabled for you";
                return (
                  <li key={server.id}>
                    <div className="mcp-nav-server">
                      <div className="mcp-nav-server-name">
                        <span className="mcp-connection-dot" aria-hidden="true" />
                        <strong>{server.name}</strong>
                        <button
                          type="button"
                          role="menuitemcheckbox"
                          aria-checked={shownPreference}
                          className={`mcp-preference-switch${shownPreference ? " on" : ""}`}
                          disabled={busy}
                          onClick={() => void togglePreference(server)}
                          aria-label={`${shownPreference ? "Disable" : "Enable"} ${server.name} for you`}
                          title={reason}
                        >
                          <span aria-hidden="true" />
                          <span className="mcp-switch-text">{busy ? "Saving" : shownPreference ? "On" : "Off"}</span>
                        </button>
                      </div>
                      <span className="mcp-nav-host" title={server.url}>{mcpEndpointHost(server.url)}</span>
                      <div className="mcp-nav-availability">
                        <span className={globallyAvailable ? "available" : "unavailable"}>{globallyAvailable ? "Available" : server.accessible ? "Globally disabled" : "Not authorized"}</span>
                        <span aria-hidden="true">·</span>
                        <span>{shownPreference ? "Personal enabled" : "Personal disabled"}</span>
                      </div>
                    </div>
                    {canManage && <Link role="menuitem" className="mcp-server-settings-link" href="/settings/mcp" aria-label={`Open settings for ${server.name}`} title={`Open ${server.name} settings`} onClick={() => setOpen(false)}>Manage</Link>}
                  </li>
                );
              })}
            </ul>
          )}
          {canManage && <Link role="menuitem" className="mcp-manage-link" href="/settings/mcp" onClick={() => setOpen(false)}>Manage servers <span aria-hidden="true">→</span></Link>}
          {loading && servers !== null && <div className="mcp-nav-refreshing" role="status">Refreshing…</div>}
        </div>
      )}
    </div>
  );
}
