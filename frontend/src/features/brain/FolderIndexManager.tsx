"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Card } from "@/shared/ui/Card";
import { Button } from "@/shared/ui/Button";
import { Badge } from "@/shared/ui/Badge";
import { Input } from "@/shared/ui/Input";
import { Modal } from "@/shared/ui/Modal";
import { EmptyState } from "@/shared/ui/EmptyState";
import { FolderIcon } from "@/shared/ui/icons";
import { apiFetch } from "@/shared/api/client";
import { cn } from "@/shared/lib/utils";

// ── API ──────────────────────────────────────────────────────────────

export interface IndexedFolder {
  id: number;
  repo_name: string;
  repo_path: string;
  status: string;
  total_files: number;
  total_chunks: number;
  indexed_files?: number;
  documents_indexed?: number;
  document_chunks?: number;
  last_indexed_at: string | null;
}

interface BrowseEntry {
  name: string;
  path: string;
  is_dir: boolean;
  size: number;
  child_dirs: number;
  child_files: number;
}

interface BrowseResponse {
  path: string;
  parent: string | null;
  storage_root: string;
  entries: BrowseEntry[];
}

interface RepoStructure {
  /** The scanner stores these as JSON strings. */
  languages: string | Record<string, number> | string[] | null;
  framework: string | null;
  dependencies: string | string[] | null;
  total_files: number;
  total_lines: number;
  git_branch: string | null;
}

/** The scanner returns JSON-encoded strings for languages and dependencies. */
function parseJsonField(value: unknown): unknown {
  if (typeof value !== "string") return value;
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

function formatLanguages(value: unknown): string {
  const parsed = parseJsonField(value);
  if (Array.isArray(parsed)) return parsed.join(", ");
  if (parsed && typeof parsed === "object") {
    return Object.entries(parsed as Record<string, number>)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 4)
      .map(([name, count]) => `${name} (${count})`)
      .join(", ");
  }
  return typeof parsed === "string" ? parsed : "";
}

const FOLDERS_API = "/awareness/repos";

/** Statuses that mean the background job has finished (one way or another). */
const TERMINAL_STATUSES = ["completed", "failed", "error", "idle"];

interface IndexProgress {
  indexed: number;
  total_files: number;
  errors: number;
}

async function listFolders(): Promise<IndexedFolder[]> {
  // noCache: the list carries the live indexing counters.
  const res = await apiFetch<{ repos: IndexedFolder[] }>(FOLDERS_API, { noCache: true });
  return res.repos ?? [];
}

