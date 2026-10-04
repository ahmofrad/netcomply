/** Loading placeholder row(s) sized like the content they stand in for. */
export default function LoadingSkeleton({ variant = "list" }: { variant?: "list" | "form" | "graph" }) {
  if (variant === "graph") {
    return (
      <div className="loading-state" aria-busy="true">
        <div className="skeleton skl-graph" />
      </div>
    );
  }
  if (variant === "form") {
    return (
      <div className="loading-state" aria-busy="true">
        <div className="skeleton skl-row" />
        <div className="skeleton skl-row-sm skl-w-60" />
      </div>
    );
  }
  return (
    <div className="loading-state" aria-busy="true">
      <div className="skeleton skl-row" />
      <div className="skeleton skl-row-sm skl-w-65" />
    </div>
  );
}
