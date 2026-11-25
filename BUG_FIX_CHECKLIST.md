# Bug Fix Checklist — Cortex Workspace

**Branch**: `bug-fixes` | **Base**: `main` (merged from `feature/memory-context-protocol`)

---

## ✅ P0 — Critical (COMPLETED — 13/37)

| # | Bug | Status | Commit |
|---|-----|--------|--------|
| 1 | Vector DB silent failures (upsert/search/delete) | ✅ Done | 0c0a7b82, 43fba0f7 |
| 2 | Mock embedding fallback | ✅ Done | 43fba0f7 |
| 3 | WebSocket auth bypass (6 endpoints) | ✅ Done | c1dc8a45 |
| 4 | Knowledge API data leak | ✅ Done | f637a607 |
| 5 | Repo browse path traversal | ✅ Done | f637a607 |
| 6 | Command injection in exec_command | ✅ Done | f0612843 |
| 7 | Agent loop runaway | ✅ Done | 31c5a82a |
| 8 | LLM circuit breaker | ✅ Done | 31c5a82a |
| 9 | SSRF in web tools | ✅ Done | 31c5a82a |
| 10 | Path traversal in workspace | ✅ Done | 31c5a82a |
| 11 | SQL injection in long_term | ✅ Done | 31c5a82a |
| 12 | Vault export path traversal via symlinks | ✅ Done | (this commit) |
| 13 | Plaintext passwords in memory cache | ✅ Done | (this commit) |

## ❌ P0 — Critical (REMAINING — 24/37)

### Chat / Agent / LLM (5)
| # | Master # | Bug | File:Line | Status |
|---|----------|-----|-----------|--------|
| P0-12 | 12 | WS auth bypass (ws.accept before verify) | `ws_chat.py:31`, `ws_agents.py:65` | ✅ Done |
| P0-13 | 13 | No WS message size limit | `ws_chat.py:53`, `ws_agents.py:81` | ✅ Done |
| P0-14 | 14 | SSRF in web_fetch | `tool_defs.py:170-191` | ✅ Done |
| P0-15 | 15 | Command injection in exec_command | `tool_defs.py:71-110` | ✅ Done |
| P0-16 | 16 | Path traversal to $HOME | `security.py:138-178` | ✅ Done |
| P0-17 | 17 | Agent loop runaway | `loop.py:119-376` | ✅ Done |
| P0-18 | 18 | No circuit breaker on LLM providers | `manager.py:193-215` | ✅ Done |
| P0-19 | 19 | Token counting fallback len//4 | `assembly.py:267-273`, `token_counter.py:68` | ✅ Done |
| P0-20 | 20 | Tool arg injection via _coerce_args | `loop.py:391-420` | ✅ Done (bounds validation) |
| P0-21 | 21 | Streaming connection leak | `ollama.py:287-394` | ✅ Done (finally block with aclose) |
| P0-22 | 22 | web_search SSRF via redirects | `tool_defs.py:732-929` | ✅ Done |
| P0-23 | 23 | User message unsanitized | `loop.py:194-196` | ✅ Done (sanitize_content) |

### Memory / Vault / Privacy (5)
| # | Master # | Bug | File:Line | Status |
|---|----------|-----|-----------|--------|
| P0-24 | 24 | Vault export path traversal via symlinks | `vault.py:756-814` | ✅ Done (symlink containment check) |
| P0-25 | 25 | Plaintext passwords in memory cache | `vault.py:48-95` | ✅ Done (TTL + auto-expiry) |
| P0-26 | 26 | Consent check missing on data access | `access_control.py:104-114` | ✅ Done (require_consent dependency) |
| P0-27 | 27 | IDOR in conversation search | `search.py:310-317` | ✅ Done (user_id filter) |
| P0-28 | 28 | SQL injection pattern in ilike | `long_term.py:262` | ✅ Done |

### Awareness / File Watcher / Sync (8)
| # | Master # | Bug | File:Line | Status |
|---|----------|-----|-----------|--------|
| P0-29 | 29 | unwatch() uses non-existent Observer.emitters | `file_watcher.py:104-108` | ⬜ TODO |
| P0-30 | 30 | start() creates new Observer() | `file_watcher.py:114-118` | ⬜ TODO |
| P0-31 | 31 | Callback not set on watch() | `file_watcher.py:79,89` | ⬜ TODO |
| P0-32 | 32 | Global singleton captures stale db | `indexing_orchestrator.py:92-99` | ⬜ TODO |
| P0-33 | 33 | Duplicate repo check missing user_id | `sync.py:305-315` | ⬜ TODO |
| P0-34 | 34 | watcher.watch() after commit no rollback | `sync.py:337-338` | ⬜ TODO |
| P0-35 | 35 | Hash collision uses result.id (None) | `file_indexer.py:109` | ⬜ TODO |
| P0-36 | 36 | subprocess.run no validation in service | `repo_scanner.py:250-266` | ✅ Done (process group + timeout) |

