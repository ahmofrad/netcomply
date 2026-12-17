"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import type { TopologyEdge, TopologyGraph, TopologyNode } from "@/lib/api";

type LayoutMode = "hierarchy" | "sites" | "force";

interface PositionedNode extends TopologyNode {
  x: number;
  y: number;
  vx: number;
  vy: number;
  w: number;
  h: number;
  tier: number;
}

interface SiteBox {
  site: string;
  x: number;
  y: number;
  w: number;
  h: number;
}

const VIEW_W = 1280;
const VIEW_H = 740;
const MIN_ZOOM = 0.3;
const MAX_ZOOM = 3.0;
const POS_STORAGE_PREFIX = "netcomply_topo_pos_v2_";

const ROLE_COLORS: Record<string, string> = {
  core: "#c25bff",
  distribution: "#ff9f43",
  access: "#2f76ff",
  edge: "#2fb9a8",
  firewall: "#ff5f6d",
  wireless_controller: "#5bd0a0",
  load_balancer: "#f2c94c",
  storage: "#9aa7ff",
  out_of_band: "#8fa5bb",
};
const UNMANAGED_COLOR = "#64748b";

const TIER_NAMES = [
  "Perimeter & Firewall",
  "Core",
  "Distribution",
  "Access & Managed",
  "Discovered Peers",
];

function roleTier(node: TopologyNode): number {
  if (!node.managed) return 4;
  const r = (node.role || "").toLowerCase();
  const dt = (node.device_type || "").toLowerCase();
  if (
    r === "firewall" ||
    r === "edge" ||
    r === "load_balancer" ||
    dt === "firewall" ||
    dt === "waf" ||
    dt === "management"
  ) {
    return 0;
  }
  if (r === "core" || dt === "router") return 1;
  if (r === "distribution") return 2;
  return 3;
}

function connectivityColor(status?: string | null): string {
  if (status === "REACHABLE") return "#22c55e";
  if (status === "UNREACHABLE" || status === "AUTH_FAILED") return "#ef4444";
  return "#64748b";
}

