"use client";

import { useState, useEffect, useCallback } from "react";
import { chatApi, type Conversation } from "../api";

export function useConversations() {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  
  // Restore activeId from sessionStorage on mount
  const [activeId, setActiveId] = useState<number | null>(() => {
    try {
      const stored = sessionStorage.getItem("cortex_active_conversation");
      return stored ? parseInt(stored, 10) : null;
    } catch { return null; }
  });

  const loadConversations = useCallback(async () => {
    try {
      setLoading(true);
      const res = await chatApi.list();
      setConversations(res.conversations);
    } catch {
      setError("Failed to load conversations");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadConversations();
  }, [loadConversations]);

  const createConversation = useCallback(async (title: string) => {
    const conv = await chatApi.create(title);
    setConversations((prev) => [conv, ...prev]);
    return conv;
  }, []);

  const deleteConversation = useCallback(async (id: number) => {
    await chatApi.delete(id);
    setConversations((prev) => prev.filter((c) => c.id !== id));
    if (activeId === id) setActiveId(null);
  }, [activeId]);

  const renameConversation = useCallback(async (id: number, title: string) => {
    await chatApi.rename(id, title);
    setConversations((prev) => prev.map((c) => (c.id === id ? { ...c, title } : c)));
  }, []);

  return {
    conversations,
    loading,
    error,
    activeId,
    setActiveId,
    setConversations,
    loadConversations,
    createConversation,
    deleteConversation,
    renameConversation,
  };
}
