# Memory Context Protocol — Design Spec

**Date:** 2026-11-22
**Status:** Approved (design), pending spec review
**Scope:** Long-term memory, cross-chat recall, preference learning, personalization-driven generation

---

## 1. Problem

CORTEX chats work, but the assistant does not *remember*. It cannot answer "what did we decide about the memory engine last week?", it does not adapt explanation depth, and it re-learns the same facts every session.

### 1.1 Audit evidence (2026-11-22)

| ID | Defect | Location | Effect |
|----|--------|----------|--------|
| D1 | Prompt-time memory lookup does `ILIKE '%<entire user message>%'` | `backend/app/services/memory/long_term.py:162` | Topical recall never matches a real sentence; only top-3-by-confidence "core" memories reach the prompt → personalization is static, not contextual |
| D2 | `get_messages(limit)` orders ASC + LIMIT → returns **oldest** N | `backend/app/services/interaction/conversation.py:133-140` | Extraction (`limit=50`) and history (`limit=500`) read oldest messages; new turns never extracted; >500-message chats lose newest turns |
| D3 | No embeddings for long-term memory; Qdrant had **zero collections** | `long_term_memories.embedding_id` never set; planned `services/interaction/conversation_memory.py` does not exist | No similarity search; no vector recall of past conversations |
| D4 | Only `long_term_memories` written from chat | `conversation.py:187-345` | No episodic memory of events/decisions; working memory unused in chat |
| D5 | No consolidation | `MemoryManager.consolidate_from_conversation` exists with no caller | Facts accumulate forever; conflicts never resolved |
| D6 | No preference learning | `User.preferences_json`, `programming_languages`, `current_projects` only injected if manually set | Assistant never learns style, expertise, projects |
| D7 | Token budget unenforced | `conversations.py:284-291`; `config.py:140-145` | history 2000 + memory 2000 + RAG 4000 + unbounded profile/tools vs 8192 window |
| D8 | Confidence reinforcement `+0.01` per injection, no decay | `personality/builder.py:207-212` | Runaway self-reinforcement of stale memories |
| D9 | Agent loop injects no memory | `backend/app/agents/loop.py:105-123` | Tool-agent surface has zero personalization |
| D10 | No tests for prompt assembly, extraction, or cross-chat recall | `tests/` | Regressions undetected |

### 1.2 Goals

1. **Cross-chat recall** — a fresh conversation can surface the actual earlier conversation and its details.
2. **Automatic memory formation** — facts, preferences, decisions, and corrections are learned automatically from turns.
3. **Consolidation** — duplicates merged, conflicts resolved, stale memories decayed.
4. **Preference learning** — explanation depth, style, expertise, projects, topics learned and *used*.
5. **Personalization affects generation** — learned context measurably changes what the model produces.
6. **One protocol** — a single pluggable context layer between persistence and the LLM, replacing scattered prompt-assembly logic.

### 1.3 Non-goals

