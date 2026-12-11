/** Shared status → badge class + plain-language label mapping.
 * Color is never the only signal: every badge also carries its text label
 * (AGENTS.md §21). Labels use everyday words; the raw code stays available
 * via `title` attributes for audit cross-reference. */

const BADGE: Record<string, string> = {
  SUCCESS: "status green",
  VERIFIED: "status green",
  REACHABLE: "status green",
  APPROVED_BY_POLICY: "status green",
  NO_CHANGE: "status grey",
  PARTIAL: "status amber",
  AWAITING_APPROVAL: "status amber",
  STALE: "status amber",
  FAILED: "status red",
  BLOCKED: "status red",
  VERIFICATION_FAILED: "status red",
  UNSUPPORTED: "status red",
  REJECTED: "status red",
  UNREACHABLE: "status red",
  AUTH_FAILED: "status red",
  EXECUTING: "status blue",
  PRECHECK: "status blue",
  VERIFYING: "status blue",
  READY: "status blue",
  APPROVED: "status blue",
  PLANNED: "status blue",
  INTERPRETING: "status blue",
  RESOLVING_TARGETS: "status blue",
  PLANNING: "status blue",
  CREATED: "status blue",
  CANCELLED: "status grey",
  EXPIRED: "status grey",
  SKIPPED: "status grey",
  UNKNOWN: "status grey",
};

const LABEL: Record<string, string> = {
  SUCCESS: "Succeeded",
  VERIFIED: "Verified",
  REACHABLE: "Reachable",
  APPROVED_BY_POLICY: "Auto-approved by policy",
  NO_CHANGE: "No change needed",
  PARTIAL: "Partly succeeded",
  AWAITING_APPROVAL: "Waiting for approval",
  STALE: "Out of date",
  FAILED: "Failed",
  BLOCKED: "Blocked by safety checks",
  VERIFICATION_FAILED: "Check after change failed",
  UNSUPPORTED: "Not supported",
  REJECTED: "Rejected",
  UNREACHABLE: "Not reachable",
  AUTH_FAILED: "Sign-in failed",
  EXECUTING: "Running",
  PRECHECK: "Checking the device first",
  VERIFYING: "Verifying the result",
  READY: "Ready",
  APPROVED: "Approved",
  PLANNED: "Planned",
  INTERPRETING: "Understanding your request",
  RESOLVING_TARGETS: "Finding the devices",
  PLANNING: "Making the plan",
  CREATED: "Queued",
  CANCELLED: "Cancelled",
  EXPIRED: "Expired",
  SKIPPED: "Skipped",
  UNKNOWN: "Unknown",
};

const HELP: Record<string, string> = {
  AWAITING_APPROVAL: "No change runs until a person approves this plan.",
  EXECUTING: "Netcomply is applying the approved plan on the devices.",
  PRECHECK: "Netcomply re-checks the current device state before it changes anything.",
  VERIFYING: "Netcomply reads the devices again to confirm the change worked.",
  PARTIAL: "Some devices succeeded and some did not. Open the task to see each device.",
  FAILED: "The task did not finish. Open the task to see the reason.",
  BLOCKED: "Safety checks stopped this item. It will not run.",
  STALE: "The device state changed since the plan was made. Make a new plan.",
  REACHABLE: "The last connection test reached this device.",
  UNREACHABLE: "The last connection test could not reach this device.",
  AUTH_FAILED: "Netcomply could not sign in to this device. Check the credential profile.",
  UNKNOWN: "Netcomply has not tested this device yet.",
  NO_CHANGE: "The devices already match the requested state. Nothing was changed.",
  AUTO_APPROVED: "A policy approved this low-risk plan. The approval is in the audit log.",
  APPROVED_BY_POLICY: "A policy approved this low-risk plan. The approval is in the audit log.",
};

export function statusBadge(status: string): string {
  return BADGE[status] ?? "status grey";
}

/** Plain-language label for a status code. Unknown codes keep their raw text. */
export function statusLabel(status: string): string {
  return LABEL[status] ?? status;
}

/** One-line explanation for a status code, or "" when none is defined. */
export function statusHelp(status: string): string {
  return HELP[status] ?? "";
}

/** Task statuses where work is still in flight (for badges and lists). */
export const RUNNING_STATUSES = [
  "CREATED",
  "INTERPRETING",
  "RESOLVING_TARGETS",
  "PLANNING",
  "READY",
  "PRECHECK",
  "EXECUTING",
  "VERIFYING",
];
