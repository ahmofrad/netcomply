/**
 * NetBox inventory import — review / explicit-confirm / completion contract.
 *
 * Component under test: components/NetboxImportResult.tsx, reached through
 * TaskResultView for the `netbox_import` result type.
 *
 * Contract (backend: app/inventory/netbox_import_tasks.py):
 *   - a *preview* payload (no `created_count`) renders typed counts, a
 *     candidate table with per-row conflict/unsupported reasons, and an
 *     explicit confirm button;
 *   - confirming sends ONLY the server-issued `preview_id` — never the
 *     client-rendered candidate list, device fields, or credentials;
 *   - a *completion* payload (`created_count` present) renders links to the
 *     created devices and says that no credentials were assigned and no
 *     device connection was attempted.
 *
 * Hermetic: the API client module is mocked, so no backend, MCP server, or
 * network device is ever contacted.
 *
 * Environment: the frontend ships no jsdom/testing-library and this suite adds
 * no dependencies. Static structure is asserted through
 * `react-dom/server`; the interactive confirm path runs the real
 * `react-dom/client` renderer against the minimal DOM shim defined below.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement, type ReactElement } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";

const { confirmNetboxImport } = vi.hoisted(() => ({ confirmNetboxImport: vi.fn() }));

vi.mock("@/lib/api", () => ({
  api: { confirmNetboxImport },
}));

import NetboxImportResult from "@/components/NetboxImportResult";
import TaskResultView from "@/components/TaskResultView";

/* ------------------------------------------------------------------ */
/* Fixtures                                                            */
/* ------------------------------------------------------------------ */

const PREVIEW_ID = "9b0c4b1e-6f4a-4a3d-9d2f-5c1e7a8b3d40";

type CandidateStatus = "new" | "existing" | "conflict" | "unsupported";

interface PreviewCandidate {
  hostname: string;
  management_ip?: string | null;
  platform?: string;
  role?: string | null;
  site?: string | null;
  status: CandidateStatus;
  reason: string;
}

interface PreviewPayload {
  preview_id: string;
  source: { server_id: string; server_name: string; tool: string };
  total_remote_devices: number;
  total_switches: number;
  new_count: number;
  existing_count: number;
  conflict_count: number;
  unsupported_count: number;
  credential_profile_assigned: boolean;
  device_connections_attempted: boolean;
  candidates: PreviewCandidate[];
  expires_at: string;
}

function preview(overrides: Partial<PreviewPayload> = {}): PreviewPayload {
  return {
    preview_id: PREVIEW_ID,
    source: { server_id: "s1", server_name: "netbox", tool: "netbox_device_by_role" },
    total_remote_devices: 4,
    total_switches: 4,
    new_count: 1,
    existing_count: 1,
    conflict_count: 1,
    unsupported_count: 1,
    credential_profile_assigned: false,
    device_connections_attempted: false,
    candidates: [
      {
        hostname: "sw-new-01",
        management_ip: "192.0.2.10",
        platform: "iosxe",
        role: "access",
        site: "HQ",
        status: "new",
        reason: "Ready to import without a credential profile.",
      },
      {
        hostname: "sw-known-01",
        management_ip: "192.0.2.11",
        platform: "iosxe",
        role: "access",
        site: "HQ",
        status: "existing",
        reason: "Already in Netcomply; no changes made.",
      },
      {
        // Same hostname as an existing device, different management IP.
        hostname: "sw-known-01",
        management_ip: "192.0.2.12",
        platform: "iosxe",
        role: "access",
        site: "Branch",
        status: "conflict",
        reason: "Hostname belongs to 192.0.2.11.",
      },
      {
        hostname: "fw-edge-01",
        management_ip: "192.0.2.13",
        site: "HQ",
        status: "unsupported",
        reason: "Only supported Cisco IOS/IOS-XE and Fortinet FortiOS devices can be imported.",
      },
    ],
    expires_at: "2026-12-09T12:30:00.000Z",
    ...overrides,
  };
}

interface CreatedDevice {
  device_id: string;
  hostname: string;
  management_ip: string;
}

interface CompletionPayload {
  preview_id: string;
  status: string;
  created_count: number;
  created: CreatedDevice[];
  skipped: Record<string, unknown>[];
  credential_profile_assigned: boolean;
  device_connections_attempted: boolean;
  candidates: never[];
  new_count: number;
  existing_count: number;
  conflict_count: number;
  unsupported_count: number;
}

