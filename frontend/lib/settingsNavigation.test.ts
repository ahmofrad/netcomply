import { describe, expect, it } from "vitest";
import {
  activeSettingsTab,
  settingsSectionFor,
  visibleSettingsTabs,
  SETTINGS_SECTIONS,
  SETTINGS_TABS,
} from "./settingsNavigation";

describe("Settings navigation", () => {
  it("lists the admin sections in tab order with their permissions", () => {
    expect(SETTINGS_TABS.map((tab) => tab.href)).toEqual([
      "/settings",
      "/settings/users",
      "/settings/credentials",
      "/settings/capabilities",
      "/settings/approvals",
      "/settings/identity",
      "/settings/sites",
      "/settings/mcp",
      "/settings/knowledge",
    ]);
    expect(SETTINGS_TABS.find((tab) => tab.href === "/settings/credentials")?.label).toBe("Credential Profiles");
    expect(SETTINGS_TABS.find((tab) => tab.href === "/settings/users")?.permission).toBe("user.manage");
    expect(SETTINGS_TABS.find((tab) => tab.href === "/settings/credentials")?.permission).toBe("credential.read");
    expect(SETTINGS_TABS.find((tab) => tab.href === "/settings/capabilities")?.permission).toBe("task.read");
    expect(SETTINGS_TABS.find((tab) => tab.href === "/settings/identity")?.permission).toBe("user.manage");
  });

  it("gives every section header copy and a unique route", () => {
    const hrefs = SETTINGS_SECTIONS.map((section) => section.href);
    expect(new Set(hrefs).size).toBe(hrefs.length);
    for (const section of SETTINGS_SECTIONS) {
      expect(section.title.length).toBeGreaterThan(0);
      expect(section.subtitle.length).toBeGreaterThan(0);
    }
  });

  it("exposes General and granted sections only", () => {
    expect(visibleSettingsTabs([]).map((tab) => tab.href)).toEqual(["/settings"]);
    expect(visibleSettingsTabs(["device.read", "mcp.read"]).map((tab) => tab.href)).toEqual([
      "/settings", "/settings/sites", "/settings/mcp",
    ]);
    expect(visibleSettingsTabs(["knowledge.read"]).map((tab) => tab.href)).toEqual([
      "/settings", "/settings/knowledge",
    ]);
    // user.manage opens both Users and Identity; task.read opens Capabilities and Approvals.
    expect(visibleSettingsTabs(["user.manage", "task.read"]).map((tab) => tab.href)).toEqual([
      "/settings", "/settings/users", "/settings/capabilities", "/settings/approvals", "/settings/identity",
    ]);
    expect(visibleSettingsTabs(["credential.read"]).map((tab) => tab.href)).toEqual([
      "/settings", "/settings/credentials",
    ]);
  });

  it("marks the active settings route and preserves nested paths", () => {
    expect(activeSettingsTab("/settings").label).toBe("General");
    expect(activeSettingsTab("/settings/users").label).toBe("Users");
    expect(activeSettingsTab("/settings/credentials").label).toBe("Credential Profiles");
    expect(activeSettingsTab("/settings/capabilities").label).toBe("Capabilities");
    expect(activeSettingsTab("/settings/approvals").label).toBe("Approvals");
    expect(activeSettingsTab("/settings/identity").label).toBe("Identity");
    expect(activeSettingsTab("/settings/sites").label).toBe("Sites & Roles");
    expect(activeSettingsTab("/settings/mcp/child").label).toBe("MCP Connections");
    expect(activeSettingsTab("/settings/knowledge").label).toBe("Knowledge Base");
    expect(activeSettingsTab("/settings-old").label).toBe("General");
  });

  it("provides the header copy for the current settings route", () => {
    expect(settingsSectionFor("/settings").subtitle).toBe("Appearance and browser preferences.");
    expect(settingsSectionFor("/settings/users").title).toBe("Users");
    expect(settingsSectionFor("/settings/credentials").title).toBe("Credential Profiles");
    expect(settingsSectionFor("/settings/unknown").href).toBe("/settings");
  });
});
