# Memory Context Protocol Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `subagent-driven-development` (recommended) or an equivalent plan-execution skill to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace scattered prompt/memory assembly with one Memory Context Protocol, then make CORTEX recall earlier conversations, learn preferences, and let learned context materially change generated responses.

**Architecture:** One pluggable context-provider contract feeds one budget-aware assembler. Postgres remains source of truth; Qdrant provides semantic recall. Learning runs inline for cheap signals and in background for LLM extraction. Every user-facing LLM path uses the protocol; verified superseded code is removed only after usage and route audits.

**Tech Stack:** FastAPI, Python 3.12, SQLAlchemy 2.0, Alembic, Pydantic 2, Qdrant, Ollama (`qwen3:8b`, `nomic-embed-text`), pytest/SQLite, Next.js 15/TypeScript.

**Approved spec:** `docs/superpowers/specs/2026-11-22-memory-context-protocol-design.md`

---

## Global Constraints

- Protocol owns user context assembly. No new module may concatenate profile, preference, memory, or past-conversation text directly into an LLM prompt.
- Every user-scoped SQL and Qdrant operation filters by `user_id`. Never trust client-provided ownership IDs.
- User-facing LLM paths must use protocol: chat, agent loop, legacy agent executor, memory search answer.
- Internal helper LLM calls (title generation, extraction, summarization) remain specialized and must not receive unrelated user memory.
- Provider failures degrade to omitted blocks. They must never fail the reply.
- Background work uses a fresh DB session and never blocks SSE completion.
- No speculative deletion. A candidate is deleted only after repository-wide imports, runtime route inspection, frontend calls, tests, and OpenAPI checks prove it is unused or fully migrated.
- Run `make lint` and `make format` after each logical unit. Run focused tests during development and full gates before completion.
- Commit after each task. Conventional Commit subject <= 50 chars. No generated files or runtime artifacts in commits.
- Database changes use Alembic. Define `upgrade()` and `downgrade()`. Verify `alembic upgrade head`, downgrade/upgrade cycle, and `make db-reset`.

---

## Phase 1 — Foundation

### Task 1: Baseline and migration/dead-code inventory

**Files:**
- Create: `docs/superpowers/plans/2026-11-22-memory-context-protocol-inventory.md`
- Reference: `docs/superpowers/specs/2026-11-22-memory-context-protocol-design.md`

**Interfaces:**
- Consumes: repository tree, FastAPI route table, frontend API calls.
- Produces: verified inventory of prompt call sites, memory read/write paths, duplicate routes, and deletion candidates.

- [ ] **Step 1: Record baseline quality gates**

Run:

```bash
uv run pytest -q --tb=short
uv run ruff check backend/ tests/
uv run mypy backend/ --ignore-missing-imports --explicit-package-bases --implicit-optional
```

Expected: baseline result recorded in inventory. Existing failures must be distinguished from regressions introduced by this plan.

- [ ] **Step 2: Inventory every user-facing LLM prompt path**

Search and record:

```bash
rg -n "llm_manager\.(chat|chat_stream)|_llm_chat\(|system_prompt\s*=" backend/app
rg -n "build_system_prompt|CORTEX_MEMORY_TEMPLATE|CORTEX_PROFILE_TEMPLATE|memory_block|rag_context" backend/app
```

Inventory rows must include path, user identity source, current prompt assembly, memory access, and migration target.

- [ ] **Step 3: Inventory route ownership**

Use FastAPI route inspection to list every route whose path contains `/memory`. Mark duplicate method/path pairs and the route that currently resolves first. Inspect frontend calls in `frontend/src/features/memory/api.ts` and `frontend/src/features/search/page.tsx`.

- [ ] **Step 4: Inventory deletion candidates**

At minimum evaluate:

- `backend/app/services/personality/builder.py` internal helpers and public shim.
- `ConversationService.extract_insights`, `_extract_via_llm`, `_extract_via_heuristics`.
- `MemoryManager.consolidate_from_conversation`.
- `backend/app/services/memory/search.py::CrossFileSearch`.
- `RAGPipeline.build_messages`.
- legacy duplicate `backend/app/api/memory.py::search_memory`.

For each candidate record: imports, callers, API exposure, frontend consumers, tests, replacement, and delete/keep decision. “No direct grep hit” is insufficient for public API code.

- [ ] **Step 5: Commit inventory**

```bash
git add docs/superpowers/plans/2026-11-22-memory-context-protocol-inventory.md
git commit -m "docs: map memory protocol migration scope"
```

---

### Task 2: Define protocol contract and budget allocator

**Files:**
- Create: `backend/app/services/memory/protocol.py`
- Create: `backend/app/services/memory/assembly.py`
- Create: `tests/memory/test_context_protocol.py`

**Interfaces:**
- Produces: `ContextRequest`, `ContextBlock`, `ContextProvider`, `AssembledContext`, `ContextAssemblyService`.
- Consumes: `backend.app.agents.token_counter.count_tokens`, `backend.app.core.config.settings`.

- [ ] **Step 1: Write failing contract tests**

Cover:

```python
def test_provider_contract_accepts_context_provider(): ...
def test_assembler_renders_blocks_in_priority_order(): ...
def test_assembler_skips_provider_returning_none(): ...
def test_assembler_skips_provider_that_raises(): ...
def test_assembler_caps_each_block(): ...
def test_assembler_drops_low_priority_blocks_first(): ...
def test_assembler_reports_budget_and_dropped_blocks(): ...
def test_assembler_counts_fixed_prompts_in_total(): ...
def test_assembler_appends_adaptation_instruction(): ...
```

