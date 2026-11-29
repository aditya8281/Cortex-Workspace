"use client";

import { useEffect, useState, useRef, useCallback } from "react";
import { useAuth } from "@/shared/auth/AuthProvider";
import { useRouter } from "next/navigation";
import { cn } from "@/shared/lib/utils";
import { DocumentIcon, SearchIcon, BrainIcon, BoltIcon, MenuIcon } from "@/shared/ui/icons";
import { ConversationSidebar } from "./components/ConversationSidebar";
import {
  chatApi,
  sendMessage,
  subscribeToStream,
  approveToolCall,
  type Conversation,
  type ChatMessage,
  type Source,
} from "./api";
import { ToolActivity, type ToolEvent } from "./components/ToolActivity";
import {
  downloads as modelsDownloads,
  getDefaultModel,
  setDefaultModel,
  type InstalledModel,
} from "@/features/models/api";
import { useChatTyping } from "@/shared/ws/useChatTyping";
import {
  useConversations,
  useChatStream,
  useChatMessages,
  useToolEvents,
  useDrafts,
} from "./hooks";
import {
  ChatHeader,
  ChatEmptyState,
  ChatMessagesArea,
  ChatInputArea,
  ChatContextRibbon,
} from "./components/sections";

export default function ChatPage() {
  const { user, loading } = useAuth();
  const router = useRouter();

  // ── Refs ──────────────────────────────────────────────────────────────
  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const skipFetchRef = useRef(false);
  const userScrolledUpRef = useRef(false);
  const generatingRef = useRef<Set<number>>(new Set());
  const thinkingRef = useRef<Map<number, string>>(new Map());
  const abortRef = useRef<AbortController | null>(null);
  const streamConvIdRef = useRef<number | null>(null);
  const toolEventsRef = useRef<Map<number, ToolEvent[]>>(new Map());
  const streamingMessagesRef = useRef<Map<number, ChatMessage[]>>(new Map());

  // ── Conversation Management ──────────────────────────────────────────
  const {
    conversations,
    activeId,
    setActiveId,
    loadConversations,
    setConversations,
    createConversation,
    deleteConversation,
    renameConversation,
  } = useConversations();

  // ── Chat Messages & Streaming ────────────────────────────────────────
  const {
    messages,
    setMessages,
    streamingMessagesRef: _streamingMessagesRef, // from hook, not used directly
    thinkingRef: _thinkingRef,
    toolEventsRef: _toolEventsRef,
    getMessagesForConv,
    setMessagesForConv,
    addMessage,
    updateStreamingMessage,
    finalizeStreamingMessage,
    clearConversationCache,
  } = useChatMessages();

  // ── Helpers ──────────────────────────────────────────────────────────

  const setGenerating = useCallback((convId: number, active: boolean) => {
    const next = new Set(generatingRef.current);
    if (active) next.add(convId); else next.delete(convId);
    generatingRef.current = next;
    setGeneratingIds(new Set(next));
    try {
      sessionStorage.setItem("cortex_generating", JSON.stringify([...next]));
    } catch { /* quota exceeded — non-critical */ }
  }, []);

  const handleStreamEvent = useCallback((event: any) => {
    if (activeId == null) return;
    
    if (event.type === "thinking" && event.content) {
      thinkingRef.current.set(activeId, (thinkingRef.current.get(activeId) ?? "") + event.content);
    } else if (event.type === "chunk" && event.content) {
      // Clear thinking when content starts streaming
      thinkingRef.current.set(activeId, "");
      // Update the streaming assistant message
      setMessages((prev) => {
        const idx = prev.findIndex((m) => m.id === -1);
        if (idx >= 0) {
          const updated = [...prev];
          updated[idx] = { ...updated[idx], content: updated[idx].content + event.content };
          return updated;
        }
        return prev;
      });
    } else if (event.type === "tool_call" && event.tool) {
      const events = toolEventsRef.current.get(activeId) ?? [];
      const last = events[events.length - 1];
      if (last && last.tool === event.tool && last.status === "calling") {
        last.status = "approval";
        last.callId = event.call_id;
        last.args = event.args ?? last.args;
        last.onApprove = async (callId: string, approved: boolean) => {
          try { await approveToolCall(activeId, callId, approved); } catch {}
        };
        toolEventsRef.current.set(activeId, [...events]);
        setToolEvents([...toolEventsRef.current.get(activeId)!]);
      } else if (event.type === "tool_result" && event.tool) {
        const events = toolEventsRef.current.get(activeId) ?? [];
        const last = events.findLast((e) => e.tool === event.tool && (e.status === "calling" || e.status === "approval"));
        if (last) {
          last.status = event.denied ? "denied" : "done";
          last.result = event.result;
        }
        toolEventsRef.current.set(activeId, [...events]);
        setToolEvents([...toolEventsRef.current.get(activeId)!]);
      }
    }
    }, []);

    const handleStreamDone = useCallback((data: { total_tokens: number; sources: Source[]; tool_calls: number }) => {
      setSources(data.sources ?? []);
      if (activeId != null) {
        // Clear any remaining thinking
        thinkingRef.current.set(activeId, "");
        setGenerating(activeId, false);
      }
    }, []);

    const handleStreamError = useCallback((error: string) => {
      setChatError(error);
    }, []);

  // ── Tool Events ──────────────────────────────────────────────────────
  const {
    toolEvents,
    setToolEvents,
    toolEventsRef: _toolEventsRef2,
    addToolEvent,
    updateToolEvent,
    getToolEvents,
    setToolEventsForConv,
    clearToolEvents,
  } = useToolEvents();

  // ── Drafts ───────────────────────────────────────────────────────────
  const {
    drafts,
    getDraft,
    setDraft,
    setDrafts,
    clearDraft,
  } = useDrafts();

  // ── State ────────────────────────────────────────────────────────────
  const [sources, setSources] = useState<Source[]>([]);
  const [installedModels, setInstalledModels] = useState<InstalledModel[]>([]);
  const [selectedModel, setSelectedModel] = useState<string | null>(null);
  const [chatError, setChatError] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [generatingIds, setGeneratingIds] = useState<Set<number>>(new Set());

  const isCurrentlyStreaming = activeId != null && generatingIds.has(activeId);

  // ── Streaming ────────────────────────────────────────────────────────
  const {
    abortPrevStream,
    _resubscribeStream,
    _streamResponse,
  } = useChatStream({
    activeId,
    isGenerating: isCurrentlyStreaming,
    onEvent: handleStreamEvent,
    onDone: handleStreamDone,
    onError: handleStreamError,
  });

  // Typing indicators
  const { sendTyping, isOthersTyping, typingCount } = useChatTyping({
    conversationId: activeId,
    userId: user ? Number(user.id) : undefined,
  });

    useEffect(() => {
      try {
        if (activeId == null) sessionStorage.removeItem("cortex_active_conversation");
        else sessionStorage.setItem("cortex_active_conversation", String(activeId));
      } catch { /* non-critical */ }
    }, [activeId]);

    useEffect(() => {
      if (!loading && !user) router.push("/auth");
    }, [user, loading, router]);

    useEffect(() => {
      setSelectedModel(getDefaultModel());
      modelsDownloads
        .installed()
        .then((res) => {
          const chatModels = res.models.filter((m) => !m.capabilities.includes("embedding"));
          setInstalledModels(chatModels);
          setSelectedModel((current) =>
            current && chatModels.some((m) => m.model_id === current)
              ? current
              : (chatModels[0]?.model_id ?? null),
          );
        })
        .catch(() => {});
      restoreGeneratingState();
    }, []);

  // Restore generating state from sessionStorage
  const restoreGeneratingState = useCallback(() => {
    try {
      const raw = sessionStorage.getItem("cortex_generating");
      if (raw) {
        const restored = new Set(JSON.parse(raw) as number[]);
        if (restored.size > 0) {
          generatingRef.current = restored;
          setGeneratingIds(restored);
        }
      }
      } catch (_) { /* non-critical */ }
}, []);

  // Load conversations
  useEffect(() => {
      (async () => {
        try {
          const res = await chatApi.list();
          setConversations(res.conversations);
        } catch (_) { setChatError("Failed to load conversations"); }
      })();
    }, []);

    // Load conversations on activeId change
    useEffect(() => {
      if (!activeId) {
        setMessages([]);
        return;
      }
      if (skipFetchRef.current) {
        skipFetchRef.current = false;
        return;
      }
      chatApi.get(activeId).then((conv) => {
        setMessages(conv.messages);
        const isGenerating = generatingRef.current.has(activeId) || (() => {
          try {
            const raw = sessionStorage.getItem("cortex_generating");
            return raw ? (JSON.parse(raw) as number[]).includes(activeId) : false;
          } catch { return false; }
        })();
        if (isGenerating) {
          _resubscribeStream(activeId);
        }
      }).catch(() => setMessages([]));
    }, [activeId]);

    useEffect(() => {
      if (userScrolledUpRef.current) return;
      messagesEndRef.current?.scrollIntoView({
        behavior: isCurrentlyStreaming ? "auto" : "smooth",
      });
    }, [messages, isCurrentlyStreaming]);

    const handleScroll = useCallback(() => {
      const el = scrollRef.current;
      if (!el) return;
      const isNearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
      userScrolledUpRef.current = !isNearBottom;
    }, []);

    useEffect(() => {
      const el = scrollRef.current;
      if (!el) return;
      el.addEventListener("scroll", handleScroll, { passive: true });
      return () => el.removeEventListener("scroll", handleScroll);
    }, [handleScroll]);

    useEffect(() => {
      userScrolledUpRef.current = false;
    }, [activeId]);

    useEffect(() => {
      const onVisibilityChange = () => {
        if (document.hidden) {
          abortRef.current?.abort();
          abortRef.current = null;
        } else {
          if (activeId) {
            const isGenerating = generatingRef.current.has(activeId) || (() => {
              try {
                const raw = sessionStorage.getItem("cortex_generating");
                return raw ? (JSON.parse(raw) as number[]).includes(activeId) : false;
              } catch { return false; }
            })();
            if (isGenerating && streamConvIdRef.current !== activeId) {
              _resubscribeStream(activeId);
            }
          }
        }
      };
      document.addEventListener("visibilitychange", onVisibilityChange);
      return () => document.removeEventListener("visibilitychange", onVisibilityChange);
    }, [activeId]);

    // ── Event Handlers ────────────────────────────────────────────────

    const handleSend = useCallback(async (content: string) => {
      let convId = activeId;
      if (!convId) {
        try {
          const conv = await chatApi.create(content.slice(0, 50));
          setConversations((prev) => [conv, ...prev]);
          convId = conv.id;
          const userMsg: ChatMessage = {
            id: Date.now(), role: "user", content, tokens: 0, created_at: new Date().toISOString(),
          };
          setMessages([userMsg]);
          skipFetchRef.current = true;
          setActiveId(conv.id);
          setGenerating(conv.id, true);
          setSources([]);
          setToolEvents([]);
          _streamResponse(convId, content);
          return;
        } catch { return; }
      }

      const userMsg: ChatMessage = {
        id: Date.now(), role: "user", content, tokens: 0, created_at: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, userMsg, {
        id: -1, role: "assistant" as const, content: "", tokens: 0, created_at: new Date().toISOString(),
      }]);
      setGenerating(convId, true);
      setSources([]);
      _streamResponse(convId, content);
    }, [activeId]);

    const handleStopFn = async () => {
      if (!activeId) return;
      abortRef.current?.abort();
      abortRef.current = null;
      streamConvIdRef.current = null;
      try { await chatApi.cancel(activeId); } catch { /* best effort */ }
      setGenerating(activeId, false);
      const msg = (streamingMessagesRef.current.get(activeId) ?? []).find((m) => m.id === -1);
      if (msg) {
        msg.id = Date.now();
        streamingMessagesRef.current.delete(activeId);
      }
      toolEventsRef.current.delete(activeId);
      setToolEvents([]);
      thinkingRef.current.delete(activeId);
    };

    const handleStop = useCallback(handleStopFn, [activeId, setGenerating]);

    const handleSelectConversationFn = (id: number) => {
      abortPrevStream();
      setSources([]);
      setToolEvents(toolEventsRef.current.get(id) ?? []);
      setActiveId(id);
      setSidebarOpen(false);
    };

    const handleSelectConversation = useCallback(handleSelectConversationFn, []);

    const handleDraftChangeFn = (value: string) => {
      if (activeId) {
        setDrafts((prev) => ({ ...prev, [activeId]: value }));
      }
    };

    const handleDraftChange = useCallback(handleDraftChangeFn, [activeId]);

    if (loading) return null;
    if (!user) return null;

    const activeConv = conversations.find((c) => c.id === activeId);

    return (
      <div className="relative flex h-full min-h-0 flex-col bg-bg-base">
        <ConversationSidebar
          open={sidebarOpen}
          onClose={() => setSidebarOpen(false)}
          conversations={conversations}
          activeId={activeId}
          generatingIds={generatingIds}
          onSelect={handleSelectConversation}
          onDelete={(id) => {
            if (activeId === id) {
              abortPrevStream();
              setGenerating(id, false);
            }
            setConversations((prev) => prev.filter((c) => c.id !== id));
            if (activeId === id) { setActiveId(null); setMessages([]); }
            chatApi.delete(id).catch(() => setChatError("Failed to delete"));
          }}
          onRename={(id, title) => {
            setConversations((prev) => prev.map((c) => c.id === id ? { ...c, title } : c));
            chatApi.rename(id, title).catch(() => setChatError("Failed to rename"));
          }}
          error={chatError}
          onClearError={() => setChatError(null)}
          onNewChat={async () => {
            try {
              abortPrevStream();
              const conv = await chatApi.create("New conversation");
              setConversations((prev) => [conv, ...prev]);
              setActiveId(conv.id);
              setMessages([]);
              setSidebarOpen(false);
            } catch { setChatError("Failed to create"); }
          }}
        />

        {/* Main chat area */}
        <div className="flex flex-1 flex-col min-h-0 min-w-0">
          {/* ── Header ──────────────────────────────────────────────── */}
          <ChatHeader
            activeConv={activeConv}
            installedModels={installedModels}
            selectedModel={selectedModel}
            onModelChange={setSelectedModel}
            sidebarOpen={sidebarOpen}
            onSidebarToggle={() => setSidebarOpen((prev) => !prev)}
          />

          {/* ── Messages ────────────────────────────────────────────── */}
          <ChatMessagesArea
            messages={messages}
            activeId={activeId}
            toolEvents={toolEvents}
            toolEventsRef={toolEventsRef}
            messagesEndRef={messagesEndRef}
            isCurrentlyStreaming={isCurrentlyStreaming}
            sources={sources}
            typingCount={typingCount}
            isOthersTyping={isOthersTyping}
          />

          {/* Context ribbon */}
          <ChatContextRibbon
            activeId={activeId}
            messages={messages}
            selectedModel={selectedModel}
          />

          {/* Input */}
          <ChatInputArea
            activeId={activeId}
            isCurrentlyStreaming={isCurrentlyStreaming}
            onSend={handleSend}
            onTyping={sendTyping}
            getDraft={getDraft}
            onValueChange={handleDraftChange}
            onStop={handleStop}
          />
        </div>
      </div>
  );
}