function completion(overrides: Partial<CompletionPayload> = {}): CompletionPayload {
  return {
    preview_id: PREVIEW_ID,
    status: "completed",
    created_count: 2,
    created: [
      { device_id: "d-111", hostname: "sw-new-01", management_ip: "192.0.2.10" },
      { device_id: "d-222", hostname: "sw-new-02", management_ip: "192.0.2.14" },
    ],
    skipped: [],
    credential_profile_assigned: false,
    device_connections_attempted: false,
    candidates: [],
    new_count: 0,
    existing_count: 0,
    conflict_count: 0,
    unsupported_count: 0,
    ...overrides,
  };
}

/* ------------------------------------------------------------------ */
/* Static render helpers                                              */
/* ------------------------------------------------------------------ */

function renderHtml(data: Record<string, unknown>): string {
  return renderToStaticMarkup(
    createElement(NetboxImportResult, { data }) as ReactElement
  );
}

/** Flatten markup to text so assertions do not depend on whitespace. */
function textOf(html: string): string {
  return html
    .replace(/<[^>]+>/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/\s+/g, " ")
    .trim();
}

/** Every `<tr>` in render order, as the text a screen reader would announce. */
function rowsOf(html: string): string[] {
  return [...html.matchAll(/<tr>([\s\S]*?)<\/tr>/g)].map((m) => textOf(m[1]));
}

/* ------------------------------------------------------------------ */
/* Minimal DOM shim for the interactive path                          */
/* ------------------------------------------------------------------ */

type Listener = (event: Record<string, unknown>) => void;

/** Just enough DOM for react-dom/client to mount, update, and delegate a click. */
class ShimNode {
  nodeType = 1;
  childNodes: ShimNode[] = [];
  parentNode: ShimNode | null = null;
  attributes: Record<string, string> = {};
  style: Record<string, string> = {};
  private listeners: Record<string, Listener[]> = {};
  private text = "";

  constructor(public tagName: string, text = "", nodeType = 1) {
    this.tagName = tagName.toUpperCase();
    this.text = text;
    this.nodeType = nodeType;
  }

  get firstChild() { return this.childNodes[0] ?? null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] ?? null; }
  get nextSibling(): ShimNode | null {
    const parent = this.parentNode;
    if (!parent) return null;
    return parent.childNodes[parent.childNodes.indexOf(this) + 1] ?? null;
  }
  get namespaceURI() { return "http://www.w3.org/1999/xhtml"; }
  get ownerDocument() { return globalThis.document; }
  /** Text of a text node; React reads and writes `nodeValue` to update text. */
  get nodeValue(): string | null {
    return this.nodeType === 3 ? this.text : null;
  }
  set nodeValue(value: string | null) {
    if (this.nodeType === 3) this.text = value ?? "";
  }
  get textContent() {
    if (this.nodeType === 3) return this.text;
    return this.childNodes.map((c) => c.textContent).join("");
  }
  /** Setting text on an element replaces its children with one text node. */
  set textContent(value: string) {
    if (this.nodeType === 3) {
      this.text = value;
      return;
    }
    for (const child of this.childNodes) child.parentNode = null;
    this.childNodes = [];
    if (value !== "") this.appendChild(new ShimNode("#text", value, 3));
  }

  appendChild(child: ShimNode) {
    child.parentNode = this;
    this.childNodes.push(child);
    return child;
  }
  insertBefore(child: ShimNode, ref: ShimNode | null) {
    child.parentNode = this;
    const index = ref ? this.childNodes.indexOf(ref) : -1;
    if (index < 0) this.childNodes.push(child);
    else this.childNodes.splice(index, 0, child);
    return child;
  }
  removeChild(child: ShimNode) {
    const index = this.childNodes.indexOf(child);
    if (index >= 0) this.childNodes.splice(index, 1);
    child.parentNode = null;
    return child;
  }
  setAttribute(name: string, value: string) { this.attributes[name] = String(value); }
  removeAttribute(name: string) { delete this.attributes[name]; }
  addEventListener(type: string, listener: Listener) {
    (this.listeners[type] ??= []).push(listener);
  }
  removeEventListener(type: string, listener: Listener) {
    this.listeners[type] = (this.listeners[type] ?? []).filter((l) => l !== listener);
  }

  /** Dispatch a bubbling event the way the browser would: target → ancestors. */
  dispatchEvent(event: { type: string; target?: ShimNode; bubbles: boolean }): boolean {
    const target = event.target ?? this;
    const path: ShimNode[] = [];
    for (let node: ShimNode | null = target; node; node = node.parentNode) path.push(node);
    if (!event.bubbles) path.length = 1;
    let handled = false;
    for (const currentTarget of path) {
      for (const listener of [...(currentTarget.listeners[event.type] ?? [])]) {
        listener({ type: event.type, target, currentTarget, defaultPrevented: false });
        handled = true;
      }
    }
    return handled;
  }

  /** Depth-first search for the first element matching a predicate. */
  query(pred: (el: ShimNode) => boolean): ShimNode | null {
    const walk = (node: ShimNode): ShimNode | null => {
      if (pred(node)) return node;
      for (const child of node.childNodes) {
        const hit = walk(child);
        if (hit) return hit;
      }
      return null;
    };
    return walk(this);
  }
}

