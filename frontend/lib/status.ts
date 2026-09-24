/** Shared status → badge class mapping. Color is never the only signal:
 * every badge also carries its text label (AGENTS.md §21). */
export function statusBadge(status: string): string {
  const map: Record<string, string> = {
    SUCCESS: "status green",
    VERIFIED: "status green",
    NO_CHANGE: "status grey",
    PARTIAL: "status amber",
    AWAITING_APPROVAL: "status amber",
    STALE: "status amber",
    FAILED: "status red",
    BLOCKED: "status red",
    VERIFICATION_FAILED: "status red",
    UNSUPPORTED: "status red",
    REJECTED: "status red",
    EXECUTING: "status blue",
    PRECHECK: "status blue",
    VERIFYING: "status blue",
    READY: "status blue",
    APPROVED: "status blue",
    PLANNED: "status blue",
    INTERPRETING: "status blue",
    RESOLVING_TARGETS: "status blue",
    PLANNING: "status blue",
    CANCELLED: "status grey",
    EXPIRED: "status grey",
    SKIPPED: "status grey",
    UNKNOWN: "status grey",
  };
  return map[status] ?? "status grey";
}