### Cross-Cutting (1)
| # | Master # | Bug | File:Line | Status |
|---|----------|-----|-----------|--------|
| P0-37 | 37 | Knowledge API leaks ALL users' data | `knowledge.py:38-93` | ✅ Done (user_id filters) |

---

## 🟠 P1 — High (49 total from master report)

### Repo Scanning & Indexing (17)

| # | Master # | Bug | File:Line | Status |
|---|----------|-----|-----------|--------|
| P1-1 | 38 | SQL f-string injection in fulltext | `fulltext.py:161,178,200,278` | ✅ Done (validation) |
| P1-2 | 39 | Stale file cleanup race | `incremental_indexer.py:170-174` | ✅ Done (re-scan) |
| P1-3 | 40 | Symlink escape in follow_symlinks | `incremental_indexer.py:234,237` | ✅ Done |
| P1-4 | 41 | Inaccurate token estimation | `chunker.py:116-118` | ✅ Done (tiktoken) |
| P1-5 | 42 | Missing symbol regex | `chunker.py:54-60` | ✅ Done (extended) |
| P1-6 | 43 | Decorators on wrong chunk | `chunker.py:165-166` | ✅ Done (decorator handling fixed) |
| P1-7 | 44 | Thread-unsafe _run_async() | `embedding_service.py:131-141` | ✅ Done (dedicated loop) |
| P1-8 | 45 | Non-thread-safe VectorDB singleton | `vector_db.py:241-246` | ✅ Done (threading lock) |
| P1-9 | 46 | Subprocess hangs in repo_scanner | `repo_scanner.py:248-266` | ✅ Done (process group + timeout) |
| P1-10 | 47 | OOM on large file hash | `incremental_indexer.py:248` | ✅ Done (chunked reading) |
| P1-11 | 48 | Binary files read as UTF-8 | `repository.py:76` | ✅ Done (skip binary extensions) |
| P1-12 | 49 | No file size limit before read_text() | `incremental_indexer.py:253` | ✅ Done (size check + skip) |
| P1-13 | 50 | _walk_repository uses path.walk() (Py3.12+) | `incremental_indexer.py:248` | ✅ Done (os.walk) |
| P1-14 | 51 | Document count prefix match | `api/v1/awareness/repository.py:319-333` | ✅ Done (trailing slash + like) |
| P1-15 | 52 | _index_repo_documents walks without SKIP_DIRS | `tasks/memory_tasks.py:157-167` | ✅ Done (skip SKIP_DIRS) |
| P1-16 | 53 | _get_repo_id_for_file cross-repo collision | `incremental_indexer.py:274` | ✅ Done |
| P1-17 | 54 | Tokenizer lazy load not thread-safe | `embedding_service.py:184-199` | ✅ Done |

### Chat / Agent / LLM (10)

| # | Master # | Bug | File:Line | Status |
|---|----------|-----|-----------|--------|
| P1-18 | 55 | No rate limiting on LLM calls | `manager.py:22-23, 217-225` | ✅ Done (token bucket per user) |
| P1-19 | 56 | Tool schema missing validation | `schemas.py:101-169` | ✅ Done (validation constraints added) |
| P1-19 | 57 | Budget miscalculation | `assembly.py:124-239, protocol.py:33-40` | ⬜ TODO |
| P1-20 | 58 | web_search SSRF via redirects | `tool_defs.py:732-929` | ✅ Done |
| P1-20 | 59 | /think toggle bypass | `ollama.py:16-21, 87-94` | ✅ Done (explicit startswith check) |
| P1-21 | 60 | No WS receive timeout | `ws_chat.py:53, ws_agents.py:83` | ✅ Done (asyncio.wait_for 30s timeout) |
| P1-22 | 61 | Tool results injected unsanitized | `loop.py:318-326` | ✅ Done (sanitize_tool_output) |
| P1-23 | 62 | Legacy tool registry bypasses policy | `tool_defs.py:48-68, 992-1012` | ✅ Done (migrated to ToolRegistry) |
| P1-24 | 63 | Model resolution silent fallback | `manager.py:76-84` | ⬜ TODO |
| P1-25 | 64 | Compaction recursion risk | `loop.py:227-242` | ✅ Done |

