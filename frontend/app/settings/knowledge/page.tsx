"use client";

import { useCallback, useEffect, useState } from "react";
import ErrorAlert from "@/components/ErrorAlert";
import LoadingSkeleton from "@/components/LoadingSkeleton";
import { useSettingsIdentity } from "@/components/SettingsAccess";
import {
  api,
  type KnowledgeDocument,
  type KnowledgeSearchHit,
  type KnowledgeSourceType,
} from "@/lib/api";

const SOURCE_LABELS: Record<KnowledgeSourceType, string> = {
  sop: "SOP / Runbook",
  ip_plan: "IP Plan",
  diagram: "Diagram / Topology",
  vendor_note: "Vendor Note",
};

const SOURCE_TYPES: KnowledgeSourceType[] = ["sop", "ip_plan", "diagram", "vendor_note"];

export default function KnowledgeSettingsPage() {
  const identity = useSettingsIdentity();
  const canManage = identity?.permissions.includes("knowledge.manage") ?? false;

  const [docs, setDocs] = useState<KnowledgeDocument[] | null>(null);
  const [selected, setSelected] = useState<KnowledgeDocument | null>(null);
  const [hits, setHits] = useState<KnowledgeSearchHit[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [filterType, setFilterType] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState("");

  // Author / edit form state
  const [editingId, setEditingId] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [sourceType, setSourceType] = useState<KnowledgeSourceType>("sop");
  const [tagsRaw, setTagsRaw] = useState("");
  const [content, setContent] = useState("");
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const res = await api.listKnowledge({ source_type: filterType || undefined });
      setDocs(res.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load knowledge documents");
    }
  }, [filterType]);

  useEffect(() => {
    if (identity !== null) {
      void load();
    }
  }, [identity, load]);

  if (identity === null) return <LoadingSkeleton />;

  const parseTags = (raw: string): string[] =>
    raw
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);

  const resetForm = () => {
    setEditingId(null);
    setTitle("");
    setSourceType("sop");
    setTagsRaw("");
    setContent("");
    setUploadFile(null);
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (editingId) {
        const updated = await api.updateKnowledge(editingId, {
          title: title.trim(),
          source_type: sourceType,
          tags: parseTags(tagsRaw),
          content,
        });
        setSelected(updated);
      } else if (uploadFile) {
        const fd = new FormData();
        fd.append("file", uploadFile);
        if (title.trim()) fd.append("title", title.trim());
        fd.append("source_type", sourceType);
        fd.append("tags", tagsRaw);
        const created = await api.uploadKnowledge(fd);
        setSelected(created);
      } else {
        const created = await api.createKnowledge({
          title: title.trim(),
          source_type: sourceType,
          tags: parseTags(tagsRaw),
          content,
        });
        setSelected(created);
      }
      resetForm();
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save document");
    } finally {
      setBusy(false);
    }
  };

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!searchQuery.trim()) {
      setHits(null);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await api.searchKnowledge(searchQuery.trim(), filterType || undefined);
      setHits(res.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Search failed");
    } finally {
      setBusy(false);
    }
  };

  const openDocument = async (id: string) => {
    setError(null);
    try {
      const detail = await api.getKnowledge(id);
      setSelected(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to open document");
    }
  };

  const startEdit = async (id: string) => {
    setError(null);
    try {
      const detail = await api.getKnowledge(id);
      setSelected(detail);
      setEditingId(detail.id);
      setTitle(detail.title);
      setSourceType(detail.source_type);
      setTagsRaw(detail.tags.join(", "));
      setContent(detail.content ?? "");
      setUploadFile(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load document for editing");
    }
  };

  const handleDelete = async (id: string) => {
    setBusy(true);
    setError(null);
    try {
      await api.deleteKnowledge(id);
      if (selected?.id === id) setSelected(null);
      if (editingId === id) resetForm();
      setConfirmDeleteId(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete document");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stack">
      {error && <ErrorAlert message={error} />}

      <section className="card panel" aria-labelledby="kb-search-heading">
        <div className="flex" style={{ justifyContent: "space-between", alignItems: "center" }}>
          <div>
            <h2 className="card-title" id="kb-search-heading">
              Search Knowledge Base
            </h2>
            <p className="small muted">
              Query indexed SOPs, IP plans, topology notes, and vendor playbooks. Matching snippets
              are automatically supplied to Chat Q&amp;A inside untrusted reference delimiters.
            </p>
          </div>
          <select
            className="input"
            aria-label="Filter by source type"
            value={filterType}
            onChange={(e) => setFilterType(e.target.value)}
            style={{ width: 200 }}
          >
            <option value="">All types</option>
            {SOURCE_TYPES.map((t) => (
              <option key={t} value={t}>
                {SOURCE_LABELS[t]}
              </option>
            ))}
          </select>
        </div>

        <form onSubmit={handleSearch} className="flex mt-3" style={{ gap: 8 }}>
          <input
            className="input"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search subnets (e.g. 10.50.0.0/16), VLANs, VDOM SOPs, BGP failover..."
            aria-label="Knowledge search query"
            style={{ flex: 1 }}
          />
          <button className="btn btn-primary" type="submit" disabled={busy || !searchQuery.trim()}>
            Search chunks
          </button>
          {hits !== null && (
            <button
              className="btn btn-secondary"
              type="button"
              onClick={() => {
                setHits(null);
                setSearchQuery("");
              }}
            >
              Clear
            </button>
          )}
        </form>

        {hits !== null && (
          <div className="mt-4 stack">
            <p className="small muted">
              {hits.length === 0
                ? "No matching chunks found."
                : `${hits.length} ranked chunk(s) matched:`}
            </p>
            {hits.map((h) => (
              <article key={h.chunk_id} className="card" style={{ padding: "12px 14px" }}>
                <div className="flex" style={{ justifyContent: "space-between", gap: 8 }}>
                  <div className="flex" style={{ gap: 8, alignItems: "center" }}>
                    <button
                      type="button"
                      className="btn btn-secondary btn-compact"
                      onClick={() => void openDocument(h.document_id)}
                    >
                      {h.title}
                    </button>
                    <span className="badge">{SOURCE_LABELS[h.source_type]}</span>
                    <span className="small muted">chunk #{h.chunk_index + 1}</span>
                  </div>
                  <span className="small muted">score {h.score}</span>
                </div>
                <pre
                  className="small mt-2"
                  style={{ whiteSpace: "pre-wrap", fontFamily: "inherit", margin: 0 }}
                >
                  {h.snippet}
                </pre>
              </article>
            ))}
          </div>
        )}
      </section>

      {canManage && (
        <section className="card panel" aria-labelledby="kb-editor-heading">
          <h2 className="card-title" id="kb-editor-heading">
            {editingId ? "Edit Knowledge Document" : "Add or Upload Knowledge Document"}
          </h2>
          <form onSubmit={handleSave} className="stack mt-3">
            <div className="flex" style={{ gap: 12, flexWrap: "wrap" }}>
              <div style={{ flex: 2, minWidth: 220 }}>
                <label className="small" htmlFor="kb-title">
                  Title
                </label>
                <input
                  id="kb-title"
                  className="input mt-1"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="e.g. Core VRF & Campus IP Plan"
                  required={!uploadFile}
                />
              </div>
              <div style={{ flex: 1, minWidth: 160 }}>
                <label className="small" htmlFor="kb-type">
                  Type
                </label>
                <select
                  id="kb-type"
                  className="input mt-1"
                  value={sourceType}
                  onChange={(e) => setSourceType(e.target.value as KnowledgeSourceType)}
                >
                  {SOURCE_TYPES.map((t) => (
                    <option key={t} value={t}>
                      {SOURCE_LABELS[t]}
                    </option>
                  ))}
                </select>
              </div>
              <div style={{ flex: 1, minWidth: 180 }}>
                <label className="small" htmlFor="kb-tags">
                  Tags (comma-separated)
                </label>
                <input
                  id="kb-tags"
                  className="input mt-1"
                  value={tagsRaw}
                  onChange={(e) => setTagsRaw(e.target.value)}
                  placeholder="fortigate, campus, vlan"
                />
              </div>
            </div>

            {!editingId && (
              <div>
                <label className="small" htmlFor="kb-file">
                  Optional Markdown / Text Upload (.md, .txt, max 512 KB)
                </label>
                <input
                  id="kb-file"
                  type="file"
                  accept=".md,.txt,.json,text/plain,text/markdown"
                  className="input mt-1"
                  onChange={(e) => setUploadFile(e.target.files?.[0] ?? null)}
                />
              </div>
            )}

            {!uploadFile && (
              <div>
                <label className="small" htmlFor="kb-content">
                  Content (Markdown or plain text; automatically chunked and indexed)
                </label>
                <textarea
                  id="kb-content"
                  className="input mt-1"
                  rows={6}
                  value={content}
                  onChange={(e) => setContent(e.target.value)}
                  placeholder="Document subnets, failover procedures, FortiGate VDOM roles, or ASCII/Mermaid diagrams..."
                  required={!uploadFile}
                />
              </div>
            )}

            <div className="flex" style={{ gap: 8 }}>
              <button
                className="btn btn-primary"
                type="submit"
                disabled={busy || (!uploadFile && (!title.trim() || !content.trim()))}
              >
                {editingId ? "Save changes" : uploadFile ? "Upload document" : "Save document"}
              </button>
              {editingId && (
                <button className="btn btn-secondary" type="button" onClick={resetForm}>
                  Cancel edit
                </button>
              )}
            </div>
          </form>
        </section>
      )}

      <section className="card panel" aria-labelledby="kb-list-heading">
        <h2 className="card-title" id="kb-list-heading">
          Indexed Documents ({docs?.length ?? 0})
        </h2>

        {docs !== null && docs.length === 0 && (
          <p className="small muted mt-3">
            No knowledge documents yet. Add an SOP, IP plan, or topology note above.
          </p>
        )}

        {docs !== null && docs.length > 0 && (
          <div className="table-wrap mt-3">
            <table className="table">
              <thead>
                <tr>
                  <th>Title</th>
                  <th>Type</th>
                  <th>Tags</th>
                  <th>Chunks</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {docs.map((doc) => (
                  <tr key={doc.id}>
                    <td>
                      <button
                        type="button"
                        className="btn btn-secondary btn-compact"
                        onClick={() => void openDocument(doc.id)}
                      >
                        {doc.title}
                      </button>
                    </td>
                    <td>
                      <span className="badge">{SOURCE_LABELS[doc.source_type]}</span>
                    </td>
                    <td className="small muted">
                      {doc.tags.length > 0 ? doc.tags.join(", ") : "—"}
                    </td>
                    <td>{doc.chunk_count}</td>
                    <td>
                      <div className="flex" style={{ gap: 6 }}>
                        <button
                          type="button"
                          className="btn btn-secondary btn-compact"
                          onClick={() => void openDocument(doc.id)}
                        >
                          View
                        </button>
                        {canManage && (
                          <>
                            <button
                              type="button"
                              className="btn btn-secondary btn-compact"
                              onClick={() => void startEdit(doc.id)}
                            >
                              Edit
                            </button>
                            {confirmDeleteId === doc.id ? (
                              <>
                                <button
                                  type="button"
                                  className="btn btn-danger btn-compact"
                                  disabled={busy}
                                  onClick={() => void handleDelete(doc.id)}
                                >
                                  Confirm
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-compact"
                                  onClick={() => setConfirmDeleteId(null)}
                                >
                                  Keep
                                </button>
                              </>
                            ) : (
                              <button
                                type="button"
                                className="btn btn-danger btn-compact"
                                onClick={() => setConfirmDeleteId(doc.id)}
                              >
                                Delete
                              </button>
                            )}
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {selected && (
        <section className="card panel" aria-labelledby="kb-detail-heading">
          <div className="flex" style={{ justifyContent: "space-between", alignItems: "center" }}>
            <div>
              <h2 className="card-title" id="kb-detail-heading">
                {selected.title}
              </h2>
              <p className="small muted">
                {SOURCE_LABELS[selected.source_type]} · {selected.chunk_count} chunk(s)
                {selected.tags.length > 0 ? ` · ${selected.tags.join(", ")}` : ""}
              </p>
            </div>
            <button
              type="button"
              className="btn btn-secondary btn-compact"
              onClick={() => setSelected(null)}
            >
              Close
            </button>
          </div>
          <pre
            className="mt-3 small"
            style={{
              whiteSpace: "pre-wrap",
              background: "var(--bg-subtle, rgba(0,0,0,0.04))",
              padding: 12,
              borderRadius: 6,
            }}
          >
            {selected.content ?? selected.preview}
          </pre>
        </section>
      )}
    </div>
  );
}
