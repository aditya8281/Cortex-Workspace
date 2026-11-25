/**
 * Profile API — the current user's profile and avatar.
 * Backend routes: /api/v1/me/profile, /api/v1/me/profile/photo
 */
import { apiFetch, getCsrfToken } from "@/shared/api/client";

export interface ProfileDetails {
  id: number;
  username: string;
  full_name: string;
  role: string;
  nickname: string;
  bio: string | null;
  description: string | null;
  profile_photo: string | null;
  handles: Record<string, string> | null;
  github_username: string | null;
  programming_languages: string[] | null;
  frameworks: string[] | null;
  current_projects: Array<Record<string, unknown>> | null;
  contribution_style: string | null;
  social_links: Record<string, string> | null;
  preferences: Record<string, unknown> | null;
  created_at: string | null;
}

export interface ProfileUpdate {
  [key: string]: unknown;
  full_name?: string;
  nickname?: string;
  bio?: string;
  description?: string;
  contribution_style?: string;
  programming_languages?: string[];
  frameworks?: string[];
}

export const profileApi = {
  get: () => apiFetch<ProfileDetails>("/me/profile"),

  update: (data: ProfileUpdate) =>
    apiFetch<ProfileDetails>("/me/profile", { method: "PUT", body: data }),

  removePhoto: () =>
    apiFetch<{ profile_photo: null }>("/me/profile/photo", { method: "DELETE" }),

  /**
   * Upload an avatar. Multipart cannot go through apiFetch (it JSON-encodes
   * the body), so this uses fetch directly and lets the browser set the
   * multipart boundary.
   */
  uploadPhoto: async (file: File) => {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch("/api/v1/me/profile/photo", {
      method: "POST",
      body: form,
      credentials: "include",
      headers: { "X-CSRF-Token": getCsrfToken() },
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(err.detail || "Upload failed");
    }
    return (await res.json()) as { profile_photo: string };
  },

  /** Avatar URL for <img src> — same-origin, so the session cookie rides along. */
  photoUrl: (userId?: number) =>
    userId ? `/api/v1/me/profile/photo/${userId}` : "/api/v1/me/profile/photo",
};