function truncateText(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

function loadSavedPositions(mode: LayoutMode): Record<string, { x: number; y: number }> {
  if (typeof window === "undefined") return {};
  try {
    const raw = localStorage.getItem(`${POS_STORAGE_PREFIX}${mode}`);
    return raw ? (JSON.parse(raw) as Record<string, { x: number; y: number }>) : {};
  } catch {
    return {};
  }
}

function savePositions(mode: LayoutMode, nodes: PositionedNode[]): void {
  if (typeof window === "undefined") return;
  try {
    const map: Record<string, { x: number; y: number }> = {};
    for (const n of nodes) {
      map[n.id] = { x: Math.round(n.x), y: Math.round(n.y) };
    }
    localStorage.setItem(`${POS_STORAGE_PREFIX}${mode}`, JSON.stringify(map));
  } catch {
    // Ignore quota errors
  }
}

function computeHierarchyLayout(
  rawNodes: TopologyNode[],
  edges: TopologyEdge[]
): PositionedNode[] {
  const tiers: TopologyNode[][] = [[], [], [], [], []];
  for (const n of rawNodes) {
    tiers[roleTier(n)].push(n);
  }

  const adj = new Map<string, Set<string>>();
  for (const e of edges) {
    if (!adj.has(e.source)) adj.set(e.source, new Set());
    if (!adj.has(e.target)) adj.set(e.target, new Set());
    adj.get(e.source)!.add(e.target);
    adj.get(e.target)!.add(e.source);
  }

  const xById = new Map<string, number>();
  const rowGapY = 152;
  const colGapX = 196;
  const activeTiers = tiers.map((list, t) => ({ list, t })).filter((x) => x.list.length > 0);
  const startY = 95;

  const positioned: PositionedNode[] = [];
  activeTiers.forEach(({ list, t }, rowIdx) => {
    const ordered = [...list].sort((a, b) => {
      const siteCmp = (a.site || "zzzz").localeCompare(b.site || "zzzz");
      if (t < 4 && siteCmp !== 0) return siteCmp;
      const avgX = (id: string) => {
        const peers = [...(adj.get(id) ?? [])]
          .map((p) => xById.get(p))
          .filter((v): v is number => v !== undefined);
        return peers.length
          ? peers.reduce((s, v) => s + v, 0) / peers.length
          : Number.POSITIVE_INFINITY;
      };
      const ax = avgX(a.id);
      const bx = avgX(b.id);
      if (ax !== bx) return ax - bx;
      return a.hostname.localeCompare(b.hostname);
    });

    const maxPerRow = 7;
    const subRows: TopologyNode[][] = [];
    for (let i = 0; i < ordered.length; i += maxPerRow) {
      subRows.push(ordered.slice(i, i + maxPerRow));
    }

    const baseRowY = startY + rowIdx * rowGapY;
    subRows.forEach((sub, sIdx) => {
      const y = baseRowY + sIdx * 82;
      const totalWidth = (sub.length - 1) * colGapX;
      const x0 = VIEW_W / 2 - totalWidth / 2;
      sub.forEach((n, idx) => {
        const x = x0 + idx * colGapX;
        xById.set(n.id, x);
        positioned.push({
          ...n,
          x,
          y,
          vx: 0,
          vy: 0,
          w: n.managed ? 160 : 134,
          h: n.managed ? 52 : 34,
          tier: t,
        });
      });
    });
  });

  return positioned;
}

function computeSiteLayout(rawNodes: TopologyNode[]): { nodes: PositionedNode[]; boxes: SiteBox[] } {
  const bySite = new Map<string, TopologyNode[]>();
  for (const n of rawNodes) {
    const key = n.site ? n.site : n.managed ? "No Site Assigned" : "Unmanaged Peers";
    if (!bySite.has(key)) bySite.set(key, []);
    bySite.get(key)!.push(n);
  }

  const keys = [...bySite.keys()].sort((a, b) => {
    if (a === "Unmanaged Peers") return 1;
    if (b === "Unmanaged Peers") return -1;
    return a.localeCompare(b);
  });

  const nodes: PositionedNode[] = [];
  const boxes: SiteBox[] = [];
  const cols = keys.length <= 2 ? keys.length : Math.min(3, Math.ceil(Math.sqrt(keys.length)));
  const cardW = 160;
  const cardGapX = 184;
  const cardGapY = 82;
  const boxPadX = 30;
  const boxPadTop = 48;
  const boxPadBottom = 26;
  const boxGap = 36;

  let curX = 60;
  let curY = 60;
  let rowMaxH = 0;

  keys.forEach((site, idx) => {
    const items = [...(bySite.get(site) ?? [])].sort(
      (a, b) => roleTier(a) - roleTier(b) || a.hostname.localeCompare(b.hostname)
    );
    const innerCols = Math.min(3, Math.max(1, Math.ceil(Math.sqrt(items.length))));
    const innerRows = Math.ceil(items.length / innerCols);
    const boxW = boxPadX * 2 + (innerCols - 1) * cardGapX + cardW;
    const boxH = boxPadTop + (innerRows - 1) * cardGapY + 56 + boxPadBottom;

    if (idx > 0 && idx % Math.max(1, cols) === 0) {
      curX = 60;
      curY += rowMaxH + boxGap;
      rowMaxH = 0;
    }

    boxes.push({ site, x: curX, y: curY, w: boxW, h: boxH });
    items.forEach((n, i) => {
      const col = i % innerCols;
      const row = Math.floor(i / innerCols);
      nodes.push({
        ...n,
        x: curX + boxPadX + cardW / 2 + col * cardGapX,
        y: curY + boxPadTop + 26 + row * cardGapY,
        vx: 0,
        vy: 0,
        w: n.managed ? 160 : 134,
        h: n.managed ? 52 : 34,
        tier: roleTier(n),
      });
    });

    rowMaxH = Math.max(rowMaxH, boxH);
    curX += boxW + boxGap;
  });

  return { nodes, boxes };
}

function computeSpreadLayout(
  rawNodes: TopologyNode[],
  edges: TopologyEdge[]
): PositionedNode[] {
  const nodes: PositionedNode[] = rawNodes.map((n, idx) => {
    const cols = Math.max(1, Math.ceil(Math.sqrt(rawNodes.length)));
    const row = Math.floor(idx / cols);
    const col = idx % cols;
    return {
      ...n,
      x: 240 + col * 230,
      y: 140 + row * 150,
      vx: 0,
      vy: 0,
      w: n.managed ? 160 : 134,
      h: n.managed ? 52 : 34,
      tier: roleTier(n),
    };
  });

  const index = new Map(nodes.map((n, i) => [n.id, i]));
  const simEdges = edges
    .filter((e) => index.has(e.source) && index.has(e.target))
    .map((e) => ({ i: index.get(e.source)!, j: index.get(e.target)! }));

  for (let iter = 0; iter < 180; iter++) {
    const alpha = 1 - iter / 180;
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const a = nodes[i];
        const b = nodes[j];
        const dx = b.x - a.x || 0.1;
        const dy = b.y - a.y || 0.1;
        const dist = Math.hypot(dx, dy);
        const minX = (a.w + b.w) / 2 + 28;
        const minY = (a.h + b.h) / 2 + 26;
        if (Math.abs(dx) < minX && Math.abs(dy) < minY) {
          const pushX = (minX - Math.abs(dx)) * 0.35 * Math.sign(dx);
          const pushY = (minY - Math.abs(dy)) * 0.35 * Math.sign(dy);
          a.vx -= pushX;
          a.vy -= pushY;
          b.vx += pushX;
          b.vy += pushY;
        }
        const rep = (12000 / Math.max(4000, dist * dist)) * alpha;
        a.vx -= (dx / dist) * rep;
        a.vy -= (dy / dist) * rep;
        b.vx += (dx / dist) * rep;
        b.vy += (dy / dist) * rep;
      }
    }
    for (const e of simEdges) {
      const a = nodes[e.i];
      const b = nodes[e.j];
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dist = Math.max(20, Math.hypot(dx, dy));
      const f = (dist - 230) * 0.04 * alpha;
      a.vx += (dx / dist) * f;
      a.vy += (dy / dist) * f;
      b.vx -= (dx / dist) * f;
      b.vy -= (dy / dist) * f;
    }
    for (const n of nodes) {
      n.vx *= 0.72;
      n.vy *= 0.72;
      n.x += n.vx;
      n.y += n.vy;
    }
  }
  return nodes;
}

