/** Typed API client (AGENTS.md §24: centralized client; server stays authoritative). */

export interface ApiError {
  code: string;
  message: string;
  details: Record<string, unknown>;
  request_id: string;
}

export interface Page {
  limit: number;
  offset: number;
  total: number;
}

export interface UserMe {
  id: string | null;
  username: string;
  display_name?: string | null;
  permissions: string[];
}

export interface ChatSearchHit {
  kind: "session" | "message";
  id: string;
  title: string;
  href: string;
  detail?: string;
}

export interface GlobalSearchResults {
  devices: { id: string; name: string; detail: string; href: string }[];
  tasks: { id: string; name: string; detail: string; href: string }[];
  chats: ChatSearchHit[];
}

export interface Device {
  id: string;
  hostname: string;
  management_ip: string;
  vendor: string;
  platform: string;
  model: string | null;
  serial_number: string | null;
  os_version: string | null;
  device_type: string;
  role: string | null;
  vdom?: string | null;
  site: Site | null;
  tags: string[];
  transport: { type: string; port: number };
  credential_profile_id: string | null;
  enabled: boolean;
  protected: boolean;
  protected_reason: string | null;
  connectivity_status: "UNKNOWN" | "REACHABLE" | "UNREACHABLE" | "AUTH_FAILED";
  last_seen_at: string | null;
  created_at: string | null;
}

export interface Site {
  id: string;
  name: string;
  description: string | null;
  device_count: number;
}

export interface DeviceListResponse {
  items: Device[];
  page: Page;
}

export interface McpServer {
  id: string;
  name: string;
  url: string;
  enabled: boolean;
  verify_tls: boolean;
  has_token: boolean;
  allowed_tools: string[];
  group_ids: string[];
  user_enabled: boolean;
  accessible: boolean;
}

export interface McpConnectorTemplate {
  id: string;
  name: string;
  title: string;
  category: string;
  description: string;
  default_url: string;
  suggested_allowed_tools: string[];
}

export interface McpAccessGroup {
  id: string;
  name: string;
  description: string | null;
  user_ids: string[];
  built_in: boolean;
}

export interface McpTool {
  name: string;
  description: string;
  input_schema: { properties?: Record<string, unknown>; required?: string[] };
  schema_hash: string;
  allowlisted: boolean;
}

export interface McpServerInput {
  name?: string;
  url?: string;
  enabled?: boolean;
  verify_tls?: boolean;
  bearer_token?: string;
  clear_token?: boolean;
  allowed_tools?: string[];
  group_ids?: string[];
}

export interface Task {
  id: string;
  task_type: string;
  status: string;
  original_prompt?: string | null;
  error_code: string | null;
  error_message: string | null;
  created_at: string | null;
  completed_at: string | null;
}

export interface TaskDetail extends Task {
  original_prompt: string | null;
  intent: Record<string, unknown> | null;
  targets: {
    device_id: string | null;
    status: string;
    target_type?: "device" | "mcp_server";
    server_name?: string | null;
    tool?: string | null;
  }[];
}

export interface TaskListResponse {
  items: Task[];
  page: Page;
}

export interface TaskResultItem {
  id: string;
  device_id: string | null;
  result_type: string;
  status: string;
  data: Record<string, unknown>;
  created_at: string | null;
}

export interface TaskFollowupResultGroup {
  task_id: string;
  round: number;
  status: string;
  reason: string;
  capabilities: string[];
  items: TaskResultItem[];
}

export interface TaskResultsResponse {
  task_id: string;
  summary: { results: number; succeeded: number; failed: number };
  items: TaskResultItem[];
  followups?: TaskFollowupResultGroup[];
}

export interface ChatSession {
  id: string;
  title: string | null;
  created_at: string | null;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant" | "system_internal";
  content: string;
  task_id: string | null;
  metadata?: Record<string, unknown> | null;
  created_at: string | null;
}

export interface ChatMessageResponse {
  message: ChatMessage;
  assistant_message: ChatMessage | null;
  task: { id: string; status: string } | null;
}

export interface PlanItem {
  id: string;
  device_id: string;
  resource_type: string;
  resource_id: string;
  capability: string;
  before: Record<string, unknown> | null;
  proposed: Record<string, unknown>;
  prechecks: { name: string; status: string }[];
  risk: string;
  status: string;
  reason: string;
  rollback: Record<string, unknown> | null;
}

export interface Plan {
  id: string;
  task_id: string;
  version: number;
  status: string;
  risk: string;
  expires_at: string;
  summary: { devices: number; changes: number; blocked: number; no_change: number; actionable: number };
  items: PlanItem[];
}

export interface Execution {
  id: string;
  task_id: string;
  change_plan_id: string | null;
  attempt_number: number;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  error_code: string | null;
  error_message: string | null;
}

export interface ExecutionStep {
  id: string;
  device_id: string | null;
  change_item_id: string | null;
  stage: string;
  status: string;
  sequence: number;
  started_at: string | null;
  finished_at: string | null;
  error_code: string | null;
  error_message: string | null;
}

