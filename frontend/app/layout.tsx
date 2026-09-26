"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, setToken } from "@/lib/api";
import "./globals.css";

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

export default function RootLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const bare = pathname === "/login";
  const [username, setUsername] = useState<string>("");

  useEffect(() => {
    if (bare) return;
    api
      .me()
      .then((u) => setUsername(u.username))
      .catch(() => setUsername(""));
  }, [bare, pathname]);

  function logout() {
    setToken(null);
    router.push("/login");
  }

  if (bare) {
    return (
      <html lang="en">
        <body>{children}</body>
      </html>
    );
  }

  return (
    <html lang="en">
      <body>
        <div className="app">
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
                className="small settings-label"
                style={{ background: "none", border: 0, color: "inherit", cursor: "pointer", textAlign: "left" }}
                onClick={logout}
              >
                &#9211; Sign out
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
      </body>
    </html>
  );
}