export default function TopologyGraphView({ graph }: { graph: TopologyGraph }) {
  const router = useRouter();
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [mode, setMode] = useState<LayoutMode>("hierarchy");
  const [showUnmanaged, setShowUnmanaged] = useState<boolean>(
    () => graph.nodes.filter((n) => !n.managed).length <= 20
  );
  const [siteFilter, setSiteFilter] = useState<string>("");
  const [search, setSearch] = useState<string>("");
  const [hoverId, setHoverId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [layoutVersion, bumpLayout] = useReducer((x: number) => x + 1, 0);

  const viewRef = useRef({ x: 0, y: 0, k: 1 });
  const [, setViewTick] = useReducer((x: number) => x + 1, 0);
  const nodesRef = useRef<PositionedNode[]>([]);
  const siteBoxesRef = useRef<SiteBox[]>([]);
  const dragRef = useRef<{
    kind: "node" | "pan";
    node: PositionedNode | null;
    startClient: { x: number; y: number };
    startNode: { x: number; y: number };
    startView: { x: number; y: number; k: number };
    moved: number;
  } | null>(null);

  const sites = useMemo(
    () =>
      [...new Set(graph.nodes.map((n) => n.site).filter((s): s is string => Boolean(s)))].sort(),
    [graph.nodes]
  );

  const visibleNodes = useMemo(() => {
    return graph.nodes.filter((n) => {
      if (!showUnmanaged && !n.managed) return false;
      if (siteFilter) {
        if (n.site === siteFilter) return true;
        return graph.edges.some(
          (e) =>
            (e.source === n.id &&
              graph.nodes.find((x) => x.id === e.target)?.site === siteFilter) ||
            (e.target === n.id &&
              graph.nodes.find((x) => x.id === e.source)?.site === siteFilter)
        );
      }
      return true;
    });
  }, [graph, showUnmanaged, siteFilter]);

  const visibleNodeIds = useMemo(() => new Set(visibleNodes.map((n) => n.id)), [visibleNodes]);

  const visibleEdges = useMemo(
    () => graph.edges.filter((e) => visibleNodeIds.has(e.source) && visibleNodeIds.has(e.target)),
    [graph.edges, visibleNodeIds]
  );

  const fitNodes = useCallback((list: PositionedNode[], boxes: SiteBox[]) => {
    if (list.length === 0) {
      viewRef.current = { x: 0, y: 0, k: 1 };
      setViewTick();
      return;
    }
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    for (const n of list) {
      minX = Math.min(minX, n.x - n.w / 2);
      minY = Math.min(minY, n.y - n.h / 2);
      maxX = Math.max(maxX, n.x + n.w / 2);
      maxY = Math.max(maxY, n.y + n.h / 2);
    }
    for (const b of boxes) {
      minX = Math.min(minX, b.x);
      minY = Math.min(minY, b.y);
      maxX = Math.max(maxX, b.x + b.w);
      maxY = Math.max(maxY, b.y + b.h);
    }
    const pad = 64;
    const spanW = Math.max(200, maxX - minX + pad * 2);
    const spanH = Math.max(200, maxY - minY + pad * 2);
    const k = Math.max(MIN_ZOOM, Math.min(1.15, Math.min(VIEW_W / spanW, VIEW_H / spanH)));
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    viewRef.current = { x: VIEW_W / 2 - cx * k, y: VIEW_H / 2 - cy * k, k };
    setViewTick();
  }, []);

  useEffect(() => {
    let computed: PositionedNode[] = [];
    let boxes: SiteBox[] = [];
    if (mode === "hierarchy") {
      computed = computeHierarchyLayout(visibleNodes, visibleEdges);
    } else if (mode === "sites") {
      const res = computeSiteLayout(visibleNodes);
      computed = res.nodes;
      boxes = res.boxes;
    } else {
      computed = computeSpreadLayout(visibleNodes, visibleEdges);
    }

    const saved = loadSavedPositions(mode);
    for (const n of computed) {
      if (saved[n.id]) {
        n.x = saved[n.id].x;
        n.y = saved[n.id].y;
      }
    }
    nodesRef.current = computed;
    siteBoxesRef.current = boxes;
    fitNodes(computed, boxes);
    bumpLayout();
  }, [visibleNodes, visibleEdges, mode, fitNodes]);

  const toViewBox = useCallback((clientX: number, clientY: number) => {
    const svg = svgRef.current;
    if (!svg) return { x: 0, y: 0 };
    const ctm = svg.getScreenCTM();
    if (!ctm) return { x: 0, y: 0 };
    const pt = new DOMPoint(clientX, clientY).matrixTransform(ctm.inverse());
    return { x: pt.x, y: pt.y };
  }, []);

  const zoomBy = useCallback(
    (factor: number, centerClient?: { x: number; y: number }) => {
      const v = viewRef.current;
      const nextK = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, v.k * factor));
      const anchor = centerClient
        ? toViewBox(centerClient.x, centerClient.y)
        : { x: VIEW_W / 2, y: VIEW_H / 2 };
      const ratio = nextK / v.k;
      viewRef.current = {
        x: anchor.x - (anchor.x - v.x) * ratio,
        y: anchor.y - (anchor.y - v.y) * ratio,
        k: nextK,
      };
      setViewTick();
    },
    [toViewBox]
  );

  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      zoomBy(e.deltaY < 0 ? 1.15 : 0.87, { x: e.clientX, y: e.clientY });
    };
    svg.addEventListener("wheel", onWheel, { passive: false });
    return () => svg.removeEventListener("wheel", onWheel);
  }, [zoomBy]);

  const onNodePointerDown = (e: React.PointerEvent, node: PositionedNode) => {
    e.stopPropagation();
    (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
    dragRef.current = {
      kind: "node",
      node,
      startClient: { x: e.clientX, y: e.clientY },
      startNode: { x: node.x, y: node.y },
      startView: { ...viewRef.current },
      moved: 0,
    };
  };

  const onBackgroundPointerDown = (e: React.PointerEvent) => {
    (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
    dragRef.current = {
      kind: "pan",
      node: null,
      startClient: { x: e.clientX, y: e.clientY },
      startNode: { x: 0, y: 0 },
      startView: { ...viewRef.current },
      moved: 0,
    };
  };

  const onPointerMove = (e: React.PointerEvent) => {
    const drag = dragRef.current;
    if (!drag) return;
    drag.moved = Math.hypot(e.clientX - drag.startClient.x, e.clientY - drag.startClient.y);
    const a = toViewBox(drag.startClient.x, drag.startClient.y);
    const b = toViewBox(e.clientX, e.clientY);
    if (drag.kind === "node" && drag.node) {
      const k = viewRef.current.k || 1;
      drag.node.x = drag.startNode.x + (b.x - a.x) / k;
      drag.node.y = drag.startNode.y + (b.y - a.y) / k;
      bumpLayout();
    } else if (drag.kind === "pan") {
      viewRef.current = {
        ...drag.startView,
        x: drag.startView.x + (b.x - a.x),
        y: drag.startView.y + (b.y - a.y),
      };
      setViewTick();
    }
  };

  const onPointerUp = () => {
    const drag = dragRef.current;
    dragRef.current = null;
    if (!drag) return;
    if (drag.kind === "node" && drag.node) {
      if (drag.moved > 5) {
        savePositions(mode, nodesRef.current);
      } else {
        setSelectedId((prev) => (prev === drag.node!.id ? null : drag.node!.id));
      }
    } else if (drag.kind === "pan" && drag.moved < 5) {
      setSelectedId(null);
    }
  };

  const resetSavedPositions = () => {
    if (typeof window !== "undefined") {
      localStorage.removeItem(`${POS_STORAGE_PREFIX}${mode}`);
    }
    let computed: PositionedNode[] = [];
    let boxes: SiteBox[] = [];
    if (mode === "hierarchy") {
      computed = computeHierarchyLayout(visibleNodes, visibleEdges);
    } else if (mode === "sites") {
      const res = computeSiteLayout(visibleNodes);
      computed = res.nodes;
      boxes = res.boxes;
    } else {
      computed = computeSpreadLayout(visibleNodes, visibleEdges);
    }
    nodesRef.current = computed;
    siteBoxesRef.current = boxes;
    fitNodes(computed, boxes);
    bumpLayout();
  };

  void layoutVersion;
  const nodes = nodesRef.current;
  const boxes = siteBoxesRef.current;
  const nodeById = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes]);
  const focusId = hoverId ?? selectedId;

  const searchNeedle = search.trim().toLowerCase();
  const matchedIds = useMemo(() => {
    if (!searchNeedle) return null;
    const set = new Set<string>();
    for (const n of nodes) {
      const hay =
        `${n.hostname} ${n.management_ip ?? ""} ${n.platform ?? ""} ${n.role ?? ""} ${n.site ?? ""}`.toLowerCase();
      if (hay.includes(searchNeedle)) set.add(n.id);
    }
    return set;
  }, [nodes, searchNeedle]);

  const connectedToFocus = useMemo(() => {
    const set = new Set<string>();
    if (!focusId) return set;
    for (const e of visibleEdges) {
      if (e.source === focusId) set.add(e.target);
      if (e.target === focusId) set.add(e.source);
    }
    return set;
  }, [focusId, visibleEdges]);

  const selectedNode = selectedId ? nodeById.get(selectedId) ?? null : null;
  const selectedLinks = useMemo(() => {
    if (!selectedNode) return [];
    return visibleEdges
      .filter((e) => e.source === selectedNode.id || e.target === selectedNode.id)
      .map((e) => {
        const isSource = e.source === selectedNode.id;
        const peerId = isSource ? e.target : e.source;
        return {
          peer: nodeById.get(peerId) ?? null,
          peerId,
          localPort: isSource ? e.source_port : e.target_port,
          remotePort: isSource ? e.target_port : e.source_port,
          protocol: e.protocol,
        };
      });
  }, [selectedNode, visibleEdges, nodeById]);

  const unmanagedCount = graph.nodes.filter((n) => !n.managed).length;
  const legendRoles = [
    ...new Set(graph.nodes.map((n) => n.role).filter((r): r is string => Boolean(r))),
  ];
  const view = viewRef.current;

  if (graph.nodes.length === 0) {
    return (
      <div className="empty">
        <h3>No topology data yet</h3>
        <p>Click &ldquo;Refresh from network&rdquo; above to sweep CDP/LLDP neighbors.</p>
      </div>
    );
  }

  return (
    <div className="topo-shell">
      <div className="topo-toolbar" role="toolbar" aria-label="Topology display controls">
        <div className="topo-toolbar-group">
          <div className="topo-seg" role="group" aria-label="Layout mode">
            <button
              type="button"
              className={mode === "hierarchy" ? "is-active" : ""}
              onClick={() => setMode("hierarchy")}
            >
              Hierarchy
            </button>
            <button
              type="button"
              className={mode === "sites" ? "is-active" : ""}
              onClick={() => setMode("sites")}
            >
              By site
            </button>
            <button
              type="button"
              className={mode === "force" ? "is-active" : ""}
              onClick={() => setMode("force")}
            >
              Spread
            </button>
          </div>

          {sites.length > 0 && (
            <select
              className="input input-compact"
              aria-label="Filter by site"
              value={siteFilter}
              onChange={(e) => setSiteFilter(e.target.value)}
            >
              <option value="">All sites ({sites.length})</option>
              {sites.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          )}

          <label className="small" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <input
              type="checkbox"
              checked={showUnmanaged}
              onChange={(e) => setShowUnmanaged(e.target.checked)}
            />
            Show unmanaged peers ({unmanagedCount})
          </label>
        </div>

        <div className="topo-toolbar-group">
          <input
            className="input input-compact"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Find host, IP, role…"
            aria-label="Search topology nodes"
            style={{ width: 190 }}
          />
          <button
            type="button"
            className="btn btn-secondary btn-compact"
            onClick={() => fitNodes(nodes, boxes)}
          >
            Fit view
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-compact"
            onClick={resetSavedPositions}
          >
            Reset layout
          </button>
        </div>
      </div>

      <div className="topo-wrap">
        <svg
          ref={svgRef}
          viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
          className="topo-canvas topo-interactive"
          role="group"
          aria-label="Interactive network topology graph. Click a device to inspect details, drag to reposition, scroll to zoom."
          onPointerDown={onBackgroundPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerLeave={onPointerUp}
          onDoubleClick={() => fitNodes(nodes, boxes)}
        >
          <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
            {mode === "sites" &&
              boxes.map((b) => (
                <g key={b.site}>
                  <rect
                    x={b.x}
                    y={b.y}
                    width={b.w}
                    height={b.h}
                    rx={12}
                    fill="rgba(255,255,255,0.03)"
                    stroke="rgba(143,165,187,0.28)"
                    strokeDasharray="6 4"
                  />
                  <text
                    x={b.x + 14}
                    y={b.y + 24}
                    fill="#9db4cc"
                    fontSize={12}
                    fontWeight={700}
                  >
                    {b.site}
                  </text>
                </g>
              ))}

            {mode === "hierarchy" &&
              TIER_NAMES.map((label, t) => {
                const rowNodes = nodes.filter((n) => n.tier === t);
                if (rowNodes.length === 0) return null;
                const minY = Math.min(...rowNodes.map((n) => n.y)) - 34;
                const minX = Math.min(...rowNodes.map((n) => n.x - n.w / 2)) - 22;
                return (
                  <text
                    key={label}
                    x={minX}
                    y={minY + 12}
                    fill="rgba(157, 180, 204, 0.55)"
                    fontSize={10}
                    fontWeight={600}
                    letterSpacing={0.6}
                  >
                    {label.toUpperCase()}
                  </text>
                );
              })}

            {visibleEdges.map((e, idx) => {
              const a = nodeById.get(e.source);
              const b = nodeById.get(e.target);
              if (!a || !b) return null;
              const isFocus = focusId !== null && (a.id === focusId || b.id === focusId);
              const opacity = focusId ? (isFocus ? 1 : 0.14) : matchedIds ? 0.35 : 0.72;
              const mx = (a.x + b.x) / 2;
              const my = (a.y + b.y) / 2;
              const dx = b.x - a.x;
              const dy = b.y - a.y;
              const len = Math.max(1, Math.hypot(dx, dy));
              const curveOffset = Math.abs(dy) < 20 ? 34 : 18;
              const cx = mx - (dy / len) * curveOffset;
              const cy = my + (dx / len) * curveOffset;
              const pathD = `M ${a.x} ${a.y} Q ${cx} ${cy} ${b.x} ${b.y}`;
              const labelX = (a.x + 2 * cx + b.x) / 4;
              const labelY = (a.y + 2 * cy + b.y) / 4;

              return (
                <g key={`${e.source}-${e.target}-${idx}`} style={{ opacity }}>
                  <path
                    d={pathD}
                    fill="none"
                    stroke={isFocus ? "#60a5fa" : "#426388"}
                    strokeWidth={isFocus ? 2.4 : 1.4}
                  />
                  {isFocus && (e.source_port || e.target_port) && (
                    <g>
                      <rect
                        x={labelX - 58}
                        y={labelY - 10}
                        width={116}
                        height={18}
                        rx={5}
                        fill="#0a1624"
                        stroke="#3b82f6"
                        strokeWidth={0.8}
                      />
                      <text
                        x={labelX}
                        y={labelY + 3}
                        fill="#dbeafe"
                        fontSize={9}
                        fontWeight={600}
                        textAnchor="middle"
                      >
                        {truncateText(
                          [e.source_port, e.target_port].filter(Boolean).join(" ↔ "),
                          22
                        )}
                      </text>
                    </g>
                  )}
                </g>
              );
            })}

            {nodes.map((n) => {
              const isFocus = focusId === n.id;
              const isNeighbor = connectedToFocus.has(n.id);
              const isMatched = matchedIds === null || matchedIds.has(n.id);
              let opacity = 1;
              if (matchedIds && !isMatched) opacity = 0.2;
              else if (focusId && !isFocus && !isNeighbor) opacity = 0.25;

              const accent = n.managed
                ? ROLE_COLORS[(n.role ?? "").toLowerCase()] ?? "#2f76ff"
                : UNMANAGED_COLOR;
              const selected = selectedId === n.id;
              const subLine = n.managed
                ? [n.platform, n.management_ip].filter(Boolean).join(" · ")
                : n.platform ?? "neighbor";

              return (
                <g
                  key={n.id}
                  transform={`translate(${n.x} ${n.y})`}
                  style={{ opacity, cursor: "grab" }}
                  className="topo-node"
                  tabIndex={0}
                  role="button"
                  aria-label={`${n.hostname}${n.managed ? ` (${n.platform ?? "managed"})` : " (unmanaged neighbor)"}`}
                  onPointerDown={(ev) => onNodePointerDown(ev, n)}
                  onPointerEnter={() => setHoverId(n.id)}
                  onPointerLeave={() => setHoverId((h) => (h === n.id ? null : h))}
                  onDoubleClick={(ev) => {
                    ev.stopPropagation();
                    if (n.device_id) router.push(`/devices/${n.device_id}`);
                  }}
                  onKeyDown={(ev) => {
                    if (ev.key === "Enter" || ev.key === " ") {
                      ev.preventDefault();
                      setSelectedId(n.id);
                    }
                  }}
                >
                  <rect
                    className="topo-card"
                    x={-n.w / 2}
                    y={-n.h / 2}
                    width={n.w}
                    height={n.h}
                    rx={n.managed ? 9 : 16}
                    fill={n.managed ? "#132235" : "#162130"}
                    stroke={selected ? "#ffffff" : isFocus ? "#60a5fa" : "rgba(148,163,184,0.35)"}
                    strokeWidth={selected || isFocus ? 2 : 1}
                  />
                  {n.managed && (
                    <rect
                      x={-n.w / 2}
                      y={-n.h / 2}
                      width={5}
                      height={n.h}
                      rx={2}
                      fill={accent}
                    />
                  )}
                  {n.managed && (
                    <circle
                      cx={n.w / 2 - 12}
                      cy={-n.h / 2 + 12}
                      r={4}
                      fill={connectivityColor(n.connectivity_status)}
                    />
                  )}
                  <text
                    x={n.managed ? -n.w / 2 + 13 : 0}
                    y={n.managed ? -4 : 4}
                    fill="#f1f5f9"
                    fontSize={n.managed ? 12 : 11}
                    fontWeight={n.managed ? 700 : 500}
                    textAnchor={n.managed ? "start" : "middle"}
                    style={{ pointerEvents: "none" }}
                  >
                    {truncateText(n.hostname, n.managed ? 17 : 16)}
                  </text>
                  {n.managed && (
                    <text
                      x={-n.w / 2 + 13}
                      y={14}
                      fill="#94a3b8"
                      fontSize={9.5}
                      textAnchor="start"
                      style={{ pointerEvents: "none" }}
                    >
                      {truncateText(subLine || (n.role ?? "device"), 22)}
                    </text>
                  )}
                </g>
              );
            })}
          </g>
        </svg>

        <div className="topo-controls">
          <button
            type="button"
            className="topo-ctl"
            aria-label="Zoom in"
            onClick={() => zoomBy(1.2)}
          >
            +
          </button>
          <button
            type="button"
            className="topo-ctl"
            aria-label="Zoom out"
            onClick={() => zoomBy(0.83)}
          >
            −
          </button>
          <button
            type="button"
            className="topo-ctl"
            aria-label="Fit graph to screen"
            onClick={() => fitNodes(nodes, boxes)}
          >
            ⤢
          </button>
        </div>

        <div className="topo-legend" aria-hidden="true">
          <span className="legend-item">
            <span className="dot managed" /> managed
          </span>
          <span className="legend-item">
            <span className="dot unmanaged" /> neighbor
          </span>
          {legendRoles.map((role) => (
            <span key={role} className="legend-item">
              <span className="dot" style={{ background: ROLE_COLORS[role] ?? "#2f76ff" }} />{" "}
              {role}
            </span>
          ))}
        </div>
      </div>

      {selectedNode && (
        <section className="card topo-inspector" aria-label="Selected node details">
          <div className="flex" style={{ justifyContent: "space-between", alignItems: "center", gap: 12 }}>
            <div>
              <h3 style={{ margin: 0 }}>{selectedNode.hostname}</h3>
              <p className="small muted" style={{ margin: "4px 0 0" }}>
                {selectedNode.managed ? "Managed device" : "Discovered unmanaged neighbor"}
                {selectedNode.platform ? ` · ${selectedNode.platform}` : ""}
                {selectedNode.role ? ` · ${selectedNode.role}` : ""}
                {selectedNode.site ? ` · Site: ${selectedNode.site}` : ""}
                {selectedNode.management_ip ? ` · ${selectedNode.management_ip}` : ""}
              </p>
            </div>
            <div className="flex" style={{ gap: 8 }}>
              {selectedNode.device_id && (
                <Link className="btn btn-primary btn-compact" href={`/devices/${selectedNode.device_id}`}>
                  Open device
                </Link>
              )}
              <button
                type="button"
                className="btn btn-secondary btn-compact"
                onClick={() => setSelectedId(null)}
              >
                Close
              </button>
            </div>
          </div>

          {selectedLinks.length > 0 && (
            <div className="table-wrap mt-3">
              <table className="table">
                <thead>
                  <tr>
                    <th>Connected Peer</th>
                    <th>Local Port</th>
                    <th>Remote Port</th>
                    <th>Protocol</th>
                  </tr>
                </thead>
                <tbody>
                  {selectedLinks.map((lnk, i) => (
                    <tr key={`${lnk.peerId}-${i}`}>
                      <td>
                        <button
                          type="button"
                          className="btn btn-secondary btn-compact"
                          onClick={() => setSelectedId(lnk.peerId)}
                        >
                          {lnk.peer?.hostname ?? lnk.peerId}
                        </button>
                      </td>
                      <td className="mono small">{lnk.localPort ?? "—"}</td>
                      <td className="mono small">{lnk.remotePort ?? "—"}</td>
                      <td className="small">{lnk.protocol}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
