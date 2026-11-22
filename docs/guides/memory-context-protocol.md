# Memory Context Protocol — Implementation Guide

> **Version:** 1.0  
> **Status:** Implemented  
> **Protocol Owner:** CORTEX Memory Team

---

## Overview

The Memory Context Protocol (MCP) is a unified, budget-aware system for assembling user context into LLM prompts. It replaces all ad-hoc prompt assembly with a single contract: **providers contribute context blocks → assembler budgets and orders them → single system prompt produced**.

### Goals

1. **Single source of truth** — One protocol owns all user-facing context assembly
2. **Budget awareness** — Token budgets are explicit, enforced, and model-aware
3. **Cross-chat recall** — Fresh conversations recall earlier conversation details
4. **Personalization** — Learned preferences alter real model output
5. **Graceful degradation** — Provider failures never crash the reply

---

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    ContextAssemblyService                    │
├─────────────────────────────────────────────────────────────┤
│  1. Run providers concurrently (isolated DB sessions)       │
│  2. Measure token cost of each block                        │
│  3. Allocate budget by provider share                       │
│  4. Trim blocks at item boundaries                          │
│  5. Drop lowest-priority blocks until budget fits           │
│  6. Render: base_prompt + blocks + adaptation_instruction   │
└─────────────────────────────────────────────────────────────┘
                            │
        ┌───────────────────┼───────────────────┐
        ▼                   ▼                   ▼
   ┌─────────┐         ┌──────────┐        ┌────────┐
   │ Profile │         │Prefs     │        │Memories│
   │Provider │         │Provider  │        │Provider│
   └────┬────┘         └────┬─────┘        └────┬───┘
        │                   │                   │
        ▼                   ▼                   ▼
   User table         user_preferences   HybridRetriever
   (name, langs,      (style, expertise,  (LTM, semantic,
    frameworks,       project, topic,      episodic, Qdrant)
    projects,         constraint)          +
    contrib_style)                          Qdrant cortex_memories
```

---

## Core Types

### ContextRequest

```python
@dataclass(frozen=True)
class ContextRequest:
    session_factory: Callable[[], Session]
    user_id: int
    user_message: str
    conversation_id: int | None = None
    repo_id: int | None = None
    model_context_window: int = 8192
    reserved_output_tokens: int = 2048
    tool_overhead_tokens: int = 0
    base_prompt: str = ""
    operational_prompt: str = ""
    purpose: str = "chat"  # or "agent"
```

### ContextBlock

```python
@dataclass
class ContextBlock:
    provider: str
    title: str
    text: str
    tokens: int
    priority: int
    items: list[dict[str, Any]] = field(default_factory=list)
```

### AssembledContext

```python
@dataclass
class AssembledContext:
    system_prompt: str          # Complete rendered prompt
    blocks: list[ContextBlock]  # Included blocks (priority order)
    total_tokens: int
    fixed_tokens: int           # base + operational + adaptation
    budget_tokens: int          # model_window - reserved - tools
    remaining_tokens: int       # Budget left for history
    budget: dict[str, int]      # Actual token spend per provider
    dropped: list[str]          # Provider names that were dropped
    adaptation_instruction: str # Fixed instruction appended to blocks
```

---

## Provider Contract

```python
@runtime_checkable
class ContextProvider(Protocol):
    name: str
    priority: int  # Lower = higher priority (kept first under pressure)

    async def provide(self, request: ContextRequest) -> ContextBlock | None:
        """Return a block, or None when this provider has no content."""
