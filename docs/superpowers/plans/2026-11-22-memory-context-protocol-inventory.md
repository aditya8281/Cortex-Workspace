# Memory Context Protocol Migration Inventory

**Date:** 2026-11-22  
**Branch:** `feature/memory-context-protocol`  
**Scope:** Call sites, route ownership, and deletion candidates for the Memory Context Protocol.

## 1. User-facing LLM paths

| Path | Current prompt/context source | User source | Migration target |
|------|------------------------------|-------------|------------------|
| `backend/app/api/v1/interaction/conversations.py::_generate_response_task_impl` | `personality.builder.build_system_prompt`, direct RAG concatenation, fixed tool/focus sections, independent history budget | authenticated `user_id` | `ContextAssemblyService` with purpose `chat`; tool/focus text becomes measured operational prompt |
| `backend/app/agents/loop.py::agent_loop` | static `AGENT_PROTOCOL_PROMPT`; no profile, preference, or memory context | `user.id`; agent model currently not propagated from `run_manager` | `ContextAssemblyService` with purpose `agent`; pass concrete agent model |
| `backend/app/agents/executor.py::ExecutorAgent._execute_with_llm` | `EXECUTOR_SYSTEM_PROMPT` only | `self._agent.user_id` available | protocol context plus agent base prompt |
| `backend/app/agents/executor.py::ExecutorAgent._execute_direct` | separate `_build_system_prompt` path | `self._agent.user_id` available | protocol context plus agent base prompt |
| `backend/app/api/v1/memory/search.py::search_with_answer` | hardcoded Cortex system prompt plus code-search context | `current_user.id` available | protocol context plus retrieved code context |

### Specialized internal LLM calls (not user-response paths)

- `ConversationService._extract_via_llm`: memory extraction; migrate implementation but do not inject user memory into extractor.
- `ConversationService.generate_title`: title generation; remains specialized.
- Future conversation summarizer: specialized extraction/summarization call.
- Deprecated planner/verifier/compactor helpers: internal orchestration, not direct user-facing responses. Planner remains internal; executor is migrated because it can return user-facing output.

## 2. Current context assembly

- `backend/app/services/personality/builder.py` injects profile fields and LTM directly.
- `backend/app/services/memory/long_term.py::search` uses whole-message `ILIKE` for topical lookup.
- `backend/app/api/v1/interaction/conversations.py` appends RAG context separately.
- `backend/app/agents/loop.py` has no memory injection.
- `backend/app/agents/executor.py` has two independent prompt paths.
- `backend/app/api/v1/memory/search.py::search_with_answer` has another independent prompt path.
- `backend/app/services/intelligence/rag_pipeline.py::build_messages` is a fourth prompt path with no production caller.

## 3. Memory route ownership

FastAPI route inspection found these duplicate method/path pairs:

| Method/path | Routes | Effective route | Action |
|-------------|--------|-----------------|--------|
| `POST /api/v1/memory/search` | v1 `unified_search`, legacy `search_memory` | v1 `unified_search` (registered first) | Remove legacy endpoint after final route check; frontend uses v1 behavior |
| `POST /api/v1/memory/bulk-embed` | legacy only | legacy | Keep; live API |
| `GET/POST /api/v1/memory` | legacy only | legacy | Keep; knowledge-entry CRUD remains separate from personal memory |
| `/api/v1/memory/{entry_id}` | legacy only | legacy | Keep; ownership checked in handler |

Live frontend memory clients are in `frontend/src/features/memory/api.ts`; hub/brain/search pages consume knowledge health/stats and unified search. No frontend call targets the legacy duplicate search response specifically.

## 4. Retrieval/storage audit

- Long-term memory: `long_term_memories`, read by LTM service and prompt builder; written by conversation extraction and LTM API.
- Semantic memory: `semantic_memories`, live CRUD/API, currently not populated by chat extraction.
- Episodic memory: `episodic_memories`, live CRUD/API, currently not populated by chat extraction.
- Working memory: `working_memories`, live CRUD/API, session-scoped and not a cross-chat source.
- Conversation messages: `conversation_messages`, durable history; no vector/full-text index.
- Knowledge entries: `knowledge_entries` + Qdrant `cortex_docs`, explicit/general knowledge CRUD; distinct from personal memory protocol.
- Existing Qdrant collections for code/documents remain separate from new `cortex_memories` and `cortex_conversations` collections.

## 5. Deletion/replacement candidates

| Candidate | Current evidence | Decision after migration |
|-----------|------------------|-------------------------|
| `personality.builder` profile/LTM helpers | only chat imports public builder; no tests reference builder | Replace chat call with protocol, then delete builder package/export if repository-wide usage remains zero |
| `ConversationService.extract_insights`, `_extract_via_llm`, `_extract_via_heuristics` | only chat calls `extract_insights` | Migrate to `MemoryExtractionService`, update chat, then delete old methods |
| `MemoryManager.consolidate_from_conversation` | no caller | Delete after `MemoryConsolidator` exists; `MemoryManager` CRUD itself stays live |
| `backend/app/services/memory/search.py::CrossFileSearch` | no imports/callers outside definition | Candidate for deletion after final repository search |
| `RAGPipeline.build_messages` | no production callers; only direct unit tests | Candidate for deletion after protocol migration; remove corresponding tests |
| legacy `backend/app/api/memory.py::search_memory` | duplicate route shadowed by v1 unified search | Remove legacy handler/payload only after final OpenAPI/frontend check |
| `backend/app/core/config.py` profile/memory templates | used only by old personality builder | Delete when old builder is removed; protocol owns rendering and adaptation instruction |

## 6. Required verification before deletion

1. Repository-wide Python/TypeScript symbol and URL search.
2. FastAPI route-table inspection and OpenAPI diff.
3. Frontend client/page search.
4. Focused tests plus full backend suite.
5. Git diff review to ensure no live API/service was removed accidentally.

## 7. Baseline commands

- Route inspection completed with `backend.app.main.app`.
- Python symbol searches completed with repository `grep` (`rg` is unavailable in this environment).
- Frontend URL searches completed with repository `grep`.
- Full baseline test/lint results are recorded by controller before major implementation commits.
