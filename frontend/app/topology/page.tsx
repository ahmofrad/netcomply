"use client";

import { useEffect, useState } from "react";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import PageHeader from "@/components/PageHeader";
import TopologyGraphView from "@/components/TopologyGraph";
import { api, type TopologyGraph } from "@/lib/api";

const TOPOLOGY_CACHE_KEY = "netcomply_topology_cache_v1";

function readCachedTopology(): TopologyGraph | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = sessionStorage.getItem(TOPOLOGY_CACHE_KEY);
    return raw ? (JSON.parse(raw) as TopologyGraph) : null;
  } catch {
    return null;
  }
}

function writeCachedTopology(graph: TopologyGraph): void {
  if (typeof window === "undefined") return;
  try {
    sessionStorage.setItem(TOPOLOGY_CACHE_KEY, JSON.stringify(graph));
  } catch {
    // Ignore storage errors
  }
}

export default function TopologyPage() {
  const [graph, setGraph] = useState<TopologyGraph | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    const cached = readCachedTopology();
    if (cached) setGraph(cached);

    let active = true;
    api
      .getTopology()
      .then((fresh) => {
        if (!active) return;
        setGraph(fresh);
        writeCachedTopology(fresh);
      })
      .catch((e) => {
        if (!active) return;
        setError(e instanceof Error ? e.message : "Failed to load topology");
      });
    return () => {
      active = false;
    };
  }, []);

  async function refresh() {
    setRefreshing(true);
    setError(null);
    try {
      const fresh = await api.refreshTopology();
      setGraph(fresh);
      writeCachedTopology(fresh);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Refresh failed");
    } finally {
      setRefreshing(false);
    }
  }

  const managedCount = graph ? graph.nodes.filter((n) => n.managed).length : 0;
  const peerCount = graph ? graph.nodes.length - managedCount : 0;

  return (
    <>
      <PageHeader
        title="Topology"
        subtitle="Saved CDP/LLDP network map persisted across visits. Switch between Hierarchy, Site, or Spread layouts, drag cards to organize, or click a node to inspect links."
        actions={
          <button className="btn btn-primary" onClick={refresh} disabled={refreshing}>
            {refreshing ? "Sweeping…" : "Refresh from network"}
          </button>
        }
      />

      {error && <ErrorAlert message={error} />}

      {graph === null && !error && <LoadingSkeleton variant="graph" />}

      {graph !== null && (
        <>
          {graph.devices_failed > 0 && (
            <div className="warnbox mb-4">
              {graph.devices_failed} of {graph.devices_total} devices could not be reached during the last sweep;
              some links may be missing.
            </div>
          )}
          <TopologyGraphView graph={graph} />
          <p className="small muted mt-3">
            Saved snapshot from{" "}
            {graph.built_at ? new Date(graph.built_at * 1000).toLocaleString() : "—"} ·{" "}
            {managedCount} managed device(s) · {peerCount} neighbor(s) · {graph.edges.length} link(s)
          </p>
        </>
      )}
    </>
  );
}
