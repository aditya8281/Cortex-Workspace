"use client";

import { cn } from "@/shared/lib/utils";
import { MenuIcon } from "@/shared/ui/icons";
import type { InstalledModel } from "@/features/models/api";

interface ChatHeaderProps {
  activeConv: { id: number; title: string } | undefined;
  installedModels: InstalledModel[];
  selectedModel: string | null;
  onModelChange: (model: string | null) => void;
  sidebarOpen: boolean;
  onSidebarToggle: () => void;
}

export function ChatHeader({
  activeConv,
  installedModels,
  selectedModel,
  onModelChange,
  sidebarOpen,
  onSidebarToggle,
}: ChatHeaderProps) {
  return (
    <div
      className={cn(
        "flex h-12 items-center gap-3 px-4 flex-shrink-0",
        "border-b border-border-subtle",
        "motion-safe:transition-shadow motion-safe:duration-500",
        activeConv && "shadow-[inset_0_-1px_0_rgba(0,172,193,0.12)]",
      )}
    >
      <button
        onClick={onSidebarToggle}
        className={cn(
          "flex items-center justify-center h-8 w-8 rounded-lg",
          "text-text-muted hover:text-text-primary hover:bg-bg-surface",
          "motion-safe:transition-colors motion-safe:duration-150",
        )}
        aria-label={sidebarOpen ? "Close conversations" : "Open conversations"}
      >
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
          <line x1="4" y1="12" x2="20" y2="12" />
          <line x1="4" y1="6" x2="20" y2="6" />
          <line x1="4" y1="18" x2="20" y2="18" />
        </svg>
      </button>

      <span className="h-4 w-px bg-border-subtle" />

      {activeConv ? (
        <span className="text-sm font-medium text-text-primary truncate max-w-[280px]">
          {activeConv.title}
        </span>
      ) : (
        <span className="text-xs font-medium text-text-muted tracking-wide uppercase">
          New chat
        </span>
      )}

      <div className="flex-1" />

      {/* Model selector */}
      <div className="relative">
        <select
          value={selectedModel ?? ""}
          onChange={(e) => onModelChange(e.target.value || null)}
          aria-label="Select model"
          className={cn(
            "appearance-none rounded-lg border border-border-subtle bg-bg-elevated",
            "h-7 pl-2.5 pr-7 text-[11px] text-text-secondary font-mono",
            "outline-none cursor-pointer",
            "hover:border-border-default hover:text-text-primary",
            "focus:border-accent-red/40",
            "motion-safe:transition-colors motion-safe:duration-150",
          )}
        >
          <option value="">Default model</option>
          {installedModels.map((m) => (
            <option key={m.model_id} value={m.model_id}>{m.display_name}</option>
          ))}
        </select>
        <svg
          className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 text-text-muted"
          width="10" height="10" viewBox="0 0 16 16" fill="none"
          stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"
        >
          <path d="M4 6l4 4 4-4" />
        </svg>
      </div>
    </div>
  );
}