```

### Built-in Providers

| Provider | Name | Priority | Purpose | Data Source |
|----------|------|----------|---------|-------------|
| Profile | `profile` | 10 | chat, agent | `users` table |
| Preferences | `preferences` | 20 | chat, agent | `user_preferences` table |
| Memories | `memories` | 30 | chat, agent | LTM + semantic + episodic + Qdrant |
| Past Conversations | `past_conversations` | 40 | chat only | `conversation_summaries` + Qdrant `cortex_conversations` |
| RAG | `rag` | 50 | chat only | HybridRetrievalV2 (code/docs) |

**Purpose selection:**
- `chat` → all 5 providers
- `agent` → profile, preferences, memories only

---

## Budget Allocation

| Provider | Share | Min Tokens | Max Tokens |
|----------|-------|------------|------------|
| profile | 6% | 80 | 400 |
| preferences | 8% | 120 | 600 |
| memories | 15% | 300 | 1200 |
| past_conversations | 8% | 150 | 600 |
| rag | 20% | 200 | 2500 |

**Formula:**
```
reserved_output = max(requested_max, settings.LLM_MAX_TOKENS, ceil(window * 0.10))
tool_overhead = tool_rule_tokens + (max_iterations * iteration_reserve)
budget = model_window - reserved_output - tool_overhead
```

**Trimming rules:**
- Trim at item/sentence boundaries (never mid-UTF-8)
- Drop lowest-priority blocks first when over budget
- Keep profile/preferences before rag/past_conversations under pressure
- Return exact spend, remaining history allowance, dropped provider names

---

## Cross-Chat Recall

### Conversation Summaries

After each assistant reply:
1. Background task indexes new messages since last summary
2. Groups into blocks of ~40 messages (complete user/assistant pairs)
3. LLM summarizes with strict JSON schema: `{title, summary, topics[]}`
4. Persist to `conversation_summaries` table
5. Embed `title + summary` → Qdrant `cortex_conversations` collection

### Recall at Chat Time

When user sends message in conversation B:
1. `PastConversationsProvider` queries Qdrant `cortex_conversations`
2. Filters: `user_id = current_user`, `conversation_id != current_conversation`
3. Returns top 3 matching summaries
4. Renders as: `Title (ISO date): Summary` labeled "PAST CONVERSATIONS (earlier sessions)"

### Repair Backfill

Scheduler runs every 300s:
- Scans conversations where `newest_message_id > latest_summary.message_to`
- Also repairs `embedding_id IS NULL` summaries
- Bounded batch, fresh session per batch

---

## Preference Learning

### Inline Learner (per message)

After user message persists:
1. Regex patterns extract signals:
   - `explanation_depth=concise|in_depth`
   - `response_format=bullets|paragraphs|code`
   - `constraint=no_emoji|no_formatting`
   - `expertise=<topic>`
   - `project=<name>`
2. Upsert to `user_preferences` on `(user_id, kind, key)`
3. Confidence formula: `min(0.95, existing + 0.15)`
4. New value replaces old only if confidence exceeds stored by 20%

### Explicit Preferences (API)

`PUT /api/v1/memory/context/preferences`:
- `source="explicit"`, `confidence=1.0`
- Overrides learned conflicts immediately
- Learned conflict threshold (20%) only applies to inferred

---

## Memory Extraction

After assistant reply:
1. Background task takes newest 50 messages (not oldest!)
2. LLM extracts: facts, corrections, patterns, preferences, events
3. Validates grounding: 2+ significant words from user messages
4. Routes by type:
   - fact/correction/pattern/personality → LTM (`source="conversation"`)
   - style/expertise/project/topic/constraint → `user_preferences`
   - event → episodic memory
5. Deduplicates: normalized content + vector similarity > 0.92

---

## Consolidation & Decay

### Consolidator (every 600s)

Per user, single transaction:
1. **Merge duplicates** — Normalized title/content, SequenceMatcher > 0.95
2. **Resolve corrections** — `correction` supersedes matching `fact` title
3. **Resolve preference conflicts** — Keep highest confidence per `(kind, key)`
4. **Decay stale** — LTM ×0.98, prefs ×0.995 if not reinforced 14 days
5. **Prune** — Inactive, confidence < 0.15 after 30 days
6. **Repair embeddings** — Backfill LTM rows with null `embedding_id`

---

## API Endpoints

### Context Preview
```
GET /api/v1/memory/context/preview?query=<text>
```
Returns full `AssembledContext` for debugging — no LLM call.

### Preferences CRUD
```
GET    /api/v1/memory/context/preferences?kind=<kind>&active_only=true
PUT    /api/v1/memory/context/preferences          # Create/explicit upsert
PATCH  /api/v1/memory/context/preferences/{id}     # Update
DELETE /api/v1/memory/context/preferences/{id}     # Deactivate (soft)
```

---

## Call Sites (All User-Facing LLM Paths)

| Path | Protocol Purpose | Notes |
|------|------------------|-------|
| `POST /conversations/{id}/messages` (chat) | `chat` | Full 5 providers |
| `agent_loop()` | `agent` | 3 providers (no RAG, no past_convs) |
| `ExecutorAgent._execute_with_llm()` | `agent` | Uses agent's `model_id` |
| `ExecutorAgent._execute_direct()` | `agent` | Falls back to protocol |
| `POST /memory/search/answer` | `chat` | Code context in operational_prompt |

**Internal specialized calls (NOT protocol):**
- Title generation
- Memory extraction
- Conversation summarization
- Planner/verifier/compactor internals

---

## Degradation Behavior

| Failure | Behavior |
|---------|----------|
| Provider exception | Logged WARNING, treated as `None` (block dropped) |
| Qdrant unavailable | Vector providers return empty; keyword/core fallbacks used |
| Ollama/LLM unavailable | Chat returns error; background tasks retry with backoff |
| Embedding failure | LTM write succeeds; embedding retried by consolidation |

**Never:** Provider failure crashes the user-facing reply.

---

## Database Schema

### conversation_summaries
```sql
id, user_id, conversation_id, message_from, message_to,
title, summary, topics (JSONB), embedding_id,
created_at, updated_at
-- Unique: (conversation_id, message_from)
-- Indexes: (user_id, created_at DESC), (conversation_id)
```

### user_preferences
```sql
id, user_id, kind, key, value, confidence,
source, source_id, last_seen_at, is_active,
created_at, updated_at
-- Check: confidence BETWEEN 0 AND 1
-- Partial unique: (user_id, kind, key) WHERE is_active
-- Index: (user_id, is_active, confidence DESC)
```

---

## Testing

### Unit Tests
- `tests/memory/test_context_protocol.py` — Assembler budget logic
- `tests/memory/test_context_providers.py` — Provider behavior
- `tests/memory/test_protocol_call_site_parity.py` — All call sites use protocol

### Integration Tests
- `tests/memory/test_memory_context_e2e.py` — Live E2E against Postgres/Qdrant/Ollama

### Key Assertions
- Cross-conversation recall works
- Preferences alter real output (`concise` vs `in_depth`)
- `constraint=no_emoji` produces no emoji
- User isolation holds (SQL + Qdrant)
- Budget respected under pressure
- Degradation without reply failure

---

## Migration

```bash
# Apply
uv run alembic upgrade head

