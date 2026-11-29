"use client";

import { useEffect, useState, useCallback } from "react";
import { useAuth } from "@/shared/auth/AuthProvider";
import { useRouter } from "next/navigation";

import { Card } from "@/shared/ui/Card";
import { Button } from "@/shared/ui/Button";
import { Input } from "@/shared/ui/Input";
import { Badge } from "@/shared/ui/Badge";
import { StatusDot } from "@/shared/ui/StatusDot";
import { settingsApi, type UserProfile } from "./api";
import { apiFetch } from "@/shared/api/client";
import { Skeleton } from "@/shared/ui/Skeleton";
import { useToast } from "@/shared/ui/Toast";
import { Modal } from "@/shared/ui/Modal";
import { cn } from "@/shared/lib/utils";
import {
  TabBar,
  EmptyState,
  LoadingState,
  EmptyStates,
} from "@/shared/ui/design-system";
import { DocumentIcon, KeyIcon, LockIcon, GithubIcon, UserIcon, AlertTriangleIcon } from "@/shared/ui/icons";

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

export default function SettingsPage() {
  const { user, loading, logout } = useAuth();
  const router = useRouter();

  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [username, setUsername] = useState("");
  const [nickname, setNickname] = useState("");
  const [bio, setBio] = useState("");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [embeddingModel, setEmbeddingModel] = useState<string | null>(null);
  const [embeddingModels, setEmbeddingModels] = useState<
    { model_id: string; display_name: string; capabilities: string[] }[]
  >([]);
  const [defaultModel, setDefaultModel] = useState<string | null>(null);
  const [backgroundModel, setBackgroundModel] = useState<string | null>(null);
  const [chatModels, setChatModels] = useState<
    { model_id: string; display_name: string; capabilities: string[] }[]
  >([]);
  const [vaultLocked, setVaultLocked] = useState(true);
  const [githubStatus, setGithubStatus] = useState<{ connected: boolean; github_username: string | null } | null>(null);
  const [githubLoading, setGithubLoading] = useState(false);
  const [githubUsername, setGithubUsername] = useState("");
  const [githubToken, setGithubToken] = useState("");
  const [githubError, setGithubError] = useState<string | null>(null);
  const [githubConnecting, setGithubConnecting] = useState(false);
  const [showGitHubModal, setShowGitHubModal] = useState(false);
  const [vaultForm, setVaultForm] = useState({ current: "", next: "", confirm: "" });
  const [vaultSaving, setVaultSaving] = useState(false);
  const [deleteForm, setDeleteForm] = useState({ password: "", confirm: "" });
  const [deleting, setDeleting] = useState(false);
  const [activeTab, setActiveTab] = useState<string>("github");
  const { toast } = useToast();

  useEffect(() => {
    if (!loading && !user) router.push("/auth");
  }, [user, loading, router]);

  const loadProfile = useCallback(async () => {
    try {
      const data = await settingsApi.getProfile();
      setProfile(data);
      setUsername(data.username ?? "");
      setNickname(data.nickname ?? "");
      setBio(data.bio ?? "");
    } catch {
      // ignore
    }
  }, []);

  const loadModels = useCallback(async () => {
    try {
      const github = await apiFetch<{ connected: boolean; github_username: string | null }>("/me/github");
      setGithubStatus(github);
    } catch {
      setGithubStatus({ connected: false, github_username: null });
    }
    try {
      const [settings, installed] = await Promise.all([
        settingsApi.getModelSettings(),
        settingsApi.installedModels(),
      ]);
      setEmbeddingModel(settings.embedding_model ?? null);
      setDefaultModel(settings.default_model ?? null);
      setBackgroundModel(settings.background_model ?? null);
      setEmbeddingModels(
        installed.models.filter(
          (m) => m.capabilities.includes("embedding"),
        ),
      );
      setChatModels(
        installed.models.filter(
          (m) => !m.capabilities.includes("embedding"),
        ),
      );
    } catch {
      // models unavailable — leave the picker empty
    }
  }, []);

  const saveEmbeddingModel = useCallback(
    async (modelId: string | null) => {
      try {
        const updated = await settingsApi.updateModelSettings({
          embedding_model: modelId,
        });
        setEmbeddingModel(updated.embedding_model ?? null);
      } catch {
        // keep the previous value on failure
      }
    },
    [],
  );

  const saveDefaultModel = useCallback(async (modelId: string | null) => {
    try {
      const updated = await settingsApi.updateModelSettings({
        default_model: modelId,
      });
      setDefaultModel(updated.default_model ?? null);
      toast("Default chat model updated", "success");
    } catch {
      toast("Failed to update the default model", "error");
    }
  }, [toast]);

  const saveBackgroundModel = useCallback(async (modelId: string | null) => {
    try {
      const updated = await settingsApi.updateModelSettings({
        background_model: modelId,
      });
      setBackgroundModel(updated.background_model ?? null);
      toast("Background model updated", "success");
    } catch {
      toast("Failed to update the background model", "error");
    }
  }, [toast]);

  const handleConnectGitHub = useCallback(async () => {
    if (!githubUsername.trim() || !githubToken.trim()) return;
    setGithubConnecting(true);
    setGithubError(null);
    try {
      const res = await apiFetch<{ connected: boolean; github_username: string | null }>("/me/github", {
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
      await apiFetch("/me/github", { method: "DELETE" });
      setGithubStatus({ connected: false, github_username: null });
    } catch {
      // ignore
    } finally {
      setGithubConnecting(false);
    }
  }, []);

  const loadVault = useCallback(async () => {
    try {
      const data = await settingsApi.getVaultStatus();
      setVaultLocked(data.locked);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    loadProfile();
    loadVault();
    loadModels();
  }, [loadProfile, loadVault, loadModels]);

  const handleSave = async () => {
    setSaving(true);
    setSaved(false);
    try {
      await settingsApi.updateProfile({ nickname, bio });
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } catch {
      toast("Failed to save profile", "error");
    } finally {
      setSaving(false);
    }
  };

  const handleChangeVaultPassword = useCallback(async () => {
    if (!vaultForm.current || !vaultForm.next) return;
    if (vaultForm.next !== vaultForm.confirm) {
      toast("New passwords do not match", "error");
      return;
    }
    setVaultSaving(true);
    try {
      await settingsApi.changeVaultPassword(vaultForm.current, vaultForm.next);
      toast("Vault password updated", "success");
      setVaultForm({ current: "", next: "", confirm: "" });
    } catch (err) {
      toast(err instanceof Error ? err.message : "Failed to update vault password", "error");
    } finally {
      setVaultSaving(false);
    }
  }, [vaultForm, toast]);

  const handleDeleteAccount = useCallback(async () => {
    if (!deleteForm.password) return;
    if (deleteForm.confirm.trim().toUpperCase() !== "DELETE") {
      toast('Type DELETE to confirm', "error");
      return;
    }
    setDeleting(true);
    try {
      await settingsApi.deleteAccount(deleteForm.password);
      toast("Account scheduled for deletion — 7 days to restore", "success");
      await logout();
    } catch (err) {
      toast(err instanceof Error ? err.message : "Failed to delete account", "error");
      setDeleting(false);
    }
  }, [deleteForm, logout, toast]);

  // Skeleton loading
  if (loading || !user) return (
    <div className="h-full overflow-y-auto p-6">
      <div className="max-w-3xl space-y-6 animate-fade-in">
        <LoadingState size="lg" text="Loading settings..." />
        <div className="flex gap-0.5 p-0.5 rounded-lg bg-bg-surface border border-border-subtle">
          {[1, 2, 3, 4, 5, 6].map((i) => (
            <Skeleton key={i} className="h-8 flex-1 rounded-md" />
          ))}
        </div>
        <div className="space-y-4">
          <Skeleton className="h-12 w-full" />
          <Skeleton className="h-4 w-32" />
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-20 w-full" />
          <Skeleton className="h-10 w-32 rounded-md ml-auto" />
        </div>
      </div>
    </div>
  );

  const tabs = [
    { key: "github" as const, label: "GitHub", icon: <GithubIcon size={14} /> },
    { key: "profile" as const, label: "Profile", icon: <UserIcon size={14} /> },
    { key: "models" as const, label: "Models", icon: <DocumentIcon size={14} /> },
    { key: "vault" as const, label: "Vault", icon: <LockIcon size={14} /> },
    { key: "privacy" as const, label: "Privacy", icon: <AlertTriangleIcon size={14} /> },
    { key: "account" as const, label: "Account", icon: <KeyIcon size={14} /> },
  ];

  return (
    <div className="h-full overflow-y-auto p-6">
      <div className="max-w-3xl animate-fade-in">
        {/* Header */}
        <div className="mb-6">
          <h1 className="text-headline font-semibold text-text-primary">Settings</h1>
          <p className="mt-1 text-sm text-text-secondary">
            Manage your account, vault, and privacy preferences
          </p>
        </div>

        {/* Tab navigation using design system TabBar */}
        <TabBar
          tabs={tabs}
          activeKey={activeTab}
          onChange={setActiveTab}
          variant="pills"
          size="md"
          ariaLabel="Settings categories"
        />

        {/* GitHub Connection Tab */}
        {activeTab === "github" && (
          <div className="space-y-6 animate-fade-in">
            {/* GitHub Connection Status */}
            <Card className="p-5">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <h2 className="text-title font-semibold text-text-primary mb-1">
                    GitHub Integration
                  </h2>
                  <p className="text-xs text-text-muted mb-4">
                    Connect your GitHub account to enable repository indexing, PR reviews, and code search.
                  </p>
                </div>
                <div className="flex items-center gap-2 flex-shrink-0">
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
                      <GithubIcon size={12} className="mr-1.5" />
                      Connect GitHub
                    </Button>
                  )}
                </div>
              </div>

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
                <Badge variant={githubStatus?.connected ? "success" : "warning"}>
                  {githubStatus?.connected ? "Connected" : "Disconnected"}
                </Badge>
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

            {/* Connect GitHub Modal */}
            <Modal
              open={showGitHubModal}
              onClose={() => setShowGitHubModal(false)}
              title="Connect GitHub"
            >
              <div className="space-y-4">
                {githubError && (
                  <p className="text-sm text-danger bg-danger/5 border border-danger/20 rounded-md px-3 py-2">
                    {githubError}
                  </p>
                )}
                <Input
                  label="GitHub Username"
                  value={githubUsername}
                  onChange={(e) => setGithubUsername(e.target.value)}
                  placeholder="your-github-username"
                />
                <Input
                  label="Personal Access Token"
                  type="password"
                  value={githubToken}
                  onChange={(e) => setGithubToken(e.target.value)}
                  placeholder="ghp_..."
                />
                <p className="text-xs text-text-muted">
                  Create a token at <a href="https://github.com/settings/tokens" target="_blank" rel="noopener noreferrer" className="text-accent hover:underline">GitHub Settings → Developer settings → Personal access tokens</a>
                  with <code className="font-mono text-xs bg-bg-surface px-1 py-0.5 rounded">repo</code> scope.
                </p>
                <div className="flex justify-end gap-2 pt-2">
                  <Button variant="ghost" size="sm" onClick={() => setShowGitHubModal(false)}>
                    Cancel
                  </Button>
                  <Button
                    size="sm"
                    onClick={handleConnectGitHub}
                    loading={githubConnecting}
                    disabled={!githubUsername.trim() || !githubToken.trim()}
                  >
                    Connect
                  </Button>
                </div>
              </div>
            </Modal>
          </div>
        )}

        {/* Profile Tab */}
        {activeTab === "profile" && (
          <div className="space-y-5 animate-fade-in">
            <Card className="p-5">
              <div className="flex items-center gap-3 mb-5">
                <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-accent/12 text-accent text-lg font-semibold">
                  {username.charAt(0).toUpperCase() || "U"}
                </div>
                <div>
                  <h2 className="text-title font-semibold text-text-primary">
                    {profile?.username ?? "User"}
                  </h2>
                  <p className="text-xs text-text-muted">
                    Member since {profile?.created_at ? new Date(profile.created_at).toLocaleDateString() : "—"}
                  </p>
                </div>
              </div>

              <div className="space-y-4">
                <Input
                  label="Username"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  autoComplete="username"
                  maxLength={32}
                  required
                  aria-required="true"
                />
                <Input
                  label="Nickname"
                  value={nickname}
                  onChange={(e) => setNickname(e.target.value)}
                  placeholder="What should we call you?"
                  maxLength={64}
                />
                <div>
                  <label className="block text-xs font-medium text-text-secondary mb-1.5">
                    Bio
                  </label>
                  <textarea
                    value={bio}
                    onChange={(e) => setBio(e.target.value)}
                    rows={3}
                    maxLength={512}
                    placeholder="Tell us about yourself"
                    className={cn(
                      "w-full rounded-lg border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary placeholder:text-text-muted",
                      "focus:border-border-input-focus focus:outline-none focus:ring-1 focus:ring-accent-red/25",
                      "motion-safe:transition-colors motion-safe:duration-150",
                    )}
                  />
                </div>
                <div className="flex justify-end gap-2 pt-1">
                  {saved && (
                    <span className="text-xs text-success self-center">Saved</span>
                  )}
                  <Button onClick={handleSave} loading={saving}>
                    Save Changes
                  </Button>
                </div>
              </div>
            </Card>
          </div>
        )}

        {/* Models Tab — embedding model lives here, not in the chat picker */}
        {activeTab === "models" && (
          <div className="space-y-5 animate-fade-in">
            <Card className="p-5">
              <h2 className="text-title font-semibold text-text-primary mb-1">
                Chat Models
              </h2>
              <p className="text-xs text-text-muted mb-4">
                Which model answers your conversations, and which one does the
                background work. A smaller background model keeps memory
                learning off the GPU your chat uses.
              </p>

              <div className="space-y-5">
                <ModelPicker
                  label="Default chat model"
                  testId="default-model-picker"
                  hint="Used whenever a conversation does not pick a model."
                  models={chatModels}
                  value={defaultModel}
                  onSelect={saveDefaultModel}
                />
                <ModelPicker
                  label="Background model"
                  testId="background-model-picker"
                  hint="Memory extraction and summarisation. Small and fast is better here."
                  models={chatModels}
                  value={backgroundModel}
                  onSelect={saveBackgroundModel}
                />
              </div>
            </Card>

            <Card className="p-5">
              <h2 className="text-title font-semibold text-text-primary mb-1">
                Embedding Model
              </h2>
              <p className="text-xs text-text-muted mb-4">
                Used to index your documents and memories for retrieval. Embedding
                models cannot hold a conversation — the chat model is picked in
                the chat header.
              </p>

              {embeddingModels.length === 0 ? (
                <EmptyState
                  illustration={
                    <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="var(--accent-cyan)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" className="text-accent-cyan/60">
                      <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
                    </svg>
                  }
                  title="No embedding model installed"
                  description="Download one from the Models page to enable semantic search."
                  actionLabel="Browse Models"
                />
              ) : (
                <div className="space-y-2">
                  {embeddingModels.map((m) => {
                    const active = embeddingModel === m.model_id;
                    return (
                      <button
                        key={m.model_id}
                        type="button"
                        onClick={() => saveEmbeddingModel(m.model_id)}
                        className={cn(
                          "w-full flex items-center justify-between gap-3 px-3.5 py-3 rounded-lg border text-left",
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
                            {m.capabilities.join(" · ") || "embedding"}
                          </p>
                        </div>
                        {active && <Badge variant="success">Active</Badge>}
                      </button>
                    );
                  })}
                </div>
              )}

              {embeddingModel && (
                <p className="mt-4 text-xs text-text-muted">
                  Existing content stays indexed with the model it was indexed
                  with. Re-index a folder to switch it over.
                </p>
              )}
            </Card>
          </div>
        )}

        {/* Vault Tab */}
        {activeTab === "vault" && (
          <div className="space-y-5 animate-fade-in">
            <Card className="p-5">
              <h2 className="text-title font-semibold text-text-primary mb-1">
                Encrypted Vault
              </h2>
              <p className="text-xs text-text-muted mb-4">
                Your vault password encrypts personal data locally. It cannot be recovered if lost.
              </p>
              <div className="flex items-center justify-between py-3 px-3.5 rounded-lg bg-bg-surface border border-border-subtle">
                <div className="flex items-center gap-2.5">
                  <StatusDot color={vaultLocked ? "warning" : "success"} size="sm" />
                  <div>
                    <p className="text-sm font-medium text-text-primary">
                      {vaultLocked ? "Vault Locked" : "Vault Unlocked"}
                    </p>
                    <p className="text-xs text-text-muted">
                      {vaultLocked
                        ? "Enter your vault password to unlock"
                        : "Your encrypted storage is accessible"}
                    </p>
                  </div>
                </div>
                <Badge variant={vaultLocked ? "warning" : "success"}>
                  {vaultLocked ? "Locked" : "Unlocked"}
                </Badge>
              </div>
              <div className="mt-4">
                <a
                  href="/vault"
                  className="inline-flex items-center gap-1 text-xs font-medium text-accent hover:text-accent/80 motion-safe:transition-colors motion-safe:duration-150"
                >
                  Open Vault
                  <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5">
                    <path d="M2.5 6h7m0 0L6.5 3m3 3L6.5 9" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </a>
              </div>
            </Card>

            <Card className="p-5">
              <h2 className="text-title font-semibold text-text-primary mb-1">
                Change Vault Password
              </h2>
              <p className="text-xs text-text-muted mb-4">
                Your account password confirms the change. The vault password
                cannot be recovered if lost.
              </p>
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <Input
                  label="Current account password"
                  type="password"
                  value={vaultForm.current}
                  onChange={(e) => setVaultForm({ ...vaultForm, current: e.target.value })}
                  autoComplete="current-password"
                />
                <Input
                  label="New vault password"
                  type="password"
                  value={vaultForm.next}
                  onChange={(e) => setVaultForm({ ...vaultForm, next: e.target.value })}
                  autoComplete="new-password"
                />
                <Input
                  label="Confirm new vault password"
                  type="password"
                  value={vaultForm.confirm}
                  onChange={(e) => setVaultForm({ ...vaultForm, confirm: e.target.value })}
                  autoComplete="new-password"
                />
              </div>
              <div className="mt-4 flex justify-end">
                <Button
                  onClick={handleChangeVaultPassword}
                  loading={vaultSaving}
                  disabled={!vaultForm.current || !vaultForm.next || !vaultForm.confirm}
                >
                  Update Vault Password
                </Button>
              </div>
            </Card>
          </div>
        )}

        {/* Privacy Tab */}
        {activeTab === "privacy" && (
          <div className="space-y-5 animate-fade-in">
            <Card className="p-5">
              <h2 className="text-title font-semibold text-text-primary mb-1">
                Privacy Controls
              </h2>
              <p className="text-xs text-text-muted mb-4">
                Control what data CORTEX collects and processes. All processing happens locally.
              </p>
              <div className="space-y-0">
                {[
                  { label: "Telemetry", desc: "Anonymous usage statistics", status: "Disabled", variant: "default" as const },
                  { label: "Data Processing", desc: "Local-only inference and analysis", status: "Local", variant: "success" as const },
                  { label: "Encryption at Rest", desc: "AES-256 for stored data", status: "Active", variant: "success" as const },
                  { label: "Network Isolation", desc: "No data leaves your machine", status: "Enforced", variant: "success" as const },
                ].map((item, i) => (
                  <div
                    key={item.label}
                    className={`flex items-center justify-between py-3 ${
                      i < 3 ? "border-b border-border-subtle" : ""
                    }`}
                  >
                    <div>
                      <p className="text-sm text-text-primary">{item.label}</p>
                      <p className="text-xs text-text-muted">{item.desc}</p>
                    </div>
                    <Badge variant={item.variant}>{item.status}</Badge>
                  </div>
                ))}
              </div>
            </Card>
            <Card className="p-5">
              <a
                href="/privacy"
                className="inline-flex items-center gap-1 text-xs font-medium text-accent hover:text-accent/80 motion-safe:transition-colors motion-safe:duration-150"
              >
                Advanced Privacy Settings
                <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5">
                  <path d="M2.5 6h7m0 0L6.5 3m3 3L6.5 9" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </a>
            </Card>
          </div>
        )}

        {/* Account Tab */}
        {activeTab === "account" && (
          <div className="space-y-5 animate-fade-in">
            <Card className="p-5">
              <h2 className="text-title font-semibold text-text-primary mb-1">
                Account Details
              </h2>
              <p className="text-xs text-text-muted mb-4">
                Your account information and session management.
              </p>
              <div className="space-y-3">
                {[
                  { label: "Username", value: user.username, icon: <UserIcon size={14} className="text-text-muted" /> },
                  { label: "User ID", value: String(user.id), icon: <KeyIcon size={14} className="text-text-muted" /> },
                ].map((item) => (
                  <div key={item.label} className="flex items-center justify-between py-2.5 px-3.5 rounded-lg bg-bg-surface">
                    <div className="flex items-center gap-2">
                      {item.icon}
                      <span className="text-xs text-text-muted">{item.label}</span>
                    </div>
                    <span className="text-sm font-mono text-text-secondary">{item.value}</span>
                  </div>
                ))}
              </div>
            </Card>

            <Card className="p-5">
              <h2 className="text-title font-semibold text-danger mb-1">
                Sign Out
              </h2>
              <p className="text-xs text-text-muted mb-4">
                You&apos;ll need to sign in again next time.
              </p>
              <Button variant="danger" size="sm" onClick={logout}>
                Sign Out
              </Button>
            </Card>

            <Card className="border-danger/30 p-5">
              <h2 className="text-title font-semibold text-danger mb-1">
                Delete Account
              </h2>
              <p className="text-xs text-text-muted mb-4">
                Your account is scheduled for deletion and your data is kept for
                7 days — you can restore it from the sign-in page during that
                window. Type DELETE to confirm.
              </p>
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <Input
                  label="Account password"
                  type="password"
                  value={deleteForm.password}
                  onChange={(e) => setDeleteForm({ ...deleteForm, password: e.target.value })}
                  autoComplete="current-password"
                />
                <Input
                  label='Type "DELETE" to confirm'
                  value={deleteForm.confirm}
                  onChange={(e) => setDeleteForm({ ...deleteForm, confirm: e.target.value })}
                  placeholder="DELETE"
                />
              </div>
              <div className="mt-4 flex justify-end">
                <Button
                  variant="danger"
                  onClick={handleDeleteAccount}
                  loading={deleting}
                  disabled={
                    !deleteForm.password ||
                    deleteForm.confirm.trim().toUpperCase() !== "DELETE"
                  }
                >
                  Delete My Account
                </Button>
              </div>
            </Card>
          </div>
        )}
      </div>
    </div>
  );
}
