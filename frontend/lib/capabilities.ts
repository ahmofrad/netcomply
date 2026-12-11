import type { CapabilityRecord, CapabilityRisk, CapabilityUpdatePayload } from "./api";

export const CAPABILITY_RISKS: readonly CapabilityRisk[] = ["LOW", "MEDIUM", "HIGH", "CRITICAL"];

export interface CapabilityFilters {
  /** Case-insensitive substring match on name, description, and permission. */
  query: string;
  risk: CapabilityRisk | "all";
  access: "read" | "write" | "all";
}

export const NO_CAPABILITY_FILTERS: CapabilityFilters = { query: "", risk: "all", access: "all" };

function matchesQuery(capability: CapabilityRecord, needle: string) {
  if (!needle) return true;
  return [capability.name, capability.description, capability.permission]
    .some((field) => field.toLowerCase().includes(needle));
}

export function filterCapabilities(
  capabilities: readonly CapabilityRecord[],
  filters: CapabilityFilters
): CapabilityRecord[] {
  const needle = filters.query.trim().toLowerCase();
  return capabilities.filter(
    (capability) =>
      matchesQuery(capability, needle)
      && (filters.risk === "all" || capability.risk === filters.risk)
      && (filters.access === "all" || capability.access === filters.access)
  );
}

function sameText(left: string, right: string) {
  return left.trim() === right.trim();
}

/** Whether an editable field differs from the code default. */
export function isCapabilityCustomized(capability: CapabilityRecord): boolean {
  return !sameText(capability.description, capability.default.description)
    || capability.risk !== capability.default.risk;
}

/** Fields that differ between the draft and the saved record; empty when there is nothing to save. */
export function capabilityChanges(
  saved: CapabilityRecord,
  draft: { description: string; risk: CapabilityRisk }
): CapabilityUpdatePayload {
  const changes: CapabilityUpdatePayload = {};
  if (!sameText(draft.description, saved.description)) changes.description = draft.description;
  if (draft.risk !== saved.risk) changes.risk = draft.risk;
  return changes;
}

/** Send only the default values so a restore never resends an unchanged field. */
export function capabilityRestorePayload(capability: CapabilityRecord): CapabilityUpdatePayload {
  const changes: CapabilityUpdatePayload = {};
  if (!sameText(capability.description, capability.default.description)) {
    changes.description = capability.default.description;
  }
  if (capability.risk !== capability.default.risk) changes.risk = capability.default.risk;
  return changes;
}

/** Read-only admins see the registered policy; only capability.manage may change it. */
export function canManageCapabilities(permissions: readonly string[]) {
  return permissions.includes("capability.manage");
}

/** Status badge class per risk level; the badge text always names the level (never color alone). */
export function riskBadge(risk: CapabilityRisk): string {
  switch (risk) {
    case "LOW":
      return "status green";
    case "MEDIUM":
      return "status blue";
    case "HIGH":
      return "status amber";
    default:
      return "status red";
  }
}
