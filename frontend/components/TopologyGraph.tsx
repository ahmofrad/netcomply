"use client";

/**
 * Interactive force-directed topology (PRD §33 "Future — Network graph").
 *
 * - Draggable nodes (pointer events; drag reheats the simulation).
 * - Pan (drag background) and zoom (wheel / buttons / double-click reset).
 * - Hover highlights a node's links and dims the rest.
 * - Click (without drag) opens the managed device's page; keyboard users get
 *   focus + Enter on the same affordance.
 * - The simulation cools down (alpha decay) and stops; it never burns RAF
 *   frames when settled, unlike the previous fixed 240-frame loop.
 * - prefers-reduced-motion: layout is computed synchronously, no animation.
 */

import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import type { TopologyGraph } from "@/lib/api";

interface SimNode {
  x: number;
  y: number;
  vx: number;
  vy: number;
  id: string;
  hostname: string;
  managed: boolean;
  type: string;
  role: string | null;
  site: string | null;
  device_id: string | null;
  fx: number | null; // pinned x while dragging
  fy: number | null;
}

interface SimEdge {
  i: number;
  j: number;
  source_port: string | null;
  target_port: string | null;
}

const WIDTH = 900;
const HEIGHT = 560;
const REPULSION = 4200;
const SPRING_LENGTH = 150;
const SPRING_STRENGTH = 0.045;
const CENTER_GRAVITY = 0.03;
const DAMPING = 0.82;
const ALPHA_DECAY = 0.985;
const ALPHA_FLOOR = 0.01;
const MIN_ZOOM = 0.45;
const MAX_ZOOM = 3.5;
const SITE_SEPARATION = 260; // repulsion boost between different sites

// Role → node color (v0.10 predefined vocabulary). Access is the default,
// unmanaged peers stay gray. Contrast-checked against the dark canvas.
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
const UNMANAGED_COLOR = "#5b6b80";

