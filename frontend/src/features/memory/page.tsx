"use client";

import { useCallback, useEffect, useState } from "react";
import { Card } from "@/shared/ui/Card";
import { Button } from "@/shared/ui/Button";
import { Badge } from "@/shared/ui/Badge";
import { Input } from "@/shared/ui/Input";
import { Skeleton } from "@/shared/ui/Skeleton";
import {
  longTermMemory,
  episodicMemory,
  preferences,
  type LTMEntry,
  type EpisodicMemory,
  type PreferenceEntry,
} from "@/features/memory/api";
import { ContextPreviewCard } from "./ContextPreviewCard";
import { KnowledgeEntriesCard } from "./KnowledgeEntriesCard";

const CATEGORY_ORDER = [
  "preference",
  "fact",
  "pattern",
  "correction",
  "context",
  "personality",
];

const CATEGORY_LABEL: Record<string, string> = {
  preference: "Preferences",
  fact: "Facts",
  pattern: "Patterns",
  correction: "Corrections",
  context: "Context",
  personality: "Personality",
};

function MemoryRow({
  title,
  content,
  meta,
  onDelete,
}: {
  title: string;
  content: string;
  meta: string;
  onDelete?: () => void;
}) {
  return (
    <div className="flex items-start justify-between gap-3 border-b border-border-subtle py-3 last:border-b-0">
      <div className="min-w-0">
        <p className="truncate text-sm font-medium text-text-primary">{title}</p>
        <p className="mt-0.5 text-xs text-text-secondary">{content}</p>
        <p className="mt-1 font-mono text-[0.625rem] uppercase tracking-wider text-text-muted">
          {meta}
        </p>
      </div>
      {onDelete && (
        <Button variant="danger" size="sm" onClick={onDelete} aria-label={`Delete ${title}`}>
          Delete
        </Button>
      )}
    </div>
  );
}

function PreferenceRow({
  pref,
  onSave,
  onDelete,
}: {
  pref: PreferenceEntry;
  onSave: (value: string) => void;
  onDelete: () => void;
}) {
  const [value, setValue] = useState(pref.value);
  const [editing, setEditing] = useState(false);

  return (
    <div className="flex items-start justify-between gap-3 border-b border-border-subtle py-3 last:border-b-0">
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium text-text-primary">
          {pref.key.replace(/_/g, " ")}
        </p>
        {editing ? (
          <div className="mt-1.5 flex items-center gap-2">
            <Input
              value={value}
              onChange={(e) => setValue(e.target.value)}
              aria-label={`Value for ${pref.key}`}
            />
            <Button
              size="sm"
              onClick={() => {
                onSave(value);
                setEditing(false);
              }}
            >
              Save
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        ) : (
          <p className="mt-0.5 text-xs text-text-secondary">{pref.value}</p>
        )}
        <p className="mt-1 font-mono text-[0.625rem] uppercase tracking-wider text-text-muted">
          {pref.kind} · confidence {pref.confidence.toFixed(2)} · {pref.source ?? "learned"}
        </p>
      </div>
      <div className="flex shrink-0 gap-1.5">
        {!editing && (
          <Button size="sm" variant="ghost" onClick={() => setEditing(true)}>
            Edit
          </Button>
        )}
        <Button
          variant="danger"
          size="sm"
          onClick={onDelete}
          aria-label={`Delete ${pref.key}`}
        >
          Delete
        </Button>
      </div>
    </div>
  );
}

