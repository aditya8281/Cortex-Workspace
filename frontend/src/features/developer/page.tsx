"use client";

import { useState, useEffect, useCallback } from "react";
import { useAuth } from "@/shared/auth/AuthProvider";
import { useRouter } from "next/navigation";
import { useGSAP } from "@gsap/react";
import gsap from "gsap";
import { CodeIcon, GithubIcon, GlobeIcon, CodeFileIcon, SettingsIcon } from "@/shared/ui/icons";
import { Card } from "@/shared/ui/Card";
import { Button } from "@/shared/ui/Button";
import { Input } from "@/shared/ui/Input";
import { Badge } from "@/shared/ui/Badge";
import { Skeleton } from "@/shared/ui/Skeleton";
import { Modal } from "@/shared/ui/Modal";
import { StatusDot } from "@/shared/ui/StatusDot";
import { apiFetch, getCsrfToken } from "@/shared/api/client";
import { cn } from "@/shared/lib/utils";
import {
  catalog,
  downloads,
  getDefaultModel,
  setDefaultModel,
  type HardwareInfo,
  type FamilySummary,
} from "@/features/models/api";
import { HardwareBar } from "../models/components/HardwareBar";
import { ModelDetailModal } from "../models/components/ModelDetailModal";

gsap.registerPlugin(useGSAP);

// ── Types ────────────────────────────────────────────────────────────────

interface GitHubStatus {
  connected: boolean;
  github_username: string | null;
}

interface GitHubConnectPayload {
  username: string;
  token: string;
}

// ── Tabs ────────────────────────────────────────────────────────────────

type TabKey = "catalog" | "github" | "playground" | "webhooks" | "mcp";

const TABS: { key: TabKey; label: string; icon: React.ReactNode }[] = [
  { key: "catalog", label: "Model Catalog", icon: <CodeIcon size={14} /> },
  { key: "github", label: "GitHub", icon: <GithubIcon size={14} /> },
  { key: "playground", label: "API Playground", icon: <CodeFileIcon size={14} /> },
  { key: "webhooks", label: "Webhooks", icon: <GlobeIcon size={14} /> },
  { key: "mcp", label: "MCP Servers", icon: <SettingsIcon size={14} /> },
];

// ── Loading Skeleton ────────────────────────────────────────────────────

function PageSkeleton() {
  return (
    <div className="max-w-5xl space-y-6">
      <div>
        <Skeleton className="h-6 w-48" />
        <Skeleton className="h-4 w-64 mt-2" />
      </div>
      <div className="flex gap-2">
        <Skeleton className="h-8 w-20 rounded-md" />
        <Skeleton className="h-8 w-20 rounded-md" />
        <Skeleton className="h-8 w-20 rounded-md" />
        <Skeleton className="h-8 w-20 rounded-md" />
        <Skeleton className="h-8 w-20 rounded-md" />
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {Array.from({ length: 6 }).map((_, i) => (
          <div key={i} className="bg-bg-elevated rounded-lg border border-border-subtle p-4 space-y-3">
            <Skeleton className="h-4 w-28" />
            <Skeleton className="h-3 w-16" />
            <Skeleton className="h-3 w-full" />
            <Skeleton className="h-3 w-3/4" />
          </div>
        ))}
      </div>
    </div>
  );
}

// ── Model Picker ────────────────────────────────────────────────────────