# Verify
uv run alembic current
# Should show: bc7bd8c1b17b (head)

# Rollback
uv run alembic downgrade aec874fe106e
uv run alembic upgrade head
```

---

## Removed Code (Per Inventory)

| Component | Status | Reason |
|-----------|--------|--------|
| `personality.builder` | Deleted | Superseded by protocol shim |
| `ConversationService.extract_insights` | Deleted | Moved to `MemoryExtractionService` |
| `MemoryManager.consolidate_from_conversation` | Deleted | No callers; replaced by `MemoryConsolidator` |
| `CrossFileSearch` | Deleted | No callers |
| `RAGPipeline.build_messages` | Deleted | No callers; replaced by protocol |
| Legacy `/api/v1/memory/search` | Deleted | Duplicate of v1 unified search |

---

## Debugging

### Preview Endpoint
```bash
curl -H "Authorization: Bearer <token>" \
  "http://localhost:8000/api/v1/memory/context/preview?query=test"
```
Shows: all blocks, token spend, budget, dropped providers.

### Logs
- Provider failures: `WARNING` level with provider name + exception
- Consolidation: `INFO` per-user stats (merged, resolved, decayed, pruned)
- Extraction: `INFO` per-conversation extraction count

---

## Future Extensions

- **Prospective memory** — "Remind me to X when Y"
- **SM-2 forgetting curve** — Spaced repetition for long-term retention
- **Semantic scoring** — Cross-encoder re-ranking for memories
- **Multi-modal context** — Image/audio embeddings in protocol blocks