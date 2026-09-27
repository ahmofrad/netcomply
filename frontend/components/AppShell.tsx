"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, setToken } from "@/lib/api";

const NAV = [
  { href: "/chat", label: "Chat", icon: "\u{1F4AC}" },
  { href: "/devices", label: "Devices", icon: "\u25A3" },
  { href: "/topology", label: "Topology", icon: "\u2B1B" },
  { href: "/tasks", label: "Tasks", icon: "\u2611" },
  { href: "/approvals", label: "Approvals", icon: "\u2713" },
  { href: "/runbooks", label: "Runbooks", icon: "\u25B7" },
  { href: "/policies", label: "Policies", icon: "\u2714" },
  { href: "/history", label: "History", icon: "\u25F7" },
  { href: "/settings", label: "Settings", icon: "\u2699" },
];

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const bare = pathname === "/login";
  const [username, setUsername] = useState<string>("");
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [collapsed, setCollapsed] = useState(false);

  useEffect(() => {
    const t = document.documentElement.dataset.theme;
    setTheme(t === "dark" ? "dark" : "light");
    setCollapsed(document.documentElement.dataset.sidebar === "collapsed");
  }, []);

  useEffect(() => {
    if (bare) return;
    api
      .me()
      .then((u) => setUsername(u.username))
      .catch(() => setUsername(""));
  }, [bare, pathname]);

  function toggleTheme() {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("nc-theme", next);
    } catch {
      /* private mode */
    }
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

  return (
    <div className={`app${collapsed ? " sidebar-collapsed" : ""}`}>
      <aside className="sidebar">
        <Link className="brand" href="/chat">
          <div className="logo">N</div>
          <span>Netcomply</span>
        </Link>
        <nav className="nav">
          {NAV.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              title={collapsed ? item.label : undefined}
              className={pathname.startsWith(item.href) ? "active" : ""}
            >
              <span className="ico" aria-hidden="true">
                {item.icon}
              </span>
              <span className="label">{item.label}</span>
            </Link>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <button
            className="small settings-label shell-btn"
            onClick={toggleTheme}
            title={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
          >
            <span className="ico" aria-hidden="true">
              {theme === "dark" ? "\u2600" : "\u263E"}
            </span>{" "}
            <span className="label">{theme === "dark" ? "Light mode" : "Dark mode"}</span>
          </button>
          <button
            className="small settings-label shell-btn"
            onClick={toggleSidebar}
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            <span className="ico" aria-hidden="true">
              {collapsed ? "\u00BB" : "\u00AB"}
            </span>{" "}
            <span className="label">Collapse</span>
          </button>
          <button
            className="small settings-label shell-btn"
            onClick={logout}
            title="Sign out"
          >
            <span aria-hidden="true">&#9211;</span> <span className="label">Sign out</span>
          </button>
          <div className="user-card">
            <div className="avatar">{username ? username.slice(0, 2).toUpperCase() : ".."}</div>
            <div className="user-meta">
              {username || "Not signed in"}
              <small>Netcomply user</small>
            </div>
          </div>
        </div>
      </aside>
      <main className="main">{children}</main>
    </div>
  );
}
