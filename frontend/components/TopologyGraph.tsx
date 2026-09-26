"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import type { TopologyGraph } from "@/lib/api";

interface Node {
  x: number;
  y: number;
  vx: number;
  vy: number;
  id: string;
  hostname: string;
  managed: boolean;
  type: string;
  role: string | null;
  device_id: string | null;
}

const WIDTH = 900;
const HEIGHT = 560;
const REPULSION = 1800;
const SPRING_LENGTH = 130;
const SPRING_STRENGTH = 0.02;
const CENTER_GRAVITY = 0.008;

export default function TopologyGraphView({ graph }: { graph: TopologyGraph }) {
  const [nodes, setNodes] = useState<Node[]>([]);
  const [hover, setHover] = useState<Node | null>(null);
  const frameRef = useRef<number | undefined>(undefined);

  useEffect(() => {
    if (graph.nodes.length === 0) return;

    const initial: Node[] = graph.nodes.map((n, i) => {
      const angle = (2 * Math.PI * i) / graph.nodes.length;
      return {
        x: WIDTH / 2 + Math.cos(angle) * 200,
        y: HEIGHT / 2 + Math.sin(angle) * 180,
        vx: 0,
        vy: 0,
        id: n.id,
        hostname: n.hostname,
        managed: n.managed,
        type: n.type,
        role: n.role,
        device_id: n.device_id,
      };
    });
    setNodes([...initial]);

    const edgeIndex = new Map(initial.map((n, i) => [n.id, i]));
    const edges = graph.edges.filter(
      (e) => edgeIndex.has(e.source) && edgeIndex.has(e.target)
    );

    let frame = 0;
    const maxFrames = 240;

    function tick() {
      frame++;
      const next = [...initial];
      // Repulsion between all node pairs.
      for (let i = 0; i < next.length; i++) {
        for (let j = i + 1; j < next.length; j++) {
          const dx = next[j].x - next[i].x;
          const dy = next[j].y - next[i].y;
          const dist = Math.max(10, Math.hypot(dx, dy));
          const force = REPULSION / (dist * dist);
          const fx = (dx / dist) * force;
          const fy = (dy / dist) * force;
          next[i].vx -= fx;
          next[i].vy -= fy;
          next[j].vx += fx;
          next[j].vy += fy;
        }
      }
      // Spring forces along edges.
      for (const e of edges) {
        const i = edgeIndex.get(e.source) as number;
        const j = edgeIndex.get(e.target) as number;
        const dx = next[j].x - next[i].x;
        const dy = next[j].y - next[i].y;
        const dist = Math.max(10, Math.hypot(dx, dy));
        const stretch = (dist - SPRING_LENGTH) * SPRING_STRENGTH;
        const fx = (dx / dist) * stretch;
        const fy = (dy / dist) * stretch;
        next[i].vx += fx;
        next[i].vy += fy;
        next[j].vx -= fx;
        next[j].vy -= fy;
      }
      // Center gravity + damping + integrate.
      for (const n of next) {
        n.vx += (WIDTH / 2 - n.x) * CENTER_GRAVITY;
        n.vy += (HEIGHT / 2 - n.y) * CENTER_GRAVITY;
        n.vx *= 0.6;
        n.vy *= 0.6;
        n.x = Math.min(WIDTH - 60, Math.max(60, n.x + n.vx));
        n.y = Math.min(HEIGHT - 40, Math.max(40, n.y + n.vy));
      }
      Object.assign(initial, next.map((n) => ({ ...n })));
      setNodes(next.map((n) => ({ ...n })));
      if (frame < maxFrames) {
        frameRef.current = requestAnimationFrame(tick);
      }
    }
    frameRef.current = requestAnimationFrame(tick);
    return () => {
      if (frameRef.current) cancelAnimationFrame(frameRef.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [graph]);

  const nodeIndex = new Map(nodes.map((n, i) => [n.id, i]));

  return (
    <svg
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      style={{ width: "100%", background: "#0d1b2a", borderRadius: 12 }}
      role="img"
      aria-label="Network topology graph"
    >
      {graph.edges.map((e, i) => {
        const a = nodes[nodeIndex.get(e.source) ?? -1];
        const b = nodes[nodeIndex.get(e.target) ?? -1];
        if (!a || !b) return null;
        return (
          <g key={i}>
            <line
              x1={a.x}
              y1={a.y}
              x2={b.x}
              y2={b.y}
              stroke="#3a5a7c"
              strokeWidth={1.5}
            />
            {(e.source_port || e.target_port) && (
              <text
                x={(a.x + b.x) / 2}
                y={(a.y + b.y) / 2 - 4}
                fill="#8fa5bb"
                fontSize={9}
                textAnchor="middle"
              >
                {[e.source_port, e.target_port].filter(Boolean).join(" ↔ ")}
              </text>
            )}
          </g>
        );
      })}
      {nodes.map((n) => (
        <g
          key={n.id}
          onMouseEnter={() => setHover(n)}
          onMouseLeave={() => setHover(null)}
          style={{ cursor: n.device_id ? "pointer" : "default" }}
        >
          <circle
            cx={n.x}
            cy={n.y}
            r={n.managed ? 18 : 10}
            fill={n.managed ? "#2f76ff" : "#5b6b80"}
            stroke={hover?.id === n.id ? "#fff" : "transparent"}
            strokeWidth={2}
          />
          <text
            x={n.x}
            y={n.y + (n.managed ? 32 : 24)}
            fill="#dfe9f5"
            fontSize={11}
            fontWeight={n.managed ? 700 : 400}
            textAnchor="middle"
          >
            {n.hostname}
          </text>
          {n.device_id && (
            <Link href={`/devices/${n.device_id}`} aria-label={`Open ${n.hostname}`}>
              <circle cx={n.x} cy={n.y} r={n.managed ? 18 : 10} fill="transparent" />
            </Link>
          )}
        </g>
      ))}
    </svg>
  );
}
