/**
 * Single source for the Settings sections: route, tab label, page title, and
 * the permission required to open it. The shared layout renders the header
 * from this list and the tab strip derives its links from it, so a new section
 * only needs one entry here plus a route under app/settings.
 */
export interface SettingsSection {
  href: string;
  /** Tab strip label. */
  label: string;
  /** Page title rendered by the shared settings layout. */
  title: string;
  subtitle: string;
  /** Omit for sections every authenticated user may open. */
  permission?: string;
}

export const SETTINGS_SECTIONS: readonly SettingsSection[] = [
  {
    href: "/settings",
    label: "General",
    title: "Settings",
    subtitle: "Appearance and browser preferences.",
  },
  {
    href: "/settings/users",
    label: "Users",
    title: "Users",
    subtitle: "Local accounts and roles. Passwords are Argon2id-hashed; tokens stop working when an account is disabled.",
    permission: "user.manage",
  },
  {
    href: "/settings/credentials",
    label: "Credential Profiles",
    title: "Credential Profiles",
    subtitle: "Secrets are encrypted at rest and never shown after creation.",
    permission: "credential.read",
  },
  {
    href: "/settings/capabilities",
    label: "Capabilities",
    title: "Capabilities",
    subtitle: "Registered operations and editable descriptions and base-risk labels for new plans.",
    permission: "task.read",
  },
  {
    href: "/settings/approvals",
    label: "Approvals",
    title: "Approval Delegation",
    subtitle: "Name a backup approver for a date range. Delegates can act only while the window is open.",
    permission: "task.read",
  },
  {
    href: "/settings/identity",
    label: "Identity",
    title: "Identity (LDAP)",
    subtitle: "Directory sign-in: import users or groups and assign Netcomply roles.",
    permission: "user.manage",
  },
  {
    href: "/settings/sites",
    label: "Sites & Roles",
    title: "Sites & Roles",
    subtitle: "Sites are managed objects referenced by devices. Roles are a fixed vocabulary assigned on each device.",
    permission: "device.read",
  },
  {
    href: "/settings/mcp",
    label: "MCP Connections",
    title: "MCP Connections",
    subtitle: "Manage external server objects, group access, reviewed tools, and your personal availability.",
    permission: "mcp.read",
  },
  {
    href: "/settings/knowledge",
    label: "Knowledge Base",
    title: "Knowledge Base",
    subtitle: "Network diagrams, SOPs, IP plans, and vendor notes indexed for AI Q&A and diagnostics.",
    permission: "knowledge.read",
  },
];

/** Route tabs for the shared settings tab strip. */
export const SETTINGS_TABS: readonly { href: string; label: string; permission?: string }[] =
  SETTINGS_SECTIONS.map(({ href, label, permission }) => ({ href, label, permission }));

export function visibleSettingsTabs(permissions: readonly string[]) {
  return SETTINGS_TABS.filter((tab) => !tab.permission || permissions.includes(tab.permission));
}

export function activeSettingsTab(pathname: string) {
  return SETTINGS_TABS.filter((tab) => pathname === tab.href || pathname.startsWith(`${tab.href}/`))
    .reduce((best, tab) => tab.href.length > best.href.length ? tab : best, SETTINGS_TABS[0]);
}

/** Header copy for the settings route the user is on (General for unknown paths). */
export function settingsSectionFor(pathname: string): SettingsSection {
  return SETTINGS_SECTIONS.find((item) => item.href === pathname) ?? SETTINGS_SECTIONS[0];
}