export default function MemoryPage() {
  const [grouped, setGrouped] = useState<Record<string, LTMEntry[]> | null>(null);
  const [episodic, setEpisodic] = useState<EpisodicMemory[]>([]);
  const [prefs, setPrefs] = useState<PreferenceEntry[]>([]);
  const [stats, setStats] = useState<{
    total: number;
    active: number;
    by_category: Record<string, number>;
    avg_confidence: number;
  } | null>(null);
  const [query, setQuery] = useState("");
  const [searchHits, setSearchHits] = useState<{ ltm: LTMEntry[]; episodic: EpisodicMemory[] } | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ltm, ep, st, pr] = await Promise.all([
        longTermMemory.list(),
        episodicMemory.list({ limit: 20 }),
        longTermMemory.stats(),
        preferences.list(),
      ]);
      setGrouped(ltm.grouped ?? {});
      setEpisodic(ep.memories ?? []);
      setStats(st);
      setPrefs((pr ?? []).filter((p) => p.is_active !== false));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load memory");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const onDelete = useCallback(
    async (id: number) => {
      try {
        await longTermMemory.delete(id);
        await load();
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to delete memory");
      }
    },
    [load],
  );

  const onSearch = useCallback(async () => {
    const term = query.trim().toLowerCase();
    if (!term) {
      setSearchHits(null);
      return;
    }
    try {
      // Episodic memories are searched server-side; long-term entries are
      // already loaded, so they are matched here.
      const res = await episodicMemory.search({ query: query.trim(), limit: 20 });
      const ltmHits = Object.values(grouped ?? {})
        .flat()
        .filter(
          (entry) =>
            entry.content.toLowerCase().includes(term) ||
            entry.title.toLowerCase().includes(term),
        );
      setSearchHits({ ltm: ltmHits, episodic: res.results ?? [] });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Search failed");
    }
  }, [query, grouped]);

  if (loading) {
    return (
      <div className="space-y-4 p-6">
        <Skeleton className="h-6 w-40" />
        <Skeleton className="h-32 w-full" />
        <Skeleton className="h-24 w-full" />
      </div>
    );
  }

  return (
    <div className="space-y-6 p-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-headline font-semibold text-text-primary">Memory</h1>
          <p className="mt-1 text-sm text-text-muted">
            What Cortex has learned about you, and what you can correct.
          </p>
        </div>
        {stats && (
          <div className="flex gap-2">
            <Badge variant="default">{stats.active} active</Badge>
            <Badge variant="success">{stats.total} total</Badge>
            {episodic.length > 0 && (
              <Badge variant="warning">{episodic.length} episodes</Badge>
            )}
          </div>
        )}
      </header>

      {error && (
        <Card className="border-danger/30 p-3">
          <p className="text-xs text-danger">{error}</p>
        </Card>
      )}

      <ContextPreviewCard />

      <Card className="p-4">
        <div className="flex gap-2">
          <Input
            placeholder="Search memory…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") onSearch();
            }}
          />
          <Button size="sm" onClick={onSearch}>
            Search
          </Button>
        </div>
        {searchHits && (
          <div className="mt-3">
            {searchHits.ltm.length === 0 && searchHits.episodic.length === 0 ? (
              <p className="text-xs text-text-muted">No matches.</p>
            ) : (
              <>
                {searchHits.ltm.map((entry) => (
                  <MemoryRow
                    key={`ltm-${entry.id}`}
                    title={entry.title}
                    content={entry.content}
                    meta={`${entry.category} · confidence ${entry.confidence.toFixed(2)}`}
                  />
                ))}
                {searchHits.episodic.map((memory) => (
                  <MemoryRow
                    key={`ep-${memory.id}`}
                    title={memory.context?.title ?? "Episode"}
                    content={memory.content}
                    meta={`episode · importance ${memory.importance?.toFixed(2) ?? "0.50"}`}
                  />
                ))}
              </>
            )}
          </div>
        )}
      </Card>

      {prefs.length > 0 && (
        <Card className="p-4">
          <div className="mb-1 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-text-primary">Learned preferences</h2>
            <Badge>{prefs.length}</Badge>
          </div>
          {prefs.map((pref) => (
            <PreferenceRow
              key={`pref-${pref.id}`}
              pref={pref}
              onSave={async (value) => {
                try {
                  await preferences.update(pref.id, { value });
                  await load();
                } catch (err) {
                  setError(
                    err instanceof Error ? err.message : "Failed to update preference",
                  );
                }
              }}
              onDelete={async () => {
                try {
                  await preferences.remove(pref.id);
                  await load();
                } catch (err) {
                  setError(
                    err instanceof Error ? err.message : "Failed to delete preference",
                  );
                }
              }}
            />
          ))}
        </Card>
      )}

      <KnowledgeEntriesCard onChanged={load} />

      {CATEGORY_ORDER.map((category) => {
        const entries = grouped?.[category] ?? [];
        if (entries.length === 0) return null;
        return (
          <Card key={category} className="p-4">
            <div className="mb-1 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-text-primary">
                {CATEGORY_LABEL[category] ?? category}
              </h2>
              <Badge>{entries.length}</Badge>
            </div>
            {entries.map((entry) => (
              <MemoryRow
                key={entry.id}
                title={entry.title}
                content={entry.content}
                meta={`${entry.category} · confidence ${entry.confidence.toFixed(2)} · ${
                  entry.source ?? "learned"
                }`}
                onDelete={() => onDelete(entry.id)}
              />
            ))}
          </Card>
        );
      })}

      {episodic.length > 0 && (
        <Card className="p-4">
          <div className="mb-1 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-text-primary">Recent episodes</h2>
            <Badge>{episodic.length}</Badge>
          </div>
          {episodic.map((memory) => (
            <MemoryRow
              key={memory.id}
              title={memory.context?.title ?? "Episode"}
              content={memory.content}
              meta={`importance ${memory.importance?.toFixed(2) ?? "0.50"}`}
              onDelete={async () => {
                try {
                  await episodicMemory.delete(memory.id);
                  await load();
                } catch (err) {
                  setError(
                    err instanceof Error ? err.message : "Failed to delete episode",
                  );
                }
              }}
            />
          ))}
        </Card>
      )}

      {!loading && !Object.values(grouped ?? {}).some((g) => g.length > 0) && episodic.length === 0 && (
        <Card className="p-6 text-center">
          <p className="text-sm text-text-muted">
            Nothing learned yet. Have a normal conversation — Cortex picks up durable
            preferences, projects and facts on its own.
          </p>
        </Card>
      )}
    </div>
  );
}
