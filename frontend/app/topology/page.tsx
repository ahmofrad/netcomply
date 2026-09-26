"use client";

import { useEffect, useState } from "react";
import TopologyGraphView from "@/components/TopologyGraph";
import { api, type TopologyGraph } from "@/lib/api";

export default function TopologyPage() {
  const [graph, setGraph] = useState<TopologyGraph | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    api
      .getTopology()
      .then(setGraph)
      .catch((e) => setError(e instanceof Error ? e.message : "Failed to load topology"));
  }, []);

  async function refresh() {
    setRefreshing(true);
    setError(null);
    try {
      setGraph(await api.refreshTopology());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Refresh failed");
    } finally {
      setRefreshing(false);
    }
  }

  return (
    <>
      <div className="topbar">
        <div className="title">
          <h1>Topology</h1>
          <p>
            Network graph from CDP/LLDP neighbors. Blue nodes are managed devices; gray are
            unmanaged hosts.
          </p>
        </div>
        <button className="btn btn-primary" onClick={refresh} disabled={refreshing}>
          {refreshing ? "Sweeping…" : "Refresh from network"}
        </button>
      </div>

      {error && (
        <div className="errorbox" role="alert">
          {error}
        </div>
      )}

      {graph === null && !error && (
        <div className="loading-state" aria-busy="true">
          <div className="skeleton" style={{ height: 300, width: "80%", margin: "0 auto" }} />
        </div>
      )}

      {graph !== null && (
        <>
          {graph.devices_failed > 0 && (
            <div className="warnbox">
              {graph.devices_failed} of {graph.devices_total} devices could not be reached;
              the graph may be incomplete.
            </div>
          )}
          <TopologyGraphView graph={graph} />
          <p className="small muted" style={{ marginTop: 10 }}>
            {graph.nodes.length} nodes · {graph.edges.length} links · last sweep{" "}
            {new Date(graph.built_at * 1000).toLocaleTimeString()}
          </p>
        </>
      )}
    </>
  );
}