export interface Policy {
  id: string;
  name: string;
  description: string;
  target_selector: Record<string, unknown>;
  condition: Record<string, unknown>;
  remediation: Record<string, unknown> | null;
  enabled: boolean;
  schedule_seconds: number;
  created_at: string | null;
}

export interface Finding {
  id: string;
  device_id: string;
  resource_type: string;
  resource_id: string;
  status: string;
  detail: Record<string, unknown>;
  first_seen_at: string;
  last_seen_at: string;
  resolved_at: string | null;
}

export interface UserRecord {
  id: string;
  username: string;
  display_name: string;
  enabled: boolean;
  roles: string[];
  auth_provider: string;
  created_at: string | null;
}

export interface ApprovalRecord {
  id: string;
  task_id: string;
  task_prompt: string;
  plan_version: number;
  decision: string;
  comment: string | null;
  approver: string | null;
  delegated_from: string | null;
  created_at: string;
}

export interface ApprovalDecision {
  task_id: string;
  plan_version: number;
  decision: string;
  created_at: string;
  delegated_from_user_id?: string | null;
}

export interface NotificationPreferences {
  email: string | null;
  email_enabled: boolean;
  webhook_url: string | null;
}

export interface DelegationRecord {
  id: string;
  delegator_id: string;
  delegator_username: string | null;
  delegate_id: string;
  delegate_username: string | null;
  starts_at: string;
  ends_at: string;
  created_at: string;
}

export interface CollectionStatus {
  status: string;
  last_run?: {
    id: string;
    started_at: string;
    finished_at: string | null;
    trigger: string;
    devices_total: number;
    devices_succeeded: number;
    devices_failed: number;
  };
}

export type CapabilityRisk = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
export type CapabilityAccess = "read" | "write";

/** One registered capability as returned by GET /api/v1/capabilities (enriched). */
export interface CapabilityRecord {
  name: string;
  version: string;
  description: string;
  operation_type: string;
  access: CapabilityAccess;
  risk: CapabilityRisk;
  permission: string;
  approval_required: boolean;
  supported_platforms: string[];
  /** True when the description or base risk differs from the code default. */
  customized: boolean;
  default: { description: string; risk: CapabilityRisk; approval_required: boolean };
  updated_at: string | null;
}

/** Partial update accepted by PATCH /api/v1/capabilities/{name}. */
export interface CapabilityUpdatePayload {
  description?: string;
  risk?: CapabilityRisk;
  updated_at?: string | null;
}

export interface TopologyNode {
  id: string;
  hostname: string;
  type: "device" | "host";
  managed: boolean;
  platform: string | null;
  device_type?: string | null;
  role: string | null;
  site: string | null;
  device_id: string | null;
  management_ip?: string | null;
  connectivity_status?: string | null;
}

export interface TopologyEdge {
  source: string;
  target: string;
  source_port: string | null;
  target_port: string | null;
  protocol: string;
}

export interface TopologyGraph {
  nodes: TopologyNode[];
  edges: TopologyEdge[];
  built_at: number;
  devices_total: number;
  devices_failed: number;
}

export interface Runbook {
  id: string;
  name: string;
  description: string;
  target_selector: Record<string, unknown>;
  actions: { capability: string; parameters: Record<string, unknown> }[];
  required_variables: string[];
  created_at: string | null;
}

export interface AuditEvent {
  id: string;
  event_type: string;
  actor_user_id: string | null;
  task_id: string | null;
  execution_id: string | null;
  device_id: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
}

const TOKEN_KEY = "netcomply_token";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

export type ApiRequestInit = RequestInit & { idempotent?: boolean };

