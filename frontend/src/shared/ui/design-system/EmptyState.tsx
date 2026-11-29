"use client";

import { cn } from "@/shared/lib/utils";
import type { ReactNode } from "react";

interface EmptyStateProps {
  icon?: ReactNode;
  title: string;
  description?: string;
  actionLabel?: string;
  onAction?: () => void;
  variant?: "default" | "centered" | "inline";
  className?: string;
  illustration?: ReactNode;
}

export function EmptyState({
  icon,
  title,
  description,
  actionLabel,
  onAction,
  variant = "default",
  className,
  illustration,
}: EmptyStateProps) {
  const defaultIcon = (
    <svg
      width="48"
      height="48"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className="text-accent-cyan/60"
    >
      <circle cx="12" cy="12" r="3" strokeOpacity="0.6" />
      <circle cx="12" cy="12" r="8" strokeOpacity="0.2" />
      <path d="M12 4v2M12 18v2M4 12h2M18 12h2" strokeOpacity="0.35" />
      <path d="M7.05 7.05l1.41 1.41M15.54 15.54l1.41 1.41M7.05 16.95l1.41-1.41M15.54 8.46l1.41-1.41" strokeOpacity="0.25" />
    </svg>
  );

  const variantStyles = {
    default: "flex flex-col items-center justify-center py-12 px-4 text-center",
    centered: "flex flex-col items-center justify-center py-16 px-6 text-center max-w-md mx-auto",
    inline: "flex items-center gap-3 py-4 px-4 text-left",
  };

  return (
    <div className={cn(variantStyles[variant], "w-full")}>
      <div className="flex flex-col items-center gap-3">
        {illustration || (
          <div className="relative flex h-14 w-14 items-center justify-center rounded-2xl border border-accent-cyan/15 bg-accent-cyan-muted/10">
            {icon || (
              <svg
                width="28"
                height="28"
                viewBox="0 0 24 24"
                fill="none"
                stroke="var(--accent-cyan)"
                strokeWidth="1.5"
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <circle cx="12" cy="12" r="3" strokeOpacity="0.6" />
                <circle cx="12" cy="12" r="8" strokeOpacity="0.2" />
                <path d="M12 4v2M12 18v2M4 12h2M18 12h2" strokeOpacity="0.35" />
                <path d="M7.05 7.05l1.41 1.41M15.54 15.54l1.41 1.41M7.05 16.95l1.41-1.41M15.54 8.46l1.41-1.41" strokeOpacity="0.25" />
              </svg>
            )}
            <span className="pointer-events-none absolute inset-0 rounded-2xl border border-accent-cyan/10 motion-safe:animate-pulse" />
          </div>
        )}
        <div className="text-center">
          <h3 className="text-title font-semibold text-text-primary">{title}</h3>
          {description && (
            <p className="mt-1.5 text-sm text-text-secondary max-w-lg mx-auto leading-relaxed">
              {description}
            </p>
          )}
        </div>
        {actionLabel && onAction && (
          <button
            onClick={onAction}
            className="mt-4 px-4 py-2 rounded-lg bg-accent text-void text-sm font-medium hover:bg-accent/90 motion-safe:transition-colors"
          >
            {actionLabel}
          </button>
        )}
      </div>
    </div>
  );
}

// Pre-built empty states for common scenarios
export const EmptyStates = {
  noConversations: (
    <EmptyState
      title="No conversations yet"
      description="Start a new chat to begin your first conversation with Cortex."
      actionLabel="New chat"
      illustration={
        <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="var(--accent-cyan)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" className="text-accent-cyan/60">
          <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
        </svg>
      }
    />
  ),
  noMessages: (
    <EmptyState
      title="No messages yet"
      description="Send a message to start the conversation."
    />
  ),
  noResults: (
    <EmptyState
      title="No results found"
      description="Try adjusting your search terms or filters."
      illustration={
        <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="var(--accent-cyan)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" className="text-accent-cyan/60">
          <circle cx="11" cy="11" r="8" />
          <path d="M21 21l-4.35-4.35" />
        </svg>
      }
    />
  ),
  noData: (
    <EmptyState
      title="No data available"
      description="There's nothing to show here yet."
    />
  ),
  noModels: (
    <EmptyState
      title="No models installed"
      description="Download a model from the Models page to get started."
      actionLabel="Browse Models"
    />
  ),
  notConnected: (
    <EmptyState
      title="Not connected"
      description="Connect your account to enable this feature."
      actionLabel="Connect Now"
    />
  ),
};
