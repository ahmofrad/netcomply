"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import ConfirmDialog from "@/components/ConfirmDialog";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import { mcpEndpointHost } from "@/components/McpNavMenu";
import {
  api,
  type McpAccessGroup,
  type McpConnectorTemplate,
  type McpServer,
  type McpTool,
  type UserRecord,
} from "@/lib/api";

interface Me { permissions: string[] }

type McpTab = "overview" | "tools";
type McpSettingsTab = "servers" | "groups" | "create";
const MCP_SETTINGS_TABS: { id: McpSettingsTab; label: string }[] = [
  { id: "servers", label: "Server objects" },
  { id: "groups", label: "Access groups" },
  { id: "create", label: "Add connection" },
];
type BusyAction = "save" | "discover" | "delete" | "invoke" | null;

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

function sameMembers(left: string[], right: string[]): boolean {
  return left.length === right.length && [...left].sort().every((id, index) => id === [...right].sort()[index]);
}

function ServerIndex({
  servers,
  selectedId,
  onSelect,
  onRefresh,
  loading,
}: {
  servers: McpServer[];
  selectedId: string;
  onSelect: (id: string) => void;
  onRefresh: () => Promise<void>;
  loading: boolean;
}) {
  return (
    <aside className="card mcp-registry" aria-label="Registered MCP servers">
      <div className="mcp-registry-heading">
        <div>
          <h2 className="card-title mb-05">Server registry</h2>
          <p className="small muted mb-0">{servers.length} authorized {servers.length === 1 ? "object" : "objects"}</p>
        </div>
        <button type="button" className="mcp-refresh-button" onClick={() => void onRefresh()} disabled={loading} aria-label="Refresh registered MCP servers" title="Refresh registered servers">↻</button>
      </div>
      {servers.length === 0 ? (
        <div className="mcp-registry-empty">
          <span className="mcp-empty-symbol" aria-hidden="true">⌁</span>
          <h3>No MCP servers</h3>
          <p className="small muted">No registered objects are available to your account. An administrator can create a connection and grant group access.</p>
        </div>
      ) : (
        <div className="mcp-registry-list">
          {servers.map((server) => (
            <button
              type="button"
              key={server.id}
              className={`mcp-registry-item${selectedId === server.id ? " selected" : ""}`}
              aria-pressed={selectedId === server.id}
              onClick={() => onSelect(server.id)}
            >
              <span className="mcp-registry-item-top">
                <strong>{server.name}</strong>
                <span className={`status ${server.enabled && server.accessible ? "green" : "grey"}`}>
                  {server.enabled && server.accessible ? "Available" : server.enabled ? "No access" : "Global off"}
                </span>
              </span>
              <span className="mcp-registry-host" title={server.url}>{mcpEndpointHost(server.url)}</span>
              <span className="mcp-registry-meta">
                <span>{server.allowed_tools.length} allowed {server.allowed_tools.length === 1 ? "tool" : "tools"}</span>
                <span aria-hidden="true">·</span>
                <span>{server.user_enabled ? "Personal on" : "Personal off"}</span>
              </span>
            </button>
          ))}
        </div>
      )}
    </aside>
  );
}

function McpInvocationTest({
  server,
  tools,
  canInvoke,
  busy,
  onInvoke,
  taskId,
}: {
  server: McpServer;
  tools: McpTool[] | null;
  canInvoke: boolean;
  busy: boolean;
  onInvoke: (tool: McpTool, argumentsJson: string) => Promise<void>;
  taskId: string | null;
}) {
  const [selected, setSelected] = useState("");
  const [argumentsJson, setArgumentsJson] = useState("{}");

  // Invocation uses only the last saved allowlist and a descriptor obtained
  // from discovery. A locally staged allowlist cannot expand this authority.
  const invocableTools = tools?.filter((item) => server.allowed_tools.includes(item.name)) ?? [];
  const tool = invocableTools.find((item) => item.name === selected);
  const guard = !server.enabled
    ? "This server is disabled globally. Save global enablement before invoking a tool."
    : !server.accessible
      ? "Your current group membership does not authorize this server."
      : !server.user_enabled
        ? "This server is disabled for you. Enable it in the MCP sidebar first."
        : !canInvoke
          ? "Your account does not have mcp.invoke permission. Personal MCP access does not grant direct execution."
          : !tools
            ? "An administrator must discover tools to supply their current reviewed schemas before invocation."
            : invocableTools.length === 0
              ? "No saved allowlisted tool has a matching discovered descriptor. Ask an administrator to review tools."
              : null;

  return (
    <section className="mcp-invoke-panel" aria-labelledby={`invoke-title-${server.id}`}>
      <div className="mcp-section-heading">
        <div>
          <h3 id={`invoke-title-${server.id}`}>Direct invocation test</h3>
          <p className="small muted">Run a reviewed tool against its saved connection. This submits an external read task, not a device action.</p>
        </div>
        <span className="status blue">Read task</span>
      </div>
      {guard ? (
        <p className="small muted mb-0">{guard}</p>
      ) : (
        <form onSubmit={(event) => { event.preventDefault(); if (tool) void onInvoke(tool, argumentsJson); }}>
          <label className="field">
            Reviewed, allowlisted tool
            <select className="select mono" value={selected} disabled={busy || !tool && invocableTools.length === 0} onChange={(event) => { setSelected(event.target.value); }} required>
              <option value="">Select a tool…</option>
              {invocableTools.map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}
            </select>
          </label>
          {tool?.description && <p className="mcp-untrusted-description small muted">{tool.description}</p>}
          <label className="field">
            JSON arguments
            <textarea className="input mono" rows={5} value={argumentsJson} onChange={(event) => setArgumentsJson(event.target.value)} disabled={busy} spellCheck={false} />
            <span className="hint">
              Required: {(tool?.input_schema.required ?? []).join(", ") || "none"}. Unknown top-level fields are rejected.
              The current descriptor is pinned by its discovery hash and rechecked by the backend before a single invocation.
            </span>
          </label>
          <div className="flex wrap items-center">
            <button className="btn btn-secondary" type="submit" disabled={busy || !tool}>Invoke as read task</button>
            {taskId && <Link className="btn btn-primary" href={`/tasks/${taskId}`}>Open task</Link>}
          </div>
        </form>
      )}
    </section>
  );
}

