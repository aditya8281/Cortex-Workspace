"use client";

import { cn } from "@/shared/lib/utils";

interface ChatContextRibbonProps {
  activeId: number | null;
  messages: { role: string; content: string }[];
  selectedModel: string | null;
}

export function ChatContextRibbon({
  activeId,
  messages,
  selectedModel,
}: ChatContextRibbonProps) {
  if (!activeId || messages.length === 0) return null;

  return (
    <div id="context-ribbon" className="px-4 sm:px-6 pb-1">
      <div className="flex items-center gap-2 text-[10px] text-text-muted">
        <span className="inline-block w-1.5 h-1.5 rounded-full bg-accent-cyan" />
        <span>{messages.length} message{messages.length !== 1 ? "s" : ""}</span>
        {selectedModel && (
          <>
            <span className="w-px h-3 bg-border-subtle" />
            <span className="font-mono">{selectedModel}</span>
          </>
        )}
      </div>
    </div>
  );
}