const ORIGINAL_GLOBALS: Record<string, unknown> = {};
const SHIM_GLOBALS = [
  "document",
  "window",
  "Node",
  "Element",
  "HTMLElement",
  "HTMLIFrameElement",
  "IS_REACT_ACT_ENVIRONMENT",
];

function installDomShim(): ShimNode {
  const document = new ShimNode("html");
  document.nodeType = 9;
  const createElementShim = (tag: string) => new ShimNode(tag);
  Object.assign(document, {
    createElement: createElementShim,
    createTextNode: (text: string) => new ShimNode("#text", text, 3),
    createElementNS: (_ns: string, tag: string) => createElementShim(tag),
    body: createElementShim("body"),
  });
  // React probes these constructors (`instanceof HTMLIFrameElement`, etc.);
  // the shim node stands in for all of them.
  const constructors = { Node: ShimNode, Element: ShimNode, HTMLElement: ShimNode, HTMLIFrameElement: ShimNode };
  const globals: Record<string, unknown> = {
    document,
    window: Object.assign(document, { navigator: { userAgent: "node" }, ...constructors }),
    ...constructors,
    IS_REACT_ACT_ENVIRONMENT: true,
  };
  for (const key of SHIM_GLOBALS) {
    ORIGINAL_GLOBALS[key] = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { configurable: true, writable: true, value: globals[key] });
  }
  return createElementShim("div");
}

function removeDomShim() {
  for (const key of SHIM_GLOBALS) {
    const original = ORIGINAL_GLOBALS[key] as PropertyDescriptor | undefined;
    if (original) Object.defineProperty(globalThis, key, original);
    else delete (globalThis as Record<string, unknown>)[key];
  }
}

let container: ShimNode;
let root: ReturnType<typeof createRoot>;

/** Mount the component for real and return a handle for interaction. */
async function mountPreview(data: Record<string, unknown>) {
  await act(async () => {
    root = createRoot(container as unknown as Element);
    root.render(createElement(NetboxImportResult, { data }));
  });
  return {
    button: () => container.query((el) => el.tagName === "BUTTON")!,
    text: () => container.textContent.replace(/\s+/g, " ").trim(),
    clickButton: () => act(async () => { container.query((el) => el.tagName === "BUTTON")!.dispatchEvent({ type: "click", bubbles: true }); }),
  };
}

beforeEach(() => {
  container = installDomShim();
  root = undefined!;
  confirmNetboxImport.mockReset();
});

afterEach(async () => {
  // Unmount while the DOM shim is still installed: React touches `window`
  // and `document` during unmount, so globals are restored only afterwards.
  if (root) {
    const mounted = root;
    root = undefined!;
    await act(async () => {
      mounted.unmount();
    });
  }
  removeDomShim();
});

/* ------------------------------------------------------------------ */
/* Review (preview) state                                             */
/* ------------------------------------------------------------------ */

