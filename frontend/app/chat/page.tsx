"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import TaskResultView from "@/components/TaskResultView";
import {
  api,
  type ChatMessage,
  type ChatSession,
  type TaskResultsResponse,
  type Task,
} from "@/lib/api";

interface DisplayMessage extends ChatMessage {
  taskStatus?: string;
  taskResults?: TaskResultsResponse | null;
}

function statusBadge(status: string): string {
  const map: Record<string, string> = {
    SUCCESS: "status green",
    PARTIAL: "status amber",
    FAILED: "status red",
    EXECUTING: "status blue",
    READY: "status blue",
    UNSUPPORTED: "status red",
  };
  return map[status] ?? "status grey";
}

export default function ChatPage() {
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [messages, setMessages] = useState<DisplayMessage[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const sessionIdRef = useRef<string | null>(null);

  useEffect(() => {
    sessionIdRef.current = sessionId;
  }, [sessionId]);

  useEffect(() => {
    api
      .createChatSession()
      .then((s) => setSessionId(s.id))
      .catch((e) => setError(e.message));
    refreshSessions();
  }, []);

  function refreshSessions() {
    api
      .listChatSessions()
      .then((s) => setSessions(s))
      .catch(() => setSessions([]));
  }

  async function newSession() {
    try {
      const s = await api.createChatSession();
      setSessionId(s.id);
      setMessages([]);
      refreshSessions();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to create session");
    }
  }

  async function openSession(id: string) {
    setSessionId(id);
    setMessages([]);
    try {
      const msgs = await api.listChatMessages(id);
      setMessages(
        msgs.map((m) => ({
          ...m,
          taskStatus: undefined,
          taskResults: undefined,
        }))
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load session");
    }
  }

  const pollTask = useCallback(async (taskId: string, messageId: string) => {
    // Poll until terminal; backend is authoritative for state.
    for (let i = 0; i < 60; i++) {
      await new Promise((r) => setTimeout(r, 1000));
      try {
        const task: Task = await api.getTask(taskId);
        const terminal = ["SUCCESS", "PARTIAL", "FAILED", "CANCELLED", "UNSUPPORTED"].includes(
          task.status
        );
        if (terminal) {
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
              m.id === messageId ? { ...m, taskStatus: task.status, taskResults: results } : m
            )
          );
          return;
        }
        setMessages((prev) =>
          prev.map((m) => (m.id === messageId ? { ...m, taskStatus: task.status } : m))
        );
      } catch {
        return;
      }
    }
  }, []);

  async function send(content: string) {
    if (!sessionId || !content.trim() || sending) return;
    setSending(true);
    setError(null);
    try {
      const resp = await api.sendChatMessage(sessionId, content.trim());
      const next: DisplayMessage[] = [resp.message];
      if (resp.assistant_message) {
        next.push({
          ...resp.assistant_message,
          taskStatus: resp.task?.status,
        });
      }
      setMessages((prev) => [...prev, ...next]);
      setInput("");
      if (resp.task && resp.assistant_message) {
        void pollTask(resp.task.id, resp.assistant_message.id);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to send message");
    } finally {
      setSending(false);
    }
  }

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  return (
    <div style={{ display: "grid", gridTemplateColumns: "220px 1fr", gap: 18 }}>
      <aside>
        <button className="btn btn-secondary" style={{ width: "100%", marginBottom: 12 }} onClick={newSession}>
          + New chat
        </button>
        {sessions.length > 0 && (
          <div className="card" style={{ padding: 8 }}>
            {sessions.map((s) => (
              <div
                key={s.id}
                onClick={() => openSession(s.id)}
                style={{
                  padding: "8px 10px",
                  borderRadius: 8,
                  cursor: "pointer",
                  fontSize: 13,
                  background: s.id === sessionId ? "var(--blue-soft)" : "transparent",
                }}
              >
                <span className="mono small">{s.id.slice(0, 8)}</span>
                <div className="small muted">{s.created_at?.slice(0, 16).replace("T", " ")}</div>
              </div>
            ))}
          </div>
        )}
      </aside>
      <div className="chat-wrap">
      <section className="hero" style={{ margin: "30px 0 20px" }}>
        <h1>Netcomply Chat</h1>
        <p>Ask questions about your network. Writes always produce a reviewable plan.</p>
      </section>

      {messages.length === 0 && (
        <div className="quick-actions">
          <div
            className="card quick"
            onClick={() => setInput("Show me down interfaces on HQ switches")}
          >
            <div aria-hidden="true">&#129513;</div>
            <h3>Find unused ports</h3>
            <p>Check for access ports that are down.</p>
          </div>
          <div
            className="card quick"
            onClick={() => setInput("Show device facts for SW-HQ-01")}
          >
            <div aria-hidden="true">&#128187;</div>
            <h3>Show device info</h3>
            <p>Get facts, version, and details.</p>
          </div>
          <div
            className="card quick"
            onClick={() => setInput("Run show interfaces status on SW-HQ-01")}
          >
            <div aria-hidden="true">&#128736;</div>
            <h3>Run a custom command</h3>
            <p>Approved show commands only.</p>
          </div>
        </div>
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
              {m.content}
              {m.task_id && (
                <p className="small muted" style={{ margin: "6px 0 0" }}>
                  Task{" "}
                  <Link className="link" href={`/tasks/${m.task_id}`}>
                    details &rarr;
                  </Link>{" "}
                  {m.taskStatus && <span className={statusBadge(m.taskStatus)}>{m.taskStatus}</span>}
                </p>
              )}
              {m.taskResults?.items?.map((item) => (
                <TaskResultView key={item.id} item={item} />
              ))}
            </div>
          </div>
        ))}
        <div ref={bottomRef} />
      </div>

      <div className="chat-input" style={{ marginTop: 18 }}>
        <input
          className="input"
          aria-label="Network request"
          placeholder="Ask Netcomply..."
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && send(input)}
          disabled={!sessionId || sending}
        />
        <button
          className="btn btn-primary"
          aria-label="Send"
          onClick={() => send(input)}
          disabled={!sessionId || sending || !input.trim()}
        >
          {sending ? "…" : "\u2192"}
        </button>
      </div>
      <div className="hint">
        Results render as typed tables/cards; the assistant summarizes outcomes once the task completes.
      </div>
      </div>
    </div>
  );
}