async function request<T>(path: string, init?: ApiRequestInit): Promise<T> {
  const token = getToken();
  const { idempotent = false, ...fetchInit } = init ?? {};
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...((fetchInit.headers as Record<string, string> | undefined) ?? {}),
  };
  // A retry can only duplicate work the backend can deduplicate. Mark those
  // calls explicitly and give them one key per logical call.
  if (idempotent && !headers["Idempotency-Key"]) {
    headers["Idempotency-Key"] = crypto.randomUUID();
  }
  let res: Response;
  try {
    res = await fetch(path, { ...fetchInit, headers });
  } catch (error) {
    // Network failure: retry once, only with an idempotency key.
    if (!idempotent) throw error;
    res = await fetch(path, { ...fetchInit, headers });
  }
  if (res.status === 401 && typeof window !== "undefined" && !path.includes("/auth/login")) {
    setToken(null);
    window.location.href = "/login";
    throw new Error("Authentication required");
  }
  if (!res.ok) {
    let error: ApiError | null = null;
    try {
      error = (await res.json()).error ?? null;
    } catch {
      /* non-JSON error body */
    }
    throw new Error(error ? `${error.code}: ${error.message}` : `HTTP ${res.status}`);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export interface ChatStreamTaskEvent {
  task_id: string;
  status: string;
  task_type: string;
}

export interface ChatStreamFollowupEvent {
  parent_task_id: string;
  task_id: string;
  round: number;
  status: string;
  reason: string;
  capabilities: string[];
}

export interface ChatStreamDoneEvent extends ChatStreamTaskEvent {
  results: Array<{
    id: string;
    device_id: string | null;
    result_type: string;
    status: string;
    data: Record<string, unknown>;
    created_at: string | null;
  }>;
  followups?: TaskFollowupResultGroup[];
}

/**
 * Subscribe to a chat session's task stream (SSE, API.md §11a).
 *
 * Returns a disposer. `onTask` fires on every state change of the session's
 * latest task; `onFollowup` fires on agent_loop investigation rounds; `onDone`
 * fires once when it reaches a terminal state and carries the final results.
 * Errors (including auth) surface via onError; callers should fall back to
 * polling when the stream fails.
 *
 * The stream endpoint requires the Bearer token; EventSource cannot set
 * headers, so the token rides in the query string — the backend accepts
 * either. Transport errors close the stream; callers fall back to polling.
 */
export function streamChatSession(
  sessionId: string,
  handlers: {
    onTask: (event: ChatStreamTaskEvent) => void;
    onFollowup?: (event: ChatStreamFollowupEvent) => void;
    onDone: (event: ChatStreamDoneEvent) => void;
    onError?: (err: unknown) => void;
  }
): () => void {
  const token = getToken();
  const qs = token ? `?token=${encodeURIComponent(token)}` : "";
  const es = new EventSource(`/api/v1/chat/sessions/${sessionId}/stream${qs}`);
  es.addEventListener("task", (ev) => {
    try {
      handlers.onTask(JSON.parse((ev as MessageEvent).data));
    } catch (err) {
      handlers.onError?.(err);
    }
  });
  es.addEventListener("followup", (ev) => {
    try {
      handlers.onFollowup?.(JSON.parse((ev as MessageEvent).data));
    } catch (err) {
      handlers.onError?.(err);
    }
  });
  es.addEventListener("done", (ev) => {
    try {
      handlers.onDone(JSON.parse((ev as MessageEvent).data));
    } catch (err) {
      handlers.onError?.(err);
    } finally {
      es.close();
    }
  });
  es.addEventListener("timeout", () => es.close());
  es.onerror = (err) => {
    // EventSource auto-reconnects; surface the first error so the caller can
    // decide to fall back to polling, then let it retry once before closing.
    handlers.onError?.(err);
    es.close();
  };
  return () => es.close();
}

export interface HostKey {
  id: string;
  key_type: string;
  fingerprint: string;
  first_seen_at: string | null;
  last_verified_at: string | null;
}

export interface CameraDeviceRef {
  id: string;
  hostname: string;
  management_ip: string;
  device_type: string;
  role: string | null;
  vendor: string;
  platform: string;
  model: string | null;
  site: string | null;
  connectivity_status: string;
  enabled: boolean;
}

export interface CameraHealthItem {
  device: CameraDeviceRef;
  available: boolean;
  observed_at: string | null;
  status: "ok" | "warning" | "critical" | "unknown";
  health_status: string | null;
  uptime_seconds: number | null;
  current_time: string | null;
  cpu_usage_percent: number | null;
  memory_usage_percent: number | null;
  storage_total: number;
  storage_problems: number;
  stream_count: number;
  enabled_stream_count: number;
  cert_not_after: string | null;
  checks: { id: string; label: string; status: string; message: string; passed: boolean | null }[];
  unread: string[];
  recording: { available?: boolean; recording?: boolean | null; message?: string | null } | null;
  retention: { available?: boolean; estimated_days_left?: number | null; message?: string | null } | null;
  changes: { field: string; from: unknown; to: unknown }[];
  channels: Record<string, unknown>[];
  network_context: { available: boolean; message?: string; likely_root_cause?: string };
}

export interface CameraHealthResponse {
  items: CameraHealthItem[];
  total: number;
  limit: number;
  offset: number;
  summary: {
    total: number;
    ok: number;
    warning: number;
    critical: number;
    unknown: number;
    with_unread: number;
    never_observed: number;
  };
  proposed_links: number;
}

export interface CameraUnreadReport {
  summary: {
    devices_covered: number;
    devices_with_unread: number;
    unread_field_count: number;
    unsupported_device_count: number;
  };
  unread_fields: { field: string; device_count: number; devices: string[] }[];
  unsupported_devices: { device: CameraDeviceRef; missing_capabilities: string[]; reason: string }[];
}

export interface CameraLinksResponse {
  confirmed: {
    id: string;
    status: string;
    source: string;
    channel_id: string | null;
    camera: CameraDeviceRef;
    nvr: CameraDeviceRef;
  }[];
  proposed: {
    id: string;
    status: string;
    source: string;
    channel_id: string | null;
    evidence: Record<string, unknown>;
    camera: CameraDeviceRef;
    nvr: CameraDeviceRef;
  }[];
  orphan_channels: { nvr: CameraDeviceRef; channel: Record<string, unknown>; observed_at: string }[];
  drift_channels?: { nvr: CameraDeviceRef; channel: Record<string, unknown>; observed_at: string }[];
}

export interface CameraCooldown {
  host: string;
  blocked_until: string;
  active: boolean;
  remaining_seconds: number;
  failure_count: number;
  last_failure_at: string;
  last_device_id: string | null;
}

export interface CameraThresholds {
  scope: string;
  scope_key: string;
  overrides: Record<string, number>;
  thresholds: Record<string, number>;
  defaults: Record<string, number>;
}

export interface DeviceCreatePayload {
  hostname: string;
  management_ip: string;
  vendor: "cisco" | "fortinet" | "hpe" | "mikrotik" | "hikvision" | "dahua" | "generic" | "fake";
  platform: string;
  device_type: "switch" | "firewall" | "router" | "waf" | "management" | "server" | "storage" | "camera" | "nvr";
  role: string | null;
  vdom?: string | null;
  /** Site reference resolved server-side; create=true provisions inline. */
  site: { name: string; create: boolean } | null;
  tags: string[];
  transport: { type: "ssh" | "https" | "netconf" | "restconf"; port: number };
  credential_profile_id: string | null;
  enabled: boolean;
  protected: boolean;
  protected_reason: string | null;
}

export interface CredentialProfile {
  id: string;
  name: string;
  provider: string;
  secret_reference?: string | null;
  username_hint: string | null;
  has_enable_secret: boolean;
  enabled: boolean;
  created_at: string | null;
}

// ---- LDAP identity (v0.4) ----

export interface LdapConfigPayload {
  enabled: boolean;
  server_uri: string;
  bind_dn: string;
  bind_password?: string | null;
  user_base_dn: string;
  group_base_dn: string;
  user_search_filter: string;
  group_search_filter: string;
  member_of_attribute: string;
}

export interface LdapConfigOut {
  enabled: boolean;
  server_uri: string;
  bind_dn: string;
  user_base_dn: string;
  group_base_dn: string;
  user_search_filter: string;
  group_search_filter: string;
  member_of_attribute: string;
  bind_password_set: boolean;
}

export interface LdapEntry {
  dn: string;
  cn: string;
  username: string;
  display_name: string;
}

export interface LdapImportPayload {
  dn: string;
  cn: string;
  username: string;
  display_name: string;
  role: string;
}

export type KnowledgeSourceType = "diagram" | "sop" | "ip_plan" | "vendor_note";

export interface KnowledgeChunk {
  id: string;
  chunk_index: number;
  token_estimate: number;
  content: string;
}

export interface KnowledgeDocument {
  id: string;
  title: string;
  source_type: KnowledgeSourceType;
  tags: string[];
  chunk_count: number;
  preview: string;
  content?: string;
  chunks?: KnowledgeChunk[];
  created_at: string | null;
  updated_at: string | null;
}

export interface KnowledgeSearchHit {
  document_id: string;
  chunk_id: string;
  title: string;
  source_type: KnowledgeSourceType;
  tags: string[];
  chunk_index: number;
  score: number;
  snippet: string;
}

export const api = {
  login: (username: string, password: string) =>
    request<{ user: { id: string; username: string; display_name: string }; access_token: string }>(
      "/api/v1/auth/login",
      { method: "POST", body: JSON.stringify({ username, password }) }
    ),
  me: () => request<UserMe>("/api/v1/auth/me"),
  listMcpServers: () => request<{ items: McpServer[] }>("/api/v1/mcp-servers"),
  createMcpServer: (payload: McpServerInput) =>
    request<McpServer>("/api/v1/mcp-servers", { method: "POST", body: JSON.stringify(payload) }),
  updateMcpServer: (id: string, payload: McpServerInput) =>
    request<McpServer>(`/api/v1/mcp-servers/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteMcpServer: (id: string) =>
    request<void>(`/api/v1/mcp-servers/${id}`, { method: "DELETE" }),
  discoverMcpTools: (id: string) =>
    request<{ items: McpTool[]; discovered_total: number }>(`/api/v1/mcp-servers/${id}/discover`, { method: "POST" }),
  authorizedMcpTools: (id: string) =>
    request<{ items: McpTool[]; discovered_total: number }>(`/api/v1/mcp-servers/${id}/tools`, { method: "POST" }),
  invokeMcpTool: (id: string, payload: { tool: string; arguments: Record<string, unknown>; schema_hash?: string }) =>
    request<{ task_id: string; status: string }>(`/api/v1/mcp-servers/${id}/invoke`, {
      method: "POST", body: JSON.stringify(payload),
    }),
  setMcpPreference: (id: string, enabled: boolean) =>
    request<McpServer>(`/api/v1/mcp-servers/${id}/preference`, {
      method: "PATCH", body: JSON.stringify({ enabled }),
    }),
  listMcpGroups: () => request<{ items: McpAccessGroup[] }>("/api/v1/mcp-groups"),
  createMcpGroup: (payload: { name: string; description: string | null; user_ids: string[] }) =>
    request<McpAccessGroup>("/api/v1/mcp-groups", { method: "POST", body: JSON.stringify(payload) }),
  updateMcpGroupMembers: (id: string, userIds: string[]) =>
    request<McpAccessGroup>(`/api/v1/mcp-groups/${id}/members`, {
      method: "PUT", body: JSON.stringify({ user_ids: userIds }),
    }),
  listSites: () => request<Site[]>(`/api/v1/sites`),
  createSite: (name: string, description?: string) =>
    request<Site>(`/api/v1/sites`, {
      method: "POST",
      body: JSON.stringify({ name, description: description ?? null }),
    }),
  updateSite: (id: string, name: string, description?: string) =>
    request<Site>(`/api/v1/sites/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ name, description: description ?? null }),
    }),
  deleteSite: (id: string) => request<void>(`/api/v1/sites/${id}`, { method: "DELETE" }),
  listDevices: (params?: Record<string, string>) => {
    const qs = params ? "?" + new URLSearchParams(params).toString() : "";
    return request<DeviceListResponse>(`/api/v1/devices${qs}`);
  },
  getDevice: (id: string) => request<Device>(`/api/v1/devices/${id}`),
  listCameraHealth: (params?: Record<string, string>) => {
    const qs = params ? "?" + new URLSearchParams(params).toString() : "";
    return request<CameraHealthResponse>(`/api/v1/cameras/health${qs}`);
  },
  runCameraSweep: (payload: {
    role?: string;
    site?: string;
    device_types?: ("camera" | "nvr")[];
    device_ids?: string[];
  }) =>
    request<{ id: string; status: string }>("/api/v1/cameras/sweep", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getCameraUnreadReport: () => request<CameraUnreadReport>("/api/v1/cameras/unread-report"),
  listCameraLinks: () => request<CameraLinksResponse>("/api/v1/cameras/links"),
  confirmCameraLink: (id: string) =>
    request<{ id: string; status: string }>(`/api/v1/cameras/links/${id}/confirm`, {
      method: "POST",
    }),
  dismissCameraLink: (id: string) =>
    request<void>(`/api/v1/cameras/links/${id}`, { method: "DELETE" }),
  getCameraThresholds: (params?: { device_id?: string; site_id?: string }) => {
    const qs = params ? "?" + new URLSearchParams(params).toString() : "";
    return request<CameraThresholds>(`/api/v1/cameras/thresholds${qs}`);
  },
  putCameraThresholds: (payload: Record<string, number | string | null>) =>
    request<CameraThresholds>("/api/v1/cameras/thresholds", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  listCameraCooldowns: () =>
    request<{ items: CameraCooldown[] }>("/api/v1/cameras/cooldowns"),
  clearCameraCooldown: (host: string) =>
    request<void>(`/api/v1/cameras/cooldowns/${encodeURIComponent(host)}`, {
      method: "DELETE",
    }),
  createDevice: (payload: DeviceCreatePayload) =>
    request<Device>(`/api/v1/devices`, {
      method: "POST",
      body: JSON.stringify(payload),
      idempotent: true,
    }),
  previewNetboxImport: (
    device_kind: "switch" | "firewall" | "ftd" | "server" | "storage" | "router" | "camera" | "nvr" = "switch"
  ) =>
    request<Task>("/api/v1/devices/netbox-import/preview", {
      method: "POST",
      body: JSON.stringify({ device_kind }),
    }),
  confirmNetboxImport: (preview_id: string) =>
    request<Task>("/api/v1/devices/netbox-import/confirm", {
      method: "POST", body: JSON.stringify({ preview_id }),
    }),
  updateDevice: (id: string, payload: Partial<DeviceCreatePayload>) =>
    request<Device>(`/api/v1/devices/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  testDevice: (id: string) =>
    request<Task>(`/api/v1/devices/${id}/test`, { method: "POST" }),
  deleteDevice: (id: string) =>
    request<void>(`/api/v1/devices/${id}`, { method: "DELETE" }),
  listHostKeys: (id: string) => request<HostKey[]>(`/api/v1/devices/${id}/host-keys`),
  resetHostKeys: (id: string) =>
    request<void>(`/api/v1/devices/${id}/host-keys/reset`, { method: "POST" }),
  listCredentialProfiles: () =>
    request<{ items: CredentialProfile[] }>(`/api/v1/credential-profiles`),
  getLdapConfig: () => request<LdapConfigOut>(`/api/v1/identity/ldap`),
  putLdapConfig: (payload: LdapConfigPayload) =>
    request<LdapConfigOut>(`/api/v1/identity/ldap`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  testLdap: () => request<{ success: boolean; error?: string }>(`/api/v1/identity/ldap/test`, { method: "POST" }),
  searchLdap: (kind: "users" | "groups", query: string) =>
    request<{ items: LdapEntry[] }>(`/api/v1/identity/ldap/search`, {
      method: "POST",
      body: JSON.stringify({ kind, query }),
    }),
  importLdapUser: (payload: LdapImportPayload) =>
    request<{ id: string; username: string }>(`/api/v1/identity/ldap/import-user`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  importLdapGroup: (payload: LdapImportPayload) =>
    request<{ id: string; dn: string }>(`/api/v1/identity/ldap/import-group`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listLdapGroupMappings: () =>
    request<{ items: { id: string; dn: string; cn: string; role_id: string }[] }>(
      `/api/v1/identity/ldap/group-mappings`
    ),
  createCredentialProfile: (payload: {
    name: string;
    provider?: "database_encrypted" | "vault";
    secret_reference?: string | null;
    username_hint?: string | null;
    secret?: { username: string; password: string; enable_secret: string | null };
  }) =>
    request<CredentialProfile>(`/api/v1/credential-profiles`, {
      method: "POST",
      body: JSON.stringify(payload),
      idempotent: true,
    }),
  updateCredentialProfile: (
    id: string,
    payload: {
      name?: string;
      secret_reference?: string | null;
      username_hint?: string | null;
      secret?: { username: string; password: string | null; enable_secret: string | null };
    }
  ) =>
    request<CredentialProfile>(`/api/v1/credential-profiles/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  disableCredentialProfile: (id: string) =>
    request<CredentialProfile>(`/api/v1/credential-profiles/${id}/disable`, { method: "POST" }),
  listTasks: (params?: Record<string, string>) => {
    const qs = params ? "?" + new URLSearchParams(params).toString() : "";
    return request<TaskListResponse>(`/api/v1/tasks${qs}`);
  },
  getTask: (id: string) => request<TaskDetail>(`/api/v1/tasks/${id}`),
  getTaskResults: (id: string, opts?: { includeFollowups?: boolean }) => {
    const qs = opts?.includeFollowups ? "?include_followups=true" : "";
    return request<TaskResultsResponse>(`/api/v1/tasks/${id}/results${qs}`);
  },
  createChatSession: () =>
    request<ChatSession>(`/api/v1/chat/sessions`, { method: "POST" }),
  listChatSessions: (params?: { limit: string; offset: string; archived?: string }) =>
    request<{ items: ChatSession[]; page: Page }>(
      `/api/v1/chat/sessions${params ? "?" + new URLSearchParams(params).toString() : ""}`
    ),
  deleteChatSession: (id: string) =>
    request<void>(`/api/v1/chat/sessions/${id}`, { method: "DELETE" }),
  restoreChatSession: (id: string) =>
    request<ChatSession>(`/api/v1/chat/sessions/${id}/restore`, { method: "POST" }),
  renameChatSession: (id: string, title: string) =>
    request<ChatSession>(`/api/v1/chat/sessions/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ title }),
    }),
  sendChatMessage: (sessionId: string, content: string) =>
    request<ChatMessageResponse>(`/api/v1/chat/sessions/${sessionId}/messages`, {
      method: "POST",
      body: JSON.stringify({ content }),
      idempotent: true,
    }),
  createTask: (payload: {
    type: "OBSERVE" | "PLAN" | "CHANGE" | "VERIFY";
    targets: { device_ids: string[] };
    actions: { capability: string; parameters: Record<string, unknown> }[];
  }) =>
    request<Task>(`/api/v1/tasks`, {
      method: "POST",
      body: JSON.stringify(payload),
      idempotent: true,
    }),
  replanTask: (id: string) =>
    request<Task>(`/api/v1/tasks/${id}/replan`, { method: "POST", body: JSON.stringify({}) }),
  searchChatMessages: (q: string) =>
    request<{
      items: { id: string; session_id: string; session_title: string | null; role: string; content: string; created_at: string | null }[];
    }>(`/api/v1/chat/search?q=${encodeURIComponent(q)}&limit=8`),
  listNotifications: () =>
    request<{ items: { id: string; kind: string; title: string; body: string | null; task_id: string | null; created_at: string }[] }>(`/api/v1/notifications`),
  getNotificationPreferences: () =>
    request<NotificationPreferences>(`/api/v1/notifications/preferences`),
  updateNotificationPreferences: (payload: NotificationPreferences) =>
    request<NotificationPreferences>(`/api/v1/notifications/preferences`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  listDelegations: () => request<DelegationRecord[]>(`/api/v1/approvals/delegations`),
  createDelegation: (payload: {
    delegate_username: string;
    starts_at?: string | null;
    ends_at: string;
  }) =>
    request<DelegationRecord>(`/api/v1/approvals/delegations`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteDelegation: (id: string) =>
    request<void>(`/api/v1/approvals/delegations/${id}`, { method: "DELETE" }),
  downloadAuditExport: async (format: "csv" | "pdf", params?: Record<string, string>) => {
    const query = new URLSearchParams({ format, ...(params ?? {}) }).toString();
    const token = getToken();
    const res = await fetch(`/api/v1/audit-events/export?${query}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) throw new Error("Audit export failed");
    const blob = await res.blob();
    const disposition = res.headers.get("Content-Disposition") ?? "";
    const fromHeader = /filename="?([^";]+)"?/.exec(disposition)?.[1];
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = fromHeader ?? `audit-events.${format}`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  },
  listChatMessages: (sessionId: string) =>
    request<ChatMessage[]>(`/api/v1/chat/sessions/${sessionId}/messages`),
  streamChatSession,
  getTaskPlan: (id: string) => request<Plan>(`/api/v1/tasks/${id}/plan`),
  cancelTask: (id: string) =>
    request<{ id: string; status: string; cancel_requested: boolean }>(`/api/v1/tasks/${id}/cancel`, {
      method: "POST",
    }),
  globalSearch: async (query: string): Promise<GlobalSearchResults> => {
    const q = query.trim();
    if (!q) return { devices: [], tasks: [], chats: [] };
    const [devicesRes, tasksRes, chatsRes, msgRes] = await Promise.allSettled([
      api.listDevices({ search: q, limit: "8" }),
      api.listTasks({ limit: "50" }),
      api.listChatSessions({ limit: "50", offset: "0" }),
      api.searchChatMessages(q),
    ]);
    let deviceItems: Awaited<ReturnType<typeof api.listDevices>>["items"] = [];
    if (devicesRes.status === "fulfilled") deviceItems = devicesRes.value.items;
    if (deviceItems.length === 0) {
      // Server search matches hostnames only; widen to IP/site/vendor/role here.
      try {
        const all = await api.listDevices({ limit: "200" });
        const needle = q.toLowerCase();
        deviceItems = all.items.filter((d) =>
          [d.hostname, d.management_ip, d.vendor, d.platform, d.role ?? "", d.site?.name ?? ""]
            .join(" ")
            .toLowerCase()
            .includes(needle)
        );
      } catch {
        /* keep empty */
      }
    }
    const devices = deviceItems.slice(0, 8).map((d) => ({
      id: d.id,
      name: d.hostname,
      detail: `${d.management_ip} · ${d.vendor} · ${d.site?.name ?? "No site"}`,
      href: `/devices/${d.id}`,
    }));
    const tasks =
      tasksRes.status === "fulfilled"
        ? tasksRes.value.items
            .filter((t) =>
              [t.id, t.original_prompt ?? "", t.task_type, t.status]
                .join(" ")
                .toLowerCase()
                .includes(q.toLowerCase())
            )
            .slice(0, 8)
            .map((t) => ({
              id: t.id,
              name: t.original_prompt?.slice(0, 60) || `Task ${t.id.slice(0, 8)}`,
              detail: `${t.task_type} · ${t.status} · ${t.id.slice(0, 8)}`,
              href: `/tasks/${t.id}`,
            }))
        : [];
    const chats: ChatSearchHit[] =
      chatsRes.status === "fulfilled"
        ? chatsRes.value.items
            .filter((s) => (s.title ?? "").toLowerCase().includes(q.toLowerCase()))
            .slice(0, 8)
            .map((s) => ({
              kind: "session" as const,
              id: s.id,
              title: s.title ?? "Untitled chat",
              href: `/chat?session=${s.id}`,
            }))
        : [];
    const messageChats: ChatSearchHit[] =
      msgRes.status === "fulfilled"
        ? msgRes.value.items.map((m) => ({
            kind: "message" as const,
            id: m.id,
            title: m.content.replaceAll("\n", " ").slice(0, 80),
            detail: `${m.session_title ?? "Chat"} · ${m.role}`,
            href: `/chat?session=${m.session_id}`,
          }))
        : [];
    const seenSessions = new Set(chats.map((c) => c.id));
    for (const hit of messageChats) {
      if (chats.length >= 8) break;
      const sessionId = hit.href.split("session=")[1];
      if (seenSessions.has(sessionId)) continue;
      chats.push(hit);
    }
    return { devices, tasks, chats };
  },
  approveTask: (id: string, planVersion: number, comment?: string) =>
    request<ApprovalDecision>(`/api/v1/tasks/${id}/approve`, {
      method: "POST",
      body: JSON.stringify({ plan_version: planVersion, comment: comment ?? null }),
    }),
  rejectTask: (id: string, planVersion: number, comment?: string) =>
    request<ApprovalDecision>(`/api/v1/tasks/${id}/reject`, {
      method: "POST",
      body: JSON.stringify({ plan_version: planVersion, comment: comment ?? null }),
    }),
  executeTask: (id: string) =>
    request<Execution>(`/api/v1/tasks/${id}/execute`, { method: "POST" }),
  retryTask: (id: string) =>
    request<Execution>(`/api/v1/tasks/${id}/retry`, { method: "POST" }),
  rollbackTask: (id: string) =>
    request<{ id: string; status: string; rollback_of: string }>(`/api/v1/tasks/${id}/rollback`, {
      method: "POST",
    }),
  getExecution: (id: string) => request<Execution>(`/api/v1/executions/${id}`),
  listTaskExecutions: (taskId: string) =>
    request<Execution[]>(`/api/v1/tasks/${taskId}/executions`),
  getExecutionSteps: (id: string) =>
    request<ExecutionStep[]>(`/api/v1/executions/${id}/steps`),
  listRunbooks: () => request<{ items: Runbook[] }>(`/api/v1/runbooks`),
  createRunbook: (payload: {
    name: string;
    description: string;
    target_selector: Record<string, unknown>;
    actions: { capability: string; parameters: Record<string, unknown> }[];
  }) => request<Runbook>(`/api/v1/runbooks`, { method: "POST", body: JSON.stringify(payload) }),
  launchRunbook: (id: string, variables: Record<string, unknown>) =>
    request<{ task_id: string; status: string }>(`/api/v1/runbooks/${id}/launch`, {
      method: "POST",
      body: JSON.stringify({ variables }),
    }),
  saveTaskAsRunbook: (taskId: string, name: string, description: string) =>
    request<Runbook>(`/api/v1/tasks/${taskId}/save-as-runbook`, {
      method: "POST",
      body: JSON.stringify({ name, description }),
    }),
  getTopology: () => request<TopologyGraph>(`/api/v1/topology`),
  refreshTopology: () =>
    request<TopologyGraph>(`/api/v1/topology/refresh`, { method: "POST" }),
  listPolicies: () => request<{ items: Policy[] }>(`/api/v1/policies`),
  createPolicy: (payload: {
    name: string;
    description: string;
    target_selector: Record<string, unknown>;
    condition: Record<string, unknown>;
    remediation: Record<string, unknown> | null;
    enabled: boolean;
  }) => request<Policy>(`/api/v1/policies`, { method: "POST", body: JSON.stringify(payload) }),
  setPolicyEnabled: (id: string, enabled: boolean) =>
    request<Policy>(`/api/v1/policies/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ enabled }),
    }),
  evaluatePolicy: (id: string) =>
    request<{ id: string; status: string; devices_evaluated: number; findings_count: number; task_id: string | null }>(
      `/api/v1/policies/${id}/evaluate`,
      { method: "POST" }
    ),
  listFindings: (policyId: string) =>
    request<{ items: Finding[] }>(`/api/v1/policies/${policyId}/findings`),
  listUsers: () => request<UserRecord[]>(`/api/v1/users`),
  createUser: (payload: {
    username: string;
    password: string;
    display_name: string;
    roles: string[];
  }) => request<UserRecord>(`/api/v1/users`, { method: "POST", body: JSON.stringify(payload) }),
  disableUser: (id: string) =>
    request<UserRecord>(`/api/v1/users/${id}/disable`, { method: "POST" }),
  updateUser: (
    id: string,
    payload: { display_name?: string; roles?: string[]; password?: string }
  ) =>
    request<UserRecord>(`/api/v1/users/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  enableUser: (id: string) =>
    request<UserRecord>(`/api/v1/users/${id}/enable`, { method: "POST" }),
  listApprovals: () => request<{ items: ApprovalRecord[] }>(`/api/v1/approvals`),
  collectionStatus: () => request<CollectionStatus>(`/api/v1/collection/status`),
  listCapabilities: () => request<{ items: CapabilityRecord[] }>(`/api/v1/capabilities`),
  listMcpTemplates: () => request<{ items: McpConnectorTemplate[] }>(`/api/v1/mcp-servers/templates`),
  updateCapability: (name: string, payload: CapabilityUpdatePayload) =>
    request<CapabilityRecord>(`/api/v1/capabilities/${encodeURIComponent(name)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  restoreCapabilityDefaults: () =>
    request<{ items: CapabilityRecord[] }>(`/api/v1/capabilities/restore-defaults`, { method: "POST" }),
  listKnowledge: (params?: { source_type?: string; tag?: string; search?: string }) => {
    const clean = Object.fromEntries(
      Object.entries(params ?? {}).filter(([, v]) => Boolean(v && v.trim()))
    ) as Record<string, string>;
    const qs = new URLSearchParams(clean).toString();
    return request<{ items: KnowledgeDocument[] }>(`/api/v1/knowledge${qs ? `?${qs}` : ""}`);
  },
  getKnowledge: (id: string) => request<KnowledgeDocument>(`/api/v1/knowledge/${id}`),
  searchKnowledge: (q: string, sourceType?: string, limit = 8) => {
    const qs = new URLSearchParams({
      q,
      limit: String(limit),
      ...(sourceType ? { source_type: sourceType } : {}),
    }).toString();
    return request<{ items: KnowledgeSearchHit[]; query: string }>(`/api/v1/knowledge/search?${qs}`);
  },
  createKnowledge: (payload: {
    title: string;
    source_type: KnowledgeSourceType;
    tags: string[];
    content: string;
  }) =>
    request<KnowledgeDocument>(`/api/v1/knowledge`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  uploadKnowledge: async (formData: FormData): Promise<KnowledgeDocument> => {
    const token = getToken();
    const res = await fetch(`/api/v1/knowledge/upload`, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: formData,
    });
    if (!res.ok) {
      let msg = "Knowledge upload failed";
      try {
        const err = (await res.json()) as { error?: { message?: string } };
        if (err?.error?.message) msg = err.error.message;
      } catch {
        // Ignore non-JSON error bodies
      }
      throw new Error(msg);
    }
    return (await res.json()) as KnowledgeDocument;
  },
  updateKnowledge: (
    id: string,
    payload: {
      title?: string;
      source_type?: KnowledgeSourceType;
      tags?: string[];
      content?: string;
    }
  ) =>
    request<KnowledgeDocument>(`/api/v1/knowledge/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteKnowledge: (id: string) =>
    request<void>(`/api/v1/knowledge/${id}`, { method: "DELETE" }),
  listAuditEvents: (params?: Record<string, string>) => {
    const qs = params ? "?" + new URLSearchParams(params).toString() : "";
    return request<{ items: AuditEvent[]; page: Page }>(`/api/v1/audit-events${qs}`);
  },
};
