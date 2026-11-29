"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "@/shared/auth/AuthProvider";
import { useRouter } from "next/navigation";
import { cn } from "@/shared/lib/utils";
import { Card } from "@/shared/ui/Card";
import { Button } from "@/shared/ui/Button";
import { Badge } from "@/shared/ui/Badge";
import { Input } from "@/shared/ui/Input";
import { Skeleton } from "@/shared/ui/Skeleton";
import { ProfileIcon } from "@/shared/ui/icons";
import { profileApi, type ProfileDetails } from "./api";
import {
  EmptyState,
  LoadingState,
  EmptyStates,
} from "@/shared/ui/design-system";

const MAX_PHOTO_BYTES = 2 * 1024 * 1024;

function listToText(list: string[] | null): string {
  return (list ?? []).join(", ");
}

function textToList(text: string): string[] {
  return text
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

export default function ProfilePage() {
  const { user, loading } = useAuth();
  const router = useRouter();

  const [profile, setProfile] = useState<ProfileDetails | null>(null);
  const [form, setForm] = useState({
    full_name: "",
    nickname: "",
    bio: "",
    description: "",
    contribution_style: "",
    programming_languages: "",
    frameworks: "",
  });
  const [loadingProfile, setLoadingProfile] = useState(true);
  const [saving, setSaving] = useState(false);
  const [photoBusy, setPhotoBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [avatarVersion, setAvatarVersion] = useState(0);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!loading && !user) router.push("/auth");
  }, [user, loading, router]);

  const load = useCallback(async () => {
    setLoadingProfile(true);
    setError(null);
    try {
      const p = await profileApi.get();
      setProfile(p);
      setForm({
        full_name: p.full_name ?? "",
        nickname: p.nickname ?? "",
        bio: p.bio ?? "",
        description: p.description ?? "",
        contribution_style: p.contribution_style ?? "",
        programming_languages: listToText(p.programming_languages),
        frameworks: listToText(p.frameworks),
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load profile");
    } finally {
      setLoadingProfile(false);
    }
  }, []);

  useEffect(() => {
    if (user) load();
  }, [user, load]);

  const save = useCallback(async () => {
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await profileApi.update({
        full_name: form.full_name,
        nickname: form.nickname,
        bio: form.bio,
        description: form.description,
        contribution_style: form.contribution_style,
        programming_languages: textToList(form.programming_languages),
        frameworks: textToList(form.frameworks),
      });
      setProfile(updated);
      setNotice("Profile saved");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save profile");
    } finally {
      setSaving(false);
    }
  }, [form]);

  const onPickPhoto = useCallback(async (file: File | undefined) => {
    if (!file) return;
    setError(null);
    setNotice(null);
    if (file.size > MAX_PHOTO_BYTES) {
      setError("Photo must be 2 MB or smaller");
      return;
    }
    setPhotoBusy(true);
    try {
      await profileApi.uploadPhoto(file);
      setAvatarVersion((v) => v + 1);
      setNotice("Photo updated");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to upload photo");
    } finally {
      setPhotoBusy(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }, [load]);

  const removePhoto = useCallback(async () => {
    setError(null);
    setNotice(null);
    setPhotoBusy(true);
    try {
      await profileApi.removePhoto();
      setAvatarVersion((v) => v + 1);
      setNotice("Photo removed");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove photo");
    } finally {
      setPhotoBusy(false);
    }
  }, [load]);

  if (loading || loadingProfile) {
    return (
      <div className="space-y-4 p-6 animate-fade-in">
        <div className="flex items-center gap-3">
          <LoadingState size="lg" text="Loading profile..." />
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <Skeleton className="h-24 w-full rounded-lg" />
          <Skeleton className="h-24 w-full rounded-lg" />
        </div>
        <Skeleton className="h-40 w-full rounded-lg" />
      </div>
    );
  }

  const hasPhoto = Boolean(profile?.profile_photo);
  const avatarSrc = `${profileApi.photoUrl()}?v=${avatarVersion}`;

  return (
    <div className="space-y-6 p-6 animate-fade-in max-w-4xl mx-auto">
      <header className="space-y-1">
        <h1 className="text-headline font-semibold text-text-primary">Profile</h1>
        <p className="text-sm text-text-muted">
          How Cortex introduces you, and what it knows about how you work.
        </p>
      </header>

      {error && (
        <div
          className={cn(
            "rounded-lg border p-3",
            "bg-danger/5 border-danger/20 text-danger",
            "animate-fade-in",
          )}
          role="alert"
        >
          <p className="text-xs">{error}</p>
        </div>
      )}
      {notice && !error && (
        <div
          className={cn(
            "rounded-lg border p-3",
            "bg-success/5 border-success/20 text-success",
            "animate-fade-in",
          )}
        >
          <p className="text-xs">{notice}</p>
        </div>
      )}

      {/* Profile Header Card */}
      <div className="rounded-xl border border-border-subtle bg-bg-elevated overflow-hidden animate-fade-in">
        <div className="p-5">
          <div className="flex flex-wrap items-center gap-4">
            <div className="flex h-20 w-20 items-center justify-center overflow-hidden rounded-2xl bg-accent/12 text-accent flex-shrink-0">
              {hasPhoto ? (
                <img
                  src={`${avatarSrc}&v=${avatarVersion}`}
                  alt="Profile photo"
                  className="h-full w-full object-cover"
                />
              ) : (
                <ProfileIcon className="text-3xl" size={32} />
              )}
            </div>

            <div className="min-w-0 flex-1">
              <p className="text-title font-semibold text-text-primary">
                {profile?.full_name || profile?.nickname || user?.username}
              </p>
              <p className="text-xs text-text-muted">@{profile?.username ?? user?.username}</p>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {profile?.role && <Badge variant="default">{profile.role}</Badge>}
                {profile?.created_at && (
                  <Badge variant="default">
                    since {new Date(profile.created_at).toLocaleDateString()}
                  </Badge>
                )}
              </div>
            </div>

            <div className="flex items-center gap-2">
              <input
                ref={fileRef}
                type="file"
                accept="image/jpeg,image/png,image/webp"
                className="hidden"
                onChange={(e) => onPickPhoto(e.target.files?.[0])}
              />
              <Button
                size="sm"
                loading={photoBusy}
                onClick={() => fileRef.current?.click()}
              >
                {hasPhoto ? "Replace photo" : "Upload photo"}
              </Button>
              {hasPhoto && (
                <Button variant="danger" size="sm" onClick={removePhoto} disabled={photoBusy}>
                  Remove
                </Button>
              )}
            </div>
          </div>
          <p className="mt-3 text-[11px] text-text-muted">
            JPEG, PNG or WebP, up to 2 MB. Stored locally under your storage root.
          </p>
        </div>
      </div>

      {/* Details Form */}
      <div className="rounded-xl border border-border-subtle bg-bg-elevated overflow-hidden animate-fade-in">
        <div className="p-5 border-b border-border-subtle">
          <h2 className="text-title font-semibold text-text-primary">Details</h2>
        </div>
        <div className="p-5">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <Input
              label="Full name"
              value={form.full_name}
              onChange={(e) => setForm({ ...form, full_name: e.target.value })}
              placeholder="Ada Lovelace"
            />
            <Input
              label="Nickname"
              value={form.nickname}
              onChange={(e) => setForm({ ...form, nickname: e.target.value })}
              placeholder="How should Cortex address you?"
            />
            <Input
              label="Programming languages"
              value={form.programming_languages}
              onChange={(e) => setForm({ ...form, programming_languages: e.target.value })}
              placeholder="Python, TypeScript"
            />
            <Input
              label="Frameworks"
              value={form.frameworks}
              onChange={(e) => setForm({ ...form, frameworks: e.target.value })}
              placeholder="FastAPI, Next.js"
            />
            <Input
              label="Contribution style"
              value={form.contribution_style}
              onChange={(e) => setForm({ ...form, contribution_style: e.target.value })}
              placeholder="Reviews first, then code"
            />
          </div>

          <div className="mt-4 space-y-4">
            <div>
              <label className="block text-xs font-medium text-text-secondary mb-1.5">
                Bio
              </label>
              <textarea
                value={form.bio}
                onChange={(e) => setForm({ ...form, bio: e.target.value })}
                rows={2}
                maxLength={512}
                placeholder="Tell us about yourself"
                className={cn(
                  "w-full rounded-lg border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary placeholder:text-text-muted",
                  "focus:border-border-input-focus focus:outline-none focus:ring-1 focus:ring-accent-red/25",
                  "motion-safe:transition-colors motion-safe:duration-150",
                )}
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-text-secondary mb-1.5">
                Description
              </label>
              <textarea
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
                rows={3}
                maxLength={2000}
                placeholder="Background, projects, working context"
                className={cn(
                  "w-full rounded-lg border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary placeholder:text-text-muted",
                  "focus:border-border-input-focus focus:outline-none focus:ring-1 focus:ring-accent-red/25",
                  "motion-safe:transition-colors motion-safe:duration-150",
                )}
              />
            </div>
          </div>

          <div className="mt-4 flex items-center justify-end gap-3">
            {notice && !error && (
              <span className="text-xs text-success animate-fade-in">{notice}</span>
            )}
            <Button onClick={save} loading={saving}>
              Save Profile
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