function McpConnection({
  server,
  groups,
  preferenceBusy,
  canManage,
  canInvoke,
  onRefresh,
  onPreference,
  onError,
}: {
  server: McpServer;
  groups: McpAccessGroup[];
  preferenceBusy: boolean;
  canManage: boolean;
  canInvoke: boolean;
  onRefresh: () => Promise<void>;
  onPreference: (server: McpServer, enabled: boolean) => Promise<void>;
  onError: (message: string | null) => void;
}) {
  const [tab, setTab] = useState<McpTab>("overview");
  const [url, setUrl] = useState(server.url);
  const [enabled, setEnabled] = useState(server.enabled);
  const [verifyTls, setVerifyTls] = useState(server.verify_tls);
  const [token, setToken] = useState("");
  const [clearToken, setClearToken] = useState(false);
  const [groupIds, setGroupIds] = useState(server.group_ids);
  const [allowedTools, setAllowedTools] = useState(server.allowed_tools);
  const [tools, setTools] = useState<McpTool[] | null>(null);
  const [discoveredTotal, setDiscoveredTotal] = useState<number | null>(null);
  const [busy, setBusy] = useState<BusyAction>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [taskId, setTaskId] = useState<string | null>(null);

  const connectionDirty = url.trim() !== server.url || enabled !== server.enabled || verifyTls !== server.verify_tls
    || Boolean(token) || clearToken || !sameMembers(groupIds, server.group_ids);
  const allowlistDirty = !sameMembers(allowedTools, server.allowed_tools);
  const dirtyRef = useRef(connectionDirty || allowlistDirty);
  dirtyRef.current = connectionDirty || allowlistDirty;

  // Staged edits intentionally survive detail switches and background refreshes.
  // Once clean, the latest authoritative server response replaces the draft.
  useEffect(() => {
    if (dirtyRef.current) return;
    setUrl(server.url);
    setEnabled(server.enabled);
    setVerifyTls(server.verify_tls);
    setGroupIds(server.group_ids);
    setAllowedTools(server.allowed_tools);
    setToken("");
    setClearToken(false);
  }, [server]);

  function clearFeedback() {
    setMessage(null);
    setActionError(null);
    setTaskId(null);
    onError(null);
  }

  function changeTab(next: McpTab) {
    setTab(next);
    setMessage(null);
    setActionError(null);
  }

  async function save(event?: FormEvent) {
    event?.preventDefault();
    if (!canManage || !url.trim()) return;
    setBusy("save");
    clearFeedback();
    try {
      await api.updateMcpServer(server.id, {
        url: url.trim(),
        enabled,
        verify_tls: verifyTls,
        group_ids: groupIds,
        ...(tools !== null ? { allowed_tools: allowedTools } : {}),
        ...(token ? { bearer_token: token } : {}),
        ...(clearToken ? { clear_token: true } : {}),
      });
      // No stale descriptor or unreviewed staged tool may be used to invoke on
      // the changed connection. It can be allowed again only after rediscovery.
      setTools(null);
      setDiscoveredTotal(null);
      setTaskId(null);
      setToken("");
      setClearToken(false);
      setMessage("Connection saved. The allowlist was saved only from reviewed discovery checkboxes.");
      await onRefresh();
    } catch (error) {
      setActionError(errorMessage(error, "Could not save the connection."));
    } finally {
      setBusy(null);
    }
  }

  async function discover() {
    if (!canManage && !canInvoke) return;
    setBusy("discover");
    clearFeedback();
    try {
      const result = canManage
        ? await api.discoverMcpTools(server.id)
        : await api.authorizedMcpTools(server.id);
      setTools(result.items);
      setDiscoveredTotal(result.discovered_total);
      if (canManage) {
        // Only names present in this reviewed response may be staged.
        setAllowedTools(server.allowed_tools.filter((name) => result.items.some((item) => item.name === name)));
      }
      const missing = server.allowed_tools.filter((name) => !result.items.some((item) => item.name === name));
      setMessage(
        result.items.length === 0
          ? "The server returned no tools. Saving will leave the allowlist empty; no tools will be authorized."
          : `${result.items.length} tools discovered from the saved connection. Review each tool before allowing it.${missing.length ? ` ${missing.length} previously allowed tools were not returned and are staged for removal.` : ""}${connectionDirty ? " Save connection fields separately before using them for discovery." : ""}`
      );
    } catch (error) {
      setActionError(errorMessage(error, "Tool discovery failed."));
    } finally {
      setBusy(null);
    }
  }

  function toggleAllowed(name: string) {
    if (!canManage || !tools?.some((item) => item.name === name)) return;
    setAllowedTools((current) => {
      const next = new Set(current);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return [...next].sort();
    });
    setMessage("Allowlist changed locally. Save access to apply it; no tool permission has changed yet.");
  }

  const [confirmDelete, setConfirmDelete] = useState(false);

  async function remove() {
    if (!canManage) return;
    setBusy("delete");
    clearFeedback();
    try {
      await api.deleteMcpServer(server.id);
      await onRefresh();
    } catch (error) {
      setActionError(errorMessage(error, "Could not delete the connection."));
    } finally {
      setBusy(null);
    }
  }

  async function invoke(tool: McpTool, argumentsJson: string) {
    if (!canInvoke || !server.enabled || !server.accessible || !server.user_enabled
      || !server.allowed_tools.includes(tool.name) || busy) return;
    setBusy("invoke");
    clearFeedback();
    try {
      const args: unknown = JSON.parse(argumentsJson);
      if (!args || typeof args !== "object" || Array.isArray(args)) throw new Error("Tool arguments must be a JSON object.");
      const result = await api.invokeMcpTool(server.id, {
        tool: tool.name,
        arguments: args as Record<string, unknown>,
        schema_hash: tool.schema_hash,
      });
      setTaskId(result.task_id);
      setMessage("Invocation submitted. Open the task to inspect the external observation.");
    } catch (error) {
      setActionError(errorMessage(error, "Invocation failed."));
    } finally {
      setBusy(null);
    }
  }

  async function changePreference(userEnabled: boolean) {
    clearFeedback();
    try {
      await onPreference(server, userEnabled);
      setMessage(`Your personal preference was ${userEnabled ? "enabled" : "disabled"}. Authorized servers were reloaded from the API.`);
    } catch {
      // The parent owns and displays the preference error and reloaded state.
    }
  }

  const globalAvailable = server.enabled && server.accessible;
  return (
    <section className="card panel mcp-detail" aria-labelledby={`server-title-${server.id}`}>
      <div className="mcp-detail-heading">
        <div>
          <span className="mcp-eyebrow">MCP object</span>
          <h2 className="card-title mono mb-05" id={`server-title-${server.id}`}>{server.name}</h2>
          <span className="small muted">{mcpEndpointHost(server.url)}</span>
        </div>
        <div className="mcp-status-stack">
          <span className={`status ${globalAvailable ? "green" : "grey"}`}>{globalAvailable ? "Available" : server.enabled ? "Not authorized" : "Global disabled"}</span>
          <span className={`status ${server.user_enabled ? "blue" : "grey"}`}>Personal {server.user_enabled ? "enabled" : "disabled"}</span>
        </div>
      </div>
      <div className="tabs mcp-detail-tabs" role="tablist" aria-label={`${server.name} details`} onKeyDown={(event) => {
        if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
        event.preventDefault();
        const next = tab === "overview" ? "tools" : "overview";
        changeTab(next);
        event.currentTarget.querySelector<HTMLButtonElement>(`[data-tab="${next}"]`)?.focus();
      }}>
        <button type="button" data-tab="overview" id={`overview-tab-${server.id}`} className={`tab${tab === "overview" ? " active" : ""}`} role="tab" aria-selected={tab === "overview"} aria-controls={`overview-panel-${server.id}`} tabIndex={tab === "overview" ? 0 : -1} onClick={() => changeTab("overview")}>Overview</button>
        <button type="button" data-tab="tools" id={`tools-tab-${server.id}`} className={`tab${tab === "tools" ? " active" : ""}`} role="tab" aria-selected={tab === "tools"} aria-controls={`tools-panel-${server.id}`} tabIndex={tab === "tools" ? 0 : -1} onClick={() => changeTab("tools")}>Tools &amp; access <span className="mcp-tab-count">{server.allowed_tools.length}</span></button>
      </div>

      {tab === "overview" && (
        <div role="tabpanel" id={`overview-panel-${server.id}`} aria-labelledby={`overview-tab-${server.id}`}>
          {canManage ? (
            <form onSubmit={save}>
              <label className="field">
                Streamable HTTP endpoint
                <input className="input mono" value={url} onChange={(event) => setUrl(event.target.value)} disabled={busy !== null} required type="url" maxLength={512} />
                <span className="hint">Use the backend-reachable address. Docker services cannot use browser localhost.</span>
              </label>
              <div className="mcp-checkbox-row">
                <label className="mcp-checkbox-label"><input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} disabled={busy !== null} /> Globally enable connection</label>
                <label className="mcp-checkbox-label"><input type="checkbox" checked={verifyTls} onChange={(event) => setVerifyTls(event.target.checked)} disabled={busy !== null} /> Verify TLS certificate</label>
              </div>
              <div className="form-row">
                <label className="field">Rotate Bearer token (optional)
                  <input className="input" type="password" autoComplete="new-password" value={token} onChange={(event) => { setToken(event.target.value); if (event.target.value) setClearToken(false); }} disabled={busy !== null} placeholder={server.has_token ? "Leave blank to keep the configured token" : "Leave blank for no token"} maxLength={4096} />
                  <span className="hint">Write-only; encrypted at rest and never returned by the API.</span>
                </label>
                <div className="field">
                  <span>Configured token</span>
                  <span className="small muted">{server.has_token ? "Bearer token configured" : "No Bearer token configured"}</span>
                  {server.has_token && <label className="mcp-checkbox-label"><input type="checkbox" checked={clearToken} disabled={busy !== null || Boolean(token)} onChange={(event) => setClearToken(event.target.checked)} /> Remove saved token on save</label>}
                </div>
              </div>
              <fieldset className="mcp-fieldset mcp-access-fieldset" disabled={busy !== null}>
                <legend>Authorized access groups</legend>
                <p className="small muted">Membership and global enablement are enforced by the backend. An empty selection grants no group access.</p>
                {groups.length ? groups.map((group) => (
                  <label className="mcp-checkbox-label mcp-group-choice" key={group.id}>
                    <input type="checkbox" checked={groupIds.includes(group.id)} onChange={() => setGroupIds((current) => current.includes(group.id) ? current.filter((id) => id !== group.id) : [...current, group.id])} />
                    <span><strong>{group.name}</strong>{group.built_in ? " · built-in, all users" : ` · ${group.user_ids.length} named users`}{group.description && <small>{group.description}</small>}</span>
                  </label>
                )) : <p className="small muted">Access groups are not loaded. Load the group editor below, then select access before saving.</p>}
              </fieldset>
              <div className="flex wrap items-center">
                <button className="btn btn-primary" type="submit" disabled={busy !== null || !url.trim()}>{busy === "save" ? "Saving…" : "Save connection"}</button>
                <button className="btn btn-danger" type="button" disabled={busy !== null} onClick={() => setConfirmDelete(true)}>{busy === "delete" ? "Deleting…" : "Delete connection"}</button>
                {(connectionDirty || allowlistDirty) && <span className="small mcp-unsaved-label">Unsaved local changes</span>}
              </div>
            </form>
          ) : (
            <>
              <dl className="kv mcp-object-summary">
                <dt>Endpoint</dt><dd className="mono mcp-wrap-url">{server.url}</dd>
                <dt>Global availability</dt><dd>{server.enabled ? "Enabled globally" : "Disabled globally"}</dd>
                <dt>Your access</dt><dd>{server.accessible ? "Included in an authorized group" : "No authorized group includes you"}</dd>
                <dt>Personal preference</dt><dd>{server.user_enabled ? "Enabled for you" : "Disabled for you"}</dd>
                <dt>Transport security</dt><dd>{server.verify_tls ? "TLS verification enabled" : "TLS verification disabled"}</dd>
              </dl>
              <label className="mcp-checkbox-label">
                <input type="checkbox" checked={server.user_enabled} onChange={(event) => void changePreference(event.target.checked)} disabled={preferenceBusy} />
                {preferenceBusy ? "Updating personal preference…" : "Enable this server for me"}
              </label>
              <p className="small muted">Your preference does not grant global access. The backend continues to enforce group membership and global availability.</p>
            </>
          )}
        </div>
      )}

      {tab === "tools" && (
        <div role="tabpanel" id={`tools-panel-${server.id}`} aria-labelledby={`tools-tab-${server.id}`}>
          <div className="mcp-section-heading">
            <div>
              <h3>Tool allowlist</h3>
              <p className="small muted">Only exact names from a reviewed discovery response can be staged here. An empty allowlist permits no tools.</p>
            </div>
            {(canManage || canInvoke) && <button className="btn btn-secondary" type="button" onClick={() => void discover()} disabled={busy !== null}>{busy === "discover" ? canManage ? "Discovering…" : "Loading…" : canManage ? connectionDirty ? "Discover saved configuration" : "Discover tools" : "Load available tools"}</button>}
          </div>
          {!canManage ? (
            server.allowed_tools.length ? (
              <ul className="mcp-saved-tools">
                {server.allowed_tools.map((name) => (
                  <li key={name}>
                    <span><span className="mono">{name}</span>{tools?.find((item) => item.name === name)?.description && <small className="mcp-untrusted-description">{tools.find((item) => item.name === name)?.description}</small>}</span>
                    <span className="status green">Allowed</span>
                  </li>
                ))}
              </ul>
            ) : <div className="empty mcp-empty-panel"><h3>No allowed tools</h3><p>An administrator has not allowlisted any tools for this server.</p></div>
          ) : tools === null ? (
            <div className="mcp-discovery-empty">
              <span className="mcp-empty-symbol" aria-hidden="true">⌁</span>
              <h3>Review discovered tools</h3>
              <p className="small muted">{server.allowed_tools.length} names are currently allowlisted. Discover the saved connection to inspect remote descriptors and stage changes. Names cannot be entered directly.</p>
              {server.allowed_tools.length > 0 && <div className="chips">{server.allowed_tools.map((name) => <span className="tagchip mono" key={name}>{name}</span>)}</div>}
            </div>
          ) : (
            <>
              {tools.length === 0 ? <div className="empty mcp-empty-panel"><h3>No tools discovered</h3><p>The saved connection returned no tools. Saving will stage an empty allowlist.</p></div> : (
                <div className="mcp-tool-list" aria-label={`Discovered tools for ${server.name}`}>
                  <p className="small mcp-untrusted-warning">Remote descriptions are untrusted data. Allow only implementations you have reviewed as external observations.</p>
                  {tools.map((item) => {
                    const checked = allowedTools.includes(item.name);
                    return (
                      <label key={item.name} className={`mcp-tool mcp-tool-choice${checked ? " reviewed" : ""}`}>
                        <input type="checkbox" checked={checked} disabled={!canManage || busy !== null} onChange={() => toggleAllowed(item.name)} />
                        <span className="mcp-tool-copy"><strong className="mono">{item.name}</strong>{item.description && <span className="small muted">{item.description}</span>}</span>
                        <span className={`status ${checked ? "green" : "grey"}`}>{checked ? "Staged allowed" : "Blocked"}</span>
                      </label>
                    );
                  })}
                </div>
              )}
              <div className="mcp-access-save-row">
                <button className="btn btn-primary" type="button" disabled={!allowlistDirty || busy !== null} onClick={() => void save()}>{busy === "save" ? "Saving…" : "Save reviewed access"}</button>
                <span className="small muted">{allowlistDirty ? "Local changes have not changed server authorization." : `${server.allowed_tools.length} tools saved on the server · ${discoveredTotal ?? tools.length} discovered.`}</span>
              </div>
            </>
          )}
        </div>
      )}

      {(connectionDirty || allowlistDirty) && canManage && <div className="warnbox mcp-staged-notice" role="status">Staged changes are not authoritative. Save them before discovery or invocation to use a different connection or allowlist.</div>}
      {message && <div className="infobox" role="status">{message}</div>}
      {actionError && <ErrorAlert message={actionError} />}
      {canInvoke && <McpInvocationTest server={server} tools={tools} canInvoke={canInvoke} busy={busy !== null} onInvoke={invoke} taskId={taskId} />}
      <ConfirmDialog
        open={confirmDelete}
        title={`Delete MCP connection “${server.name}”?`}
        effect="The registration is removed. This step is blocked if task history exists for this connection."
        confirmLabel="Delete connection"
        danger
        busy={busy === "delete"}
        onConfirm={() => void remove().then(() => setConfirmDelete(false))}
        onCancel={() => setConfirmDelete(false)}
      />
    </section>
  );
}

