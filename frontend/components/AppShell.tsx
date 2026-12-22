"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Fragment, useEffect, useRef, useState } from "react";
import CommandPalette from "@/components/CommandPalette";
import McpNavMenu from "@/components/McpNavMenu";
import NotificationBell from "@/components/NotificationBell";
import NavIcon from "@/components/NavIcon";
import { ToastProvider } from "@/components/Toast";
import { api, setToken } from "@/lib/api";
import { RUNNING_STATUSES } from "@/lib/status";

const NAV = [
  { href: "/chat", label: "Chat", icon: "chat" },
  { href: "/devices", label: "Devices", icon: "devices" },
  { href: "/cameras", label: "Cameras", icon: "camera" },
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
  // Rail opens after a short deliberate hover, or stays open when pinned
  // (touch screens have no hover, so the button is the only way in).
  const [navHovered, setNavHovered] = useState(false);
  const [navPinned, setNavPinned] = useState(false);
  const hoverTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const navOpen = navHovered || navPinned;

  // Longest-prefix active state keeps detail routes within their section.
  // All Settings sections use the shared page tabs rather than separate sidebar entries.
  const activeHref = NAV.filter(
    (item) => pathname === item.href || pathname.startsWith(item.href + "/")
  ).reduce<string | null>(
    (best, item) => (best === null || item.href.length > best.length ? item.href : best),
    null
  );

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

  // The tab title carries the approval count, so a waiting plan is visible
  // from any browser tab.
  useEffect(() => {
    if (bare) return;
    const waiting = approvalCount ?? 0;
    document.title = waiting > 0 ? `(${waiting}) Approvals · Netcomply` : "Netcomply";
  }, [approvalCount, bare]);

  // Keyboard shortcut: "c" starts a new chat.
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

  function scheduleNavOpen() {
    if (hoverTimer.current) clearTimeout(hoverTimer.current);
    hoverTimer.current = setTimeout(() => setNavHovered(true), 220);
  }

  function scheduleNavClose() {
    if (hoverTimer.current) clearTimeout(hoverTimer.current);
    hoverTimer.current = setTimeout(() => setNavHovered(false), 160);
  }

  function handleNavClick(e: React.MouseEvent<HTMLElement>) {
    // Only collapse & blur on pointer clicks; keyboard Enter keeps accessible focus.
    if (e.detail > 0) {
      e.currentTarget.blur();
      if (hoverTimer.current) clearTimeout(hoverTimer.current);
      setNavHovered(false);
      setNavPinned(false);
    }
  }

  useEffect(() => () => {
    if (hoverTimer.current) clearTimeout(hoverTimer.current);
  }, []);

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
      <div className="app">
        <aside
          className={`sidebar${navOpen ? " is-open" : ""}`}
          onMouseEnter={scheduleNavOpen}
          onMouseLeave={scheduleNavClose}
        >
          <Link className="brand" href="/chat" onClick={handleNavClick}>
            <div className="logo">N</div>
            <span>Netcomply</span>
          </Link>
          <nav className="nav" aria-label="Main">
            {NAV.map((item) => {
              const count = badgeFor(item);
              const showBadge = count !== null && count > 0;
              return (
                <Fragment key={item.href}>
                  <Link
                    href={item.href}
                    title={item.label}
                    className={activeHref === item.href ? "active" : ""}
                    aria-current={activeHref === item.href ? "page" : undefined}
                    onClick={handleNavClick}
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
                  {item.href === "/tasks" && <McpNavMenu canManage={canManageMcp} />}
                </Fragment>
              );
            })}
          </nav>
          <div className="sidebar-bottom">
            <button
              type="button"
              className="rail-toggle"
              aria-expanded={navOpen}
              aria-label={navOpen ? "Close navigation" : "Open navigation"}
              title={navOpen ? "Close navigation" : "Open navigation"}
              onClick={() => setNavPinned((current) => !current)}
            >
              <NavIcon name={navOpen ? "collapse" : "expand"} />
            </button>
            <div className="user-card">
              <div className="avatar" aria-hidden="true">
                {username ? username.slice(0, 2).toUpperCase() : ".."}
              </div>
              <div className="user-meta">
                {username || "Not signed in"}
                <small>Netcomply user</small>
              </div>
              <button
                className="user-signout"
                onClick={logout}
                title="Sign out"
                aria-label="Sign out"
              >
                <NavIcon name="logout" />
              </button>
            </div>
          </div>
        </aside>
        <main className="main">
          <div className="topbar"><NotificationBell /></div>
          {children}
        </main>
        <CommandPalette />
      </div>
    </ToastProvider>
  );
}