export default function TopologyGraphView({ graph }: { graph: TopologyGraph }) {
  const router = useRouter();
  const svgRef = useRef<SVGSVGElement | null>(null);
  const nodesRef = useRef<SimNode[]>([]);
  const edgesRef = useRef<SimEdge[]>([]);
  const alphaRef = useRef(0);
  const rafRef = useRef<number | undefined>(undefined);
  const viewRef = useRef({ x: 0, y: 0, k: 1 });
  const dragRef = useRef<{
    mode: "node" | "pan";
    node: SimNode | null;
    startClient: { x: number; y: number };
    startView: { x: number; y: number };
    moved: number;
  } | null>(null);
  const [, force] = useReducer((x: number) => x + 1, 0);
  const [hoverId, setHoverId] = useState<string | null>(null);
  const [, setViewTick] = useReducer((x: number) => x + 1, 0);
  const reducedMotion = useRef(false);

  // ---------------------------------------------------------------- layout
  useEffect(() => {
    const initial: SimNode[] = graph.nodes.map((n, i) => {
      const angle = (2 * Math.PI * i) / Math.max(1, graph.nodes.length);
      return {
        x: WIDTH / 2 + Math.cos(angle) * 210,
        y: HEIGHT / 2 + Math.sin(angle) * 185,
        vx: 0,
        vy: 0,
        id: n.id,
        hostname: n.hostname,
        managed: n.managed,
        type: n.type,
        role: n.role,
        site: n.site,
        device_id: n.device_id,
        fx: null,
        fy: null,
      };
    });
    // Seed nodes of the same site near each other so the force layout
    // converges into visible site clusters without a hard bin-packing.
    const siteSeed = new Map<string, { x: number; y: number }>();
    const sites = [...new Set(initial.map((n) => n.site).filter((s): s is string => !!s))];
    sites.forEach((s, i) => {
      const angle = (2 * Math.PI * i) / Math.max(1, sites.length) - Math.PI / 2;
      siteSeed.set(s, {
        x: WIDTH / 2 + Math.cos(angle) * 240,
        y: HEIGHT / 2 + Math.sin(angle) * 200,
      });
    });
    for (const n of initial) {
      const seed = n.site ? siteSeed.get(n.site) : undefined;
      if (seed) {
        n.x = seed.x + (Math.random() - 0.5) * 90;
        n.y = seed.y + (Math.random() - 0.5) * 90;
      }
    }
    const index = new Map(initial.map((n, i) => [n.id, i]));
    const edges: SimEdge[] = graph.edges
      .filter((e) => index.has(e.source) && index.has(e.target))
      .map((e) => ({
        i: index.get(e.source) as number,
        j: index.get(e.target) as number,
        source_port: e.source_port,
        target_port: e.target_port,
      }));
    nodesRef.current = initial;
    edgesRef.current = edges;
    viewRef.current = { x: 0, y: 0, k: 1 };
    setHoverId(null);

    reducedMotion.current = window.matchMedia(
      "(prefers-reduced-motion: reduce)"
    ).matches;

    if (reducedMotion.current) {
      // Settle instantly: no animation, final layout only.
      for (let s = 0; s < 320; s++) stepSimulation(alphaRef.current);
      alphaRef.current = 0;
      force();
      return;
    }

    alphaRef.current = 1;
    force();
    const loop = () => {
      if (alphaRef.current > ALPHA_FLOOR) {
        stepSimulation(alphaRef.current);
        alphaRef.current *= ALPHA_DECAY;
        force();
        rafRef.current = requestAnimationFrame(loop);
      } else {
        rafRef.current = undefined;
      }
    };
    rafRef.current = requestAnimationFrame(loop);
    return () => {
      if (rafRef.current) cancelAnimationFrame(rafRef.current);
      rafRef.current = undefined;
    };
  }, [graph]);

  function reheat(level: number) {
    if (reducedMotion.current) return;
    alphaRef.current = Math.max(alphaRef.current, level);
    if (rafRef.current === undefined) {
      rafRef.current = requestAnimationFrame(loopFn);
    }
  }

  const loopFn = useCallback(() => {
    if (alphaRef.current > ALPHA_FLOOR) {
      stepSimulation(alphaRef.current);
      alphaRef.current *= ALPHA_DECAY;
      force();
      rafRef.current = requestAnimationFrame(loopFn);
    } else {
      rafRef.current = undefined;
    }
  }, []);

  function stepSimulation(alpha: number) {
    const nodes = nodesRef.current;
    const edges = edgesRef.current;
    if (nodes.length === 0) return;

    // Pairwise repulsion (O(n²) is fine for network-scale node counts).
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const a = nodes[i];
        const b = nodes[j];
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const dist = Math.max(24, Math.hypot(dx, dy));
        const force = (REPULSION / (dist * dist)) * alpha;
        const fx = (dx / dist) * force;
        const fy = (dy / dist) * force;
        a.vx -= fx;
        a.vy -= fy;
        b.vx += fx;
        b.vy += fy;
      }
    }
    // Site clustering: nodes of different sites repel harder so sites
    // separate into visually distinct clusters (v0.10 site objects).
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const a = nodes[i];
        const b = nodes[j];
        if (a.site && b.site && a.site !== b.site) {
          const dx = b.x - a.x;
          const dy = b.y - a.y;
          const dist = Math.max(24, Math.hypot(dx, dy));
          const force = ((REPULSION * 2.2) / (dist * dist)) * alpha * (SITE_SEPARATION / 260);
          const fx = (dx / dist) * force;
          const fy = (dy / dist) * force;
          a.vx -= fx;
          a.vy -= fy;
          b.vx += fx;
          b.vy += fy;
        }
      }
    }
    // Springs along links.
    for (const e of edges) {
      const a = nodes[e.i];
      const b = nodes[e.j];
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dist = Math.max(10, Math.hypot(dx, dy));
      const stretch = (dist - SPRING_LENGTH) * SPRING_STRENGTH;
      const fx = (dx / dist) * stretch;
      const fy = (dy / dist) * stretch;
      a.vx += fx;
      a.vy += fy;
      b.vx -= fx;
      b.vy -= fy;
    }
    // Gravity, pinned nodes, damping, integration.
    for (const n of nodes) {
      if (n.fx !== null && n.fy !== null) {
        n.x = n.fx;
        n.y = n.fy;
        n.vx = 0;
        n.vy = 0;
        continue;
      }
      n.vx += (WIDTH / 2 - n.x) * CENTER_GRAVITY * alpha;
      n.vy += (HEIGHT / 2 - n.y) * CENTER_GRAVITY * alpha;
      n.vx *= DAMPING;
      n.vy *= DAMPING;
      n.x = Math.min(WIDTH - 50, Math.max(50, n.x + n.vx));
      n.y = Math.min(HEIGHT - 40, Math.max(40, n.y + n.vy));
    }
  }

  // ------------------------------------------------------------ coordinate
  const toViewBox = useCallback((clientX: number, clientY: number) => {
    const svg = svgRef.current;
    if (!svg) return { x: 0, y: 0 };
    const ctm = svg.getScreenCTM();
    if (!ctm) return { x: 0, y: 0 };
    const pt = new DOMPoint(clientX, clientY).matrixTransform(ctm.inverse());
    return { x: pt.x, y: pt.y };
  }, []);

  const toGraph = useCallback(
    (clientX: number, clientY: number) => {
      const v = toViewBox(clientX, clientY);
      const { x, y, k } = viewRef.current;
      return { x: (v.x - x) / k, y: (v.y - y) / k };
    },
    [toViewBox]
  );

  // ------------------------------------------------------------- pointer UX
  const onNodePointerDown = (e: React.PointerEvent, node: SimNode) => {
    e.stopPropagation();
    (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
    dragRef.current = {
      mode: "node",
      node,
      startClient: { x: e.clientX, y: e.clientY },
      startView: { ...viewRef.current },
      moved: 0,
    };
  };

  const onBackgroundPointerDown = (e: React.PointerEvent) => {
    (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
    dragRef.current = {
      mode: "pan",
      node: null,
      startClient: { x: e.clientX, y: e.clientY },
      startView: { ...viewRef.current },
      moved: 0,
    };
  };

  const onPointerMove = (e: React.PointerEvent) => {
    const drag = dragRef.current;
    if (!drag) return;
    const dx = e.clientX - drag.startClient.x;
    const dy = e.clientY - drag.startClient.y;
    drag.moved = Math.max(drag.moved, Math.hypot(dx, dy));
    if (drag.mode === "node" && drag.node) {
      const gp = toGraph(e.clientX, e.clientY);
      drag.node.fx = Math.min(WIDTH - 40, Math.max(40, gp.x));
      drag.node.fy = Math.min(HEIGHT - 30, Math.max(30, gp.y));
      reheat(0.4);
      force();
    } else {
      const v0 = toViewBox(drag.startClient.x, drag.startClient.y);
      const v1 = toViewBox(e.clientX, e.clientY);
      viewRef.current.x = drag.startView.x + (v1.x - v0.x);
      viewRef.current.y = drag.startView.y + (v1.y - v0.y);
      setViewTick();
    }
  };

  const onPointerUp = () => {
    const drag = dragRef.current;
    dragRef.current = null;
    if (!drag) return;
    if (drag.mode === "node" && drag.node) {
      const wasClick = drag.moved < 5;
      drag.node.fx = null;
      drag.node.fy = null;
      reheat(0.22);
      if (wasClick && drag.node.device_id) {
        router.push(`/devices/${drag.node.device_id}`);
      }
    }
  };

  // Wheel zoom, cursor-anchored. React's onWheel is passive; attach natively.
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const v = viewRef.current;
      const pt = toViewBox(e.clientX, e.clientY);
      const factor = Math.exp(-e.deltaY * 0.0016);
      const k = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, v.k * factor));
      v.x = pt.x - ((pt.x - v.x) * k) / v.k;
      v.y = pt.y - ((pt.y - v.y) * k) / v.k;
      v.k = k;
      setViewTick();
    };
    svg.addEventListener("wheel", onWheel, { passive: false });
    return () => svg.removeEventListener("wheel", onWheel);
  }, [toViewBox]);

  const zoomBy = (factor: number) => {
    const v = viewRef.current;
    const cx = WIDTH / 2;
    const cy = HEIGHT / 2;
    const k = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, v.k * factor));
    v.x = cx - ((cx - v.x) * k) / v.k;
    v.y = cy - ((cy - v.y) * k) / v.k;
    v.k = k;
    setViewTick();
  };

  const resetView = () => {
    viewRef.current = { x: 0, y: 0, k: 1 };
    setViewTick();
  };

  // ------------------------------------------------------------ render data
  const nodes = nodesRef.current;
  const edges = edgesRef.current;
  const view = viewRef.current;

  const neighborIds = new Set<string>();
  if (hoverId) {
    for (const e of edges) {
      const a = nodes[e.i];
      const b = nodes[e.j];
      if (a?.id === hoverId) neighborIds.add(b?.id ?? "");
      if (b?.id === hoverId) neighborIds.add(a?.id ?? "");
    }
  }
  const dimming = hoverId !== null;
  const legendRoles = [
    ...new Set(nodes.map((n) => n.role).filter((r): r is string => !!r && !!ROLE_COLORS[r])),
  ];

  const onNodeKeyDown = (e: React.KeyboardEvent, node: SimNode) => {
    if ((e.key === "Enter" || e.key === " ") && node.device_id) {
      e.preventDefault();
      router.push(`/devices/${node.device_id}`);
    }
  };

  if (nodes.length === 0) {
    return (
      <div className="empty">
        <h3>No topology data yet</h3>
        <p>Run a network sweep to discover devices and links.</p>
      </div>
    );
  }

  return (
    <div className="topo-wrap">
      <svg
        ref={svgRef}
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="topo-canvas topo-interactive"
        role="group"
        aria-label="Network topology graph. Drag nodes to rearrange, drag the background to pan, scroll to zoom."
        onPointerDown={onBackgroundPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerLeave={onPointerUp}
        onDoubleClick={resetView}
      >
        <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
          {edges.map((e, i) => {
            const a = nodes[e.i];
            const b = nodes[e.j];
            if (!a || !b) return null;
            const connected =
              hoverId !== null && (a.id === hoverId || b.id === hoverId);
            const opacity = dimming ? (connected ? 1 : 0.18) : 0.85;
            return (
              <g key={i} style={{ opacity, transition: "opacity var(--t-med) var(--ease)" }}>
                <line
                  x1={a.x}
                  y1={a.y}
                  x2={b.x}
                  y2={b.y}
                  stroke={connected ? "#5b9bff" : "#3a5a7c"}
                  strokeWidth={connected ? 2.5 : 1.5}
                />
                {(e.source_port || e.target_port) && connected && (
                  <text
                    x={(a.x + b.x) / 2}
                    y={(a.y + b.y) / 2 - 6}
                    fill="#8fa5bb"
                    fontSize={9}
                    textAnchor="middle"
                    style={{ paintOrder: "stroke", stroke: "#0d1b2a", strokeWidth: 3 }}
                  >
                    {[e.source_port, e.target_port].filter(Boolean).join(" ↔ ")}
                  </text>
                )}
              </g>
            );
          })}
          {nodes.map((n) => {
            const hovered = hoverId === n.id;
            const neighbor = neighborIds.has(n.id);
            const opacity = dimming && !hovered && !neighbor ? 0.25 : 1;
            const r = n.managed ? 18 : 10;
            return (
              <g
                key={n.id}
                transform={`translate(${n.x} ${n.y})`}
                style={{ opacity, transition: "opacity var(--t-med) var(--ease)" }}
                onPointerDown={(e) => onNodePointerDown(e, n)}
                onPointerEnter={() => setHoverId(n.id)}
                onPointerLeave={() => setHoverId((h) => (h === n.id ? null : h))}
                onKeyDown={(e) => onNodeKeyDown(e, n)}
                tabIndex={n.device_id ? 0 : -1}
                role={n.device_id ? "link" : "img"}
                aria-label={
                  n.device_id
                    ? `${n.hostname} — open device page`
                    : `${n.hostname} (unmanaged)`
                }
                className="topo-node"
              >
                <circle
                  r={hovered ? r + 3 : r}
                  fill={
                    n.managed
                      ? ROLE_COLORS[n.role ?? ""] ?? "#2f76ff"
                      : UNMANAGED_COLOR
                  }
                  stroke={hovered ? "#ffffff" : "transparent"}
                  strokeWidth={2}
                  style={{
                    transition: "r var(--t-fast) var(--ease), fill var(--t-fast) var(--ease)",
                    cursor: dragRef.current?.mode === "pan" ? "grabbing" : "grab",
                  }}
                />
                <text
                  y={n.managed ? 32 : 24}
                  fill={hovered ? "#ffffff" : "#dfe9f5"}
                  fontSize={11}
                  fontWeight={n.managed ? 700 : 400}
                  textAnchor="middle"
                  style={{ transition: "fill var(--t-fast) var(--ease)", pointerEvents: "none" }}
                >
                  {n.hostname}
                </text>
                {(n.site || n.role) && (
                  <text
                    y={n.managed ? 46 : 38}
                    fill={hovered ? "#bcd3ff" : "#8fa5bb"}
                    fontSize={9}
                    textAnchor="middle"
                    style={{ pointerEvents: "none" }}
                  >
                    {[n.site, n.role].filter(Boolean).join(" · ")}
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
          onClick={() => zoomBy(1.25)}
        >
          +
        </button>
        <button
          type="button"
          className="topo-ctl"
          aria-label="Zoom out"
          onClick={() => zoomBy(0.8)}
        >
          −
        </button>
        <button
          type="button"
          className="topo-ctl"
          aria-label="Reset view"
          onClick={resetView}
        >
          ⤢
        </button>
      </div>

      <div className="topo-legend" aria-hidden="true">
        <span className="legend-item">
          <span className="dot managed" /> managed
        </span>
        <span className="legend-item">
          <span className="dot unmanaged" /> unmanaged
        </span>
        {legendRoles.map((role) => (
          <span key={role} className="legend-item">
            <span className="dot" style={{ background: ROLE_COLORS[role] ?? "#2f76ff" }} /> {role}
          </span>
        ))}
      </div>
    </div>
  );
}