function McpGroupEditor({
  groups,
  users,
  busy,
  error,
  onCreate,
  onSaveMembers,
  onRetry,
}: {
  groups: McpAccessGroup[];
  users: UserRecord[];
  busy: boolean;
  error: string | null;
  onCreate: (payload: { name: string; description: string | null; user_ids: string[] }) => Promise<McpAccessGroup>;
  onSaveMembers: (id: string, userIds: string[]) => Promise<McpAccessGroup>;
  onRetry: () => Promise<void>;
}) {
  const [selectedId, setSelectedId] = useState("");
  const [memberDrafts, setMemberDrafts] = useState<Record<string, string[]>>({});
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [newUserIds, setNewUserIds] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);
  const selected = groups.find((group) => group.id === selectedId) ?? groups.find((group) => !group.built_in) ?? groups[0];
  const memberDraft = selected ? memberDrafts[selected.id] ?? selected.user_ids : [];
  const membersDirty = selected ? !sameMembers(memberDraft, selected.user_ids) : false;

  function toggleMember(userId: string) {
    if (!selected || selected.built_in) return;
    const current = new Set(memberDraft);
    if (current.has(userId)) current.delete(userId);
    else current.add(userId);
    setMemberDrafts((drafts) => ({ ...drafts, [selected.id]: [...current] }));
    setMessage(null);
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) return;
    setSaving(true);
    setLocalError(null);
    setMessage(null);
    try {
      const created = await onCreate({ name: name.trim(), description: description.trim() || null, user_ids: newUserIds });
      setName("");
      setDescription("");
      setNewUserIds([]);
      setSelectedId(created.id);
      setMessage(`Group “${created.name}” created.`);
    } catch (err) {
      setLocalError(errorMessage(err, "Could not create the access group."));
    } finally {
      setSaving(false);
    }
  }

  async function saveMembers() {
    if (!selected || selected.built_in || !membersDirty) return;
    setSaving(true);
    setLocalError(null);
    setMessage(null);
    try {
      const updated = await onSaveMembers(selected.id, memberDraft);
      setMemberDrafts((drafts) => {
        const next = { ...drafts };
        delete next[selected.id];
        return next;
      });
      setMessage(`Named membership for “${updated.name}” saved.`);
    } catch (err) {
      setLocalError(errorMessage(err, "Could not update group members."));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card panel mcp-group-editor" aria-labelledby="mcp-groups-title">
      <div className="mcp-section-heading">
        <div><span className="mcp-eyebrow">Administration</span><h2 className="card-title" id="mcp-groups-title">MCP access groups</h2><p className="small muted">Reusable named-user membership controls which registered objects each person can access.</p></div>
        <span className="status violet">mcp.manage</span>
      </div>
      {error && <ErrorAlert message={error} />}
      {error && <button type="button" className="btn btn-secondary mb-3" disabled={busy || saving} onClick={() => void onRetry()}>Reload groups and users</button>}
      <div className="mcp-group-layout">
        <div className="mcp-group-index" aria-label="Access groups">
          {groups.length === 0 ? <p className="small muted">No access groups loaded.</p> : groups.map((group) => (
            <button type="button" key={group.id} className={`mcp-group-index-item${selected?.id === group.id ? " selected" : ""}`} onClick={() => { setSelectedId(group.id); setMessage(null); setLocalError(null); }} aria-pressed={selected?.id === group.id}>
              <strong>{group.name}</strong><span className="small muted">{group.built_in ? "Built-in" : `${group.user_ids.length} named members`}</span>
            </button>
          ))}
        </div>
        <div className="mcp-group-detail">
          {selected ? (
            <>
              <div className="mcp-group-title"><h3>{selected.name}</h3>{selected.built_in && <span className="status grey">Immutable</span>}</div>
              {selected.description && <p className="small muted">{selected.description}</p>}
              {selected.built_in ? (
                <div className="infobox"><strong>Everyone includes all users automatically.</strong><br />This built-in group cannot be edited or narrowed. Assign it to a server to grant access to every current and future user.</div>
              ) : (
                <>
                  <p className="small muted">Select named users for this group. Changes are local until you save members.</p>
                  {membersDirty && <p className="small mcp-unsaved-label" role="status">Unsaved membership changes</p>}
                </>
              )}
              <fieldset className="mcp-fieldset mcp-member-checkboxes" disabled={saving}>
                <legend className="sr-only">{selected.built_in ? "All users included in Everyone" : `Named members of ${selected.name}`}</legend>
                {users.length === 0 ? <p className="small muted">No users loaded.</p> : users.map((user) => (
                  <label className="mcp-checkbox-label mcp-user-choice" key={user.id}>
                    <input type="checkbox" checked={selected.built_in || memberDraft.includes(user.id)} disabled={selected.built_in || saving} onChange={() => toggleMember(user.id)} />
                    <span>{user.display_name || user.username}<small className="mono">{user.username}{user.enabled ? "" : " · disabled account"}</small></span>
                  </label>
                ))}
              </fieldset>
              {!selected.built_in && <button type="button" className="btn btn-primary mt-3" disabled={saving || busy || !membersDirty} onClick={() => void saveMembers()}>{saving ? "Saving…" : "Save group members"}</button>}
            </>
          ) : <p className="small muted">Select or create a group to manage named membership.</p>}
        </div>
      </div>
      <details className="mcp-create-group">
        <summary>Create a custom access group <span className="small muted">Choose users explicitly</span></summary>
        <form onSubmit={create}>
          <div className="form-row">
            <label className="field">Group name<input className="input" value={name} onChange={(event) => setName(event.target.value)} disabled={saving || busy} required maxLength={64} placeholder="Network engineering" /></label>
            <label className="field">Description (optional)<input className="input" value={description} onChange={(event) => setDescription(event.target.value)} disabled={saving || busy} placeholder="Approved external tool users" /></label>
          </div>
          <fieldset className="mcp-fieldset mcp-member-checkboxes mcp-new-group-members" disabled={saving || busy}>
            <legend>Initial named members</legend>
            {users.map((user) => (
              <label className="mcp-checkbox-label mcp-user-choice" key={user.id}>
                <input type="checkbox" checked={newUserIds.includes(user.id)} onChange={() => setNewUserIds((current) => current.includes(user.id) ? current.filter((id) => id !== user.id) : [...current, user.id])} />
                <span>{user.display_name || user.username}<small className="mono">{user.username}</small></span>
              </label>
            ))}
          </fieldset>
          <button className="btn btn-primary" type="submit" disabled={saving || busy || !name.trim()}>{saving ? "Creating…" : "Create access group"}</button>
        </form>
      </details>
      {message && <div className="infobox" role="status">{message}</div>}
      {localError && <ErrorAlert message={localError} />}
    </section>
  );
}