describe("NetboxImportResult — review", () => {
  it("is announced as a labelled region and says it never connects to devices", () => {
    const html = renderHtml(preview() as unknown as Record<string, unknown>);
    expect(html).toContain('<section class="netbox-import-result" aria-label="NetBox inventory import">');
    expect(html).toContain("<h3>Review NetBox switches</h3>");
    expect(html).toContain("Inventory only · no device connections");
  });

  it("renders one row per typed candidate count", () => {
    const html = renderHtml(
      preview({ new_count: 3, existing_count: 2, conflict_count: 1, unsupported_count: 4 }) as unknown as Record<string, unknown>
    );
    const counts = html.match(/<div class="netbox-import-counts">([\s\S]*?)<\/div>/)?.[1] ?? "";
    const entries = [...counts.matchAll(/<span><strong>(\d+)<\/strong> ([a-z]+)<\/span>/g)].map(
      (m) => `${m[1]} ${m[2]}`
    );
    expect(entries).toEqual(["3 new", "2 existing", "1 conflicts", "4 unsupported"]);
  });

  it("uses the server counts rather than recounting the candidate rows", () => {
    // The server owns the classification; the table may be a subset.
    const html = renderHtml(
      preview({ new_count: 7, existing_count: 0, conflict_count: 0, unsupported_count: 0 }) as unknown as Record<string, unknown>
    );
    expect(textOf(html.match(/<div class="netbox-import-counts">[\s\S]*?<\/div>/)![0])).toBe("7 new 0 existing 0 conflicts 0 unsupported");
  });

  it("labels the table columns and shows every candidate in order", () => {
    const html = renderHtml(preview() as unknown as Record<string, unknown>);
    expect(html).toContain("<thead><tr><th>Switch</th><th>Management IP</th><th>Site</th><th>Status</th></tr></thead>");
    const rows = rowsOf(html);
    expect(rows).toHaveLength(5); // header + 4 candidates
    expect(rows[1]).toContain("sw-new-01");
    expect(rows[2]).toContain("sw-known-01");
    expect(rows[3]).toContain("sw-known-01");
    expect(rows[4]).toContain("fw-edge-01");
  });

  it("shows the server's reason next to each switch, including conflict and unsupported causes", () => {
    const rows = rowsOf(renderHtml(preview() as unknown as Record<string, unknown>));
    expect(rows[1]).toContain("Ready to import without a credential profile.");
    expect(rows[2]).toContain("Already in Netcomply; no changes made.");
    expect(rows[3]).toContain("Hostname belongs to 192.0.2.11.");
    expect(rows[4]).toContain("Only supported Cisco IOS/IOS-XE and Fortinet FortiOS devices can be imported.");
  });

  it("distinguishes existing and conflicting switches visually and textually", () => {
    const html = renderHtml(preview() as unknown as Record<string, unknown>);
    const badges = [...html.matchAll(/<span class="status (\w+)">([a-z]+)<\/span>/g)].map((m) => `${m[2]}:${m[1]}`);
    expect(badges).toEqual(["new:blue", "existing:green", "conflict:amber", "unsupported:amber"]);
    // Status is also carried by the visible word, never by colour alone.
    expect(textOf(html)).toContain("conflict");
    expect(textOf(html)).toContain("unsupported");
  });

  it("falls back to explicit placeholders for a missing IP or site", () => {
    const html = renderHtml(
      preview({
        candidates: [{ hostname: "sw-bare", management_ip: null, site: null, status: "unsupported", reason: "A hostname and primary management IP are required." }],
      }) as unknown as Record<string, unknown>
    );
    const row = rowsOf(html)[1];
    expect(row).toContain("Not provided");
    expect(row).toContain("—");
  });

  it("states that only new switches are added, credentials stay unassigned, and when the preview expires", () => {
    const text = textOf(renderHtml(preview() as unknown as Record<string, unknown>));
    expect(text).toContain("Only new, validated switches will be added.");
    expect(text).toContain("Credentials remain unassigned until you choose a profile.");
    expect(text).toMatch(/Preview expires .+\./);
  });

  it("omits the expiry sentence when the server sends no expiry", () => {
    const html = renderHtml(preview({ expires_at: "" }) as unknown as Record<string, unknown>);
    expect(html).not.toContain("Preview expires");
  });

  it("does not render a table when there are no candidates", () => {
    const html = renderHtml(preview({ candidates: [], new_count: 0, existing_count: 0, conflict_count: 0, unsupported_count: 0 }) as unknown as Record<string, unknown>);
    expect(html).not.toContain("<table");
    expect(html).not.toContain("<tbody>");
  });

  it("never echoes credential or connection fields into the review", () => {
    const html = renderHtml(preview() as unknown as Record<string, unknown>);
    expect(html).not.toContain("credential_profile_assigned");
    expect(html).not.toContain("device_connections_attempted");
    expect(html).not.toContain("password");
    expect(html).not.toContain(PREVIEW_ID);
  });
});

