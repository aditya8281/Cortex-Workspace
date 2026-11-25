/**
 * Settings API — profile, consent, vault status
 */
import { apiFetch } from "@/shared/api/client";

export interface UserProfile {
  id: number;
  username: string;
  email: string;
  nickname: string | null;
  bio: string | null;
  is_active: boolean;
  created_at: string;
}

export interface ConsentItem {
  id: number;
  user_id: number;
  consent_type: string;
  scope: string | null;
  granted: boolean;
  context: Record<string, any> | null;
  created_at: string;
}

export interface ModelSettings {
  inference_backend: string;
  huggingface_token: string | null;
  auto_download: boolean;
  max_concurrent_downloads: number;
  /** Embedding model used to index this user's documents and memories. */
  embedding_model: string | null;
  /** Chat model used when a conversation does not name one. */
  default_model: string | null;
  /** Model used for background work (memory extraction). */
  background_model: string | null;
}

export interface InstalledModelLite {
  model_id: string;
  display_name: string;
  capabilities: string[];
}

export const settingsApi = {
  getProfile: () => apiFetch<UserProfile>("/auth/me"),
  updateProfile: (data: Partial<{ nickname: string; bio: string; full_name: string }>) =>
    apiFetch<UserProfile>("/me/profile", {
      method: "PUT",
      body: data,
    }),

  getConsents: () => apiFetch<ConsentItem[]>("/privacy/consent"),
  grantConsent: (consentType: string, scope?: string) =>
    apiFetch<ConsentItem>("/privacy/consent/grant", {
      method: "POST",
      body: { consent_type: consentType, scope },
    }),
  revokeConsent: (consentType: string, reason?: string) => {
    const qs = new URLSearchParams({ consent_type: consentType });
    if (reason) qs.set("reason", reason);
    // The backend route is POST-only — a GET here returns 405.
    return apiFetch<{ consent_type: string; success: boolean }>(
      `/privacy/consent/revoke?${qs}`,
      { method: "POST" },
    );
  },

  getVaultStatus: () =>
    apiFetch<{ locked: boolean; has_vault_password: boolean }>("/privacy/vault/status"),

  getModelSettings: () => apiFetch<ModelSettings>("/privacy/models/settings"),

  updateModelSettings: (data: Partial<ModelSettings>) =>
    apiFetch<ModelSettings>("/privacy/models/settings", {
      method: "PUT",
      body: data,
    }),

  installedModels: () =>
    apiFetch<{ models: InstalledModelLite[] }>("/models/installed", { noCache: true }),

  /** Change the vault password (requires the current account password). */
  changeVaultPassword: (currentPassword: string, vaultPassword: string) =>
    apiFetch<{ message: string }>("/auth/me", {
      method: "PUT",
      body: { current_password: currentPassword, vault_password: vaultPassword },
    }),

  /** Soft-delete the account. Data is kept for 7 days and can be restored. */
  deleteAccount: (password: string) =>
    apiFetch<{ message: string }>("/auth/me", { method: "DELETE", body: { password } }),
};
