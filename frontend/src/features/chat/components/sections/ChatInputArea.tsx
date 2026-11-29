"use client";

import { cn } from "@/shared/lib/utils";
import { StreamingIndicator } from "../StreamingIndicator";
import { ChatInput } from "../ChatInput";

interface ChatInputAreaProps {
  activeId: number | null;
  isCurrentlyStreaming: boolean;
  onSend: (content: string) => void;
  onTyping: () => void;
  getDraft: (id: number) => string;
  onValueChange: (value: string) => void;
  onStop: () => void;
}

export function ChatInputArea({
  activeId,
  isCurrentlyStreaming,
  onSend,
  onTyping,
  getDraft,
  onValueChange,
  onStop,
}: ChatInputAreaProps) {
  return (
    <>
      {/* Streaming indicator — centered bar above input */}
      {activeId && isCurrentlyStreaming && (
        <div className="flex justify-center px-4 sm:px-6 pb-3">
          <StreamingIndicator centered />
        </div>
      )}

      {/* Input */}
      <div className="pb-20">
        <ChatInput
          onSend={onSend}
          onTyping={onTyping}
          disabled={isCurrentlyStreaming}
          initialValue={getDraft(activeId ?? 0) ?? ""}
          onValueChange={onValueChange}
          onStop={onStop}
        />
      </div>
    </>
  );
}
