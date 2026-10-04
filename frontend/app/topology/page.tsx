"use client";

import { useEffect, useState } from "react";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import PageHeader from "@/components/PageHeader";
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
      <PageHeader
        title="Topology"
        subtitle="Network graph from CDP/LLDP neighbors. Blue nodes are managed devices; gray are unmanaged hosts."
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
            <div className="warnbox">
              {graph.devices_failed} of {graph.devices_total} devices could not be reached;
              the graph may be incomplete.
            </div>
          )}
          <TopologyGraphView graph={graph} />
          <p className="small muted mt-4">
            {graph.nodes.length} nodes · {graph.edges.length} links · last sweep{" "}
            {new Date(graph.built_at * 1000).toLocaleTimeString()}
          </p>
        </>
      )}
    </>
  );
}
