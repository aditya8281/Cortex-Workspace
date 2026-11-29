"use client";

import { cn } from "@/shared/lib/utils";
import { CodeIcon, BrainIcon, GlobeIcon, SettingsIcon, SearchIcon, DocumentIcon, ZapIcon } from "@/shared/ui/icons";

interface FeatureItem {
  icon: React.ReactNode;
  title: string;
  description: string;
}

interface ComingSoonProps {
  title: string;
  description: string;
  version: string;
  icon?: React.ReactNode;
  features?: FeatureItem[];
  actionLabel?: string;
  onAction?: () => void;
  className?: string;
}

export function ComingSoon({
  title,
  description,
  version,
  icon,
  features = [],
  actionLabel,
  onAction,
  className,
}: ComingSoonProps) {
  const defaultIcon = icon || (
    <div className="flex h-16 w-16 items-center justify-center rounded-2xl border border-accent-cyan/15 bg-accent-cyan-muted/10">
      <CodeIcon size={28} className="text-accent-cyan" />
    </div>
  );

  return (
    <div className={cn("flex flex-col items-center justify-center h-full text-center max-w-2xl mx-auto px-4", className)}>
      <div className="chat-empty-entrance relative mb-6">
        {defaultIcon}
        <span className="pointer-events-none absolute inset-0 rounded-2xl border border-accent-cyan/10 motion-safe:animate-pulse" />
      </div>

      <div className="flex items-center justify-center gap-2 mb-3">
        <span className="rounded-full bg-accent-cyan/10 px-2 py-0.5 text-[10px] font-medium text-accent-cyan uppercase tracking-wide">
          {version}
        </span>
        {onAction && actionLabel && (
          <button
            onClick={onAction}
            className="rounded-full bg-accent-red/10 px-2.5 py-0.5 text-[10px] font-medium text-accent-red hover:bg-accent-red/20 motion-safe:transition-colors"
          >
            {actionLabel}
          </button>
        )}
      </div>

      <h2 className="chat-empty-entrance chat-empty-delay-1 text-headline font-semibold text-text-primary tracking-tight">
        {title}
      </h2>
      <p className="chat-empty-entrance chat-empty-delay-2 mt-3 text-sm text-text-secondary max-w-lg mx-auto leading-relaxed">
        {description}
      </p>

      {features.length > 0 && (
        <div className="chat-empty-entrance chat-empty-delay-3 mt-8 grid grid-cols-1 md:grid-cols-2 gap-4 w-full max-w-2xl mx-auto">
          {features.map((feature, i) => (
            <div
              key={feature.title}
              className={cn(
                "group relative rounded-xl border border-border-subtle p-4 text-left",
                "bg-bg-elevated/60",
                "hover:border-accent-cyan/20 hover:bg-bg-surface/80",
                "active:scale-[0.98]",
                "motion-safe:transition-all motion-safe:duration-200",
              )}
              style={{ animationDelay: `${i * 100}ms` }}
            >
              <span className="pointer-events-none absolute left-0 top-3 bottom-3 w-[2px] rounded-full bg-accent-cyan/0 group-hover:bg-accent-cyan/40 motion-safe:transition-colors motion-safe:duration-200" />
              <span className="flex items-center justify-center h-8 w-8 rounded-lg bg-bg-surface text-text-muted group-hover:text-accent-cyan motion-safe:transition-colors motion-safe:duration-150 mb-2">
                {feature.icon}
              </span>
              <span className="block text-sm text-text-primary font-medium leading-snug">{feature.title}</span>
              <span className="block text-xs text-text-muted mt-1 leading-snug">{feature.description}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
