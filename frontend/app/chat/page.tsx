"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import Markdown from "@/components/Markdown";
import TaskResultView from "@/components/TaskResultView";
import {
  api,
  type ChatMessage,
  type ChatSession,
  type TaskResultsResponse,
  type Task,
} from "@/lib/api";
import { relativeTime } from "@/lib/format";
import { statusBadge } from "@/lib/status";

interface DisplayMessage extends ChatMessage {
  taskStatus?: string;
  taskResults?: TaskResultsResponse | null;
  expanded?: boolean;
}

const SESSION_PAGE_SIZE = 20;
const TERMINAL = ["SUCCESS", "PARTIAL", "FAILED", "CANCELLED", "UNSUPPORTED"];
const STAGE_TEXT: Record<string, string> = {
  CREATED: "Queued…",
  INTERPRETING: "Understanding your request…",
  RESOLVING_TARGETS: "Resolving devices…",
  PLANNING: "Planning…",
  READY: "Ready…",
  EXECUTING: "Working on devices…",
  VERIFYING: "Verifying results…",
  AWAITING_APPROVAL: "Waiting for approval — see Approvals",
};

export default function ChatPage() {
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [sessionsTotal, setSessionsTotal] = useState(0);
  const [sessionsOffset, setSessionsOffset] = useState(0);
  const [messages, setMessages] = useState<DisplayMessage[]>([]);
  const [input, setInput] = useState("");
  const [lastSent, setLastSent] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [renameText, setRenameText] = useState("");
  const bottomRef = useRef<HTMLDivElement>(null);
  const sidebarRef = useRef<HTMLDivElement>(null);
  const sessionIdRef = useRef<string | null>(null);

  useEffect(() => {
    sessionIdRef.current = sessionId;
  }, [sessionId]);

  const loadSessions = useCallback(async (offset: number, append: boolean) => {
    const scrollTop = sidebarRef.current?.scrollTop ?? 0;
    try {
      const res = await api.listChatSessions({
        limit: String(SESSION_PAGE_SIZE),
        offset: String(offset),
      });
      setSessions((prev) => (append ? [...prev, ...res.items] : res.items));
      setSessionsTotal(res.page.total);
      setSessionsOffset(offset + res.items.length);
      // Preserve sidebar scroll position across refreshes.
      requestAnimationFrame(() => {
        if (sidebarRef.current) sidebarRef.current.scrollTop = scrollTop;
      });
    } catch {
      /* session list is best-effort */
    }
  }, []);

  useEffect(() => {
    // No session is created on page load — a session exists only after you
    // send the first message. This prevents phantom empty chats on refresh.
    loadSessions(0, false);
  }, [loadSessions]);

  async function newSession() {
    setSessionId(null);
    setMessages([]);
    setError(null);
  }

  async function openSession(id: string) {
    setSessionId(id);
    setMessages([]);
    setError(null);
    try {
      const msgs = await api.listChatMessages(id);
      const hydrated = await Promise.all(
        msgs.map(async (m) => {
          if (m.role !== "assistant" || !m.task_id) return m;
          // Restore results tables for historical messages (they were only
          // attached live during the original poll).
          try {
            const [task, results] = await Promise.all([
              api.getTask(m.task_id),
              api.getTaskResults(m.task_id).catch(() => null),
            ]);
            return { ...m, taskStatus: task.status, taskResults: results, expanded: true };
          } catch {
            return m;
          }
        })
      );
      setMessages(hydrated);
      // Deliberately no scroll: switching chats must not move the viewport.
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load session");
    }
  }

  async function removeSession(id: string, e: React.MouseEvent) {
    e.stopPropagation();
    if (!window.confirm("Remove this chat? The audit trail is preserved.")) return;
    try {
      await api.deleteChatSession(id);
      if (id === sessionId) await newSession();
      await loadSessions(0, false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove chat");
    }
  }

  async function saveRename(id: string) {
    if (!renameText.trim()) {
      setRenaming(null);
      return;
    }
    try {
      await api.renameChatSession(id, renameText.trim());
      setRenaming(null);
      await loadSessions(0, false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Rename failed");
    }
  }

  const pollTask = useCallback(async (taskId: string, messageId: string) => {
    // Poll until terminal; backend is authoritative for state.
    for (let i = 0; i < 90; i++) {
      await new Promise((r) => setTimeout(r, 1000));
      try {
        const task: Task = await api.getTask(taskId);
        if (TERMINAL.includes(task.status)) {
          let results: TaskResultsResponse | null = null;
          try {
            results = await api.getTaskResults(taskId);
          } catch {
            results = null;
          }
          // The backend writes an operator-facing summary into the assistant
          // message once the task completes; refresh messages to pick it up.
          try {
            if (sessionIdRef.current) {
              const fresh = await api.listChatMessages(sessionIdRef.current);
              setMessages((prev) =>
                prev.map((m) => {
                  const updated = fresh.find((f) => f.id === m.id);
                  return updated ? { ...m, content: updated.content } : m;
                })
              );
            }
          } catch {
            /* summary refresh is best-effort */
          }
          setMessages((prev) =>
            prev.map((m) =>
              m.id === messageId
                ? { ...m, taskStatus: task.status, taskResults: results, expanded: true }
                : m
            )
          );
          loadSessions(0, false); // title may have been generated
          // The AI title lands via a background task; refresh once more after
          // it has had time to write.
          setTimeout(() => loadSessions(0, false), 4000);
          return;
        }
        setMessages((prev) =>
          prev.map((m) => (m.id === messageId ? { ...m, taskStatus: task.status } : m))
        );
      } catch {
        return;
      }
    }
  }, [loadSessions]);

  async function send(content: string) {
    if (!content.trim() || sending) return;
    setSending(true);
    setError(null);
    try {
      // Lazy session creation: only a real message creates a session.
      let sid = sessionId;
      if (!sid) {
        const s = await api.createChatSession();
        sid = s.id;
        setSessionId(s.id);
      }
      const resp = await api.sendChatMessage(sid, content.trim());
      const next: DisplayMessage[] = [resp.message];
      if (resp.assistant_message) {
        next.push({ ...resp.assistant_message, taskStatus: resp.task?.status, expanded: true });
      }
      setMessages((prev) => [...prev, ...next]);
      setLastSent(content.trim());
      setInput("");
      // Only a fresh send scrolls to the bottom — loading history doesn't.
      bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
      loadSessions(0, false);
      if (resp.task && resp.assistant_message) {
        void pollTask(resp.task.id, resp.assistant_message.id);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to send message");
    } finally {
      setSending(false);
    }
  }

  function onInputKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send(input);
    } else if (e.key === "ArrowUp" && !input && lastSent) {
      e.preventDefault();
      setInput(lastSent);
    }
  }

  return (
    <div style={{ display: "grid", gridTemplateColumns: "250px 1fr", gap: 18 }}>
      <aside>
        <button
          className="btn btn-secondary"
          style={{ width: "100%", marginBottom: 12 }}
          onClick={newSession}
        >
          + New chat
        </button>
        <div
          ref={sidebarRef}
          className="card"
          style={{ padding: 8, maxHeight: "70vh", overflowY: "auto" }}
        >
          {sessions.map((s) => (
            <div
              key={s.id}
              onClick={() => openSession(s.id)}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => e.key === "Enter" && openSession(s.id)}
              style={{
                padding: "8px 10px",
                borderRadius: 8,
                cursor: "pointer",
                fontSize: 13,
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: 6,
                background: s.id === sessionId ? "var(--blue-soft)" : "transparent",
              }}
            >
              {renaming === s.id ? (
                <input
                  className="input"
                  style={{ fontSize: 12, padding: "4px 6px" }}
                  value={renameText}
                  autoFocus
                  onChange={(e) => setRenameText(e.target.value)}
                  onKeyDown={(e) => {
                    e.stopPropagation();
                    if (e.key === "Enter") saveRename(s.id);
                    if (e.key === "Escape") setRenaming(null);
                  }}
                  onClick={(e) => e.stopPropagation()}
                  onBlur={() => saveRename(s.id)}
                />
              ) : (
                <>
                  <span
                    style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: 1 }}
                  >
                    {s.title ?? "Untitled chat"}
                    <div className="small muted">{relativeTime(s.created_at)}</div>
                  </span>
                  <span style={{ display: "flex", gap: 2 }}>
                    <button
                      aria-label={`Rename chat ${s.title ?? s.id.slice(0, 8)}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        setRenaming(s.id);
                        setRenameText(s.title ?? "");
                      }}
                      style={{ background: "none", border: 0, cursor: "pointer", color: "var(--muted)", padding: 2 }}
                    >
                      &#9998;
                    </button>
                    <button
                      aria-label={`Remove chat ${s.title ?? s.id.slice(0, 8)}`}
                      onClick={(e) => removeSession(s.id, e)}
                      style={{ background: "none", border: 0, cursor: "pointer", color: "var(--muted)", padding: 2 }}
                    >
                      &#10005;
                    </button>
                  </span>
                </>
              )}
            </div>
          ))}
          {sessions.length < sessionsTotal && (
            <button
              className="btn btn-secondary"
              style={{ width: "100%", marginTop: 8 }}
              onClick={() => loadSessions(sessionsOffset, true)}
            >
              Load more ({sessionsTotal - sessions.length} remaining)
            </button>
          )}
        </div>
      </aside>

      <div className="chat-wrap">
        {messages.length === 0 && (
          <>
            <section className="hero" style={{ margin: "30px 0 20px" }}>
              <h1>Netcomply Chat</h1>
              <p>Ask questions about your network. Writes always produce a reviewable plan.</p>
            </section>
            <div className="quick-actions">
              <div className="card quick" onClick={() => setInput("Show me down interfaces on HQ switches")}>
                <div aria-hidden="true">&#129513;</div>
                <h3>Find unused ports</h3>
                <p>Check for access ports that are down.</p>
              </div>
              <div className="card quick" onClick={() => setInput("Show device facts for SW-HQ-01")}>
                <div aria-hidden="true">&#128187;</div>
                <h3>Show device info</h3>
                <p>Get facts, version, and details.</p>
              </div>
              <div className="card quick" onClick={() => setInput("Run show interfaces status on SW-HQ-01")}>
                <div aria-hidden="true">&#128736;</div>
                <h3>Run a custom command</h3>
                <p>Approved show commands only.</p>
              </div>
            </div>
          </>
        )}

        {error && (
          <div className="errorbox" role="alert">
            {error}
          </div>
        )}

        <div aria-live="polite">
          {messages.map((m) => (
            <div key={m.id} className={`msg ${m.role === "user" ? "user" : ""}`}>
              <div className={m.role === "user" ? "avatar" : "logo"} aria-hidden="true">
                {m.role === "user" ? "JD" : "N"}
              </div>
              <div className="bubble">
                {m.role === "assistant" ? <Markdown text={m.content} /> : m.content}
                {m.task_id && (
                  <p className="small muted" style={{ margin: "6px 0 0" }}>
                    {m.taskStatus && !TERMINAL.includes(m.taskStatus) ? (
                      <span className="status blue">
                        <span className="pulse" aria-hidden="true" /> {STAGE_TEXT[m.taskStatus] ?? m.taskStatus}
                      </span>
                    ) : m.taskStatus ? (
                      <>
                        <span className={statusBadge(m.taskStatus)}>{m.taskStatus}</span>{" "}
                        <Link className="link" href={`/tasks/${m.task_id}`}>
                          details &rarr;
                        </Link>
                      </>
                    ) : null}
                  </p>
                )}
                {m.taskResults && m.taskResults.items.length > 0 && (
                  <div style={{ marginTop: 6 }}>
                    <button
                      className="small link"
                      style={{ background: "none", border: 0, cursor: "pointer", padding: 0 }}
                      onClick={() =>
                        setMessages((prev) =>
                          prev.map((x) =>
                            x.id === m.id ? { ...x, expanded: !(x.expanded ?? true) } : x
                          )
                        )
                      }
                    >
                      {(m.expanded ?? true) ? "Hide results ▾" : `${m.taskResults.items.length} result(s) ▸`}
                    </button>
                    {(m.expanded ?? true) &&
                      m.taskResults.items.map((item) => <TaskResultView key={item.id} item={item} />)}
                  </div>
                )}
              </div>
            </div>
          ))}
          <div ref={bottomRef} />
        </div>

        <div className="chat-input" style={{ marginTop: 18 }}>
          <textarea
            className="input"
            aria-label="Network request"
            placeholder="Ask Netcomply… (Enter to send, Shift+Enter for a new line, ↑ to edit last)"
            value={input}
            rows={Math.min(6, Math.max(2, input.split("\n").length))}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onInputKeyDown}
            disabled={sending}
            style={{ resize: "vertical" }}
          />
          <button
            className="btn btn-primary"
            aria-label="Send"
            onClick={() => send(input)}
            disabled={sending || !input.trim()}
          >
            {sending ? "…" : "\u2192"}
          </button>
        </div>
        <div className="hint">
          Results render as typed tables/cards; the assistant summarizes outcomes once the task
          completes.
        </div>
      </div>
    </div>
  );
}
