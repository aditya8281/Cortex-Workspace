"use client";

import { useState, useCallback } from "react";

export function useDrafts() {
  const [drafts, setDrafts] = useState<Record<number, string>>({});

  const getDraft = useCallback((convId: number) => {
    return drafts[convId] ?? "";
  }, [drafts]);

  const setDraft = useCallback((convId: number, value: string) => {
    setDrafts((prev) => ({ ...prev, [convId]: value }));
  }, []);

  const clearDraft = useCallback((convId: number) => {
    setDrafts((prev) => {
      const next = { ...prev };
      delete next[convId];
      return next;
    });
  }, []);

  return {
    drafts,
    getDraft,
    setDraft,
    setDrafts,
    clearDraft,
  };
}
