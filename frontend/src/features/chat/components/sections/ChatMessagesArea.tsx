"use client";

import { cn } from "@/shared/lib/utils";
import { MessageBubble } from "../MessageBubble";
import { ToolActivity } from "../ToolActivity";
import type { ChatMessage, ToolEvent, Source } from "../../api";

interface ChatMessagesAreaProps {
  messages: ChatMessage[];
  activeId: number | null;
  toolEvents: ToolEvent[];
  toolEventsRef: React.RefObject<Map<number, ToolEvent[]>>;
  messagesEndRef: React.RefObject<HTMLDivElement | null>;
  isCurrentlyStreaming: boolean;
  sources: Source[];
  typingCount: number;
  isOthersTyping: boolean;
}

export function ChatMessagesArea({
  messages,
  activeId,
  toolEvents,
  toolEventsRef,
  messagesEndRef,
  isCurrentlyStreaming,
  sources,
  typingCount,
  isOthersTyping,
}: ChatMessagesAreaProps) {
  return (
    <div ref={messagesEndRef} className="flex-1 min-h-0 overflow-y-auto px-4 sm:px-6 py-4">
      {!activeId ? (
        <div className="flex flex-col items-center justify-center h-full" />
      ) : (
        <>
          <div className="max-w-3xl mx-auto space-y-4 pb-4">
            {messages.map((msg, i) => (
              <div key={msg.id || i} className="space-y-3">
                <MessageBubble
                  role={msg.role === "system" ? "assistant" : msg.role}
                  content={msg.content}
                  thinkingContent={msg.thinking_content ?? undefined}
                  isStreaming={msg.id === -1}
                  timestamp={msg.created_at}
                  style={{ "--i": i } as React.CSSProperties}
                />
                {/* Tool events — each in its own bubble, staggered entrance */}
                {msg.role === "assistant" && i === messages.length - 1 && toolEvents.length > 0 && (
                  <div className="flex flex-col gap-1.5 ml-2">
                    {toolEvents.map((evt, j) => (
                      <div
                        key={`${evt.tool}-${j}`}
                        className="animate-fade-in"
                        style={{
                          animationDelay: `${j * 60}ms`,
                          animationFillMode: "backwards",
                        }}
                      >
                        <ToolActivity {...evt} />
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ))}
            <div ref={messagesEndRef} />
          </div>

          {/* Sources */}
          {sources.length > 0 && (
            <div className="border-t border-border-subtle px-4 sm:px-6 py-2">
              <details className="group" aria-label={`Sources panel with ${sources.length} items`}>
                <summary className="text-xs text-text-muted font-medium cursor-pointer hover:text-text-secondary motion-safe:transition-colors motion-safe:duration-150">
                  Sources ({sources.length})
                </summary>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {sources.map((s, i) => (
                    <span key={i} className="rounded-md border border-border-subtle bg-bg-elevated px-2 py-0.5 text-xs text-text-muted font-mono">
                      {s.file_path.split("/").pop()}
                    </span>
                  ))}
                </div>
              </details>
            </div>
          )}

          {/* Typing indicator */}
          {isOthersTyping && (
            <div className="px-4 sm:px-6 py-1">
              <p className="text-xs text-text-muted italic">
                Someone is typing{typingCount > 1 ? ` (${typingCount})` : ""}…
              </p>
            </div>
          )}
        </>
      )}
    </div>
  );
}