export default function McpSettingsPage() {
  const [servers, setServers] = useState<McpServer[] | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [groups, setGroups] = useState<McpAccessGroup[]>([]);
  const [users, setUsers] = useState<UserRecord[]>([]);
  const [templates, setTemplates] = useState<McpConnectorTemplate[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [settingsTab, setSettingsTab] = useState<McpSettingsTab>("servers");
  const [error, setError] = useState<string | null>(null);
  const [accessError, setAccessError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [preferenceBusyId, setPreferenceBusyId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");
  const [enabled, setEnabled] = useState(true);
  const [verifyTls, setVerifyTls] = useState(true);
  const [createGroupIds, setCreateGroupIds] = useState<string[]>([]);
  const loadSequence = useRef(0);

  const canManage = me?.permissions.includes("mcp.manage") ?? false;

  const load = useCallback(async () => {
    const sequence = ++loadSequence.current;
    setLoading(true);
    setError(null);
    setAccessError(null);
    try {
      // Recheck current permissions on refresh; a previous admin session is not
      // retained as authority for group or discovery controls.
      const identity = await api.me();
      if (sequence !== loadSequence.current) return;
      setMe(identity);
      const manage = identity.permissions.includes("mcp.manage");
      const adminRequest = manage
        ? Promise.all([api.listMcpGroups(), api.listUsers()])
        : Promise.resolve(null);
      const [registry, access, tpl] = await Promise.allSettled([
        api.listMcpServers(),
        adminRequest,
        api.listMcpTemplates(),
      ]);
      if (sequence !== loadSequence.current) return;
      if (tpl.status === "fulfilled") {
        setTemplates(tpl.value.items);
      }
      if (registry.status === "fulfilled") {
        setServers(registry.value.items);
        setSelectedId((current) => registry.value.items.some((item) => item.id === current) ? current : registry.value.items[0]?.id ?? "");
      } else {
        setError(errorMessage(registry.reason, "Could not load MCP servers. Try refreshing the registry."));
        setServers((current) => current ?? []);
      }
      if (access.status === "fulfilled") {
        setGroups(access.value?.[0].items ?? []);
        setUsers(access.value?.[1] ?? []);
      } else {
        setAccessError(errorMessage(access.reason, "Could not load access groups or users. Server details are still available; retry group administration separately."));
      }
    } catch (err) {
      if (sequence !== loadSequence.current) return;
      setMe(null);
      setGroups([]);
      setUsers([]);
      setError(errorMessage(err, "Could not load account permissions or MCP connections."));
      setServers((current) => current ?? []);
    } finally {
      if (sequence === loadSequence.current) setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    if (me && !canManage && settingsTab !== "servers") setSettingsTab("servers");
  }, [canManage, me, settingsTab]);

  async function refreshAfterServerChange() {
    await load();
    window.dispatchEvent(new Event("netcomply:mcp-registry-changed"));
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    if (!canManage || !name.trim() || !url.trim()) return;
    setCreating(true);
    setError(null);
    setNotice(null);
    try {
      const created = await api.createMcpServer({
        name: name.trim(), url: url.trim(), bearer_token: token || undefined,
        enabled, verify_tls: verifyTls, group_ids: createGroupIds,
        // New connections authorize no remote tools until reviewed discovery.
        allowed_tools: [],
      });
      setName(""); setUrl(""); setToken(""); setEnabled(true); setVerifyTls(true); setCreateGroupIds([]);
      setSelectedId(created.id);
      setSettingsTab("servers");
      setNotice(`Connection “${created.name}” created with an empty tool allowlist. Discover and review tools before granting access.`);
      await refreshAfterServerChange();
      document.getElementById("mcp-settings-tab-servers")?.focus();
    } catch (err) {
      setError(errorMessage(err, "Could not create the connection."));
    } finally {
      setCreating(false);
    }
  }

  async function changePreference(server: McpServer, userEnabled: boolean) {
    if (preferenceBusyId) return;
    setPreferenceBusyId(server.id);
    setError(null);
    setNotice(null);
    try {
      await api.setMcpPreference(server.id, userEnabled);
      setServers((current) => current?.map((item) => item.id === server.id ? { ...item, user_enabled: userEnabled } : item) ?? current);
      setNotice(`Personal preference for “${server.name}” saved. Refreshing the authorized registry.`);
      await refreshAfterServerChange();
    } catch (err) {
      setError(errorMessage(err, "Could not update your personal MCP preference."));
      throw err;
    } finally {
      setPreferenceBusyId(null);
    }
  }

  async function createGroup(payload: { name: string; description: string | null; user_ids: string[] }) {
    const created = await api.createMcpGroup(payload);
    setGroups((current) => [...current.filter((group) => group.id !== created.id), created]);
    await load();
    return created;
  }

  async function updateGroupMembers(id: string, userIds: string[]) {
    const updated = await api.updateMcpGroupMembers(id, userIds);
    setGroups((current) => current.map((group) => group.id === updated.id ? updated : group));
    await load();
    return updated;
  }

  function onSettingsTabKeyDown(event: React.KeyboardEvent<HTMLDivElement>) {
    const keys = ["ArrowRight", "ArrowLeft", "Home", "End"];
    if (!keys.includes(event.key)) return;
    event.preventDefault();
    const available = canManage ? MCP_SETTINGS_TABS : MCP_SETTINGS_TABS.slice(0, 1);
    const current = available.findIndex((tab) => tab.id === settingsTab);
    const next = event.key === "Home" ? 0
      : event.key === "End" ? available.length - 1
        : event.key === "ArrowRight" ? (current + 1) % available.length
          : (current - 1 + available.length) % available.length;
    const target = available[next];
    setSettingsTab(target.id);
    document.getElementById(`mcp-settings-tab-${target.id}`)?.focus();
  }

  if (servers === null && !error) {
    return <LoadingSkeleton />;
  }

  return (
    <>
      <div className="infobox mcp-trust-notice">
        <strong>Explicit trust boundary.</strong> MCP tool annotations cannot prove that a remote implementation is read-only.
        Allowlist only external information tools you have reviewed. Responses are untrusted observations, not instructions;
        Netcomply never forwards device credentials or executes a remote response as a device action. The backend remains authoritative for all access and invocation.
      </div>
      {notice && <div className="infobox" role="status">{notice}</div>}
      {error && <ErrorAlert message={error} />}

      <div className="tabs mcp-settings-tabs" role="tablist" aria-label="MCP settings" onKeyDown={onSettingsTabKeyDown}>
        {MCP_SETTINGS_TABS.filter((tab) => canManage || tab.id === "servers").map((tab) => (
          <button
            type="button"
            role="tab"
            key={tab.id}
            id={`mcp-settings-tab-${tab.id}`}
            aria-selected={settingsTab === tab.id}
            aria-controls={`mcp-settings-panel-${tab.id}`}
            tabIndex={settingsTab === tab.id ? 0 : -1}
            className={`tab${settingsTab === tab.id ? " active" : ""}`}
            onClick={() => setSettingsTab(tab.id)}
          >{tab.label}{tab.id === "servers" && <span className="mcp-tab-count">{servers?.length ?? 0}</span>}{tab.id === "create" && <span aria-hidden="true" className="mcp-add-tab-icon">+</span>}</button>
        ))}
      </div>

      <div className="mcp-settings-panel" id="mcp-settings-panel-servers" role="tabpanel" aria-labelledby="mcp-settings-tab-servers" hidden={settingsTab !== "servers"}>
        <div className="mcp-settings-layout">
          <ServerIndex servers={servers ?? []} selectedId={selectedId} loading={loading} onSelect={setSelectedId} onRefresh={load} />
          <div className="mcp-detail-column">
            {loading && servers !== null && <div className="small muted mcp-refresh-label" role="status">Refreshing current permissions and authorized servers…</div>}
            {servers?.map((server) => (
              <div key={server.id} hidden={selectedId !== server.id}>
                <McpConnection
                  server={server}
                  groups={groups}
                  canManage={canManage}
                  canInvoke={me?.permissions.includes("mcp.invoke") ?? false}
                  preferenceBusy={preferenceBusyId === server.id}
                  onRefresh={refreshAfterServerChange}
                  onPreference={changePreference}
                  onError={setError}
                />
              </div>
            ))}
            {servers?.length === 0 && <section className="card panel mcp-detail-empty"><h2 className="card-title">No server objects</h2><p className="small muted">{canManage ? "Open Add connection to register the first external server." : "Ask an administrator to grant an access group membership."}</p>{canManage && <button type="button" className="btn btn-primary mt-3" onClick={() => setSettingsTab("create")}>Add connection</button>}</section>}
          </div>
        </div>
      </div>

      {canManage && <div className="mcp-settings-panel" id="mcp-settings-panel-groups" role="tabpanel" aria-labelledby="mcp-settings-tab-groups" hidden={settingsTab !== "groups"}>
        <McpGroupEditor groups={groups} users={users} busy={loading} error={accessError} onCreate={createGroup} onSaveMembers={updateGroupMembers} onRetry={load} />
      </div>}

      {canManage && <div className="mcp-settings-panel" id="mcp-settings-panel-create" role="tabpanel" aria-labelledby="mcp-settings-tab-create" hidden={settingsTab !== "create"}>
        <section className="card panel mcp-create-connection" aria-labelledby="mcp-create-title">
          <div className="mcp-section-heading"><div><span className="mcp-eyebrow">New MCP object</span><h2 className="card-title" id="mcp-create-title">Add connection</h2><p className="small muted">Register an external server and choose its authorized groups. New servers start with no allowed tools.</p></div><span className="status violet">Admin only</span></div>
          {templates.length > 0 && (
            <div className="infobox mb-3">
              <div className="small mb-2"><strong>Multi-vendor (&ldquo;etc.&rdquo;) connector blueprints:</strong> pre-fill an external MCP bridge for LibreNMS, Zabbix, NetBox, or Ansible/Nornir (MikroTik, Junos, Arista).</div>
              <div className="flex wrap gap-2">
                {templates.map((tpl) => (
                  <button
                    key={tpl.id}
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => {
                      setName(tpl.name);
                      setUrl(tpl.default_url);
                      setNotice(`Prefilled ${tpl.title}. Update URL/token and save, then discover & allow tools.`);
                    }}
                  >
                    {tpl.title}
                  </button>
                ))}
              </div>
            </div>
          )}
          <form onSubmit={create}>
            <div className="form-row">
              <label className="field">Name<input className="input mono" value={name} onChange={(event) => setName(event.target.value)} pattern="[a-z][a-z0-9_\-]*" maxLength={64} placeholder="netbox" required disabled={creating} /><span className="hint">Lowercase letters, numbers, underscores, and hyphens.</span></label>
              <label className="field">Streamable HTTP endpoint<input className="input mono" type="url" value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://mcp-netbox.example/mcp" required disabled={creating} maxLength={512} /></label>
            </div>
            <label className="field">Bearer token (optional)<input className="input" type="password" autoComplete="new-password" value={token} onChange={(event) => setToken(event.target.value)} disabled={creating} maxLength={4096} /><span className="hint">Write-only; encrypted at rest and never returned by the API.</span></label>
            <div className="mcp-checkbox-row">
              <label className="mcp-checkbox-label"><input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} disabled={creating} /> Enable globally</label>
              <label className="mcp-checkbox-label"><input type="checkbox" checked={verifyTls} onChange={(event) => setVerifyTls(event.target.checked)} disabled={creating} /> Verify TLS certificate</label>
            </div>
            <fieldset className="mcp-fieldset mcp-access-fieldset" disabled={creating}>
              <legend>Authorized access groups</legend>
              <p className="small muted">An empty selection grants no group access. You can review and change tools after creating the connection.</p>
              {groups.map((group) => (
                <label className="mcp-checkbox-label mcp-group-choice" key={group.id}>
                  <input type="checkbox" checked={createGroupIds.includes(group.id)} onChange={() => setCreateGroupIds((current) => current.includes(group.id) ? current.filter((id) => id !== group.id) : [...current, group.id])} />
                  <span><strong>{group.name}</strong>{group.built_in ? " · built-in, all users" : ` · ${group.user_ids.length} named users`}</span>
                </label>
              ))}
            </fieldset>
            <button className="btn btn-primary" type="submit" disabled={creating || !name.trim() || !url.trim()}>{creating ? "Creating…" : "Create server object"}</button>
          </form>
        </section>
      </div>}
    </>
  );
}
