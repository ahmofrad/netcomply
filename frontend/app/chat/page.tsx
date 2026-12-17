"use client";

import Link from "next/link";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import ConfirmDialog from "@/components/ConfirmDialog";
import ErrorAlert from "@/components/ErrorAlert";
import Markdown from "@/components/Markdown";
import TaskResultView from "@/components/TaskResultView";
import { useToast } from "@/components/Toast";
import {
  api,
  type ChatMessage,
  type ChatSession,
  type ChatStreamFollowupEvent,
  type Device,
  type TaskResultsResponse,
  type Task,
} from "@/lib/api";
import { downloadText, resultsToCsv, resultsToText } from "@/lib/exportResults";
import { relativeTime } from "@/lib/format";
import { statusBadge, statusLabel } from "@/lib/status";

interface DisplayMessage extends ChatMessage {
  taskStatus?: string;
  taskError?: string | null;
  taskResults?: TaskResultsResponse | null;
  followupSteps?: ChatStreamFollowupEvent[];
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
  VERIFYING: "Investigating follow-up checks…",
  AWAITING_APPROVAL: "Waiting for approval",
};

function ChatPageInner() {
  const { push } = useToast();
  const searchParams = useSearchParams();
  const [userInitials, setUserInitials] = useState("U");
  const [sessionQuery, setSessionQuery] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<ChatSession | null>(null);
  const [deletingSession, setDeletingSession] = useState(false);
  const [removed, setRemoved] = useState<ChatSession[]>([]);
  const [removedTotal, setRemovedTotal] = useState(0);
  const [removedQuery, setRemovedQuery] = useState("");
  const [showRemoved, setShowRemoved] = useState(false);
  const [loadingRemoved, setLoadingRemoved] = useState(false);
  const [restoringId, setRestoringId] = useState<string | null>(null);
  const [quickDevices, setQuickDevices] = useState<Device[]>([]);
  const [stoppingTaskId, setStoppingTaskId] = useState<string | null>(null);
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
  const handledParamRef = useRef(false);
  const handledNewRef = useRef(false);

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

  const loadRemoved = useCallback(async (offset = 0) => {
    setLoadingRemoved(true);
    try {
      const res = await api.listChatSessions({
        limit: "50",
        offset: String(offset),
        archived: "true",
      });
      setRemoved((current) => (offset === 0 ? res.items : [...current, ...res.items]));
      setRemovedTotal(res.page.total);
    } catch {
      /* removed list is best-effort */
    } finally {
      setLoadingRemoved(false);
    }
  }, []);

  useEffect(() => {
    // No session is created on page load — a session exists only after you
    // send the first message. This prevents phantom empty chats on refresh.
    loadSessions(0, false);
  }, [loadSessions]);

  useEffect(() => {
    api
      .me()
      .then((u) => {
        const name = u.display_name?.trim() ? u.display_name : u.username;
        const initials = name
          .split(/\s+/)
          .filter(Boolean)
          .slice(0, 2)
          .map((part) => part.charAt(0).toUpperCase())
          .join("");
        if (initials) setUserInitials(initials);
      })
      .catch(() => {});
    api
      .listDevices({ limit: "3" })
      .then((res) => setQuickDevices(res.items))
      .catch(() => setQuickDevices([]));
    try {
      const draft = localStorage.getItem("nc-chat-draft");
      if (draft) setInput(draft);
    } catch {
      /* draft restore is best-effort */
    }
  }, []);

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
              api.getTaskResults(m.task_id, { includeFollowups: true }).catch(() => null),
            ]);
            return { ...m, taskStatus: task.status, taskResults: results, expanded: false };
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

  useEffect(() => {
    if (handledParamRef.current) return;
    const target = searchParams.get("session");
    if (!target) return;
    handledParamRef.current = true;
    void openSession(target);
    // openSession identity changes between renders; run once for the param.
  }, [searchParams]);

  useEffect(() => {
    if (handledNewRef.current) return;
    if (searchParams.get("new") !== "1") return;
    handledNewRef.current = true;
    void newSession();
  }, [searchParams]);

  async function removeSessionConfirmed() {
    if (!deleteTarget || deletingSession) return;
    setDeletingSession(true);
    const target = deleteTarget;
    try {
      await api.deleteChatSession(target.id);
      if (target.id === sessionId) await newSession();
      await loadSessions(0, false);
      push("Chat removed.", {
        label: "Undo",
        run: () => {
          void (async () => {
            try {
              await api.restoreChatSession(target.id);
              await loadSessions(0, false);
              await openSession(target.id);
              push("Chat restored.");
            } catch (err) {
              setError(err instanceof Error ? err.message : "Failed to restore chat");
            }
          })();
        },
      });
      void loadRemoved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove chat");
    } finally {
      setDeletingSession(false);
      setDeleteTarget(null);
    }
  }

  async function restoreSession(session: ChatSession) {
    if (restoringId) return;
    setRestoringId(session.id);
    setError(null);
    try {
      await api.restoreChatSession(session.id);
      await Promise.all([loadRemoved(), loadSessions(0, false)]);
      push(`Restored “${session.title ?? "Untitled chat"}”.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to restore chat");
    } finally {
      setRestoringId(null);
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
    // Poll until terminal; backend is authoritative for state. Transient
    // fetch errors must not abandon the poll — that strands the assistant
    // message on "Task created…" until a manual reload.
    let failures = 0;
    for (let i = 0; i < 90; i++) {
      await new Promise((r) => setTimeout(r, 1000));
      let task: Task;
      try {
        task = await api.getTask(taskId);
        failures = 0;
      } catch {
        // Tolerate brief outages (backend restart, network blip); give up
        // only after a sustained streak.
        if (++failures >= 10) return;
        continue;
      }
      try {
        if (TERMINAL.includes(task.status)) {
          let results: TaskResultsResponse | null = null;
          try {
            results = await api.getTaskResults(taskId, { includeFollowups: true });
          } catch {
            results = null;
          }
          // The backend writes the operator-facing summary into the assistant
          // message AFTER the task reaches a terminal state (the summarizer
          // LLM call takes seconds), so a single fetch can race it and return
          // the "Task … created" placeholder. Poll the message until the real
          // summary lands, then stop.
          const isPlaceholder = (c?: string) => !c || /^Task \S+ (created|failed)/.test(c);
          for (let j = 0; j < 30; j++) {
            try {
              if (sessionIdRef.current) {
                const fresh = await api.listChatMessages(sessionIdRef.current);
                const updated = fresh.find((f) => f.id === messageId);
                setMessages((prev) =>
                  prev.map((m) => {
                    const up = fresh.find((f) => f.id === m.id);
                    return up ? { ...m, content: up.content } : m;
                  })
                );
                if (!isPlaceholder(updated?.content)) break;
              } else {
                break;
              }
            } catch {
              /* summary refresh is best-effort */
            }
            await new Promise((r) => setTimeout(r, 1000));
          }
          setMessages((prev) =>
            prev.map((m) =>
              m.id === messageId
                                        ? {
                            ...m,
                            taskStatus: task.status,
                            taskError: task.error_message ?? task.error_code ?? null,
                            taskResults: results,
                            expanded: false,
                          }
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
        /* state update failed; next tick retries */
      }
    }
  }, [loadSessions]);

  const finalizeTask = useCallback(
    async (taskId: string, messageId: string, streamedResults: TaskResultsResponse | null) => {
      let results: TaskResultsResponse | null = streamedResults;
      if (!results) {
        try {
          results = await api.getTaskResults(taskId, { includeFollowups: true });
        } catch {
          results = null;
        }
      }
      const task = await api.getTask(taskId).catch(() => null);
      const isPlaceholder = (c?: string) => !c || /^Task \S+ (created|failed)/.test(c);
      for (let j = 0; j < 30; j++) {
        try {
          if (sessionIdRef.current) {
            const fresh = await api.listChatMessages(sessionIdRef.current);
            const updated = fresh.find((f) => f.id === messageId);
            setMessages((prev) =>
              prev.map((m) => {
                const up = fresh.find((f) => f.id === m.id);
                return up ? { ...m, content: up.content } : m;
              })
            );
            if (!isPlaceholder(updated?.content)) break;
          } else {
            break;
          }
        } catch {
          /* summary refresh is best-effort */
        }
        await new Promise((r) => setTimeout(r, 1000));
      }
      setMessages((prev) =>
        prev.map((m) =>
          m.id === messageId
            ? {
                ...m,
                taskStatus: task?.status ?? "SUCCESS",
                taskError: task?.error_message ?? task?.error_code ?? null,
                taskResults: results,
                expanded: false,
              }
            : m
        )
      );
    },
    []
  );

  /**
   * Watch a task to completion: try the SSE stream first (live status
   * updates without polling); on stream failure fall back to the 1s poll.
   * The terminal-state handling (results fetch + summary refresh) is shared
   * with pollTask via finalizeTask.
   */
  const watchTask = useCallback(
    (taskId: string, messageId: string) => {
      const sid = sessionIdRef.current;
      if (!sid || !("EventSource" in window)) {
        void pollTask(taskId, messageId);
        return;
      }
      let fellBack = false;
      let sawEvent = false;
      let watchdog: ReturnType<typeof setTimeout> | null = null;
      const armWatchdog = () => {
        if (watchdog) clearTimeout(watchdog);
        watchdog = setTimeout(() => {
          // No stream activity at all (proxy buffering, dead connection):
          // fall back to polling. Active streams reset this on every event.
          if (!sawEvent) fallback();
        }, 10000);
      };
      const fallback = () => {
        if (fellBack) return;
        fellBack = true;
        if (watchdog) clearTimeout(watchdog);
        void pollTask(taskId, messageId);
      };
      try {
        const dispose = api.streamChatSession(sid, {
          onTask: (ev) => {
            sawEvent = true;
            armWatchdog();
            if (ev.task_id !== taskId) return;
            setMessages((prev) =>
              prev.map((m) => (m.id === messageId ? { ...m, taskStatus: ev.status } : m))
            );
          },
          onFollowup: (ev) => {
            sawEvent = true;
            armWatchdog();
            if (ev.parent_task_id !== taskId) return;
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== messageId) return m;
                const existing = m.followupSteps ?? [];
                const idx = existing.findIndex((s) => s.task_id === ev.task_id);
                const next =
                  idx >= 0
                    ? existing.map((s, i) => (i === idx ? ev : s))
                    : [...existing, ev];
                return { ...m, followupSteps: next };
              })
            );
          },
          onDone: async (ev) => {
            dispose();
            if (watchdog) clearTimeout(watchdog);
            if (ev.task_id !== taskId) return;
            const bundledResults: TaskResultsResponse = {
              task_id: taskId,
              summary: {
                results: ev.results.length,
                succeeded: ev.results.filter((r) => r.status === "SUCCESS").length,
                failed: ev.results.filter((r) => r.status === "FAILED").length,
              },
              items: ev.results,
              followups: ev.followups ?? [],
            };
            await finalizeTask(taskId, messageId, bundledResults);
            loadSessions(0, false);
            setTimeout(() => loadSessions(0, false), 4000);
          },
          onError: fallback,
        });
        armWatchdog();
      } catch {
        fallback();
      }
    },
    [pollTask, loadSessions, finalizeTask]
  );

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
        next.push({ ...resp.assistant_message, taskStatus: resp.task?.status, expanded: false });
      }
      setMessages((prev) => [...prev, ...next]);
      setLastSent(content.trim());
      setInput("");
      try {
        localStorage.removeItem("nc-chat-draft");
      } catch {
        /* draft clear is best-effort */
      }
      // Only a fresh send scrolls to the bottom — loading history doesn't.
      bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
      loadSessions(0, false);
      if (resp.task && resp.assistant_message) {
        void watchTask(resp.task.id, resp.assistant_message.id);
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

  async function stopTask(taskId: string) {
    if (stoppingTaskId) return;
    setStoppingTaskId(taskId);
    setError(null);
    try {
      await api.cancelTask(taskId);
      push("Stop requested. The task will end soon.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not stop the task");
    } finally {
      setStoppingTaskId(null);
    }
  }

  async function copyResults(items: TaskResultsResponse["items"]) {
    try {
      await navigator.clipboard.writeText(resultsToText(items));
      push("Results copied.");
    } catch {
      setError("Copy failed. Your browser blocked clipboard access.");
    }
  }

  const filteredSessions = sessionQuery.trim()
    ? sessions.filter((s) => (s.title ?? "").toLowerCase().includes(sessionQuery.trim().toLowerCase()))
    : sessions;
  const sessionGroups: { label: string; items: ChatSession[] }[] = [];
  {
    const now = Date.now();
    const startOfToday = new Date();
    startOfToday.setHours(0, 0, 0, 0);
    const buckets: { label: string; items: ChatSession[] }[] = [
      { label: "Today", items: [] },
      { label: "Yesterday", items: [] },
      { label: "Earlier this week", items: [] },
      { label: "Older", items: [] },
    ];
    for (const s of filteredSessions) {
      const t = s.created_at ? new Date(s.created_at).getTime() : 0;
      if (t >= startOfToday.getTime()) buckets[0].items.push(s);
      else if (t >= startOfToday.getTime() - 86400000) buckets[1].items.push(s);
      else if (now - t < 7 * 86400000) buckets[2].items.push(s);
      else buckets[3].items.push(s);
    }
    sessionGroups.push(...buckets.filter((b) => b.items.length > 0));
  }
  const firstQuickDevice = quickDevices[0]?.hostname;

  return (
    <div className="chat-layout">
      <aside>
        <button
          className="btn btn-secondary w-full mb-3"
          
          onClick={newSession}
        >
          + New chat
        </button>
        <input
          className="input"
          placeholder="Search chats…"
          aria-label="Search chats"
          value={sessionQuery}
          onChange={(e) => setSessionQuery(e.target.value)}
          style={{ marginBottom: 10 }}
        />
        <div
          ref={sidebarRef}
          className="card sessions-card"
        >
          {sessionGroups.map((group) => (
            <div key={group.label}>
              <div className="session-group-heading">{group.label}</div>
              {group.items.map((s) => (
            <div
              key={s.id}
              onClick={() => openSession(s.id)}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && openSession(s.id)}
              className={`session-row${s.id === sessionId ? " active" : ""}`}
            >
              {renaming === s.id ? (
                <input
                  className="input input-compact"
                  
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
                    className="session-row-title"
                  >
                    {s.title ?? "Untitled chat"}
                    <div className="small muted">{relativeTime(s.created_at)}</div>
                  </span>
                  <span className="session-row-actions">
                    <button
                      aria-label={`Rename chat ${s.title ?? s.id.slice(0, 8)}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        setRenaming(s.id);
                        setRenameText(s.title ?? "");
                      }}
                      className="icon-btn"
                    >
                      &#9998;
                    </button>
                    <button
                      aria-label={`Remove chat ${s.title ?? s.id.slice(0, 8)}`}
                      onClick={(e) => { e.stopPropagation(); setDeleteTarget(s); }}
                      className="icon-btn"
                    >
                      &#10005;
                    </button>
                  </span>
                </>
              )}
            </div>
              ))}
            </div>
          ))}
          {sessions.length < sessionsTotal && (
            <button
              className="btn btn-secondary w-full mt-2"
              
              onClick={() => loadSessions(sessionsOffset, true)}
            >
              Load more ({sessionsTotal - sessions.length} remaining)
            </button>
          )}
          <div className="removed-toggle">
            <button
              type="button"
              className="small link link-btn"
              aria-expanded={showRemoved}
              onClick={() => {
                const next = !showRemoved;
                setShowRemoved(next);
                if (next) void loadRemoved();
              }}
            >
              {showRemoved ? "Hide recently removed ▾" : "Recently removed ▸"}
            </button>
            {showRemoved && (
              <input
                className="input input-compact"
                placeholder="Search removed chats…"
                aria-label="Search removed chats"
                value={removedQuery}
                onChange={(event) => setRemovedQuery(event.target.value)}
              />
            )}
            {showRemoved &&
              removed.filter((s) =>
                (s.title ?? "").toLowerCase().includes(removedQuery.trim().toLowerCase())
              ).length === 0 && (
                <p className="small muted">
                  {loadingRemoved ? "Loading…" : "No removed chats match."}
                </p>
              )}
            {showRemoved &&
              removed
                .filter((s) =>
                  (s.title ?? "").toLowerCase().includes(removedQuery.trim().toLowerCase())
                )
                .map((s) => (
                <div key={s.id} className="removed-row">
                  <span>{s.title ?? "Untitled chat"}</span>
                  <button
                    type="button"
                    className="btn btn-secondary btn-compact"
                    disabled={restoringId === s.id}
                    onClick={() => void restoreSession(s)}
                  >
                    {restoringId === s.id ? "Restoring…" : "Restore"}
                  </button>
                </div>
              ))}
            {showRemoved && removed.length < removedTotal && (
              <button
                type="button"
                className="small link link-btn"
                disabled={loadingRemoved}
                onClick={() => void loadRemoved(removed.length)}
              >
                {loadingRemoved
                  ? "Loading…"
                  : `Load more removed (${removedTotal - removed.length})`}
              </button>
            )}
          </div>
        </div>
      </aside>

      <div className="chat-wrap">
        {messages.length === 0 && (
          <>
            <section className="hero hero-compact">
              <h1>Netcomply Chat</h1>
              <p>Ask questions about your network. Writes always produce a reviewable plan.</p>
            </section>
            <div className="quick-actions">
              <div className="card quick" onClick={() => setInput("Show me down interfaces on HQ switches")}>
                <div aria-hidden="true">&#129513;</div>
                <h3>Find unused ports</h3>
                <p>Check for access ports that are down.</p>
              </div>
              <div className="card quick" onClick={() => setInput(`Show device facts for ${firstQuickDevice ?? "a device"}`)}>
                <div aria-hidden="true">&#128187;</div>
                <h3>Show device info</h3>
                <p>{firstQuickDevice ? `Facts for ${firstQuickDevice}.` : "Facts, version, and details."}</p>
              </div>
              <div className="card quick" onClick={() => setInput(`Run show interfaces status on ${firstQuickDevice ?? "a device"}`)}>
                <div aria-hidden="true">&#128736;</div>
                <h3>Run a custom command</h3>
                <p>Approved show commands only.</p>
              </div>
            </div>
          </>
        )}

        {error && (
          <ErrorAlert message={error} onRetry={() => { setError(null); void loadSessions(0, false); }} />
        )}

        <div aria-live="polite">
          {messages.map((m) => (
            <div key={m.id} className={`msg ${m.role === "user" ? "user" : ""}`}>
              <div className={m.role === "user" ? "avatar" : "logo"} aria-hidden="true">
                {m.role === "user" ? userInitials : "N"}
              </div>
              <div className="bubble">
                {m.role === "assistant" ? <Markdown text={m.content} /> : m.content}
                {m.task_id && (
                  <p className="small muted mt-15 mb-0">
                    {m.taskStatus && !TERMINAL.includes(m.taskStatus) ? (
                      <>
                        <span className="status blue">
                          <span className="pulse" aria-hidden="true" /> {STAGE_TEXT[m.taskStatus] ?? statusLabel(m.taskStatus)}
                        </span>{" "}
                        <button
                          type="button"
                          className="btn btn-secondary btn-compact chat-stop-btn"
                          disabled={stoppingTaskId === m.task_id}
                          onClick={() => void stopTask(m.task_id as string)}
                        >
                          {stoppingTaskId === m.task_id ? "Stopping…" : "Stop"}
                        </button>
                      </>
                    ) : m.taskStatus ? (
                      <>
                        <span className={statusBadge(m.taskStatus)}>{statusLabel(m.taskStatus)}</span>{" "}
                        {m.taskStatus === "FAILED" && (
                          <span className="small muted">
                            {m.taskError ? `${m.taskError}. ` : "No reason was recorded. "}
                            Change the request and send it again.
                          </span>
                        )}{" "}
                        <Link className="link" href={`/tasks/${m.task_id}`}>
                          details &rarr;
                        </Link>
                      </>
                    ) : null}
                  </p>
                )}
                {m.followupSteps && m.followupSteps.length > 0 && m.taskStatus && !TERMINAL.includes(m.taskStatus) && (
                  <div className="small muted mt-1">
                    {m.followupSteps.map((step) => (
                      <div key={step.task_id}>
                        Round {step.round}: {step.capabilities.join(", ")} ({statusLabel(step.status)})
                      </div>
                    ))}
                  </div>
                )}
                {m.taskResults && (m.taskResults.items.length > 0 || (m.taskResults.followups?.length ?? 0) > 0) && (
                  <div className="mt-15">
                    <button
                      className="small link link-btn"
                      
                      onClick={() =>
                        setMessages((prev) =>
                          prev.map((x) =>
                            x.id === m.id ? { ...x, expanded: !(x.expanded ?? false) } : x
                          )
                        )
                      }
                    >
                      {(m.expanded ?? false)
                        ? "Hide results ▾"
                        : `${m.taskResults.items.length} result(s)` +
                          ((m.taskResults.followups?.length ?? 0) > 0
                            ? ` + ${m.taskResults.followups?.length} follow-up(s) ▸`
                            : " ▸")}
                    </button>{" "}
                    <button
                      type="button"
                      className="small link link-btn"
                      onClick={() => void copyResults(m.taskResults?.items ?? [])}
                    >
                      Copy results
                    </button>{" "}
                    <button
                      type="button"
                      className="small link link-btn"
                      onClick={() => downloadText("chat-results.csv", resultsToCsv(m.taskResults?.items ?? []))}
                    >
                      Download CSV
                    </button>
                    {(m.expanded ?? false) && (
                      <>
                        {m.taskResults.items.map((item) => (
                          <TaskResultView key={item.id} item={item} />
                        ))}
                        {(m.taskResults.followups ?? []).map((fg) => (
                          <div key={fg.task_id} className="mt-3">
                            <div className="small muted mb-1">
                              Follow-up round {fg.round} &middot;{" "}
                              <span className="mono">{fg.capabilities.join(", ")}</span>
                              {fg.reason ? ` — ${fg.reason}` : ""}
                            </div>
                            {fg.items.map((item) => (
                              <TaskResultView key={item.id} item={item} />
                            ))}
                          </div>
                        ))}
                      </>
                    )}
                  </div>
                )}
              </div>
            </div>
          ))}
          <div ref={bottomRef} />
        </div>

        <div className="chat-input mt-6">
          <textarea
            className="input resize-y"
            aria-label="Network request"
            placeholder="Ask Netcomply… (Enter to send, Shift+Enter for a new line, ↑ to edit last)"
            value={input}
            rows={Math.min(6, Math.max(2, input.split("\n").length))}
            onChange={(e) => {
              setInput(e.target.value);
              try {
                localStorage.setItem("nc-chat-draft", e.target.value);
              } catch {
                /* draft save is best-effort */
              }
            }}
            onKeyDown={onInputKeyDown}
            disabled={sending}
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
      <ConfirmDialog
        open={deleteTarget !== null}
        title="Remove this chat?"
        effect="The conversation is removed from your list. The audit trail is preserved."
        confirmLabel="Remove chat"
        danger
        busy={deletingSession}
        onConfirm={() => void removeSessionConfirmed()}
        onCancel={() => setDeleteTarget(null)}
      />
    </div>
  );
}

export default function ChatPage() {
  return (
    <Suspense fallback={null}>
      <ChatPageInner />
    </Suspense>
  );
}