### Memory / Vault / Privacy (10)

| # | Master # | Bug | File:Line | Status |
|---|----------|-----|-----------|--------|
| P1-26 | 65 | Unbounded growth in merge_duplicates | `consolidation.py:236-282` | ⬜ TODO |
| P1-27 | 66 | Data loss in decay_and_prune | `consolidation.py:161-166` | ⬜ TODO |
| P1-28 | 67 | Large file OOM in document_indexer | `document_indexer.py:279-293` | ⬜ TODO |
| P1-29 | 68 | Prompt injection in extraction | `extraction.py:365-388, 516-537` | ⬜ TODO |
| P1-30 | 69 | PII leakage | `extraction.py:212-227, 589-591` | ⬜ TODO |
| P1-31 | 70 | Graph cycles & millions of edges | `graph.py:40-112` | ⬜ TODO |
| P1-32 | 71 | Weak KDF (PBKDF2 only) | `vault.py:151-162` | ⬜ TODO |
| P1-33 | 72 | Audit log tampering | `audit.py:24-56, 128-139` | ⬜ TODO |
| P1-34 | 73 | Dual-write race (DB before FS) | `long_term.py:66-112` | ⬜ TODO |
| P1-35 | 74 | Expired items never auto-cleaned | `working.py:66-78, 185-207` | ⬜ TODO |

### Awareness / File Watcher / Sync (8)

| # | Master # | Bug | File:Line | Status |
|---|----------|-----|-----------|--------|
| P1-36 | 75 | Debounce drops events | `file_watcher.py:38-45` | ⬜ TODO |
| P1-37 | 76 | stop() leaks OS watches | `file_watcher.py:121-130` | ⬜ TODO |
| P1-38 | 77 | Per-file commits in scan_directory | `file_indexer.py:58-116` | ⬜ TODO |
| P1-39 | 78 | detect_changes missing transaction | `file_indexer.py:165-170` | ⬜ TODO |
| P1-39 | 79 | Sync recovery watches before callback set | `main.py:226-242` | ⬜ TODO |
| P1-40 | 80 | Empty-string hash collides | `file_indexer.py:258-268` | ⬜ TODO |
| P1-40 | 81 | is_running AttributeError | `file_watcher.py:132-134` | ⬜ TODO |
| P1-41 | 82 | Missing user_id in repo duplicate check | `sync.py:305-315` | ⬜ TODO |

### Cross-Cutting (4)

| # | Master # | Bug | File:Line | Status |
|---|----------|-----|-----------|--------|
| P1-41 | 83 | Arq worker not started when Redis down | `main.py:345-375` | ⬜ TODO |
| P1-42 | 84 | Conversation backfill no error tracking | `conversation_index.py:90-110` | ⬜ TODO |
| P1-43 | 85 | Sync watches but callback not set | `sync.py:337, 378, 404` | ⬜ TODO |
| P1-44 | 86 | No health check for indexing pipeline | `health.py` | ⬜ TODO |

---

## 🟡 P2 — Medium (44)

*Will detail after P1 completion*

---

## 🟢 P3 — Low/Info (3)

| # | Master # | Bug | File:Line | Status |
|---|----------|-----|-----------|--------|
| P3-1 | 135 | Missing pytest.mark.e2e registration | `test_memory_context_e2e.py:17` | ⬜ TODO |
| P3-2 | 136 | Rate limiter in-memory fallback not process-safe | `auth/service.py:62-78` | ⬜ TODO |
| P3-3 | 137 | CSP dynamic connect-src | `middleware.py:17` | ⬜ TODO |

---

## Progress Tracking

```
P0: ████████████████░░░░░░░░  16/37 (43%)
P1: ███████████████████████████░  27/49 (55%)
P2: ░░░░░░░░░░░░░░░░░░░░  0/44 (0%)
P3: ░░░░░░░░░░░░░░░░░░░░  0/3  (0%)
```

---

## Next Actions

1. **Fix remaining P1** (28 bugs) - high priority
2. **Then P2** (44 bugs)
3. Run tests after each batch of 5-10 fixes
4. Commit after each batch
5. Update checklist with ✅ as completed

---

## Notes

- Use `uv run pytest tests/ -q --tb=no -p no:cacheprovider --ignore=tests/ws --ignore=backend/tests/memory/test_memory_api.py --ignore=tests/privacy --ignore=tests/models/test_json_columns.py` for fast test runs
- Use `uv run ruff check backend/ tests/ && uv run mypy backend/ --ignore-missing-imports --explicit-package-bases --implicit-optional` for lint/type checks
- Frontend: `cd frontend && npm test`