export function FolderIndexManager({ onChanged }: { onChanged?: () => void }) {
  const [folders, setFolders] = useState<IndexedFolder[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [structures, setStructures] = useState<Record<number, RepoStructure>>({});
  const [progress, setProgress] = useState<Record<number, IndexProgress>>({});

  // Browse dialog state
  const [browseOpen, setBrowseOpen] = useState(false);
  const [browsePath, setBrowsePath] = useState<string | null>(null);
  const [browseData, setBrowseData] = useState<BrowseResponse | null>(null);
  const [browseLoading, setBrowseLoading] = useState(false);
  const [pathInput, setPathInput] = useState("");
  const [adding, setAdding] = useState(false);

  const reload = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setFolders(await listFolders());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load indexed folders");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    reload();
  }, [reload]);

  /**
   * Indexing runs on the backend, so it keeps going when the user switches
   * tabs. Poll the folders that are still working so the progress is visible
   * when they come back — and stop polling once everything is done.
   *
   * The interval is created once and reads the folder list from a ref: making
   * it depend on `folders` made every poll restart the effect, which turned
   * the poll into a tight loop that tripped the API rate limiter.
   */
  const foldersRef = useRef(folders);
  useEffect(() => {
    foldersRef.current = folders;
  }, [folders]);

  useEffect(() => {
    let cancelled = false;
    const tick = async () => {
      if (typeof document !== "undefined" && document.hidden) return;
      const working = foldersRef.current.filter(
        (f) => !TERMINAL_STATUSES.includes(f.status ?? ""),
      );
      if (working.length === 0) return;
      try {
        const next: Record<number, IndexProgress> = {};
        for (const folder of working) {
          const status = await apiFetch<IndexProgress>(
            `${FOLDERS_API}/${folder.id}/status`,
            { noCache: true },
          );
          next[folder.id] = {
            indexed: status.indexed ?? 0,
            total_files: status.total_files ?? 0,
            errors: status.errors ?? 0,
          };
        }
        if (cancelled) return;
        setProgress(next);
        // Refresh the list too — it carries the file/chunk counters.
        const list = await listFolders();
        if (!cancelled) setFolders(list);
      } catch {
        // transient — the next tick retries
      }
    };
    const timer = setInterval(tick, 3000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, []);

  const openBrowse = useCallback(async () => {
    setBrowseOpen(true);
    setBrowseLoading(true);
    try {
      const res = await apiFetch<BrowseResponse>(`${FOLDERS_API}/browse`);
      setBrowseData(res);
      setBrowsePath(res.path);
      setPathInput(res.path);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to browse storage");
    } finally {
      setBrowseLoading(false);
    }
  }, []);

  /** List the contents of *path* — browsing only; it never changes the target. */
  const browseTo = useCallback(async (path: string) => {
    setBrowseLoading(true);
    try {
      const res = await apiFetch<BrowseResponse>(
        `${FOLDERS_API}/browse?path=${encodeURIComponent(path)}`,
      );
      setBrowseData(res);
      setBrowsePath(res.path);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to open folder");
    } finally {
      setBrowseLoading(false);
    }
  }, []);

  /** Open a listed folder: browse into it and make it the indexing target. */
  const openFolder = useCallback(
    async (path: string) => {
      setPathInput(path);
      await browseTo(path);
    },
    [browseTo],
  );

  const addFolder = useCallback(
    async (path: string) => {
      setAdding(true);
      setError(null);
      try {
        const name = path.split("/").filter(Boolean).pop() ?? path;
        const created = await apiFetch<{ repo: { id: number } }>(FOLDERS_API, {
          method: "POST",
          body: { name, path },
        });
        // Index immediately so the folder is searchable straight away.
        await apiFetch(`${FOLDERS_API}/${created.repo.id}/index`, {
          method: "POST",
          body: { force: false },
        });
        setNotice(`Added "${name}" — indexing started.`);
        setBrowseOpen(false);
        await reload();
        onChanged?.();
      } catch (err) {
        const message = err instanceof Error ? err.message : "Failed to add folder";
        if (/already registered/i.test(message)) {
          setNotice(`"${name}" is already indexed.`);
          setBrowseOpen(false);
          await reload();
        } else {
          setError(message);
        }
      } finally {
        setAdding(false);
      }
    },
    [reload, onChanged],
  );

  const indexFolder = useCallback(
    async (folder: IndexedFolder) => {
      setBusyId(folder.id);
      setError(null);
      try {
        await apiFetch(`${FOLDERS_API}/${folder.id}/index`, {
          method: "POST",
          body: { force: false },
        });
        setNotice(`Indexing "${folder.repo_name}"…`);
        await reload();
        onChanged?.();
      } catch (err) {
        setError(err instanceof Error ? err.message : "Index failed");
      } finally {
        setBusyId(null);
      }
    },
    [reload, onChanged],
  );

  const buildGraph = useCallback(
    async (folder: IndexedFolder) => {
      setBusyId(folder.id);
      setError(null);
      try {
        await apiFetch(`${FOLDERS_API}/${folder.id}/graph`, { method: "POST" });
        setNotice(`Knowledge graph rebuilt for "${folder.repo_name}".`);
        await reload();
        onChanged?.();
      } catch (err) {
        setError(err instanceof Error ? err.message : "Graph build failed");
      } finally {
        setBusyId(null);
      }
    },
    [reload, onChanged],
  );

  const removeFolder = useCallback(
    async (folder: IndexedFolder) => {
      setBusyId(folder.id);
      setError(null);
      try {
        await apiFetch(`${FOLDERS_API}/${folder.id}`, { method: "DELETE" });
        setNotice(`Removed "${folder.repo_name}".`);
        await reload();
        onChanged?.();
      } catch (err) {
        setError(err instanceof Error ? err.message : "Remove failed");
      } finally {
        setBusyId(null);
      }
    },
    [reload, onChanged],
  );

  const scanFolder = useCallback(
    async (folder: IndexedFolder) => {
      setBusyId(folder.id);
      setError(null);
      try {
        const structure = await apiFetch<RepoStructure>(
          `${FOLDERS_API}/scan?repo_path=${encodeURIComponent(folder.repo_path)}`,
          { method: "POST" },
        );
        setStructures((prev) => ({ ...prev, [folder.id]: structure }));
        setNotice(`Scanned "${folder.repo_name}".`);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Scan failed");
      } finally {
        setBusyId(null);
      }
    },
    [],
  );

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-title font-semibold text-text-primary">
            Indexed folders
          </h2>
          <p className="text-xs text-text-muted mt-0.5">
            Everything inside these folders is searchable and feeds the knowledge
            graph.
          </p>
        </div>
        <Button size="sm" onClick={openBrowse}>
          Add folder
        </Button>
      </div>

      {error && (
        <div className="rounded-lg border border-danger/20 bg-danger/5 px-3 py-2">
          <p className="text-xs text-danger">{error}</p>
        </div>
      )}
      {notice && (
        <div className="rounded-lg border border-success/20 bg-success/5 px-3 py-2">
          <p className="text-xs text-success">{notice}</p>
        </div>
      )}

      {loading ? (
        <Card className="p-4 text-xs text-text-muted">Loading folders…</Card>
      ) : folders.length === 0 ? (
        <Card className="p-6">
          <EmptyState
            icon={<FolderIcon size={32} className="text-text-muted/40" />}
            title="Nothing indexed yet"
            description="Pick the folders you want Cortex to remember — your notes, projects, documents. Everything inside them becomes searchable."
            action={
              <Button onClick={openBrowse}>
                <FolderIcon size={14} />
                Choose folders
              </Button>
            }
          />
        </Card>
      ) : (
        <div className="space-y-2">
          {folders.map((f) => {
            const files = f.indexed_files ?? f.total_files ?? 0;
            const chunks = (f.document_chunks ?? 0) + (f.total_chunks ?? 0);
            return (
              <Card key={f.id} className="p-4">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <FolderIcon size={14} className="text-text-muted" />
                      <p className="truncate text-sm font-medium text-text-primary">
                        {f.repo_name}
                      </p>
                      <Badge
                        variant={
                          f.status === "completed"
                            ? "success"
                            : f.status === "failed" || f.status === "error"
                              ? "danger"
                              : "warning"
                        }
                      >
                        {f.status}
                      </Badge>
                    </div>
                    <p className="mt-1 truncate font-mono text-[0.625rem] text-text-muted">
                      {f.repo_path}
                    </p>
                    <p className="mt-1 text-xs text-text-secondary">
                      {files} file{files === 1 ? "" : "s"} · {chunks} chunk
                      {chunks === 1 ? "" : "s"}
                      {f.last_indexed_at
                        ? ` · indexed ${new Date(f.last_indexed_at).toLocaleString()}`
                        : ""}
                    </p>
                    {progress[f.id] && (
                      <p className="mt-1 text-[0.625rem] text-accent">
                        indexing… {progress[f.id].indexed}/{progress[f.id].total_files} files
                        {progress[f.id].errors > 0
                          ? ` · ${progress[f.id].errors} errors`
                          : ""}
                      </p>
                    )}
                    {structures[f.id] && (
                      <p className="mt-1 text-[0.625rem] text-text-muted">
                        {(() => {
                          const s = structures[f.id];
                          const langs = formatLanguages(s.languages);
                          return [
                            s.framework ? `framework: ${s.framework}` : "",
                            langs ? `languages: ${langs}` : "",
                            s.git_branch ? `branch: ${s.git_branch}` : "",
                            `${s.total_lines} lines`,
                          ]
                            .filter(Boolean)
                            .join(" · ");
                        })()}
                      </p>
                    )}
                  </div>
                  <div className="flex flex-shrink-0 gap-1.5">
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={busyId === f.id}
                      onClick={() => indexFolder(f)}
                    >
                      {busyId === f.id ? "Working…" : "Index"}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={busyId === f.id}
                      onClick={() => scanFolder(f)}
                    >
                      Scan
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={busyId === f.id}
                      onClick={() => buildGraph(f)}
                    >
                      Graph
                    </Button>
                    <Button
                      size="sm"
                      variant="danger"
                      disabled={busyId === f.id}
                      onClick={() => removeFolder(f)}
                    >
                      Remove
                    </Button>
                  </div>
                </div>
              </Card>
            );
          })}
        </div>
      )}

      <Modal open={browseOpen} onClose={() => setBrowseOpen(false)} title="Choose a folder to index">
        <div className="space-y-3">
          <p className="text-xs text-text-muted">
            Any folder on this machine works — it does not have to be inside
            your storage root. The path below is what gets indexed.
          </p>

          <div className="flex gap-2">
            <Input
              value={pathInput}
              onChange={(e) => setPathInput(e.target.value)}
              placeholder="/home/you/Documents/notes"
              aria-label="Folder path to index"
            />
            <Button
              size="sm"
              variant="ghost"
              disabled={browseLoading || !pathInput.trim()}
              onClick={() => browseTo(pathInput.trim())}
            >
              Browse
            </Button>
          </div>
          <p className="text-[0.625rem] text-text-muted">
            Storage root: {browseData?.storage_root ?? "—"}
            {browsePath ? ` · showing ${browsePath}` : ""}
          </p>

          <div className="max-h-72 overflow-y-auto rounded-lg border border-border-subtle">
            {browseLoading ? (
              <p className="p-3 text-xs text-text-muted">Loading…</p>
            ) : !browseData || browseData.entries.length === 0 ? (
              <p className="p-3 text-xs text-text-muted">No folders here.</p>
            ) : (
              browseData.entries.map((e) => (
                <div
                  key={e.path}
                  className="flex items-center justify-between gap-2 border-b border-border-subtle px-3 py-2 last:border-b-0"
                >
                  <div className="min-w-0">
                    <p className="truncate text-xs text-text-primary">{e.name}</p>
                    {e.is_dir && (
                      <p className="text-[0.625rem] text-text-muted">
                        {e.child_dirs} folders · {e.child_files} files
                      </p>
                    )}
                  </div>
                  {e.is_dir ? (
                    <Button size="sm" variant="ghost" onClick={() => openFolder(e.path)}>
                      Open
                    </Button>
                  ) : (
                    <span className="text-[0.625rem] font-mono text-text-muted">
                      {e.size > 1024 ? `${Math.round(e.size / 1024)} KB` : `${e.size} B`}
                    </span>
                  )}
                </div>
              ))
            )}
          </div>

          <div className="flex items-center justify-between gap-2">
            <Button
              size="sm"
              variant="ghost"
              disabled={!browseData?.parent}
              onClick={() => browseData?.parent && browseTo(browseData.parent)}
            >
              ← Up
            </Button>
            <div className="flex gap-2">
              <Button size="sm" variant="ghost" onClick={() => setBrowseOpen(false)}>
                Cancel
              </Button>
              <Button
                size="sm"
                disabled={adding || !pathInput.trim()}
                onClick={() => addFolder(pathInput.trim())}
              >
                {adding
                  ? "Adding…"
                  : pathInput.trim()
                    ? `Index "${pathInput.trim().split("/").filter(Boolean).pop() ?? pathInput.trim()}"`
                    : "Index this folder"}
              </Button>
            </div>
          </div>
        </div>
      </Modal>
    </div>
  );
}