function ModelPicker({
  label,
  hint,
  testId,
  models,
  value,
  onSelect,
}: {
  label: string;
  hint: string;
  testId: string;
  models: { model_id: string; display_name: string; capabilities: string[] }[];
  value: string | null;
  onSelect: (modelId: string | null) => void;
}) {
  return (
    <div data-testid={testId}>
      <div className="flex items-center justify-between mb-1.5">
        <p className="text-xs font-medium text-text-secondary">{label}</p>
        {value && (
          <button
            type="button"
            onClick={() => onSelect(null)}
            className="text-[0.625rem] text-text-muted hover:text-text-secondary motion-safe:transition-colors"
          >
            Use server default
          </button>
        )}
      </div>
      <p className="text-[0.625rem] text-text-muted mb-2">{hint}</p>
      {models.length === 0 ? (
        <p className="text-xs text-text-muted">
          No chat model installed. Download one from the Models page.
        </p>
      ) : (
        <div className="space-y-1.5">
          {models.map((m) => {
            const active = value === m.model_id;
            return (
              <button
                key={m.model_id}
                type="button"
                onClick={() => onSelect(m.model_id)}
                className={cn(
                  "w-full flex items-center justify-between gap-3 px-3.5 py-2.5 rounded-lg border text-left",
                  "motion-safe:transition-colors motion-safe:duration-150",
                  active
                    ? "border-accent/40 bg-accent/5"
                    : "border-border-subtle bg-bg-surface hover:border-border-default",
                )}
              >
                <div className="min-w-0">
                  <p className="text-sm font-medium text-text-primary truncate">
                    {m.display_name}
                  </p>
                  <p className="text-[0.625rem] font-mono uppercase tracking-wider text-text-muted">
                    {m.model_id}
                  </p>
                </div>
                {active && <Badge variant="success">Active</Badge>}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

// ── Developer Page ──────────────────────────────────────────────────────

export default function DeveloperPage() {
  const router = useRouter();
  const { user, loading: authLoading } = useAuth();

  const [activeTab, setActiveTab] = useState<TabKey>("catalog");

  // Hardware
  const [hardware, setHardware] = useState<HardwareInfo | null>(null);
  const [hardwareLoading, setHardwareLoading] = useState(true);
  const [hardwareError, setHardwareError] = useState<string | null>(null);

  // GitHub
  const [githubStatus, setGithubStatus] = useState<GitHubStatus | null>(null);
  const [githubLoading, setGithubLoading] = useState(false);
  const [githubUsername, setGithubUsername] = useState("");
  const [githubToken, setGithubToken] = useState("");
  const [githubError, setGithubError] = useState<string | null>(null);
  const [githubConnecting, setGithubConnecting] = useState(false);

  // Playground
  const [playgroundQuery, setPlaygroundQuery] = useState("");
  const [playgroundResult, setPlaygroundResult] = useState<string | null>(null);
  const [playgroundLoading, setPlaygroundLoading] = useState(false);

  // Webhooks
  const [webhooks, setWebhooks] = useState<any[]>([]);
  const [webhooksLoading, setWebhooksLoading] = useState(true);
  const [webhookForm, setWebhookForm] = useState<{ url: string; events: string[] }>({ url: "", events: [] });
  const [webhookCreating, setWebhookCreating] = useState(false);

  // MCP
  const [mcpServers, setMcpServers] = useState<any[]>([]);
  const [mcpLoading, setMcpLoading] = useState(true);
  const [mcpForm, setMcpForm] = useState({ name: "", command: "", args: "", env: {} });
  const [mcpCreating, setMcpCreating] = useState(false);

  // Compare
  const [compareSelectedIds, setCompareSelectedIds] = useState<string[]>([]);

  // Detail modal
  const [detailFamily, setDetailFamily] = useState<FamilySummary | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);

  // GitHub modal
  const [showGitHubModal, setShowGitHubModal] = useState(false);

  // ── Auth redirect ───────────────────────────────────────────────────────

  useEffect(() => {
    if (!authLoading && !user) {
      router.replace("/auth");
    }
  }, [authLoading, user, router]);

  // ── Load hardware on mount ──────────────────────────────────────────────

  const loadHardware = useCallback(() => {
    setHardwareError(null);
    catalog
      .hardware()
      .then(setHardware)
      .catch(() => {
        setHardware(null);
        setHardwareError("Failed to load hardware info");
      })
      .finally(() => setHardwareLoading(false));
  }, []);

  useEffect(() => {
    loadHardware();
  }, [loadHardware]);

  // Load GitHub status
  const loadGithubStatus = useCallback(async () => {
    try {
      const res = await apiFetch<GitHubStatus>("/me/github");
      setGithubStatus(res);
    } catch {
      setGithubStatus({ connected: false, github_username: null });
    }
  }, []);

  useEffect(() => {
    loadGithubStatus();
  }, [loadGithubStatus]);

  // Load webhooks
  const loadWebhooks = useCallback(async () => {
    setWebhooksLoading(true);
    try {
      const res = await apiFetch<{ webhooks: any[] }>("/me/webhooks");
      setWebhooks(res.webhooks ?? []);
    } catch {
      setWebhooks([]);
    } finally {
      setWebhooksLoading(false);
    }
  }, []);

  useEffect(() => {
    if (activeTab === "webhooks") loadWebhooks();
  }, [activeTab, loadWebhooks]);

  // Load MCP servers
  const loadMcpServers = useCallback(async () => {
    setMcpLoading(true);
    try {
      const res = await apiFetch<{ servers: any[] }>("/me/mcp");
      setMcpServers(res.servers ?? []);
    } catch {
      setMcpServers([]);
    } finally {
      setMcpLoading(false);
    }
  }, []);

  useEffect(() => {
    if (activeTab === "mcp") loadMcpServers();
  }, [activeTab, loadMcpServers]);

  const handleConnectGitHub = useCallback(async () => {
    if (!githubUsername.trim() || !githubToken.trim()) return;
    setGithubConnecting(true);
    setGithubError(null);
    try {
      const res = await apiFetch<GitHubStatus>("/me/github", {
        method: "POST",
        body: { username: githubUsername, token: githubToken },
      });
      setGithubStatus(res);
      setGithubUsername("");
      setGithubToken("");
    } catch (err) {
      setGithubError(err instanceof Error ? err.message : "Failed to connect GitHub");
    } finally {
      setGithubConnecting(false);
    }
  }, [githubUsername, githubToken]);

  const handleDisconnectGitHub = useCallback(async () => {
    setGithubConnecting(true);
    try {
      await apiFetch<GitHubStatus>("/me/github", { method: "DELETE" });
      setGithubStatus({ connected: false, github_username: null });
    } catch {
      // ignore
    } finally {
      setGithubConnecting(false);
    }
  }, []);

  const handlePlaygroundRun = useCallback(async () => {
    if (!playgroundQuery.trim()) return;
    setPlaygroundLoading(true);
    setPlaygroundResult(null);
    try {
      const res = await apiFetch<{ result: string }>("/developer/playground/run", {
        method: "POST",
        body: { query: playgroundQuery },
      });
      setPlaygroundResult(res.result);
    } catch (err) {
      setPlaygroundResult(err instanceof Error ? err.message : "Error running query");
    } finally {
      setPlaygroundLoading(false);
    }
  }, [playgroundQuery]);

  const handleCreateWebhook = useCallback(async () => {
    if (!webhookForm.url.trim()) return;
    setWebhookCreating(true);
    try {
      await apiFetch("/me/webhooks", {
        method: "POST",
        body: webhookForm,
      });
      setWebhookForm({ url: "", events: [] });
      loadWebhooks();
    } catch (err) {
      // ignore
    } finally {
      setWebhookCreating(false);
    }
  }, [webhookForm, loadWebhooks]);

  const handleDeleteWebhook = useCallback(async (id: string) => {
    try {
      await apiFetch(`/me/webhooks/${id}`, { method: "DELETE" });
      loadWebhooks();
    } catch {
      // ignore
    }
  }, [loadWebhooks]);

  const handleCreateMcpServer = useCallback(async () => {
    if (!mcpForm.name.trim() || !mcpForm.command.trim()) return;
    setMcpCreating(true);
    try {
      await apiFetch("/me/mcp", {
        method: "POST",
        body: mcpForm,
      });
      setMcpForm({ name: "", command: "", args: "", env: {} });
      loadMcpServers();
    } catch (err) {
      // ignore
    } finally {
      setMcpCreating(false);
    }
  }, [mcpForm, loadMcpServers]);

  const handleDeleteMcpServer = useCallback(async (id: string) => {
    try {
      await apiFetch(`/me/mcp/${id}`, { method: "DELETE" });
      loadMcpServers();
    } catch {
      // ignore
    }
  }, [loadMcpServers]);

  // ── Auth redirect ───────────────────────────────────────────────────────

  useEffect(() => {
    if (!authLoading && !user) {
      router.replace("/auth");
    }
  }, [authLoading, user, router]);

  // ── Auth redirect ───────────────────────────────────────────────────────

  if (authLoading || !user) {
    return (
      <div className="max-w-5xl mx-auto space-y-6">
        <div className="space-y-1">
          <Skeleton className="h-6 w-32" />
          <Skeleton className="h-4 w-56" />
        </div>
        <div className="flex gap-2">
          <Skeleton className="h-8 w-20 rounded-md" />
          <Skeleton className="h-8 w-20 rounded-md" />
          <Skeleton className="h-8 w-20 rounded-md" />
          <Skeleton className="h-8 w-20 rounded-md" />
          <Skeleton className="h-8 w-20 rounded-md" />
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="bg-bg-elevated rounded-lg border border-border-subtle p-4 space-y-3">
              <Skeleton className="h-4 w-28" />
              <Skeleton className="h-3 w-16" />
              <Skeleton className="h-3 w-full" />
              <Skeleton className="h-3 w-3/4" />
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (!user) {
    return null;
  }

  // ── Derived ──────────────────────────────────────────────────────────────

  const compareDisabled = compareSelectedIds.length >= 5;

  // ── Render ───────────────────────────────────────────────────────────────

  return (
    <div className="max-w-5xl mx-auto space-y-6 animate-fade-in">
      {/* Page header */}
      <div>
        <h1 className="text-headline font-semibold text-text-primary">Developer</h1>
        <p className="text-sm text-text-secondary mt-0.5">
          Model catalog, GitHub integration, API playground, webhooks, and MCP servers
        </p>
      </div>

      {/* Hardware bar */}
      <HardwareBar hardware={hardware} loading={hardwareLoading} />

      {hardwareError && (
        <div className="rounded-lg border border-danger/20 bg-danger/5 px-4 py-3 text-sm text-danger">
          {hardwareError}
          <button
            onClick={loadHardware}
            className="ml-2 text-xs font-medium text-danger underline hover:text-danger/80"
          >
            Retry
          </button>
        </div>
      )}

      {/* Tab bar */}
      <div
        className="flex items-center border-b border-border-subtle gap-1"
        role="tablist"
        aria-label="Developer tabs"
      >
        {TABS.map((tab) => {
          const isActive = activeTab === tab.key;
          return (
            <button
              key={tab.key}
              role="tab"
              aria-selected={isActive}
              onClick={() => setActiveTab(tab.key)}
              className={`relative px-4 py-2.5 text-sm font-medium motion-safe:transition-colors -mb-px ${
                isActive
                  ? "text-text-primary"
                  : "text-text-muted hover:text-text-secondary"
              }`}
            >
              <span className="flex items-center gap-1.5">
                {tab.icon}
                {tab.label}
              </span>
              {isActive && (
                <span className="absolute bottom-0 left-2 right-2 h-0.5 rounded-full bg-accent" />
              )}
            </button>
          );
        })}
      </div>

      {/* Tab content */}
      <div role="tabpanel" aria-label={`${activeTab} tab`} className="animate-fade-in" key={activeTab}>
        {activeTab === "catalog" && (
          <div className="space-y-6">
            {/* Stats bar */}
            <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
              <StatCard label="Total Models" value={0} />
              <StatCard label="Families" value={0} />
              <StatCard label="Downloaded" value={0} />
              <StatCard label="Embedding Families" value={0} />
            </div>

            {/* Model catalog */}
            <div>
              <span className="text-label uppercase text-text-muted tracking-wider text-[11px]">
                Model Families
              </span>
              <div className="mt-3">
                <p className="text-sm text-text-muted text-center py-8">
                  Model catalog browser coming in v1.11
                </p>
              </div>
            </div>
          </div>
        )}

        {activeTab === "github" && (
          <div className="space-y-6">
            {/* GitHub Connection Status */}
            <Card className="p-5">
              <h2 className="text-title font-semibold text-text-primary mb-1">
                GitHub Integration
              </h2>
              <p className="text-xs text-text-muted mb-4">
                Connect your GitHub account to enable repository indexing, PR reviews, and code search.
              </p>

              <div className="flex items-center justify-between py-3 px-3.5 rounded-lg bg-bg-surface border border-border-subtle">
                <div className="flex items-center gap-2.5">
                  <StatusDot color={githubStatus?.connected ? "success" : "warning"} pulse={githubStatus?.connected} size="sm" />
                  <div>
                    <p className="text-sm font-medium text-text-primary">
                      {githubStatus?.connected ? "Connected" : "Not Connected"}
                    </p>
                    <p className="text-xs text-text-muted">
                      {githubStatus?.connected
                        ? `Connected as @${githubStatus.github_username}`
                        : "No GitHub account linked"}
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  {githubStatus?.connected ? (
                    <Button
                      variant="danger"
                      size="sm"
                      onClick={handleDisconnectGitHub}
                      loading={githubConnecting}
                    >
                      Disconnect
                    </Button>
                  ) : (
                    <Button
                      variant="neural"
                      size="sm"
                      onClick={() => setShowGitHubModal(true)}
                    >
                      Connect GitHub
                    </Button>
                  )}
                </div>
              </div>
            </Card>

            {/* GitHub Username (if connected) */}
            {githubStatus?.connected && githubStatus.github_username && (
              <Card className="p-5">
                <h3 className="text-title font-semibold text-text-primary mb-1">
                  Connected Account
                </h3>
                <p className="text-xs text-text-muted mb-4">
                  @{githubStatus.github_username}
                </p>
                <div className="flex items-center justify-between py-3 px-3.5 rounded-lg bg-bg-surface border border-border-subtle">
                  <div>
                    <p className="text-sm font-medium text-text-primary">
                      @{githubStatus.github_username}
                    </p>
                    <p className="text-xs text-text-muted">
                      Repositories and PRs will be indexed for search
                    </p>
                  </div>
                </div>
              </Card>
            )}
          </div>
        )}

        {activeTab === "playground" && (
          <div className="space-y-6">
            <div>
              <span className="text-label uppercase text-text-muted tracking-wider text-[11px]">
                API Playground
              </span>
              <p className="text-xs text-text-muted mt-1">
                Test API endpoints directly from the browser
              </p>
            </div>

            <div className="bg-bg-elevated rounded-lg border border-border-subtle p-4 space-y-4">
              <span className="text-label uppercase text-text-muted tracking-wider text-[11px]">
                Try an Endpoint
              </span>
              <div className="flex items-end gap-3 flex-wrap">
                <div className="flex-1 min-w-[200px] space-y-1">
                  <label className="text-xs text-text-muted">Query</label>
                  <textarea
                    value={playgroundQuery}
                    onChange={(e) => setPlaygroundQuery(e.target.value)}
                    placeholder="Enter your query..."
                    rows={3}
                    className="w-full px-3 py-2 rounded-md text-sm font-mono bg-bg-surface border border-border-subtle text-text-primary placeholder:text-text-muted focus:outline-none focus:border-accent/60"
                  />
                </div>
                <button
                  onClick={handlePlaygroundRun}
                  disabled={playgroundLoading || !playgroundQuery.trim()}
                  className="px-3 py-2 rounded-md text-sm font-medium bg-accent text-void hover:bg-accent/90 disabled:opacity-50"
                >
                  {playgroundLoading ? "Running..." : "Run Query"}
                </button>
              </div>
              {playgroundResult && (
                <div className="rounded-lg border border-border-subtle bg-bg-surface p-4 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium text-text-secondary">Result</span>
                    <button
                      onClick={() => setPlaygroundResult(null)}
                      className="text-xs text-text-muted hover:text-text-secondary motion-safe:transition-colors"
                    >
                      Clear
                    </button>
                  </div>
                  <pre className="whitespace-pre-wrap text-sm font-mono text-text-primary bg-bg-elevated p-3 rounded-md overflow-x-auto max-h-96 overflow-y-auto">
                    {playgroundResult}
                  </pre>
                </div>
              )}
            </div>
          </div>
        )}

        {activeTab === "webhooks" && (
          <div className="space-y-6">
            <div className="flex items-center justify-between">
              <span className="text-label uppercase text-text-muted tracking-wider text-[11px]">
                Webhooks
              </span>
              <Button
                size="sm"
                onClick={() => setWebhookForm({ url: "", events: [] })}
                disabled={webhookCreating}
              >
                Add Webhook
              </Button>
            </div>

            {webhooksLoading ? (
              <div className="space-y-3">
                {[1, 2, 3].map((i) => (
                  <Card key={i} className="space-y-3">
                    <Skeleton className="h-4 w-3/4" />
                    <Skeleton className="h-3 w-1/2" />
                    <Skeleton className="h-3 w-1/3" />
                  </Card>
                ))}
              </div>
            ) : webhooks.length === 0 ? (
              <Card className="p-6 text-center">
                <p className="text-sm text-text-muted">
                  No webhooks configured. Add one to receive real-time events.
                </p>
                <Button
                  size="sm"
                  className="mt-3"
                  onClick={() => setWebhookForm({ url: "", events: [] })}
                >
                  Add Webhook
                </Button>
              </Card>
            ) : (
              <div className="space-y-3">
                {webhooks.map((wh) => (
                  <Card key={wh.id} className="p-4 flex items-center justify-between">
                    <div className="flex items-center gap-3">
                      <span className="font-mono text-sm text-text-primary">{wh.url}</span>
                      <span className="text-xs px-2 py-0.5 rounded bg-bg-surface text-text-muted">
                        {wh.events.join(", ")}
                      </span>
                    </div>
                    <Button variant="ghost" size="sm" onClick={() => handleDeleteWebhook(wh.id)}>
                      Delete
                    </Button>
                  </Card>
                ))}
              </div>
            )}

            {/* Create Webhook Modal */}
            <Modal
              open={!!webhookForm.url || webhookCreating}
              onClose={() => setWebhookForm({ url: "", events: [] })}
              title="Create Webhook"
            >
              <div className="space-y-4">
                <Input
                  label="URL"
                  value={webhookForm.url}
                  onChange={(e) => setWebhookForm({ ...webhookForm, url: e.target.value })}
                  placeholder="https://your-server.com/webhook"
                />
                <div className="space-y-2">
                  <label className="text-xs font-medium text-text-secondary">Events</label>
                  <div className="flex flex-wrap gap-2">
                    {["message.created", "conversation.created", "tool.called", "agent.run_started", "agent.run_completed"].map((event) => (
                      <label key={event} className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={webhookForm.events.includes(event)}
                          onChange={(e) => setWebhookForm({
                            ...webhookForm,
                            events: e.target.checked
                              ? [...webhookForm.events, event]
                              : webhookForm.events.filter((e) => e !== event)
                          })}
                        />
                        <span className="text-xs font-mono text-text-secondary">{event}</span>
                      </label>
                    ))}
                  </div>
                </div>
                <div className="flex justify-end gap-2 pt-2">
                  <Button variant="ghost" size="sm" onClick={() => setWebhookForm({ url: "", events: [] })}>
                    Cancel
                  </Button>
                  <Button
                    size="sm"
                    onClick={handleCreateWebhook}
                    loading={webhookCreating}
                    disabled={!webhookForm.url.trim()}
                  >
                    Create Webhook
                  </Button>
                </div>
              </div>
            </Modal>
          </div>
        )}

        {activeTab === "mcp" && (
          <div className="space-y-6">
            <div className="flex items-center justify-between">
              <span className="text-label uppercase text-text-muted tracking-wider text-[11px]">
                MCP Servers
              </span>
              <Button
                size="sm"
                onClick={() => setMcpForm({ name: "", command: "", args: "", env: {} })}
                disabled={mcpCreating}
              >
                Add MCP Server
              </Button>
            </div>

            {mcpLoading ? (
              <div className="space-y-3">
                {[1, 2, 3].map((i) => (
                  <Card key={i} className="space-y-3">
                    <Skeleton className="h-4 w-3/4" />
                    <Skeleton className="h-3 w-full" />
                    <Skeleton className="h-3 w-1/2" />
                  </Card>
                ))}
              </div>
            ) : mcpServers.length === 0 ? (
              <Card className="p-6 text-center">
                <p className="text-sm text-text-muted">
                  No MCP servers configured. Add one to extend Cortex with external tools.
                </p>
                <Button
                  size="sm"
                  className="mt-3"
                  onClick={() => setMcpForm({ name: "", command: "", args: "", env: {} })}
                >
                  Add MCP Server
                </Button>
              </Card>
            ) : (
              <div className="space-y-3">
                {mcpServers.map((server) => (
                  <Card key={server.id} className="p-4 flex items-center justify-between">
                    <div className="flex items-center gap-3">
                      <span className="font-mono text-sm text-text-primary">{server.name}</span>
                      <span className="text-xs px-2 py-0.5 rounded bg-bg-surface text-text-muted">
                        {server.command}
                      </span>
                    </div>
                    <Button variant="ghost" size="sm" onClick={() => handleDeleteMcpServer(server.id)}>
                      Delete
                    </Button>
                  </Card>
                ))}
              </div>
            )}

            {/* Create MCP Server Modal */}
            <Modal
              open={mcpCreating}
              onClose={() => setMcpForm({ name: "", command: "", args: "", env: {} })}
              title="Add MCP Server"
            >
              <div className="space-y-4">
                <Input
                  label="Name"
                  value={mcpForm.name}
                  onChange={(e) => setMcpForm({ ...mcpForm, name: e.target.value })}
                  placeholder="my-mcp-server"
                />
                <Input
                  label="Command"
                  value={mcpForm.command}
                  onChange={(e) => setMcpForm({ ...mcpForm, command: e.target.value })}
                  placeholder="npx"
                />
                <Input
                  label="Args (comma-separated)"
                  value={mcpForm.args}
                  onChange={(e) => setMcpForm({ ...mcpForm, args: e.target.value })}
                  placeholder="-y, @modelcontextprotocol/server-github"
                />
                <div className="space-y-2">
                  <label className="text-xs font-medium text-text-secondary">
                    Environment Variables (JSON)
                  </label>
                  <textarea
                    value={JSON.stringify(mcpForm.env, null, 2)}
                    onChange={(e) => {
                      try {
                        setMcpForm({ ...mcpForm, env: JSON.parse(e.target.value) });
                      } catch {
                        // ignore invalid JSON
                      }
                    }}
                    rows={4}
                    placeholder='{"GITHUB_TOKEN": "ghp_..."}'
                    className="w-full rounded-lg border border-border-default bg-bg-surface px-3 py-2 text-sm font-mono text-text-primary placeholder:text-text-muted focus:border-border-input-focus focus:outline-none motion-safe:transition-colors motion-safe:duration-150 resize-none"
                  />
                </div>
                <div className="flex justify-end gap-2 pt-2">
                  <Button variant="ghost" size="sm" onClick={() => setMcpForm({ name: "", command: "", args: "", env: {} })}>
                    Cancel
                  </Button>
                  <Button
                    size="sm"
                    onClick={handleCreateMcpServer}
                    loading={mcpCreating}
                    disabled={!mcpForm.name.trim() || !mcpForm.command.trim()}
                  >
                    Add MCP Server
                  </Button>
                </div>
              </div>
            </Modal>
          </div>
        )}

        {activeTab === "playground" && (
          <div className="space-y-6">
            <div>
              <span className="text-label uppercase text-text-muted tracking-wider text-[11px]">
                API Playground
              </span>
              <p className="text-xs text-text-muted mt-1">
                Test API endpoints directly from the browser
              </p>
            </div>

            <div className="bg-bg-elevated rounded-lg border border-border-subtle p-4 space-y-4">
              <span className="text-label uppercase text-text-muted tracking-wider text-[11px]">
                Try an Endpoint
              </span>
              <div className="flex items-end gap-3 flex-wrap">
                <div className="flex-1 min-w-[200px] space-y-1">
                  <label className="text-xs text-text-muted">Query</label>
                  <textarea
                    value={playgroundQuery}
                    onChange={(e) => setPlaygroundQuery(e.target.value)}
                    placeholder="Enter your query..."
                    rows={3}
                    className="w-full px-3 py-2 rounded-md text-sm font-mono bg-bg-surface border border-border-subtle text-text-primary placeholder:text-text-muted focus:outline-none focus:border-accent/60"
                  />
                </div>
                <button
                  onClick={handlePlaygroundRun}
                  disabled={playgroundLoading || !playgroundQuery.trim()}
                  className="px-3 py-2 rounded-md text-sm font-medium bg-accent text-void hover:bg-accent/90 disabled:opacity-50"
                >
                  {playgroundLoading ? "Running..." : "Run Query"}
                </button>
              </div>
              {playgroundResult && (
                <div className="rounded-lg border border-border-subtle bg-bg-surface p-4 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium text-text-secondary">Result</span>
                    <button
                      onClick={() => setPlaygroundResult(null)}
                      className="text-xs text-text-muted hover:text-text-secondary motion-safe:transition-colors motion-safe:duration-150"
                    >
                      Clear
                    </button>
                  </div>
                  <pre className="whitespace-pre-wrap text-sm font-mono text-text-primary bg-bg-elevated p-3 rounded-md overflow-x-auto max-h-96 overflow-y-auto">
                    {playgroundResult}
                  </pre>
                </div>
              )}
            </div>
          </div>
        )}

        {activeTab === "webhooks" && (
          <div className="space-y-6">
            <div className="flex items-center justify-between">
              <span className="text-label uppercase text-text-muted tracking-wider text-[11px]">
                Webhooks
              </span>
              <Button
                size="sm"
                onClick={() => setWebhookForm({ url: "", events: [] })}
                disabled={webhookCreating}
              >
                Add Webhook
              </Button>
            </div>

            {webhooksLoading ? (
              <div className="space-y-3">
                {[1, 2, 3].map((i) => (
                  <Card key={i} className="space-y-3">
                    <Skeleton className="h-4 w-3/4" />
                    <Skeleton className="h-3 w-1/2" />
                    <Skeleton className="h-3 w-1/3" />
                  </Card>
                ))}
              </div>
            ) : webhooks.length === 0 ? (
              <Card className="p-6 text-center">
                <p className="text-sm text-text-muted">
                  No webhooks configured. Add one to receive real-time events.
                </p>
                <Button
                  size="sm"
                  className="mt-3"
                  onClick={() => setWebhookForm({ url: "", events: [] })}
                >
                  Add Webhook
                </Button>
              </Card>
            ) : (
              <div className="space-y-3">
                {webhooks.map((wh) => (
                  <Card key={wh.id} className="p-4 flex items-center justify-between">
                    <div className="flex items-center gap-3">
                      <span className="font-mono text-sm text-text-primary">{wh.url}</span>
                      <span className="text-xs px-2 py-0.5 rounded bg-bg-surface text-text-muted">
                        {wh.events.join(", ")}
                      </span>
                    </div>
                    <Button variant="ghost" size="sm" onClick={() => handleDeleteWebhook(wh.id)}>
                      Delete
                    </Button>
                  </Card>
                ))}
              </div>
            )}

            {/* Create Webhook Modal */}
            <Modal
              open={!!webhookForm.url || webhookCreating}
              onClose={() => setWebhookForm({ url: "", events: [] })}
              title="Create Webhook"
            >
              <div className="space-y-4">
                <Input
                  label="URL"
                  value={webhookForm.url}
                  onChange={(e) => setWebhookForm({ ...webhookForm, url: e.target.value })}
                  placeholder="https://your-server.com/webhook"
                />
                <div className="space-y-2">
                  <label className="text-xs font-medium text-text-secondary">Events</label>
                  <div className="flex flex-wrap gap-2">
                    {["message.created", "conversation.created", "tool.called", "agent.run_started", "agent.run_completed"].map((event) => (
                      <label key={event} className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={webhookForm.events.includes(event)}
                          onChange={(e) => setWebhookForm({
                            ...webhookForm,
                            events: e.target.checked
                              ? [...webhookForm.events, event]
                              : webhookForm.events.filter((e) => e !== event)
                          })}
                        />
                        <span className="text-xs font-mono text-text-secondary">{event}</span>
                      </label>
                    ))}
                  </div>
                </div>
                <div className="flex justify-end gap-2 pt-2">
                  <Button variant="ghost" size="sm" onClick={() => setWebhookForm({ url: "", events: [] })}>
                    Cancel
                  </Button>
                  <Button
                    size="sm"
                    onClick={handleCreateWebhook}
                    loading={webhookCreating}
                    disabled={!webhookForm.url.trim()}
                  >
                    Create Webhook
                  </Button>
                </div>
              </div>
            </Modal>
          </div>
        )}

        {activeTab === "mcp" && (
          <div className="space-y-6">
            <div className="flex items-center justify-between">
              <span className="text-label uppercase text-text-muted tracking-wider text-[11px]">
                MCP Servers
              </span>
              <Button
                size="sm"
                onClick={() => setMcpForm({ name: "", command: "", args: "", env: {} })}
                disabled={mcpCreating}
              >
                Add MCP Server
              </Button>
            </div>

            {mcpLoading ? (
              <div className="space-y-3">
                {[1, 2, 3].map((i) => (
                  <Card key={i} className="space-y-3">
                    <Skeleton className="h-4 w-3/4" />
                    <Skeleton className="h-3 w-full" />
                    <Skeleton className="h-3 w-1/2" />
                  </Card>
                ))}
              </div>
            ) : mcpServers.length === 0 ? (
              <Card className="p-6 text-center">
                <p className="text-sm text-text-muted">
                  No MCP servers configured. Add one to extend Cortex with external tools.
                </p>
                <Button
                  size="sm"
                  className="mt-3"
                  onClick={() => setMcpForm({ name: "", command: "", args: "", env: {} })}
                >
                  Add MCP Server
                </Button>
              </Card>
            ) : (
              <div className="space-y-3">
                {mcpServers.map((server) => (
                  <Card key={server.id} className="p-4 flex items-center justify-between">
                    <div className="flex items-center gap-3">
                      <span className="font-mono text-sm text-text-primary">{server.name}</span>
                      <span className="text-xs px-2 py-0.5 rounded bg-bg-surface text-text-muted">
                        {server.command}
                      </span>
                    </div>
                    <Button variant="ghost" size="sm" onClick={() => handleDeleteMcpServer(server.id)}>
                      Delete
                    </Button>
                  </Card>
                ))}
              </div>
            )}

            {/* Create MCP Server Modal */}
            <Modal
              open={mcpCreating}
              onClose={() => setMcpForm({ name: "", command: "", args: "", env: {} })}
              title="Add MCP Server"
            >
              <div className="space-y-4">
                <Input
                  label="Name"
                  value={mcpForm.name}
                  onChange={(e) => setMcpForm({ ...mcpForm, name: e.target.value })}
                  placeholder="my-mcp-server"
                />
                <Input
                  label="Command"
                  value={mcpForm.command}
                  onChange={(e) => setMcpForm({ ...mcpForm, command: e.target.value })}
                  placeholder="npx"
                />
                <Input
                  label="Args (comma-separated)"
                  value={mcpForm.args}
                  onChange={(e) => setMcpForm({ ...mcpForm, args: e.target.value })}
                  placeholder="-y, @modelcontextprotocol/server-github"
                />
                <div className="space-y-2">
                  <label className="text-xs font-medium text-text-secondary">
                    Environment Variables (JSON)
                  </label>
                  <textarea
                    value={JSON.stringify(mcpForm.env, null, 2)}
                    onChange={(e) => {
                      try {
                        setMcpForm({ ...mcpForm, env: JSON.parse(e.target.value) });
                      } catch {
                        // ignore invalid JSON
                      }
                    }}
                    rows={4}
                    placeholder='{"GITHUB_TOKEN": "ghp_..."}'
                    className="w-full rounded-lg border border-border-default bg-bg-surface px-3 py-2 text-sm font-mono text-text-primary placeholder:text-text-muted focus:border-border-input-focus focus:outline-none motion-safe:transition-colors motion-safe:duration-150 resize-none"
                  />
                </div>
                <div className="flex justify-end gap-2 pt-2">
                  <Button variant="ghost" size="sm" onClick={() => setMcpForm({ name: "", command: "", args: "", env: {} })}>
                    Cancel
                  </Button>
                  <Button
                    size="sm"
                    onClick={handleCreateMcpServer}
                    loading={mcpCreating}
                    disabled={!mcpForm.name.trim() || !mcpForm.command.trim()}
                  >
                    Add MCP Server
                  </Button>
                </div>
              </div>
            </Modal>
          </div>
        )}

        {activeTab === "playground" && (
          <div className="space-y-6">
            <div>
              <span className="text-label uppercase text-text-muted tracking-wider text-[11px]">
                API Playground
              </span>
              <p className="text-xs text-text-muted mt-1">
                Test API endpoints directly from the browser
              </p>
            </div>

            <div className="bg-bg-elevated rounded-lg border border-border-subtle p-4 space-y-4">
              <span className="text-label uppercase text-text-muted tracking-wider text-[11px]">
                Try an Endpoint
              </span>
              <div className="flex items-end gap-3 flex-wrap">
                <div className="flex-1 min-w-[200px] space-y-1">
                  <label className="text-xs text-text-muted">Query</label>
                  <textarea
                    value={playgroundQuery}
                    onChange={(e) => setPlaygroundQuery(e.target.value)}
                    placeholder="Enter your query..."
                    rows={3}
                    className="w-full px-3 py-2 rounded-md text-sm font-mono bg-bg-surface border border-border-subtle text-text-primary placeholder:text-text-muted focus:outline-none focus:border-accent/60"
                  />
                </div>
                <button
                  onClick={handlePlaygroundRun}
                  disabled={playgroundLoading || !playgroundQuery.trim()}
                  className="px-3 py-2 rounded-md text-sm font-medium bg-accent text-void hover:bg-accent/90 disabled:opacity-50"
                >
                  {playgroundLoading ? "Running..." : "Run Query"}
                </button>
              </div>
              {playgroundResult && (
                <div className="rounded-lg border border-border-subtle bg-bg-surface p-4 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium text-text-secondary">Result</span>
                    <button
                      onClick={() => setPlaygroundResult(null)}
                      className="text-xs text-text-muted hover:text-text-secondary motion-safe:transition-colors motion-safe:duration-150"
                    >
                      Clear
                    </button>
                  </div>
                  <pre className="whitespace-pre-wrap text-sm font-mono text-text-primary bg-bg-elevated p-3 rounded-md overflow-x-auto max-h-96 overflow-y-auto">
                    {playgroundResult}
                  </pre>
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function StatCard({
  label,
  value,
  variant,
}: {
  label: string;
  value: string | number;
  variant?: "danger" | "success";
}) {
  const valueColor =
    variant === "danger"
      ? "text-danger"
      : variant === "success"
        ? "text-success"
        : "text-text-primary";

  return (
    <div className="bg-bg-elevated rounded-lg border border-border-subtle p-4 space-y-1">
      <span className="text-label uppercase text-text-muted tracking-wider text-[11px]">
        {label}
      </span>
      <p className={`text-title font-medium ${valueColor}`}>{value}</p>
    </div>
  );
}

