"use client";

import { useCallback, useEffect, useState } from "react";
import { Card } from "@/shared/ui/Card";
import { Button } from "@/shared/ui/Button";
import { Badge } from "@/shared/ui/Badge";
import { Input } from "@/shared/ui/Input";
import { knowledgeEntries, type KnowledgeEntry } from "./api";

const EMPTY = { title: "", content: "", category: "", tags: "" };

export function KnowledgeEntriesCard({ onChanged }: { onChanged?: () => void }) {
  const [entries, setEntries] = useState<KnowledgeEntry[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [form, setForm] = useState(EMPTY);
  const [editing, setEditing] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await knowledgeEntries.list({ limit: 50 });
      setEntries(res.entries ?? []);
      setTotal(res.total ?? 0);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load entries");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const resetForm = () => {
    setForm(EMPTY);
    setEditing(null);
  };

  const save = useCallback(async () => {
    if (!form.title.trim() || !form.content.trim()) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const payload = {
        title: form.title.trim(),
        content: form.content.trim(),
        category: form.category.trim() || undefined,
        tags: form.tags
          .split(",")
          .map((t) => t.trim())
          .filter(Boolean),
      };
      if (editing != null) {
        await knowledgeEntries.update(editing, payload);
        setNotice("Entry updated");
      } else {
        await knowledgeEntries.create(payload);
        setNotice("Entry created");
      }
      resetForm();
      await load();
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save entry");
    } finally {
      setBusy(false);
    }
  }, [form, editing, load, onChanged]);

  const remove = useCallback(
    async (id: number) => {
      setBusy(true);
      setError(null);
      try {
        await knowledgeEntries.delete(id);
        if (editing === id) resetForm();
        await load();
        onChanged?.();
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to delete entry");
      } finally {
        setBusy(false);
      }
    },
    [editing, load, onChanged],
  );

  const reembedAll = useCallback(async () => {
    if (entries.length === 0) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await knowledgeEntries.bulkEmbed(entries.map((e) => e.id));
      setNotice(`Re-embed queued (job ${res.job_id})`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to queue re-embed");
    } finally {
      setBusy(false);
    }
  }, [entries]);

  return (
    <Card className="p-4">
      <div className="mb-1 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-text-primary">Knowledge entries</h2>
        <div className="flex items-center gap-2">
          <Badge>{total}</Badge>
          <Button
            size="sm"
            variant="ghost"
            disabled={busy || entries.length === 0}
            onClick={reembedAll}
          >
            Re-embed all
          </Button>
        </div>
      </div>
      <p className="mb-3 text-xs text-text-muted">
        Notes you write are embedded and searchable alongside your documents.
        Re-embed after changing the embedding model in Settings.
      </p>

      {error && <p className="mb-2 text-xs text-danger">{error}</p>}
      {notice && <p className="mb-2 text-xs text-success">{notice}</p>}

      <div className="space-y-2">
        <Input
          label="Title"
          value={form.title}
          onChange={(e) => setForm({ ...form, title: e.target.value })}
          placeholder="What this entry is about"
        />
        <div>
          <label className="block text-xs font-medium text-text-secondary mb-1.5">
            Content
          </label>
          <textarea
            value={form.content}
            onChange={(e) => setForm({ ...form, content: e.target.value })}
            rows={3}
            placeholder="The fact, note or snippet to remember"
            className="w-full rounded-lg border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary placeholder:text-text-muted focus:border-border-input-focus focus:outline-none focus:ring-1 focus:ring-accent-red/25 motion-safe:transition-colors motion-safe:duration-150"
          />
        </div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <Input
            label="Category"
            value={form.category}
            onChange={(e) => setForm({ ...form, category: e.target.value })}
            placeholder="note"
          />
          <Input
            label="Tags"
            value={form.tags}
            onChange={(e) => setForm({ ...form, tags: e.target.value })}
            placeholder="comma, separated"
          />
        </div>
        <div className="flex items-center justify-end gap-2">
          {editing != null && (
            <Button size="sm" variant="ghost" onClick={resetForm}>
              Cancel
            </Button>
          )}
          <Button
            size="sm"
            onClick={save}
            loading={busy}
            disabled={!form.title.trim() || !form.content.trim()}
          >
            {editing != null ? "Save changes" : "Add entry"}
          </Button>
        </div>
      </div>

      {!loading && entries.length > 0 && (
        <div className="mt-4 border-t border-border-subtle pt-3">
          {entries.map((entry) => (
            <div
              key={entry.id}
              className="flex items-start justify-between gap-3 border-b border-border-subtle py-2.5 last:border-b-0"
            >
              <div className="min-w-0">
                <p className="truncate text-sm font-medium text-text-primary">
                  {entry.title}
                </p>
                <p className="mt-0.5 line-clamp-2 text-xs text-text-secondary">
                  {entry.content}
                </p>
                <p className="mt-1 font-mono text-[0.625rem] uppercase tracking-wider text-text-muted">
                  {entry.category ?? "note"}
                  {entry.tags.length > 0 ? ` · ${entry.tags.join(", ")}` : ""}
                  {entry.embedding_id ? " · embedded" : " · not embedded"}
                </p>
              </div>
              <div className="flex shrink-0 gap-1.5">
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setEditing(entry.id);
                    setForm({
                      title: entry.title,
                      content: entry.content,
                      category: entry.category ?? "",
                      tags: entry.tags.join(", "),
                    });
                  }}
                >
                  Edit
                </Button>
                <Button
                  size="sm"
                  variant="danger"
                  onClick={() => remove(entry.id)}
                  aria-label={`Delete ${entry.title}`}
                >
                  Delete
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