describe("NetboxImportResult — confirm control", () => {
  it("names the number of switches the button will import", () => {
    const html = renderHtml(preview({ new_count: 3 }) as unknown as Record<string, unknown>);
    expect(html).toContain('<button class="btn btn-primary" type="button">Import 3 new switches</button>');
  });

  it("is disabled when there is nothing new to import", () => {
    const html = renderHtml(preview({ new_count: 0 }) as unknown as Record<string, unknown>);
    expect(html).toContain("<button class=\"btn btn-primary\" type=\"button\" disabled=\"\">Import 0 new switches</button>");
  });

  it("does not render a confirm control at all once the import has completed", () => {
    const html = renderHtml(completion() as unknown as Record<string, unknown>);
    expect(html).not.toContain("<button");
  });
});

/* ------------------------------------------------------------------ */
/* Explicit confirmation                                               */
/* ------------------------------------------------------------------ */

describe("NetboxImportResult — explicit confirmation", () => {
  it("sends only the server-issued preview id and makes exactly one request", async () => {
    confirmNetboxImport.mockResolvedValue({ id: "t-1", status: "INTERPRETING" });
    const view = await mountPreview(preview() as unknown as Record<string, unknown>);
    await view.clickButton();
    await view.clickButton(); // second click must be a no-op (button disabled)
    expect(confirmNetboxImport).toHaveBeenCalledTimes(1);
    expect(confirmNetboxImport).toHaveBeenCalledWith(PREVIEW_ID);
  });

  it("disables the button and announces progress while the request is in flight", async () => {
    let release!: (value: unknown) => void;
    confirmNetboxImport.mockReturnValue(new Promise((resolve) => { release = resolve; }));
    const view = await mountPreview(preview() as unknown as Record<string, unknown>);
    await view.clickButton();
    // The request is pending: busy UI is committed, nothing resolved yet.
    expect(confirmNetboxImport).toHaveBeenCalledTimes(1);
    expect(view.button().attributes.disabled).toBe("");
    expect(view.button().textContent).toBe("Queueing import…");
    release({ id: "t-2", status: "INTERPRETING" });
    await act(async () => { await Promise.resolve(); });
    expect(view.button().textContent).toBe("Import queued");
  });

  it("confirms success in a live status region and keeps the button disabled", async () => {
    confirmNetboxImport.mockResolvedValue({ id: "t-1", status: "INTERPRETING" });
    const view = await mountPreview(preview() as unknown as Record<string, unknown>);
    await view.clickButton();
    expect(view.button().textContent).toBe("Import queued");
    expect(view.button().attributes.disabled).toBe("");
    const status = container.query((el) => el.attributes.role === "status");
    expect(status?.textContent).toBe("The confirmed import is queued as an audited task.");
    expect(view.text()).not.toContain("Queueing import");
  });

  it("surfaces a rejected confirm as an alert and lets the operator retry the same preview", async () => {
    confirmNetboxImport.mockRejectedValueOnce(new Error("TASK_STATE_CONFLICT: This NetBox import preview expired. Request a new preview."));
    const view = await mountPreview(preview() as unknown as Record<string, unknown>);
    await view.clickButton();
    const alert = container.query((el) => el.attributes.role === "alert");
    expect(alert?.textContent).toBe("TASK_STATE_CONFLICT: This NetBox import preview expired. Request a new preview.");
    expect(view.button().textContent).toBe("Import 1 new switches");
    expect(view.button().attributes.disabled).toBeUndefined();

    confirmNetboxImport.mockResolvedValueOnce({ id: "t-3", status: "INTERPRETING" });
    await view.clickButton();
    expect(confirmNetboxImport).toHaveBeenCalledTimes(2);
    expect(container.query((el) => el.attributes.role === "alert")).toBeNull();
    expect(view.button().textContent).toBe("Import queued");
  });

  it("falls back to a safe message when the failure carries no message", async () => {
    confirmNetboxImport.mockRejectedValueOnce("boom");
    const view = await mountPreview(preview() as unknown as Record<string, unknown>);
    await view.clickButton();
    expect(container.query((el) => el.attributes.role === "alert")?.textContent).toBe("Could not queue the import.");
    expect(view.text()).not.toContain("boom");
  });
});

/* ------------------------------------------------------------------ */
/* Completion state                                                    */
/* ------------------------------------------------------------------ */

