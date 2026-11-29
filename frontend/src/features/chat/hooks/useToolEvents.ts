"use client";

import { useState, useRef, useCallback, useEffect } from "react";
import { type ToolEvent } from "../api";

export function useToolEvents() {
  const [toolEvents, setToolEvents] = useState<ToolEvent[]>([]);
  const toolEventsRef = useRef<Map<number, ToolEvent[]>>(new Map());

  const addToolEvent = useCallback((convId: number, event: ToolEvent) => {
    const current = toolEventsRef.current.get(convId) ?? [];
    toolEventsRef.current.set(convId, [...current, event]);
  }, []);

  const updateToolEvent = useCallback((convId: number, toolName: string, updates: Partial<any>) => {
    const current = toolEventsRef.current.get(convId) ?? [];
    const idx = current.findLastIndex((e) => e.tool === toolName && (e.status === "calling" || e.status === "approval"));
    if (idx >= 0) {
      const updated = [...current];
      updated[idx] = { ...updated[idx], ...updates };
      toolEventsRef.current.set(convId, updated);
    }
  }, []);

  const getToolEvents = useCallback((convId: number) => {
    return toolEventsRef.current.get(convId) ?? [];
  }, []);

  const setToolEventsForConv = useCallback((convId: number, events: ToolEvent[]) => {
    toolEventsRef.current.set(convId, events);
  }, []);

  const clearToolEvents = useCallback((convId: number) => {
    toolEventsRef.current.delete(convId);
  }, []);

  // Sync with local state for the active conversation
  useEffect(() => {
    // This will be called when active conversation changes
  }, []);

  return {
    toolEvents,
    setToolEvents,
    toolEventsRef,
    addToolEvent,
    updateToolEvent,
    getToolEvents,
    setToolEventsForConv,
    clearToolEvents,
  };
}
