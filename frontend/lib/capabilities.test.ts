import { describe, expect, it } from "vitest";
import type { CapabilityRecord } from "./api";
import {
  canManageCapabilities,
  capabilityChanges,
  capabilityRestorePayload,
  filterCapabilities,
  isCapabilityCustomized,
  NO_CAPABILITY_FILTERS,
  riskBadge,
} from "./capabilities";

function capability(overrides: Partial<CapabilityRecord> = {}): CapabilityRecord {
  return {
    name: "interface.shutdown",
    version: "1.0.0",
    description: "Shut down one or more interfaces.",
    operation_type: "CHANGE",
    access: "write",
    risk: "HIGH",
    permission: "device.update",
    approval_required: true,
    supported_platforms: ["cisco_ios", "cisco_iosxe"],
    customized: false,
    default: { description: "Shut down one or more interfaces.", risk: "HIGH", approval_required: true },
    updated_at: null,
    ...overrides,
  };
}

describe("filterCapabilities", () => {
  const items = [
    capability(),
    capability({ name: "interface.list", description: "List interfaces.", access: "read", risk: "LOW", permission: "device.read" }),
    capability({ name: "cli.show", description: "Run an allow-listed show command.", access: "read", risk: "MEDIUM" }),
  ];

  it("returns everything when no filter is set", () => {
    expect(filterCapabilities(items, NO_CAPABILITY_FILTERS)).toHaveLength(3);
  });

  it("matches name, description, and permission case-insensitively", () => {
    expect(filterCapabilities(items, { ...NO_CAPABILITY_FILTERS, query: "SHUTDOWN" }).map((c) => c.name)).toEqual(["interface.shutdown"]);
    expect(filterCapabilities(items, { ...NO_CAPABILITY_FILTERS, query: "allow-listed" }).map((c) => c.name)).toEqual(["cli.show"]);
    expect(filterCapabilities(items, { ...NO_CAPABILITY_FILTERS, query: "device.read" }).map((c) => c.name)).toEqual(["interface.list"]);
  });

  it("filters by risk and access, and combines them with the query", () => {
    expect(filterCapabilities(items, { ...NO_CAPABILITY_FILTERS, risk: "LOW" }).map((c) => c.name)).toEqual(["interface.list"]);
    expect(filterCapabilities(items, { ...NO_CAPABILITY_FILTERS, access: "write" }).map((c) => c.name)).toEqual(["interface.shutdown"]);
    expect(filterCapabilities(items, { ...NO_CAPABILITY_FILTERS, access: "read", risk: "MEDIUM" }).map((c) => c.name)).toEqual(["cli.show"]);
    expect(filterCapabilities(items, { ...NO_CAPABILITY_FILTERS, query: "shutdown", access: "read" })).toEqual([]);
  });
});

describe("capability customization", () => {
  it("detects a field that differs from the code default, ignoring surrounding whitespace", () => {
    expect(isCapabilityCustomized(capability())).toBe(false);
    expect(isCapabilityCustomized(capability({ description: "  Shut down one or more interfaces. " }))).toBe(false);
    expect(isCapabilityCustomized(capability({ risk: "CRITICAL" }))).toBe(true);
    expect(isCapabilityCustomized(capability({ description: "Edited." }))).toBe(true);
  });

  it("reports only changed fields, ignoring whitespace-only changes", () => {
    const saved = capability();
    expect(capabilityChanges(saved, { description: saved.description, risk: saved.risk })).toEqual({});
    expect(capabilityChanges(saved, { description: "  Edited.  ", risk: "LOW" })).toEqual({
      description: "  Edited.  ",
      risk: "LOW",
    });
  });

  it("builds a restore payload from the code default for customized fields only", () => {
    expect(capabilityRestorePayload(capability())).toEqual({});
    expect(
      capabilityRestorePayload(capability({ description: "Edited.", risk: "CRITICAL" }))
    ).toEqual({ description: "Shut down one or more interfaces.", risk: "HIGH" });
    expect(capabilityRestorePayload(capability({ risk: "LOW" }))).toEqual({ risk: "HIGH" });
  });
});

describe("capability permissions and risk badges", () => {
  it("requires capability.manage to edit; task.read alone is read-only", () => {
    expect(canManageCapabilities(["task.read"])).toBe(false);
    expect(canManageCapabilities(["task.read", "capability.manage"])).toBe(true);
    expect(canManageCapabilities([])).toBe(false);
  });

  it("names the risk level in the badge and never relies on color alone", () => {
    expect(riskBadge("LOW")).toBe("status green");
    expect(riskBadge("MEDIUM")).toBe("status blue");
    expect(riskBadge("HIGH")).toBe("status amber");
    expect(riskBadge("CRITICAL")).toBe("status red");
  });
});
