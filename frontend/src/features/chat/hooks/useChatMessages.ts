"use client";

import { useState, useRef, useCallback, useEffect } from "react";
import { type ChatMessage } from "../api";

export function useChatMessages() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const streamingMessagesRef = useRef<Map<number, ChatMessage[]>>(new Map());
  const thinkingRef = useRef<Map<number, string>>(new Map());
  const toolEventsRef = useRef<Map<number, any[]>>(new Map());

  const getMessagesForConv = useCallback((convId: number) => {
    if (streamingMessagesRef.current.has(convId)) {
      return streamingMessagesRef.current.get(convId)!;
    }
    return [];
  }, []);

  const setMessagesForConv = useCallback((convId: number, msgs: any[]) => {
    streamingMessagesRef.current.set(convId, msgs);
  }, []);

  const addMessage = useCallback((convId: number, message: any) => {
    const current = streamingMessagesRef.current.get(convId) ?? [];
    streamingMessagesRef.current.set(convId, [...current, message]);
  }, []);

  const updateStreamingMessage = useCallback((convId: number, updates: Partial<any>) => {
    const current = streamingMessagesRef.current.get(convId) ?? [];
    const idx = current.findIndex((m) => m.id === -1);
    if (idx >= 0) {
      const updated = [...current];
      updated[idx] = { ...updated[idx], ...updates };
      streamingMessagesRef.current.set(convId, updated);
    }
  }, []);

  const finalizeStreamingMessage = useCallback((convId: number, finalId: number, finalTokens: number, thinkingContent?: string) => {
    const current = streamingMessagesRef.current.get(convId) ?? [];
    const idx = current.findIndex((m) => m.id === -1);
    if (idx >= 0) {
      const updated = [...current];
      updated[idx] = { ...updated[idx], id: finalId, tokens: finalTokens, thinking_content: thinkingContent };
      streamingMessagesRef.current.set(convId, updated);
    }
  }, []);

  const clearConversationCache = useCallback((convId: number) => {
    streamingMessagesRef.current.delete(convId);
  }, []);

  return {
    messages,
    setMessages,
    streamingMessagesRef,
    thinkingRef,
    toolEventsRef,
    getMessagesForConv,
    setMessagesForConv,
    addMessage,
    updateStreamingMessage,
    finalizeStreamingMessage,
    clearConversationCache,
  };
}