Use fake providers; no DB or external services.

- [ ] **Step 2: Implement protocol types**

In `protocol.py` define:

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
    purpose: str = "chat"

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
    provider: str
    title: str
    text: str
    tokens: int
    priority: int
    items: list[dict[str, Any]] = field(default_factory=list)


@runtime_checkable
class ContextProvider(Protocol):
    name: str
    priority: int

    async def provide(self, request: ContextRequest) -> ContextBlock | None: ...
```

Also define `AssembledContext` with `system_prompt`, `blocks`, `total_tokens`, `remaining_tokens` (history allowance), `budget`, and `dropped`.

- [ ] **Step 3: Implement deterministic budget allocator**

Use one exact budget formula:

```text
reserved_output_tokens = max(requested_max_tokens, settings.LLM_MAX_TOKENS,
                             ceil(model_context_window * 0.10))
tool_overhead_tokens = measured_tool_rule_tokens + (max_tool_iterations * per_iteration_reserve)
budget_tokens = model_context_window - reserved_output_tokens - tool_overhead_tokens
```

Provider allowances are percentages of `budget_tokens`:

| Provider | Share | Min | Max |
|----------|-------|-----|-----|
| profile | 6% | 80 | 400 |
| preferences | 8% | 120 | 600 |
| memories | 15% | 300 | 1200 |
| past_conversations | 8% | 150 | 600 |
| rag | 20% | 200 | 2500 |

Rules:

- Base prompt, operational prompt, provider blocks, and history all count toward the model-window limit.
- Minimums apply only when remaining budget can satisfy them; minimums never force an over-budget total.
- Trim a block at item/sentence boundaries, never mid-UTF-8 character.
- If fixed prompts plus blocks exceed `budget_tokens`, remove blocks from highest priority number to lowest.
- Keep `profile` and `preferences` before optional `rag`/`past_conversations` when pressure is high.
- Return exact token spend, remaining history allowance, and dropped provider names.
- Append the fixed adaptation instruction after provider blocks: match explanation depth, use known stack/projects, respect constraints, and never mention the context explicitly.

Use `count_tokens`; add a conservative character-based fallback only if `count_tokens` raises.

- [ ] **Step 4: Implement assembler failure isolation**

Run providers concurrently. Each provider opens its own session from `request.session_factory`; never share one SQLAlchemy session across tasks. Each provider call is wrapped independently. Log provider name and exception at warning; return `None` for that provider only. Render blocks in ascending priority. When trimming removes individual items, return only retained item metadata so usage is reinforced only for items actually rendered.

- [ ] **Step 5: Run focused tests and quality gates**

```bash
uv run pytest tests/memory/test_context_protocol.py -v
uv run ruff check backend/app/services/memory/protocol.py backend/app/services/memory/assembly.py tests/memory/test_context_protocol.py
uv run mypy backend/app/services/memory/protocol.py backend/app/services/memory/assembly.py --ignore-missing-imports --explicit-package-bases --implicit-optional
```

- [ ] **Step 6: Commit**

```bash
git add backend/app/services/memory/protocol.py backend/app/services/memory/assembly.py tests/memory/test_context_protocol.py
git commit -m "feat: add memory context protocol contract"
```

---

### Task 3: Add conversation-summary and preference schema

**Files:**
- Create: `backend/app/models/memory/conversation_summary.py`
- Create: `backend/app/models/memory/user_preference.py`
- Create: `migrations/versions/<revision>_add_memory_context_protocol.py`
- Modify: `backend/app/models/memory/__init__.py`
- Modify: `backend/app/models/__init__.py`
- Modify: `tests/conftest.py`
- Modify: `tests/models/test_memory_models.py`

**Interfaces:**
- Produces: `ConversationSummary`, `UserPreference` ORM models and DB tables.
- Consumes: `users`, `conversations` tables.

- [ ] **Step 1: Write failing model tests**

Assert table names, required fields, uniqueness, defaults, and cascade/foreign-key behavior. User preference active-row uniqueness must be `(user_id, kind, key)` with one inactive superseded row allowed for audit. Summary uniqueness must be `(conversation_id, message_from)`.

- [ ] **Step 2: Implement `ConversationSummary`**

Required fields:

- `id`, `user_id`, `conversation_id`
- `message_from`, `message_to`
- `title`, `summary`, `topics`
- `embedding_id`, `created_at`, `updated_at`

Use timezone-aware timestamps. Store `topics` as JSONB in Postgres with the repository's SQLite JSONB compiler shim for tests. Enforce `title` length 255, `summary` as text, and indexes `(user_id, created_at desc)` plus unique `(conversation_id, message_from)`.

- [ ] **Step 3: Implement `UserPreference`**

Required fields:

- `id`, `user_id`
- `kind`, `key`, `value`
- `confidence`, `source`, `source_id`
- `last_seen_at`, `is_active`, timestamps

Valid kinds: `style`, `expertise`, `project`, `topic`, `constraint`. Enforce at service/schema layer, not only in the DB. Add confidence check `0 <= confidence <= 1`, partial unique index on `(user_id, kind, key)` where `is_active = true`, and index `(user_id, is_active, confidence desc)`.

- [ ] **Step 4: Generate and inspect Alembic revision**

Run:

```bash
uv run alembic revision -m "add memory context protocol"
```

Set `down_revision = "aec874fe106e"`. Inspect SQL before applying. Both `upgrade()` and `downgrade()` must create/drop only these two tables and their indexes. Do not edit unrelated revisions.

- [ ] **Step 5: Export models and register test metadata**

Update both model `__init__.py` files and `tests/conftest.py` imports so SQLite `Base.metadata.create_all()` sees new tables.

- [ ] **Step 6: Verify migration cycle**

With local Postgres running:

```bash
uv run alembic upgrade head
uv run alembic downgrade aec874fe106e
uv run alembic upgrade head
uv run pytest tests/models/test_memory_models.py -v
```

- [ ] **Step 7: Commit**

```bash
git add backend/app/models/memory migrations/versions backend/app/models/__init__.py tests/conftest.py tests/models/test_memory_models.py
git commit -m "feat: add context protocol persistence schema"
```

---

### Task 4: Implement hybrid memory retrieval

**Files:**
- Create: `backend/app/services/memory/retrieval.py`
- Modify: `backend/app/services/memory/long_term.py`
- Modify: `backend/app/services/intelligence/embedding_service.py`
- Modify: `backend/app/services/memory/memory_search.py`
- Modify: `backend/app/services/memory/episodic.py`
- Modify: `backend/app/services/memory/semantic.py`
- Create: `tests/memory/test_retrieval_ranking.py`
- Modify: `tests/services/test_memory_services.py`

**Interfaces:**
- Produces: `MemoryRetriever.recall(user_id, query, limit=12) -> list[ScoredMemory]`.
- Consumes: LTM, semantic, episodic tables; `EmbeddingService`; `VectorDB`; `cortex_memories` collection.

- [ ] **Step 1: Write failing retrieval tests**

Cover:

- Keyword overlap finds a memory when the whole user sentence is not a substring.
- Vector result contributes semantic similarity.
- Core high-confidence memory appears even with unrelated query.
- Reciprocal-rank fusion deduplicates same memory from multiple lists.
- Category boosts rank correction/preference appropriately using exact multipliers.
- Recency, confidence, and usage affect score.
- User 2 never sees user 1 memory.
- Qdrant failure returns keyword/core candidates.
- Empty query returns core identities.

- [ ] **Step 2: Implement normalized candidate representation**

Create a `ScoredMemory` dataclass with stable key `(memory_type, memory_id)`, title/content, category, confidence, timestamps, usage, source, and component scores.

- [ ] **Step 3: Implement keyword candidates**

Load a bounded, user-scoped set from long-term, semantic, and episodic tables. Score token overlap after stopword removal and basic normalization. Do not use whole-message `ILIKE` as primary matching.

- [ ] **Step 4: Implement vector candidates**

Use Qdrant collection `cortex_memories`, point ID `memory-{long_term_id}`, payload `{user_id, memory_id, category, confidence, created_at}`. Every search must include `user_id` filter. Qdrant unavailability yields an empty vector list, not an exception.

- [ ] **Step 5: Implement fusion and final score**

Use RRF (`1/(60 + rank)`) to merge candidates. Vector lookup returns top 20; core identities are the top 3 active LTM rows by confidence and are always retained. Recency uses a 30-day half-life. A memory is stale when last use is older than 90 days and confidence is below 0.5; stale memories are excluded unless they are the only match. Then score:

| Signal | Weight |
|--------|--------|
| semantic | 0.45 |
| keyword | 0.25 |
| recency | 0.15 |
| confidence | 0.10 |
| usage | 0.05 |

Apply exact category boosts: correction ×1.25, preference ×1.20, fact ×1.0, pattern ×1.05, context ×1.0. Exclude stale, low-confidence memories unless they are the only match.

- [ ] **Step 6: Persist LTM embeddings**

Extend `LongTermMemoryService.create/update` to compute `embedding_id`, embed `title + content`, and upsert `cortex_memories`. Add `EmbeddingService.embed_strict` for protocol use: it raises when no real ONNX/Ollama backend is available and never returns deterministic mock vectors. A vector/embedding failure must not roll back the Postgres write; embedding can be retried by consolidation/backfill.

- [ ] **Step 7: Make cortex-search use canonical retrieval**

Refactor `MemorySearchService.search` to delegate relevance search to `MemoryRetriever`, while retaining related/importance/recency endpoints and response compatibility. Working-memory-only searches remain supported.

- [ ] **Step 8: Run tests and commit**

```bash
uv run pytest tests/memory/test_retrieval_ranking.py tests/services/test_memory_services.py tests/api/test_cortex_memory_api.py -v
uv run ruff check backend/app/services/memory tests/memory tests/services/test_memory_services.py
git add backend/app/services/memory backend/app/services/intelligence/embedding_service.py tests/memory tests/services/test_memory_services.py
git commit -m "feat: add hybrid user memory retrieval"
```

---

### Task 5: Build providers and integrate chat path

**Files:**
- Create: `backend/app/services/memory/providers.py`
- Modify: `backend/app/services/intelligence/llm/manager.py`
- Modify: `backend/app/services/personality/builder.py`
- Modify: `backend/app/api/v1/interaction/conversations.py`
- Modify: `backend/app/services/interaction/conversation.py`
- Modify: `backend/app/core/config.py`
- Create: `tests/memory/test_context_providers.py`
- Modify: `tests/api/test_conversations_api.py`

**Interfaces:**
- Produces: `ProfileProvider`, `PreferencesProvider`, `MemoriesProvider`, `RagProvider`.
- Consumes: `ContextAssemblyService`, `MemoryRetriever`, existing `RAGPipeline`.

- [ ] **Step 1: Write failing provider tests**

Assert profile fields, learned preferences, relevant memories, RAG context, empty-provider behavior, and user isolation. Assert all provider output appears under protocol headers. Assert registry priority order `profile=10`, `preferences=20`, `memories=30`, `past_conversations=40`, `rag=50`; `chat` selects all five and `agent` selects profile/preferences/memories.

- [ ] **Step 2: Implement profile provider**

Read only `User` fields already exposed by profile API: name, languages, frameworks, projects, contribution style. Keep output compact. Do not inject `preferences_json` into this provider; learned preferences use the dedicated table.

- [ ] **Step 3: Implement provider registry**

Create `build_default_providers(purpose)` and `ProviderRegistry` in `providers.py`. Registry owns provider instances and priorities; chat and agent call sites never import concrete providers. `chat` selects all five; `agent` selects profile/preferences/memories.

- [ ] **Step 4: Implement memory provider**

Call `MemoryRetriever.recall`. Render category-grouped facts/corrections/patterns. Track citation items with memory type/id/score. The provider returns candidates only; after assembly, the caller uses `AssembledContext.blocks[*].items` to record usage for retained items through user-scoped queries: access count +1, last-used timestamp now, confidence +0.005 capped at 1.0. Dropped/trimmed items are not reinforced.

- [ ] **Step 5: Implement preferences provider**

Read active `user_preferences` rows for the current user. Task 8 will populate the learner and expand formatting, but Task 5 must register and render the provider so priority/budget behavior is complete from the start.

- [ ] **Step 6: Implement RAG provider**

Wrap existing `RAGPipeline.retrieve_context`; retain numbered citations and citation instruction. No second retrieval implementation.

- [ ] **Step 7: Fix newest-window message loading**

Change `ConversationService.get_messages(limit)` semantics to load the newest N messages and return them chronologically. Update `get_context_messages` to query newest rows directly and reverse only after selecting by token budget. Add a test with 600 messages proving the newest message survives.

- [ ] **Step 8: Replace chat prompt assembly**

In `_generate_response_task_impl`:

- Build tool rules, intent hints, and last-message focus instruction before assembly so their measured tokens count as operational overhead.
- Build one `ContextRequest` for the active model and conversation, including base personality and operational prompt text.
- Call `ContextAssemblyService.build`.
- Use `assembled.system_prompt` as the complete memory/context base.
- Remove direct profile/memory concatenation and direct RAG concatenation.
- Select history using `assembled.remaining_tokens`, not the old independent `settings.LLM_CONTEXT_SIZE` formula.

- [ ] **Step 9: Convert personality builder to compatibility shim**

`build_system_prompt` delegates to `ContextAssemblyService` for compatibility. Delete `_retrieve_memories` and `_format_memories` after callers migrate. Update `backend/app/services/personality/__init__.py`.

- [ ] **Step 10: Resolve model context window**

Add one resolver that checks model catalog/provider metadata for the active model, then the running provider's reported context window, then `settings.LLM_CONTEXT_SIZE`. Expose a public context-window accessor on `LLMManager`/providers instead of reading private `_n_ctx` from protocol code. Reserve `max(requested_max, settings.LLM_MAX_TOKENS, 10% of window)`. Unknown/missing metadata uses safe fallback.

- [ ] **Step 11: Run tests and commit**

```bash
uv run pytest tests/memory/test_context_protocol.py tests/memory/test_context_providers.py tests/api/test_conversations_api.py -v
uv run ruff check backend/app/services/memory backend/app/services/personality backend/app/api/v1/interaction/conversations.py tests/memory
git add backend/app/services/memory backend/app/services/personality backend/app/services/intelligence/llm/manager.py backend/app/api/v1/interaction/conversations.py backend/app/services/interaction/conversation.py backend/app/core/config.py tests/memory tests/api/test_conversations_api.py
git commit -m "feat: route chat context through protocol"
```

---

## Phase 2 — Cross-Chat Recall

### Task 6: Implement conversation indexing

**Files:**
- Create: `backend/app/services/memory/conversation_index.py`
- Modify: `backend/app/services/interaction/conversation.py`
- Modify: `backend/app/main.py`
- Create: `tests/memory/test_conversation_indexer.py`

**Interfaces:**
- Produces: `ConversationIndexer.index_conversation(conversation_id, user_id)`, `index_pending(user_id=None)`.
- Consumes: `conversation_messages`, `ConversationSummary`, LLM manager, `EmbeddingService`, Qdrant `cortex_conversations`.

- [ ] **Step 1: Write failing indexer tests**

Cover:

- New messages after last summary create a new summary block.
- Re-indexing same range is idempotent.
- Summaries contain title, summary, topics, message range.
- Qdrant upsert uses `summary-{summary_id}` and `user_id` payload.
- Failed summarization leaves range unindexed and does not crash reply.
- Failed embedding keeps DB summary with null `embedding_id`.

- [ ] **Step 2: Implement block selection**

Select messages after the latest summary’s `message_to`, include complete user/assistant pairs where possible, and cap each summary block at a fixed message/token count. Do not summarize from another user’s conversation.

- [ ] **Step 3: Implement structured summarization**

Call LLM with a strict JSON schema: `{title, summary, topics[]}`. Summary is one paragraph, maximum 300 output tokens, with at most five topics. Validate categories and lengths in Python. Fall back to deterministic truncation if LLM fails.

- [ ] **Step 4: Persist and embed**

Insert `ConversationSummary`, commit, embed `title + summary`, update `embedding_id`, and upsert Qdrant point. Vector failure must not discard summary.

- [ ] **Step 5: Trigger indexing after replies**

After assistant message persistence, schedule indexing in a background task using a fresh DB session. Mark stream done before scheduling.

- [ ] **Step 6: Add repair-capable backfill scheduler**

At startup and every 300 seconds, scan every conversation whose newest message id is greater than its latest summary `message_to`, not only conversations with no summaries. Also repair `conversation_summaries.embedding_id IS NULL` rows and active LTMs with null embeddings. Use a bounded batch and fresh session per batch. This scheduler belongs to cross-chat recall, not a later cleanup phase.

- [ ] **Step 7: Run tests and commit**

```bash
uv run pytest tests/memory/test_conversation_indexer.py -v
git add backend/app/services/memory/conversation_index.py backend/app/services/interaction/conversation.py backend/app/main.py tests/memory/test_conversation_indexer.py
git commit -m "feat: index conversation summaries for recall"
```

---

### Task 7: Add past-conversation provider

**Files:**
- Modify: `backend/app/services/memory/providers.py`
- Modify: `backend/app/services/memory/retrieval.py`
- Create: `tests/memory/test_past_conversation_recall.py`

**Interfaces:**
- Produces: `PastConversationsProvider`, `MemoryRetriever.recall_conversations(...)`.
- Consumes: Qdrant `cortex_conversations`, `conversation_summaries`, `conversations`.

- [ ] **Step 1: Write failing recall tests**

Create two conversations for one user and one for another user. Assert:

- Query in conversation B recalls summary from conversation A.
- Current conversation summaries are excluded from cross-chat block.
- Other user's summary never appears.
- Missing Qdrant falls back to recent keyword-scored summaries.
- Citation items include summary/conversation IDs and date.

- [ ] **Step 2: Implement vector and fallback recall**

Search Qdrant with `user_id` and `conversation_id != current` constraints. Return at most top 3 matches. The existing `VectorDB.search` supports only equality filters, so extend it carefully with an optional exclusion mapping or add a dedicated method without weakening existing filters. Validate tests against a mocked Qdrant client and live Qdrant.

- [ ] **Step 3: Render past-conversation block**

Render conversation title, ISO date, and summary. Clearly label as earlier sessions. Never claim a match when none exists.

- [ ] **Step 4: Run tests and commit**

```bash
uv run pytest tests/memory/test_past_conversation_recall.py -v
git add backend/app/services/memory/providers.py backend/app/services/memory/retrieval.py backend/app/core/vector_db.py tests/memory/test_past_conversation_recall.py
git commit -m "feat: recall earlier conversations across chats"
```

---

## Phase 3 — Personalization and Consolidation

### Task 8: Implement preference store and inline learner

**Files:**
- Create: `backend/app/services/memory/preferences.py`
- Create: `backend/app/schemas/memory/preference.py`
- Modify: `backend/app/services/memory/providers.py`
- Modify: `backend/app/api/v1/interaction/conversations.py`
- Create: `tests/memory/test_preference_learning.py`

**Interfaces:**
- Produces: `PreferenceService`, `PreferenceLearner`, `PreferenceUpsert`.
- Consumes: `user_preferences` table.

- [ ] **Step 1: Write failing learner tests**

Table-driven cases for depth, format, stack, project, constraint, and tone signals. Assert normalized `(kind, key)`, exact confidence formula `min(0.95, existing + 0.15)`, `last_seen_at`, conflict threshold, and user isolation. Include a performance assertion that normal-message scanning stays under 5 ms.

- [ ] **Step 2: Implement `PreferenceService`**

Provide list/get/create/update/deactivate methods scoped by `user_id`. Upsert on `(user_id, kind, key)`. A new value replaces an old value only when its confidence exceeds stored confidence by 20%; otherwise stored value remains.

- [ ] **Step 3: Implement deterministic `PreferenceLearner`**

Use normalized case-insensitive regex patterns from spec §6.1. No LLM. Store compact canonical values such as `explanation_depth=concise`, `response_format=bullets`, `constraint=no_emoji`, `expertise=Python`, `project=Cortex memory engine`.

- [ ] **Step 4: Apply learner inline**

After user-message persistence, run learner in same request task. Catch failures and continue. Target under 5 ms for normal messages.

- [ ] **Step 5: Implement preferences provider**

Render active preferences ranked by confidence and recency within 600-token cap. Group by kind with readable labels.

- [ ] **Step 6: Run tests and commit**

```bash
uv run pytest tests/memory/test_preference_learning.py -v
git add backend/app/services/memory/preferences.py backend/app/services/memory/providers.py backend/app/schemas/memory/preference.py backend/app/api/v1/interaction/conversations.py tests/memory/test_preference_learning.py
git commit -m "feat: learn user preferences inline"
```

---

### Task 9: Migrate extraction into protocol learning service

**Files:**
- Create: `backend/app/services/memory/extraction.py`
- Modify: `backend/app/services/interaction/conversation.py`
- Modify: `backend/app/api/v1/interaction/conversations.py`
- Modify: `backend/app/core/config.py`
- Create: `tests/memory/test_memory_extraction.py`

**Interfaces:**
- Produces: `MemoryExtractionService.extract(conversation_id, user_id, model=None)`.
- Consumes: newest conversation messages, LTM, semantic, episodic, preference stores.

- [ ] **Step 1: Write failing extraction tests**

Cover:

- Newest 50 messages are used, not oldest 50.
- Valid fact creates LTM row.
- Preference creates typed preference.
- Event creates episodic memory.
- Ungrounded LLM output is rejected.
- Duplicate fact reinforces rather than duplicating.
- LLM failure falls back to heuristics.
- Background failure does not affect reply.

- [ ] **Step 2: Implement strict extraction contract**

Ask LLM for raw JSON array with `category`, `kind`, `title`, `content`, `confidence`. Validate allowed values and ground content in user messages. Keep existing two-significant-word grounding rule.

- [ ] **Step 3: Route extracted records by type**

- fact/correction/pattern/personality -> LTM with `source="conversation"` and `source_id=conversation_id`
- style/expertise/project/topic/constraint -> `UserPreference` with `source="conversation"` and `source_id=conversation_id`
- event -> episodic memory with conversation provenance in `context`

Deduplicate normalized content and vector similarity above 0.92.

- [ ] **Step 4: Migrate heuristic fallback**

Move existing extraction heuristics into `MemoryExtractionService`, extending them to typed preferences and events. Delete old methods from `ConversationService` after tests pass.

- [ ] **Step 5: Schedule background extraction**

After reply persistence, use `asyncio.create_task` with a fresh session. Stream completion must not wait for extraction. Track task exceptions in logs.

- [ ] **Step 6: Run tests and commit**

```bash
uv run pytest tests/memory/test_memory_extraction.py tests/services/test_memory_services.py -v
git add backend/app/services/memory/extraction.py backend/app/services/interaction/conversation.py backend/app/api/v1/interaction/conversations.py backend/app/core/config.py tests/memory/test_memory_extraction.py
git commit -m "feat: extract memories through protocol learning"
```

---

### Task 10: Implement consolidation and decay

**Files:**
- Create: `backend/app/services/memory/consolidation.py`
- Modify: `backend/app/services/memory/long_term.py`
- Modify: `backend/app/services/memory/decay.py`
- Create: `tests/memory/test_consolidation.py`

**Interfaces:**
- Produces: `MemoryConsolidator.consolidate_user(user_id) -> ConsolidationReport`.
- Consumes: LTM, preferences, semantic, episodic, Qdrant.

- [ ] **Step 1: Write failing consolidation tests**

Cover duplicate merge, contradictory preference resolution, stale-memory decay, unused preference slower decay, pruning inactive low-confidence rows, cross-user isolation, and rollback after an injected mid-run failure.

- [ ] **Step 2: Implement duplicate merge**

Normalize title/content, merge near-duplicates, preserve higher confidence, fold access counts/source references, deactivate loser.

- [ ] **Step 3: Implement conflict resolution**

For same active preference `(kind, key)` with different value, keep higher confidence. Mark loser inactive and retain it for audit under the partial unique index. Fact contradictions are explicit `correction` memories that supersede an exact normalized title; unrelated facts are not auto-merged.

- [ ] **Step 4: Implement decay/prune**

LTM confidence multiplier 0.98 per cycle when not reinforced for 14 days; preferences 0.995. Reinforcement from actual use is +0.005, not +0.01 per injection, and updates are scoped by `user_id`. Prune inactive rows below 0.15 after 30 days.

Run one transaction per user/batch. The consolidator must not call helpers that commit independently; on any exception, roll back every change for that user and leave prior state unchanged.

- [ ] **Step 5: Keep existing forgetting service coherent**

Extend `ForgettingService` to report or delegate LTM/preference operations without duplicate decay algorithms. Existing `/memory/forget` endpoint remains compatible.

- [ ] **Step 6: Run tests and commit**

```bash
uv run pytest tests/memory/test_consolidation.py tests/services/test_memory_services.py -v
git add backend/app/services/memory/consolidation.py backend/app/services/memory/long_term.py backend/app/services/memory/decay.py tests/memory/test_consolidation.py
git commit -m "feat: consolidate and decay learned memory"
```

---

## Phase 4 — Parity, APIs, Cleanup, and Verification

### Task 11: Add periodic consolidation job

**Files:**
- Create: `backend/app/services/memory/jobs.py`
- Modify: `backend/app/main.py`
- Create: `tests/memory/test_memory_jobs.py`

**Interfaces:**
- Produces: `run_memory_consolidation`, periodic scheduler.
- Consumes: fresh DB sessions, indexer, consolidator.

- [ ] **Step 1: Write failing job tests**

Assert fresh sessions, user scoping, idempotency, and warning-on-failure behavior.

- [ ] **Step 2: Implement job functions**

- Consolidation: users with memory/preferences; bounded batch per run.
- The job opens/closes its own session. `MemoryConsolidator` owns one transaction per user/batch and rolls back that user's changes on failure.

- [ ] **Step 3: Add periodic scheduler**

Run consolidation every 600 seconds. Conversation backfill already runs at startup and every 300 seconds from Task 6. Disable jobs under pytest. Keep Ollama sync task intact. Ensure shutdown cancels or stops cleanly enough to avoid warnings.

- [ ] **Step 4: Run tests and commit**

```bash
uv run pytest tests/memory/test_memory_jobs.py -v
git add backend/app/services/memory/jobs.py backend/app/main.py tests/memory/test_memory_jobs.py
git commit -m "feat: schedule memory backfill and consolidation"
```

---

### Task 12: Migrate remaining user-facing LLM paths

**Files:**
- Modify: `backend/app/agents/loop.py`
- Modify: `backend/app/agents/run_manager.py`
- Modify: `backend/app/agents/executor.py`
- Modify: `backend/app/api/v1/memory/search.py`
- Modify: `backend/app/services/intelligence/rag_pipeline.py`
- Create: `tests/memory/test_protocol_call_site_parity.py`

**Interfaces:**
- Consumes: `ContextAssemblyService`, `ContextRequest`.
- Produces: protocol-based prompts for chat, agent loop, agent executor, and memory-search answer.

- [ ] **Step 1: Write call-site parity tests**

Static and behavioral assertions that:

- User-facing prompt assembly calls protocol.
- Agent loop injects profile/preferences/memories for `purpose="agent"`.
- Legacy executor uses `Agent.user_id` when available.
- Search answer includes protocol memory for current user.
- Internal title/extraction/summarization calls remain specialized.

- [ ] **Step 2: Migrate agent loop**

Build protocol system prompt once per agent run. Use fresh DB session, `user.id`, and the agent's actual `model_id`. `backend/app/agents/run_manager.py` must pass that model into `agent_loop`. Do not inject current-conversation past summaries into agent loop. Keep tool schema and compaction behavior intact.

- [ ] **Step 3: Migrate legacy executor**

Use `self._agent.user_id` to build protocol context. Preserve agent-specific system prompt as base. If no user/model is available, fall back to current prompt.

- [ ] **Step 4: Migrate memory search answer**

Build protocol context using `current_user.id` and query, then combine with retrieved code context. Keep citations and “insufficient context” behavior.

- [ ] **Step 5: Remove or adapt dead RAG prompt builder**

If inventory confirms `RAGPipeline.build_messages` has no callers, delete it and its tests/docs. Otherwise refactor it to call protocol.

- [ ] **Step 6: Run tests and commit**

```bash
uv run pytest tests/memory/test_protocol_call_site_parity.py tests/agents -v
git add backend/app/agents backend/app/api/v1/memory/search.py backend/app/services/intelligence/rag_pipeline.py tests/memory/test_protocol_call_site_parity.py
git commit -m "feat: apply protocol to all user prompts"
```

---

### Task 13: Expose context and preference APIs

**Files:**
- Create: `backend/app/api/v1/memory/context.py`
- Create: `backend/app/schemas/memory/context.py`
- Modify: `backend/app/api/v1/memory/router.py`
- Modify: `frontend/src/features/memory/api.ts`
- Create: `tests/api/test_memory_context_api.py`

**Interfaces:**
- Produces:
  - `GET /api/v1/memory/context/preview?query=...`
  - `GET /api/v1/memory/preferences`
  - `PUT /api/v1/memory/preferences`
  - `DELETE /api/v1/memory/preferences/{id}`

- [ ] **Step 1: Write failing API tests**

Cover auth, response models, current-user scoping, invalid kind/value, cross-user 404, preference update/delete, preview budget report, and query length limits.

- [ ] **Step 2: Implement schemas and endpoints**

Use explicit Pydantic response models. Every query filters by `current_user.id`. Return 404 for another user’s preference. Preview must not expose unowned data. Explicit `PUT` writes `source="explicit"`, uses confidence 1.0, and overrides learned conflicts immediately; the normal learner conflict threshold applies only to inferred preferences.

- [ ] **Step 3: Register route ordering**

Include `context.py` router before parameterized routes in `backend/app/api/v1/memory/router.py`. Confirm no duplicate `/memory/preferences` or `/memory/context/preview` paths.

- [ ] **Step 4: Add frontend API client**

Add typed `UserPreference`, `ContextPreview`, and client methods. Do not redesign the “Coming soon” Memory page in this task; API support is enough for later UI work and avoids unapproved visual scope.

- [ ] **Step 5: Run tests and commit**

```bash
uv run pytest tests/api/test_memory_context_api.py -v
cd frontend && npm test -- --run
cd ..
git add backend/app/api/v1/memory backend/app/schemas/memory frontend/src/features/memory/api.ts tests/api/test_memory_context_api.py
git commit -m "feat: expose context and preference APIs"
```

---

### Task 14: Remove verified superseded code

**Files:**
- Modify/delete only candidates approved in Task 1 inventory.
- Modify: affected imports, exports, tests, docs.

**Required candidates:**

- Old personality memory/profile assembly after protocol shim migration.
- Old conversation extraction methods after extraction-service migration.
- `MemoryManager.consolidate_from_conversation` after protocol consolidation.
- `CrossFileSearch` if inventory proves no runtime/frontend use.
- Legacy duplicate `/api/v1/memory/search` endpoint if route inspection proves v1 route owns it.
- Any obsolete templates/constants superseded by protocol rendering.

- [ ] **Step 1: Re-run usage proof**

For each candidate, run repository-wide import/call search, frontend URL search, FastAPI route inspection, and relevant tests. Record proof in inventory.

- [ ] **Step 2: Delete in small commits**

Do not combine unrelated cleanup. Keep `MemoryManager` CRUD and knowledge collection because live APIs and background tasks use them. Keep semantic/episodic/working services and APIs because they are live memory types.

- [ ] **Step 3: Run full backend tests after deletion**

```bash
uv run pytest -q --tb=short
uv run ruff check backend/ tests/
uv run mypy backend/ --ignore-missing-imports --explicit-package-bases --implicit-optional
```

- [ ] **Step 4: Commit**

```bash
git add -A
git commit -m "refactor: remove superseded memory assembly"
```

---

### Task 15: End-to-end validation and documentation

**Files:**
- Create: `tests/e2e/test_memory_context_e2e.py` or `tests/memory/test_memory_context_e2e.py` (match existing pytest layout)
- Modify: `docs/architecture/overview.md`
- Modify: `docs/reference/database.md`
- Modify: `docs/reference/api.md`
- Modify: `docs/domains/memory.md`
- Create: `docs/guides/memory-context-protocol.md`
- Modify: `STATUS.md` if this repo tracks feature status there.

**Interfaces:**
- Validates: real Postgres, Qdrant, and Ollama behavior.

- [ ] **Step 1: Add deterministic integration tests**

Cover:

1. Conversation A contains fact X; after indexing, conversation B retrieves A's summary and fact.
2. Same data survives DB reconnect/process-style session recreation.
3. Extraction uses newest window.
4. Contradictory active preferences consolidate to one active winner; correction memories supersede an exact normalized fact title.
5. Prompt remains below `model_context_window - reserved_output` for 500 messages and 200 memories.
6. User isolation holds for SQL and Qdrant paths.

Use existing pytest markers/conventions. Live tests may be marked for service-dependent environments, but final completion requires them to run successfully against local Postgres, Qdrant, and Ollama. If any required live service is unavailable, status is **not complete** and the missing evidence must be reported.

- [ ] **Step 2: Add real-model personalization checks**

Against `qwen3:8b`:

- `style/explanation_depth=concise` produces materially shorter output than `in_depth`.
- `project=...` is mentioned when asked about current work.
- `constraint=no_emoji` produces no emoji.
- Earlier conversation fact appears in fresh-conversation answer.

Use tolerant assertions, not brittle exact wording. These are mandatory completion gates: if local Ollama is unavailable, report **not complete** and verify later rather than treating the gate as passed.

- [ ] **Step 3: Verify streaming/persistence**

Reply still streams, assistant message persists, background tasks do not delay SSE `done`, and turn is retrievable afterward.

- [ ] **Step 4: Update docs**

Document protocol contract, provider order, budgets, learning triggers, new tables, Qdrant collections, API endpoints, degradation behavior, and debugging via preview endpoint.

- [ ] **Step 5: Run all gates**

```bash
make lint
make format
make test
cd frontend && npm test -- --run
cd .. && make check
uv run alembic upgrade head
make db-reset
uv run alembic upgrade head
```

Expected: all pass; no new lint/mypy/test failures. If `make format` changes files, review and commit only intentional formatting.

- [ ] **Step 6: Final live smoke test**

With one `./start.sh` instance only:

- Register/login.
- Conversation A states a distinctive fact.
- Wait for background indexing/extraction.
- Conversation B asks for that fact.
- Preview endpoint shows `past_conversations` and `memories` blocks with budget report.
- Set a preference and verify next response reflects it.
- Verify `/api/v1/health/deep` remains healthy.

- [ ] **Step 7: Commit**

```bash
git add tests docs STATUS.md
git commit -m "docs: verify memory context protocol end to end"
```

---

## Final Verification Checklist

- [ ] One protocol contract and one assembler own user context.
- [ ] Every user-facing LLM path uses protocol.
- [ ] Newest conversation turns are used for extraction/history.
- [ ] Fresh conversation recalls earlier conversation details.
- [ ] Learned preferences appear in prompt and alter real output.
- [ ] Fixed adaptation instruction is appended after context blocks.
- [ ] Provider registry selects correct providers by purpose and priority.
- [ ] Consolidation resolves conflicts and decays stale memories.
- [ ] Prompt respects model-aware budget.
- [ ] SQL and Qdrant paths enforce user isolation.
- [ ] Qdrant/Ollama failures degrade without failing reply.
- [ ] New migration upgrades, downgrades, and resets cleanly.
- [ ] Verified superseded code removed; live memory APIs retained.
- [ ] Backend/frontend tests, lint, mypy, format, and build gates pass.
- [ ] Documentation and OpenAPI reflect new behavior.

## Expected Commit Sequence

1. `docs: map memory protocol migration scope`
2. `feat: add memory context protocol contract`
3. `feat: add context protocol persistence schema`
4. `feat: add hybrid user memory retrieval`
5. `feat: route chat context through protocol`
6. `feat: index conversation summaries for recall`
7. `feat: recall earlier conversations across chats`
8. `feat: learn user preferences inline`
9. `feat: extract memories through protocol learning`
10. `feat: consolidate and decay learned memory`
11. `feat: schedule memory backfill and consolidation`
12. `feat: apply protocol to all user prompts`
13. `feat: expose context and preference APIs`
14. `refactor: remove superseded memory assembly`
15. `docs: verify memory context protocol end to end`
