"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import { subscribeToStream, type Source, type ToolEvent } from "../api";

interface UseChatStreamOptions {
  activeId: number | null;
  isGenerating: boolean;
  onEvent: (event: any) => void;
  onDone: (data: { total_tokens: number; sources: Source[]; tool_calls: number }) => void;
  onError: (error: string) => void;
}

export function useChatStream({
  activeId,
  isGenerating,
  onEvent,
  onDone,
  onError,
}: UseChatStreamOptions) {
  const abortRef = useRef<AbortController | null>(null);
  const streamConvIdRef = useRef<number | null>(null);
  const reconnectAttempts = useRef(0);
  const MAX_RECONNECTS = 3;

  const abortPrevStream = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    streamConvIdRef.current = null;
  }, []);

  const _resubscribeStream = useCallback(async (convId: number) => {
    if (streamConvIdRef.current === convId) return;

    abortPrevStream();
    const controller = new AbortController();
    abortRef.current = controller;
    streamConvIdRef.current = convId;

    let assistantContent = "";
    let thinkingContent = "";

    try {
      for await (const event of subscribeToStream(convId, controller.signal)) {
        if (streamConvIdRef.current !== convId) return;
        if (event.type === "thinking" && event.content) {
          thinkingContent += event.content;
        }
        if (event.type === "chunk" && event.content) {
          assistantContent += event.content;
        }
        if (event.type === "done") {
          return;
        }
      }
    } catch {
      // Ignore errors during resubscribe
    }
  }, []);

  const _streamResponse = useCallback(async (convId: number, content: string) => {
    abortPrevStream();
    const controller = new AbortController();
    abortRef.current = controller;
    streamConvIdRef.current = convId;

    const isStillActive = () => !controller.signal.aborted && streamConvIdRef.current === convId;

    const updateMessages = (updater: (prev: any[]) => any[]) => {
      // This will be overridden by the parent component
    };

    try {
      for await (const event of subscribeToStream(convId, controller.signal)) {
        if (!isStillActive()) return;
        // Events are handled by the parent component via onEvent
      }
    } catch (err) {
      if (!isStillActive()) return;
    }
  }, []);

  const subscribe = useCallback(async () => {
    if (!activeId || !isGenerating) return;

    abortPrevStream();
    const controller = new AbortController();
    abortRef.current = controller;
    streamConvIdRef.current = activeId;

    for (let attempt = 0; attempt <= 3; attempt++) {
      try {
        for await (const event of subscribeToStream(activeId, controller.signal)) {
          if (streamConvIdRef.current !== activeId) return;
          
          if (event.type === "done") {
            onDone({
              total_tokens: event.total_tokens ?? 0,
              sources: event.sources ?? [],
              tool_calls: event.tool_calls ?? 0,
            });
            return;
          }
          
          onEvent(event);
        }
        
        if (streamConvIdRef.current !== activeId) return;
        
        if (attempt < 3) {
          await new Promise((r) => setTimeout(r, 500 * (attempt + 1)));
          continue;
        }
        
        onError("Connection lost. The response may still be generating.");
        return;
      } catch (err) {
        if (streamConvIdRef.current !== activeId) return;
        if (attempt < 3) {
          await new Promise((r) => setTimeout(r, 500 * (attempt + 1)));
          continue;
        }
        onError("Connection lost. The response may still be generating.");
        return;
      }
    }
  }, [activeId, isGenerating, onEvent, onDone, onError]);

  useEffect(() => {
    if (isGenerating && activeId) {
      subscribe();
    }
    return () => abortPrevStream();
  }, [isGenerating, activeId, subscribe]);

  return { abortPrevStream, _resubscribeStream, _streamResponse };
}