- No model fine-tuning, no embeddings model swap (Ollama `nomic-embed-text`, 768-dim, already working).
- No rewrite of the existing tool loop, streaming, or RAG pipeline internals — they are wrapped, not rewritten.
- No new message broker. Background work runs in-process (asyncio); the repo has no running Celery worker.
- No multi-tenant vector isolation beyond `user_id` payload filters (already the repo's isolation model).

---

## 2. Architecture — the Memory Context Protocol

A **protocol** (not a monolith): a fixed contract that context producers implement, plus one assembler that owns budgeting and injection. New context sources plug in without touching the chat path.

```
                       ┌──────────────────────── Memory Context Protocol ────────────────────────┐
                       │                                                                          │
  user message ──► ContextRequest ──► provider registry ──► ContextBlock[] ──► ContextAssembler │
                       │                 (Profile,           (title, text,        │                │
                       │                  Preferences,        tokens,              │ budget        │
                       │                  Memories,           citations)           │ allocation    │
                       │                  PastConversations,                       │ + trimming    │
                       │                  Rag)                                     ▼                │
                       │                                                        AssembledContext  │
                       └────────────────────────────────────────────────────────────┬─────────────┘
                                                                                    │
                                            system prompt + history + budget report
                                                                                    │
                                                                                    ▼
                                                        LLM (chat path, agent loop)
```

### 2.1 Contract — `backend/app/services/memory/protocol.py`

```python
@dataclass(frozen=True)
class ContextRequest:
    session_factory: Callable[[], Session]
    user_id: int
    user_message: str
    conversation_id: int | None
    repo_id: int | None
    model_context_window: int      # resolved from active model, fallback settings
    reserved_output_tokens: int     # output + 10% context reserve
    tool_overhead_tokens: int       # measured tool rules + per-iteration reserve
    base_prompt: str                # base personality / agent identity
    operational_prompt: str         # tool rules, focus guards, operational instructions
    purpose: str                    # "chat" | "agent" | "extraction"

    @property
    def budget_tokens(self) -> int:
        return max(
            0,
            self.model_context_window
            - self.reserved_output_tokens
            - self.tool_overhead_tokens,
        )

@dataclass
class ContextBlock:
    provider: str                   # stable id, e.g. "memories"
    title: str                      # rendered header, e.g. "RELEVANT MEMORIES"
    text: str                       # rendered body
    tokens: int
    priority: int                   # lower number = kept longer when trimming
    items: list[dict]               # retained citations: ids, scores, sources, rendered text

@runtime_checkable
class ContextProvider(Protocol):
    name: str
    priority: int
    async def provide(self, request: ContextRequest) -> ContextBlock | None: ...
```

Rules:

- A provider never mutates the prompt; it returns one block.
- A provider never raises into the caller: implementation wraps failures and returns `None` (degrade silently, log at warning).
- A provider is stateless per call; all state lives in DB/Qdrant.

### 2.2 Providers

| Provider | Priority | Source | Content |
|----------|----------|--------|---------|
| `profile` | 10 | `User` row | name, languages, frameworks, projects, contribution style |
| `preferences` | 20 | `user_preferences` (new) | learned style/expertise/project/topic/constraint, decayed + confidence-ranked |
| `memories` | 30 | `long_term_memories` + `semantic_memories` + `episodic_memories` | hybrid recall (vector ∪ keyword ∪ core), ranked |
| `past_conversations` | 40 | `conversation_summaries` (new) + Qdrant `cortex_conversations` | top earlier turns from *other* conversations, with title + date |
| `rag` | 50 | existing `rag_pipeline` | repo code/doc excerpts (wrapped, unchanged) |

Priority = trimming order. Lower priority is dropped first when the budget is exceeded.

A provider registry owns default provider sets. `chat` uses profile, preferences, memories, past_conversations, and rag; `agent` uses profile, preferences, and memories. Adding a provider changes the registry only, never the chat call site.

### 2.3 Assembler — `backend/app/services/memory/assembly.py`

```python
class ContextAssemblyService:
    def __init__(self, providers: Sequence[ContextProvider] | None = None): ...
    async def build(self, request: ContextRequest) -> AssembledContext: ...

@dataclass
class AssembledContext:
    system_prompt: str
    blocks: list[ContextBlock]
    total_tokens: int
    budget: dict[str, int]        # per-provider token spend
    dropped: list[str]            # providers trimmed out
```

Assembly steps:

1. Run providers (concurrently, each isolated in try/except).
2. Compute per-provider allowance = `budget_tokens * share` (shares in §5), clamped by provider min/max.
3. Trim blocks exceeding their allowance (truncate at block boundary, then sentence boundary).
4. If total still exceeds budget, drop blocks from highest priority number upward, then trim the remainder.
5. Render system prompt = base personality + blocks in priority order + fixed adaptation instruction + operational prompt.
6. Return budget report and only retained block/item metadata for observability, usage tracking, and tests.

Providers receive a session factory and open their own session. The assembler never shares one SQLAlchemy session across concurrent provider tasks.

### 2.4 Integration points

- **Chat path** — `backend/app/api/v1/interaction/conversations.py::_generate_response_task_impl` replaces its ad-hoc prompt assembly (profile/memory/RAG string concatenation) with `ContextAssemblyService.build(...)`. The tool loop, streaming, and persistence stay as-is.
- **Agent loop** — `backend/app/agents/loop.py` builds the same system prompt through the protocol with `purpose="agent"` (profile, preferences, memories providers only). Fixes D9.
- **Debug endpoint** — `GET /api/v1/memory/context/preview?query=...` returns the assembled blocks + token budget for the current user. Enables tests and user-visible transparency.

---

## 3. Data model

### 3.1 `conversation_summaries` (new)

| Column | Type | Notes |
|--------|------|-------|
| id | int PK | |
| user_id | int FK users.id, indexed | isolation boundary |
| conversation_id | int FK conversations.id, indexed | |
| message_from | int | first `conversation_messages.id` in the block |
| message_to | int | last `conversation_messages.id` in the block |
| title | str(255) | |
| summary | text | ≤ 300 tokens |
| topics | JSONB list[str] | |
| embedding_id | str(128) nullable | |
| created_at / updated_at | timestamptz | |

Unique: `(conversation_id, message_from)`. Index: `(user_id, created_at desc)`.

### 3.2 `user_preferences` (new)

| Column | Type | Notes |
|--------|------|-------|
| id | int PK | |
| user_id | int FK users.id, indexed | |
| kind | str(32) | `style` / `expertise` / `project` / `topic` / `constraint` |
| key | str(128) | normalized slug, e.g. `explanation_depth` |
| value | text | |
| confidence | float | 0..1, decays over time |
| source | str(32) | `conversation` / `explicit` / `profile` |
| source_id | int nullable | conversation id |
| last_seen_at | timestamptz | |
| is_active | bool | |
| created_at / updated_at | timestamptz | |

Unique: partial unique index on `(user_id, kind, key)` where `is_active = true`. Inactive superseded rows remain auditable until pruning. Index: `(user_id, is_active, confidence desc)`.

### 3.3 Qdrant collections

| Collection | Point id | Payload |
|------------|----------|---------|
| `cortex_memories` | `memory-{long_term_memory_id}` | `user_id, memory_id, category, confidence, created_at` |
| `cortex_conversations` | `summary-{conversation_summary_id}` | `user_id, conversation_id, summary_id, topics, created_at` |

Both cosine distance, 768-dim, `user_id` mandatory filter on every search.

### 3.4 Migration

One Alembic revision creating both tables and their indexes. Must define `upgrade()` and `downgrade()`, run `alembic revision` + `alembic upgrade head`, and be verified by `make db-reset`.

---

## 4. Retrieval — `backend/app/services/memory/retrieval.py`

`MemoryRetriever.recall(user_id, query, limit=12) -> list[ScoredMemory]`

### 4.1 Candidate generation (union)

1. **Vector** — Qdrant `cortex_memories`, top 20, filter `user_id`.
2. **Keyword** — user-scoped rows from `long_term_memories`, `semantic_memories`, `episodic_memories` scored in Python by token overlap (BM25-lite over title+content). DB-agnostic, works on SQLite in tests.
3. **Core identities** — top 3 active `long_term_memories` by confidence (always included; the "who is this user" floor).

### 4.2 Fusion

Reciprocal-rank fusion: `score = Σ 1/(60 + rank)` over the three candidate lists. Dedupe by memory id.

### 4.3 Final ranking

| Signal | Weight |
|--------|--------|
| semantic similarity (vector score, 0 when absent) | 0.45 |
| keyword overlap | 0.25 |
| recency (exponential decay, 30-day half-life) | 0.15 |
| confidence (decayed) | 0.10 |
| usage (`access_count`, log-scaled) | 0.05 |

Category boost: `correction` ×1.25, `preference` ×1.20, `fact` ×1.0, `pattern` ×1.05, `context` ×1.0.
Stale memories (`last_seen_at` older than 90 days and confidence < 0.5) are excluded unless they are the only match.

### 4.4 Degradation

Qdrant unavailable → vector candidates empty, keyword + core still answer. Embedding service unavailable → the protocol uses a strict embedding operation that raises instead of returning deterministic mock vectors; vector candidates are empty and keyword + core still answer. Retrieval never fails the turn.

---

## 5. Prompt blocks and token budgeting

### 5.1 Budget allocation

`reserved_output_tokens = max(requested_max_tokens, settings.LLM_MAX_TOKENS, ceil(model_context_window * 0.10))`
`tool_overhead_tokens = measured tool-rule tokens + (max_tool_iterations * per_iteration_reserve)`
`budget_tokens = model_context_window - reserved_output_tokens - tool_overhead_tokens`

`model_context_window` = active model context length when known (e.g. qwen3:8b ≈ 32768), else `settings.LLM_CONTEXT_SIZE` (8192).
Resolution order: (1) context length of the model used for this turn, from `model_catalog` / provider model metadata when the model is known; (2) the running LLM provider's reported context window; (3) `settings.LLM_CONTEXT_SIZE`.

| Block | Share of `budget_tokens` | Min | Max (tokens) |
|-------|-------------------------|-----|--------------|
| profile | 6% | 80 | 400 |
| preferences | 8% | 120 | 600 |
| memories | 15% | 300 | 1200 |
| past conversations | 8% | 150 | 600 |
| rag | 20% | 200 | 2500 |
| history | remainder after base prompt, operational prompt, and provider blocks | — | remainder |

The 10% output reserve is included in `reserved_output_tokens`, not a provider share.

Rules:

- Base personality, operational/tool instructions, provider blocks, and history all count toward the model-window limit.
- No block may exceed its max; trim at block boundary, then sentence boundary.
- If fixed prompts plus blocks exceed `budget_tokens`, drop blocks from highest priority number upward; then trim history oldest-first.
- Minimums apply only when the remaining budget can satisfy them; minimums never force the total over budget.
- History selection uses the **newest** messages (fixes D2): order DESC, take newest until budget, reverse back to chronological order.
- Budget report returned in `AssembledContext` and exposed by the preview endpoint.

### 5.2 Prompt shape

```
<base personality from settings.CORTEX_SYSTEM_PROMPT>

USER PROFILE
  Name: ...
  Languages: ...
  Projects: ...

USER PREFERENCES
  Explanation depth: concise, with examples
  Prefers: Python, PostgreSQL
  Working on: CORTEX memory engine

RELEVANT MEMORIES
  KNOWN FACTS
    · X — ...
  CORRECTIONS
    · Y — ...

PAST CONVERSATIONS (earlier sessions)
  · "Vector DB migration" — 2026-11-08 — decided to use Qdrant with user-scoped collections

<rag context>

Adapt to the user above: match their preferred explanation depth, use their
known stack and current projects, and respect stated constraints. Do not
mention this context explicitly.
```

The closing instruction is what makes personalization *influence generation* rather than merely being stored.

---

## 6. Learning pipeline

### 6.1 Inline — `backend/app/services/memory/preferences.py::PreferenceLearner`

Runs on the user turn before/with persistence, no LLM, < 5 ms.

Patterns (case-insensitive, normalized):

| Signal | Example | Preference |
|--------|---------|------------|
| depth | "explain briefly", "keep it short", "in depth", "detailed explanation" | `style/explanation_depth` |
| format | "as a table", "as bullet points", "show code" | `style/response_format` |
| stack | "I use Rust", "we use Postgres" | `expertise/*` |
| project | "I'm building X", "we're working on Y" | `project/*` |
| constraint | "never use X", "always do Y" | `constraint/*` |
| tone | "be concise", "no fluff", "friendly" | `style/tone` |

Behavior: upsert on `(user_id, kind, key)`; confidence `= min(0.95, existing + 0.15)`; `last_seen_at = now`.
Conflict rule: when the same `(kind, key)` already holds a different value, the new value replaces the old one only if its confidence exceeds the stored confidence by 20%; otherwise the stored value is kept and the conflict is ignored.

### 6.2 Background — LLM extraction

Triggered after the assistant reply via `asyncio.create_task` (never blocks the stream).

`MemoryExtractionService.extract(conversation_id, user_id)`:

1. Load the **newest** 50 messages (fixes D2) plus their message ids.
2. Build the extraction prompt: existing memories + preferences + conversation text.
3. LLM returns a JSON array of `{category, kind, title, content, confidence}` (`category` ∈ preference/pattern/correction/fact/context/personality; `kind` ∈ style/expertise/project/topic/constraint/fact/event).
4. Persist:
   - `category=fact|correction|pattern|personality` → `long_term_memories`
   - `kind=style|expertise|project|topic|constraint` → `user_preferences`
   - `kind=event` → `episodic_memories` (decisions, commitments, milestones)
5. Dedupe: normalized title/content match, or vector similarity > 0.92 against existing memories of that user.
6. Embed new long-term memories → upsert `cortex_memories`; update `embedding_id`.
7. On LLM failure → heuristic fallback (existing `_extract_via_heuristics`, extended to preferences) — extraction never blocks the turn and never silently produces nothing.

### 6.3 Consolidation — `backend/app/services/memory/consolidation.py`

Runs every 600 s in the existing periodic loop (`backend/app/main.py`).

1. **Dedupe** — merge near-duplicate memories (same user, normalized key or similarity > 0.95): keep the higher-confidence row, fold `access_count`, soft-delete the other.
2. **Conflict resolution** — same active preference `(kind, key)` with different values → keep the higher-confidence value, deactivate the losing row for audit, and record the winner's `source`. Fact conflicts are represented as explicit `correction` memories that supersede an exact normalized title; unrelated facts are not auto-merged.
3. **Decay** — `confidence *= 0.98` at most once per day per row for memories not reinforced in the last 14 days; preferences decay slower (`0.995`). Replaces the runaway `+0.01` reinforcement (D8): reinforcement drops to `+0.005` and only for memories actually selected and rendered into a prompt. Usage updates filter by `user_id` and update the same access timestamp used for staleness/decay.
4. **Prune** — inactive + confidence < 0.15 for > 30 days → hard delete (keeps prompt and retrieval clean).

### 6.4 Conversation indexing — `backend/app/services/memory/conversation_index.py`

Triggered after each reply (background task) and by a backfill job (startup + every 300 s).

1. Take unindexed message blocks per conversation (messages with id > `conversation_summaries.message_to` for that conversation).
2. Summarize the block with the LLM (≤ 300 output tokens): one-paragraph summary + up to 5 topics + a short title.
3. Insert `conversation_summaries` row.
4. Embed `title + summary` → upsert Qdrant `cortex_conversations`.
5. Idempotent: unique `(conversation_id, message_from)`; re-runs skip indexed ranges.

Backfill covers conversations created before this change.

---

## 7. Cross-chat recall flow

1. User opens a new conversation and asks "what did we decide about the memory engine?".
2. `past_conversations` provider embeds the question, searches Qdrant `cortex_conversations` with `user_id` filter, top 3.
3. Matches from **other** conversations are rendered as `PAST CONVERSATIONS (earlier sessions)` with conversation title, date, and summary text. Summaries from the current conversation are excluded here — those turns are already covered by the chat history block, and duplicating them wastes budget.
4. The `memories` provider also recalls facts extracted from those conversations (long-term memories with `source="conversation"`, `source_id=<conversation_id>`).
5. The LLM answers from the retrieved summary + facts, with citations available in the debug endpoint.

No retrieval → no block → the assistant answers normally (no fabrication of past conversations).

---

## 8. Personalization affecting generation

- `USER PREFERENCES` block carries learned depth/style/stack/project constraints.
- The closing adaptation instruction tells the model to match depth, use known stack, respect constraints, and to not mention the context.
- `profile` + `preferences` + `memories` + `past_conversations` blocks are stable and small, so they survive trimming.
- Verification (end-to-end, real `qwen3:8b`):
  - set `style/explanation_depth = concise` → answer is materially shorter than with `in depth`;
  - set `project/… = Cortex memory engine` → answer mentions the project when asked "what should I work on next?";
  - `constraint/… = never use emojis` → answer contains no emoji.

---

## 9. Background jobs

Implemented in-process (no Celery — no worker runs in this deployment).

| Job | Interval | Location | Failure handling |
|-----|----------|----------|------------------|
| `conversation_index_backfill` | startup + 300 s | `main.py` periodic loop | warning, continue |
| `memory_consolidation` | 600 s | `main.py` periodic loop | warning, continue |
| `llm_memory_extraction` | per turn (task) | `conversations.py` | per-conversation try/except |
| `preference_inline` | per turn | `conversations.py` | never blocks, log at debug |

All periodic jobs must use a **separate DB session** (not the request session) and must not hold the event loop for long.

---

## 10. Failure handling

| Failure | Behavior |
|---------|----------|
| Qdrant down | Vector candidates skipped; keyword + core memories still injected; warning logged |
| Embedding service down | Same as above; `embedding_id` stays null; retry on next consolidation cycle |
| LLM extraction fails | Heuristic fallback; turn unaffected |
| Conversation summarization fails | Block left unindexed; next cycle retries |
| Consolidation fails | Warning; next cycle retries; no data loss (transactional) |
| Provider raises | Caught by assembler; provider skipped; other providers unaffected |

---

## 11. API changes

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/v1/memory/context/preview?query=...` | Assembled blocks + token budget for debugging/testing |
| GET | `/api/v1/memory/preferences` | List learned preferences |
| PUT | `/api/v1/memory/preferences` | Set/update one preference (explicit correction path) |
| DELETE | `/api/v1/memory/preferences/{id}` | Remove a preference |

All endpoints require auth and scope by `current_user.id`. Response models defined in `backend/app/schemas/memory/`.

---

## 12. Testing strategy

### 12.1 Unit (SQLite, fast)

- Retrieval ranking: synthetic memories, verify signal weights and category boost.
- Keyword scoring: token overlap behavior; empty query returns core identities.
- Preference learner: each pattern → expected `(kind, key)`.
- Budget allocator: each block capped; priority trimming order; history keeps newest.
- Consolidation: dedupe, conflict resolution, decay, prune.
- Protocol contract: a fake provider returning `None` / raising → assembler degrades.

### 12.2 Integration (Postgres, marked)

- Cross-chat recall: create conversation A (fact X) → index → new conversation B asks about X → assert `past_conversations` block contains A's summary and `memories` block contains the extracted fact.
- Persistence: memories/preferences/summaries survive a session/engine restart (query DB after reconnect).
- Extraction: newest-window behavior (messages > 50 are used, not the oldest).
- Conflict: two contradictory facts → consolidation keeps one, supersedes the other.
- Budget: full prompt stays under `model_context_window - reserved_output` for a 500-message conversation.

### 12.3 End-to-end (real `qwen3:8b` via Ollama) — mandatory completion gate

- Ask about a fact stated in a conversation from a previous session → answer contains the fact (not a generic guess).
- Preference changes measurable output: concise vs in-depth answer length; project mention; no-emoji constraint.
- Streaming unaffected: reply still streams, persists, and is retrievable afterwards.

These checks are mandatory for completion. If Postgres, Qdrant, or Ollama is unavailable, the result is **not complete**; the missing live evidence must be reported and verified before acceptance.

### 12.4 Gates

`make lint`, `make format`, `make check`, `cd frontend && npm test`, `make db-reset`, `alembic upgrade head`. No regressions in the existing 2082-test backend suite.

---

## 13. Phasing

| Phase | Contents | Ships as |
|-------|----------|----------|
| **1. Foundation** | Protocol + assembler + budget allocator; newest-window fix; hybrid retrieval; profile/preferences/memories providers; chat path integration | Correct, budgeted, ranked context |
| **2. Depth** | `conversation_summaries` table; `cortex_conversations` collection; conversation indexer; `past_conversations` provider; backfill job | Cross-chat recall |
| **3. Personalization** | `user_preferences` table; inline learner; background LLM extraction; preferences provider; adaptation instruction; consolidation + decay | Preferences that change responses |
| **4. Parity & hardening** | Agent-loop injection; preview/preferences endpoints; docs; full e2e suite | Complete, documented, verified |

Each phase is independently shippable and leaves the system in a working state.

---

## 14. Risks and mitigations

| Risk | Mitigation |
|------|------------|
| Embedding cost/latency per turn | Embeddings happen in background tasks; prompt-time retrieval is one vector query (batch) |
| Qdrant unavailable in some deployments | Keyword + core fallbacks keep personalization working |
| Prompt bloat from many memories | Hard caps per block + priority trimming + pruning |
| Extraction noise polluting memory | Confidence thresholds, dedupe, decay, prune, and `is_active` soft-delete |
| Cross-chat leakage between users | `user_id` filter mandatory in every Qdrant query and every SQL query; asserted in tests |
| Schema migration on existing DBs | Additive only (new tables); `upgrade`/`downgrade` both defined; verified with `make db-reset` |

---

## 15. Change map

**New files**

```
backend/app/services/memory/protocol.py               # contract
backend/app/services/memory/assembly.py               # ContextAssemblyService
backend/app/services/memory/retrieval.py              # MemoryRetriever
backend/app/services/memory/preferences.py            # PreferenceLearner + PreferenceService
backend/app/services/memory/consolidation.py          # MemoryConsolidator
backend/app/services/memory/conversation_index.py     # ConversationIndexer
backend/app/models/memory/conversation_summary.py     # ConversationSummary
backend/app/models/memory/user_preference.py          # UserPreference
backend/app/schemas/memory/context.py                 # Pydantic schemas
backend/app/api/v1/memory/context.py                  # preview + preferences endpoints
migrations/versions/<rev>_add_memory_context_protocol.py
tests/memory/test_context_protocol.py
tests/memory/test_retrieval_ranking.py
tests/memory/test_preference_learning.py
tests/memory/test_conversation_recall.py              # Postgres e2e
```

**Modified files**

```
backend/app/api/v1/interaction/conversations.py      # use protocol; background learning
backend/app/agents/loop.py                            # agent path uses protocol
backend/app/services/personality/builder.py           # delegate to protocol (thin shim)
backend/app/services/memory/long_term.py              # embedding_id population, decay-aware search
backend/app/services/interaction/conversation.py      # newest-window message loading
backend/app/main.py                                  # periodic jobs
backend/app/api/router.py                             # register new routers
```

---

## 16. Acceptance criteria

1. A fact stated in conversation A is retrievable in conversation B (different session), verified end-to-end against a real model.
2. Learned preferences demonstrably change output (depth, project mention, constraint).
3. Prompt assembly is exclusively through `ContextAssemblyService`; no other module concatenates memory into a prompt.
4. Total prompt tokens stay within the budget for a 500-message conversation and a 200-memory user.
5. `user_id` isolation holds for every memory read/write/query (asserted by tests).
6. Fresh install works: `make db-reset` → `alembic upgrade head` → app boots clean.
7. Existing backend suite, lint, format, and frontend tests stay green.
