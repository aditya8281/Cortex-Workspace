"use client";

import { cn } from "@/shared/lib/utils";
import { DocumentIcon, SearchIcon, BrainIcon, BoltIcon } from "@/shared/ui/icons";

interface SuggestedPrompt {
  icon: React.ReactNode;
  label: string;
  description: string;
  prompt: string;
}

const suggestedPrompts: SuggestedPrompt[] = [
  { icon: <DocumentIcon size={16} />, label: "Summarize", description: "Key concepts and architecture of this project", prompt: "Can you help me summarize the key concepts of this project?" },
  { icon: <SearchIcon size={16} />, label: "Search code", description: "Find authentication, WebSocket, and session patterns", prompt: "Search the codebase for anything related to authentication and WebSocket connections" },
  { icon: <BrainIcon size={16} />, label: "System state", description: "Memory, knowledge graph, and health stats", prompt: "Show me the current memory and knowledge graph statistics" },
  { icon: <BoltIcon size={16} />, label: "Quick answer", description: "Architecture overview and system design", prompt: "What is the architecture of this system?" },
];

interface ChatEmptyStateProps {
  onSend: (prompt: string) => void;
}

export function ChatEmptyState({ onSend }: ChatEmptyStateProps) {
  return (
    <div className="relative flex flex-col items-center justify-center h-full text-center max-w-lg mx-auto">
      <div className="chat-empty-entrance relative mb-8">
        <div className="flex h-16 w-16 items-center justify-center rounded-2xl border border-accent-cyan/15 bg-accent-cyan-muted/10">
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="var(--accent-cyan)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="12" cy="12" r="3" strokeOpacity="0.6" />
            <circle cx="12" cy="12" r="8" strokeOpacity="0.2" />
            <path d="M12 4v2M12 18v2M4 12h2M18 12h2" strokeOpacity="0.35" />
            <path d="M7.05 7.05l1.41 1.41M15.54 15.54l1.41 1.41M7.05 16.95l1.41-1.41M15.54 8.46l1.41-1.41" strokeOpacity="0.25" />
          </svg>
        </div>
        <span className="pointer-events-none absolute inset-0 rounded-2xl border border-accent-cyan/10 motion-safe:animate-pulse" />
      </div>

      <h2 className="chat-empty-entrance chat-empty-delay-1 text-display font-semibold text-text-primary tracking-tight">
        Ask Cortex anything
      </h2>
      <p className="chat-empty-entrance chat-empty-delay-2 mt-3 text-sm text-text-secondary max-w-lg mx-auto leading-relaxed">
        Questions about your code, research, analysis, or a conversation.
        Cortex has context.
      </p>

      <div className="chat-empty-entrance chat-empty-delay-3 mt-8 grid grid-cols-2 gap-2.5 w-full">
        {suggestedPrompts.map((p) => (
          <button
            key={p.label}
            onClick={() => onSend(p.prompt)}
            aria-label={`Suggested prompt: ${p.label}`}
            className={cn(
              "group relative rounded-xl border border-border-subtle p-3.5 text-left",
              "bg-bg-elevated/60",
              "hover:border-accent-cyan/20 hover:bg-bg-surface/80",
              "active:scale-[0.98]",
              "motion-safe:transition-all motion-safe:duration-200",
            )}
          >
            <span className="pointer-events-none absolute left-0 top-3 bottom-3 w-[2px] rounded-full bg-accent-cyan/0 group-hover:bg-accent-cyan/40 motion-safe:transition-colors motion-safe:duration-200" />
            <span className="flex items-center justify-center h-7 w-7 rounded-lg bg-bg-surface text-text-muted group-hover:text-accent-cyan motion-safe:transition-colors motion-safe:duration-150 mb-2">
              {p.icon}
            </span>
            <span className="block text-[13px] text-text-primary font-medium leading-snug">{p.label}</span>
            <span className="block text-[11px] text-text-muted mt-1 leading-snug">{p.description}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