describe("NetboxImportResult — completion", () => {
  it("reports the imported heading and the created count", () => {
    const html = renderHtml(completion() as unknown as Record<string, unknown>);
    expect(html).toContain("<h3>NetBox inventory import result</h3>");
    expect(html).toContain("Added <strong>2</strong> switches.");
    expect(html).not.toContain("Review NetBox switches");
  });

  it("shows per-row skipped and failed outcomes without hiding created devices", () => {
    const html = renderHtml({
      ...completion(),
      created_count: 1,
      created: [completion().created[0]],
      skipped_count: 1,
      skipped: [{ hostname: "sw-stale", status: "conflict", reason: "A matching IP now exists." }],
      failed_count: 1,
      failed: [{ hostname: "sw-failed", status: "new", reason: "Could not create this record." }],
    } as unknown as Record<string, unknown>);
    expect(html).toContain("1 skipped.");
    expect(html).toContain("1 failed.");
    expect(html).toContain("sw-stale");
    expect(html).toContain("A matching IP now exists.");
    expect(html).toContain("sw-failed");
    expect(html).toContain("Could not create this record.");
    expect(html).toContain('href="/devices/d-111"');
  });

  it("links every created switch to its device page with its management IP", () => {
    const html = renderHtml(completion() as unknown as Record<string, unknown>);
    expect(html).toContain('<li><a class="link" href="/devices/d-111">sw-new-01</a><span class="mono muted">192.0.2.10</span></li>');
    expect(html).toContain('<li><a class="link" href="/devices/d-222">sw-new-02</a><span class="mono muted">192.0.2.14</span></li>');
    expect(html.match(/<li>/g)).toHaveLength(2);
  });

  it("states zero credentials assigned and no existing inventory modified", () => {
    const text = textOf(renderHtml(completion() as unknown as Record<string, unknown>));
    expect(text).toContain("Credentials remain unassigned.");
    expect(text).toContain("Existing inventory was not modified.");
    expect(text).toContain("Inventory only · no device connections");
  });

  it("renders a sensible zero-result completion without a list", () => {
    const html = renderHtml(completion({ created_count: 0, created: [] }) as unknown as Record<string, unknown>);
    expect(html).toContain("Added <strong>0</strong> switches.");
    expect(html).not.toContain("<ul");
    expect(html).toContain("Credentials remain unassigned.");
  });

  it("never renders a confirm control or the candidate table after completion", () => {
    const html = renderHtml(completion() as unknown as Record<string, unknown>);
    expect(html).not.toContain("<button");
    expect(html).not.toContain("<table");
    expect(html).not.toContain("netbox-import-counts");
  });
});

/* ------------------------------------------------------------------ */
/* Routing through TaskResultView                                      */
/* ------------------------------------------------------------------ */

describe("TaskResultView — netbox_import result type", () => {
  it("renders the NetBox review for a successful preview result", () => {
    const html = renderToStaticMarkup(
      createElement(TaskResultView, {
        item: {
          id: "r-1",
          device_id: null,
          result_type: "netbox_import",
          status: "SUCCESS",
          data: preview() as unknown as Record<string, unknown>,
          created_at: null,
        },
      })
    );
    expect(html).toContain('<section class="netbox-import-result" aria-label="NetBox inventory import">');
    expect(html).toContain("<h3>Review NetBox switches</h3>");
  });

  it("renders the created-device links for a completed import", () => {
    const html = renderToStaticMarkup(
      createElement(TaskResultView, {
        item: {
          id: "r-2",
          device_id: null,
          result_type: "netbox_import",
          status: "SUCCESS",
          data: completion() as unknown as Record<string, unknown>,
          created_at: null,
        },
      })
    );
    expect(html).toContain("<h3>NetBox inventory import result</h3>");
    expect(html).toContain('href="/devices/d-111"');
  });

  it("renders a failed import as the error box, never as an importable review", () => {
    const html = renderToStaticMarkup(
      createElement(TaskResultView, {
        item: {
          id: "r-3",
          device_id: null,
          result_type: "netbox_import",
          status: "FAILED",
          data: {
            error_code: "MCP_SERVER_DISABLED",
            message: "The NetBox MCP server is disabled.",
          },
          created_at: null,
        },
      })
    );
    expect(html).toContain("The NetBox MCP server is disabled.");
    expect(html).not.toContain("<button");
    expect(html).not.toContain("Review NetBox switches");
  });
});
