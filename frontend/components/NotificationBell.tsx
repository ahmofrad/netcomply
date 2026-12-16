"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, getToken } from "@/lib/api";

type NotificationItem = {
  id: string;
  kind: string;
  title: string;
  body: string | null;
  task_id: string | null;
  created_at: string;
  read_at?: string | null;
};

export default function NotificationBell() {
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [open, setOpen] = useState(false);

  async function load() {
    try {
      const res = await api.listNotifications();
      setItems(res.items as NotificationItem[]);
    } catch {
      /* bell hides itself on failure via empty list */
    }
  }

  useEffect(() => {
    void load();
    // Polling stays as a fallback when the live stream is not available.
    const timer = setInterval(() => void load(), 30000);
    const token = getToken();
    let source: EventSource | null = null;
    if (token) {
      source = new EventSource(`/api/v1/notifications/stream?token=${encodeURIComponent(token)}`);
      source.addEventListener("notification", () => void load());
      source.onerror = () => {
        // Close on error; the 30 s poll keeps the bell fresh until reload.
        source?.close();
        source = null;
      };
    }
    return () => {
      clearInterval(timer);
      source?.close();
    };
  }, []);

  const unread = items.filter((i) => !i.read_at).length;

  return (
    <div className="notif-bell-wrap">
      <button
        type="button"
        className="notif-bell"
        aria-label={unread > 0 ? `Notifications, ${unread} unread` : "Notifications"}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <span aria-hidden="true">🔔</span>
        {unread > 0 && <span className="nav-badge nav-badge-urgent">{unread > 99 ? "99+" : unread}</span>}
      </button>
      {open && (
        <div className="notif-panel card">
          <div className="section-title">
            <h2>Notifications</h2>
          </div>
          {items.length === 0 ? (
            <p className="small muted">No notifications yet.</p>
          ) : (
            <ul className="notif-list">
              {items.slice(0, 20).map((n) => (
                <li key={n.id}>
                  <b>{n.title}</b>
                  {n.body && <div className="small muted">{n.body}</div>}
                  <div className="small muted">{new Date(n.created_at).toLocaleString()}</div>
                  {n.task_id && (
                    <Link className="link" href={`/approvals/${n.task_id}`}>
                      Open approval
                    </Link>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
