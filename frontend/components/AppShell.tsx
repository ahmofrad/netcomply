"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Fragment, useEffect, useState } from "react";
import GlobalSearch from "@/components/GlobalSearch";
import McpNavMenu from "@/components/McpNavMenu";
import NavIcon from "@/components/NavIcon";
import { ToastProvider } from "@/components/Toast";
import { api, setToken } from "@/lib/api";
import { RUNNING_STATUSES } from "@/lib/status";
import { useTheme } from "@/hooks/useTheme";

const NAV = [
  { href: "/chat", label: "Chat", icon: "chat" },
  { href: "/devices", label: "Devices", icon: "devices" },
  { href: "/topology", label: "Topology", icon: "topology" },
  { href: "/tasks", label: "Tasks", icon: "tasks", badge: "running" as const },
  { href: "/approvals", label: "Approvals", icon: "approvals", badge: "approvals" as const },
  { href: "/runbooks", label: "Runbooks", icon: "runbooks" },
  { href: "/policies", label: "Policies", icon: "policies" },
  { href: "/history", label: "History", icon: "history" },
  { href: "/settings", label: "Settings", icon: "settings" },
];

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const bare = pathname === "/login";
  const [username, setUsername] = useState<string>("");
  const [canManageMcp, setCanManageMcp] = useState(false);
  const [approvalCount, setApprovalCount] = useState<number | null>(null);
  const [runningCount, setRunningCount] = useState<number | null>(null);
  const { theme, setTheme } = useTheme();
  const [collapsed, setCollapsed] = useState(false);

  // Longest-prefix active state keeps detail routes within their section.
  // All Settings sections use the shared page tabs rather than separate sidebar entries.
  const activeHref = NAV.filter(
    (item) => pathname === item.href || pathname.startsWith(item.href + "/")
  ).reduce<string | null>(
    (best, item) => (best === null || item.href.length > best.length ? item.href : best),
    null
  );

  useEffect(() => {
    setCollapsed(document.documentElement.dataset.sidebar === "collapsed");
  }, []);

  useEffect(() => {
    if (bare) return;
    let active = true;
    function refreshIdentity() {
      api
        .me()
        .then((u) => {
          if (!active) return;
          setUsername(u.display_name?.trim() ? u.display_name : u.username);
          setCanManageMcp(u.permissions.includes("mcp.manage"));
        })
        .catch(() => {
          if (!active) return;
          setUsername("");
          setCanManageMcp(false);
        });
    }
    refreshIdentity();
    // Registry and preference refreshes also recheck current permissions. The
    // server remains authoritative; this only removes stale administrative UI.
    window.addEventListener("netcomply:mcp-registry-changed", refreshIdentity);
    return () => {
      active = false;
      window.removeEventListener("netcomply:mcp-registry-changed", refreshIdentity);
    };
  }, [bare, pathname]);

  // Sidebar badges: plans waiting for a decision, tasks running now.
  // Refreshed on navigation and on a slow timer; failures hide the badge.
  useEffect(() => {
    if (bare) return;
    let active = true;
    async function refreshBadges() {
      const [approvals, running] = await Promise.allSettled([
        api.listTasks({ status: "AWAITING_APPROVAL", limit: "1" }),
        Promise.all(RUNNING_STATUSES.map((s) => api.listTasks({ status: s, limit: "1" }))),
      ]);
      if (!active) return;
      setApprovalCount(approvals.status === "fulfilled" ? approvals.value.page.total : null);
      setRunningCount(
        running.status === "fulfilled"
          ? running.value.reduce((sum, res) => sum + res.page.total, 0)
          : null
      );
    }
    void refreshBadges();
    const timer = setInterval(refreshBadges, 30000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [bare, pathname]);

  // Keyboard shortcuts: "c" starts a new chat, "/" focuses search (GlobalSearch).
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target as HTMLElement | null;
      const typing =
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable);
      if (typing || bare) return;
      if (e.key.toLowerCase() === "c" && pathname !== "/chat") {
        e.preventDefault();
        router.push("/chat?new=1");
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [bare, pathname, router]);

  function toggleTheme() {
    setTheme(theme === "dark" ? "light" : "dark");
  }

  function toggleSidebar() {
    const next = !collapsed;
    setCollapsed(next);
    if (next) {
      document.documentElement.dataset.sidebar = "collapsed";
    } else {
      delete document.documentElement.dataset.sidebar;
    }
    try {
      localStorage.setItem("nc-sidebar", next ? "collapsed" : "expanded");
    } catch {
      /* private mode */
    }
  }

  function logout() {
    setToken(null);
    router.push("/login");
  }

  if (bare) {
    return <>{children}</>;
  }

  function badgeFor(item: (typeof NAV)[number]): number | null {
    if (item.badge === "approvals") return approvalCount;
    if (item.badge === "running") return runningCount;
    return null;
  }

  return (
    <ToastProvider>
      <div className={`app${collapsed ? " sidebar-collapsed" : ""}`}>
        <aside className="sidebar">
          <Link className="brand" href="/chat">
            <div className="logo">N</div>
            <span>Netcomply</span>
          </Link>
          <GlobalSearch />
          <nav className="nav" aria-label="Main">
            {NAV.map((item) => {
              const count = badgeFor(item);
              const showBadge = count !== null && count > 0;
              return (
                <Fragment key={item.href}>
                  <Link
                    href={item.href}
                    title={collapsed ? item.label : undefined}
                    className={activeHref === item.href ? "active" : ""}
                    aria-current={activeHref === item.href ? "page" : undefined}
                  >
                    <span className="ico" aria-hidden="true">
                      <NavIcon name={item.icon} />
                    </span>
                    <span className="label">{item.label}</span>
                    {showBadge && (
                      <span
                        className={`nav-badge${item.badge === "approvals" ? " nav-badge-urgent" : ""}`}
                        aria-label={`${count} waiting`}
                      >
                        {count > 99 ? "99+" : count}
                      </span>
                    )}
                  </Link>
                  {item.href === "/tasks" && <McpNavMenu collapsed={collapsed} canManage={canManageMcp} />}
                </Fragment>
              );
            })}
          </nav>
          <div className="sidebar-bottom">
            <button
              className="small settings-label shell-btn"
              onClick={toggleTheme}
              title={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
            >
              <span className="ico" aria-hidden="true">
                <NavIcon name={theme === "dark" ? "sun" : "moon"} />
              </span>{" "}
              <span className="label">{theme === "dark" ? "Light mode" : "Dark mode"}</span>
            </button>
            <button
              className="small settings-label shell-btn"
              onClick={toggleSidebar}
              title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            >
              <span className="ico" aria-hidden="true">
                <NavIcon name={collapsed ? "expand" : "collapse"} />
              </span>{" "}
              <span className="label">Collapse</span>
            </button>
            <button
              className="small settings-label shell-btn"
              onClick={logout}
              title="Sign out"
            >
              <span aria-hidden="true">
                <NavIcon name="logout" />
              </span>{" "}
              <span className="label">Sign out</span>
            </button>
            <div className="user-card">
              <div className="avatar" aria-hidden="true">
                {username ? username.slice(0, 2).toUpperCase() : ".."}
              </div>
              <div className="user-meta">
                {username || "Not signed in"}
                <small>Netcomply user</small>
              </div>
            </div>
          </div>
        </aside>
        <main className="main">{children}</main>
      </div>
    </ToastProvider>
  );
}
