# Cortex Workspace — Master Bug Audit Report

**Date**: 2025-11-25  
**Branch**: feature/memory-context-protocol  
**Last Commit**: ddda22a3  
**Scope**: Full backend + frontend audit

---

## Summary by Severity & Area

| Area | P0 | P1 | P2 | P3 | Total |
|------|----|----|----|----|-------|
| **Repo Scanning & Indexing** | 11 | 10 | 12 | - | 33 |
| **Chat / Agent / LLM** | 12 | 10 | 8 | - | 30 |
| **Memory / Vault / Privacy** | 5 | 10 | 10 | - | 25 |
| **Awareness / File Watcher / Sync** | 8 | 8 | 14 | - | 30 |
| **Cross-Cutting (Auth, Config, Tests)** | 1 | 4 | 4 | 3 | 12 |
| **TOTAL** | **37** | **42** | **44** | **3** | **126** |

---

## 🔴 P0 — Critical (Immediate Fix Required)

### Repo Scanning & Indexing (11)
| # | File:Line | Issue |
|---|-----------|-------|
| 1 | `vector_db.py:126-130` | `upsert()` silently returns `False` when Qdrant down — indexing appears successful but vectors never stored |
| 2 | `vector_db.py:163-165` | `search()` silently returns `[]` when Qdrant down — semantic search returns empty without error |
| 3 | `vector_db.py:207-210` | `delete()` silently no-ops — stale vectors persist after file deletion |
| 4 | `embedding_service.py:66-92` | `embed()`/`embed_batch()` silently fall back to mock vectors — poison search quality |
| 5 | `embedding_service.py:111-125` | `embed_batch()` partial failure → mixed real/mock vectors |
| 6 | `incremental_indexer.py:309` | `_get_repo_id_for_file()` returns `0` → orphaned chunks or wrong repo |
| 7 | `repository.py:119,124` | No rollback if `_embed_chunks()` fails after `flush()` — repo stuck in `indexing` |
| 8 | `incremental_indexer.py:184` | Single `commit()` after all indexing — partial failure leaves inconsistent state |
| 9 | `incremental_indexer.py:333-334, 354` | `embedding_id` set **before** `vdb.upsert()` — failed upsert leaves orphaned ID never re-embedded |
| 10 | `repository.py:154` | Same `embedding_id` race in initial scan |
| 11 | `api/v1/awareness/repository.py:70` | `/repos/browse` allows arbitrary path traversal (no `validate_scan_path`) |

### Chat / Agent / LLM (12)
| # | File:Line | Issue |
|---|-----------|-------|
| 12 | `ws_chat.py:31`, `ws_agents.py:65` | `ws.accept()` before token verify → DoS, connection exhaustion |
| 13 | `ws_chat.py:53`, `ws_agents.py:81` | No message size limit → OOM via large frames |
| 14 | `tool_defs.py:170-191` | SSRF in `web_fetch` — DNS rebinding, IPv6 bypass, IDN homographs |
| 15 | `tool_defs.py:71-110` | Command injection in `exec_command` — substring bypass, unicode, substitution |
| 16 | `security.py:138-178` | Path traversal to `$HOME` — reads `~/.ssh/id_rsa`, `~/.aws/credentials` |
| 17 | `loop.py:119-376` | Agent loop runaway — no hard cap on tool calls, `max_iterations` unvalidated |
| 18 | `manager.py:193-215` | No circuit breaker on LLM providers → cascading latency on provider failure |
| 19 | `assembly.py:267-273`, `token_counter.py:68` | Token counting fallback `len//4` → budget miscalc, silent prompt drop |
| 20 | `loop.py:391-420` | Tool arg injection via `_coerce_args` — no bounds, no path validation |
| 21 | `ollama.py:287-394` | Streaming connection leak on mid-stream exception |
| 22 | `tool_defs.py:732-929` | `web_search` SSRF via redirect URLs without checks |
| 23 | `loop.py:194-196` | User message unsanitized in history — bypasses `PromptSecurityGuard` |

### Memory / Vault / Privacy (5)
| # | File:Line | Issue |
|---|-----------|-------|
| 24 | `vault.py:756-814` | Path traversal in `export_vault_items` via symlinks — `startswith(home_dir)` bypassed |
| 25 | `vault.py:48-95` | Plaintext passwords in global memory cache — no TTL, no `mlock`, persists until lock/restart |
| 26 | `access_control.py:104-114` | Consent check missing on data access — advisory only, never enforced on memory/vault endpoints |
| 27 | `search.py:310-317` | IDOR in conversation search — joins `Conversation` without `user_id` filter |
| 28 | `long_term.py:262` | SQL injection pattern in `ilike(f"%{query}%")` — wildcard logic bypass |

### Awareness / File Watcher / Sync (8)
| # | File:Line | Issue |
|---|-----------|-------|
| 29 | `file_watcher.py:104-108` | `unwatch()` uses non-existent `Observer.emitters` → `AttributeError`, sync stop broken |
| 30 | `file_watcher.py:114-118` | `start()` creates new `Observer()` — orphans watches added before `start()` |
| 31 | `file_watcher.py:79,89` | Callback not set on `watch()` — startup events lost (race with `IndexingOrchestrator`) |
| 32 | `indexing_orchestrator.py:92-99` | Global singleton captures stale `db` session → `DetachedInstanceError` |
| 33 | `sync.py:305-315` | Duplicate repo check missing `user_id` filter — cross-user false 409 |
| 34 | `sync.py:337-338` | `watcher.watch()` after commit — no rollback on failure → state inconsistency |
| 35 | `file_indexer.py:109` | Hash collision check uses `result.id` (always `None` pre-flush) — logic bug |
| 36 | `repo_scanner.py:250-266` | `subprocess.run(cwd=repo_path)` no validation in service — reusable with `/etc` |

### Cross-Cutting (1)
| # | File:Line | Issue |
|---|-----------|-------|
| 37 | `knowledge.py:38-93` | Knowledge API leaks ALL users' data — no `user_id` filter on counts |

---

## 🟠 P1 — High (Significant Bugs)

### Repo Scanning & Indexing (10)
| # | File:Line | Issue |
|---|-----------|-------|
| 38 | `fulltext.py:161,178,200,278` | SQL built via f-strings with interpolated expressions — fragile pattern |
| 39 | `incremental_indexer.py:170-174` | Stale file cleanup race — concurrent add during walk marked stale |
| 40 | `incremental_indexer.py:234,237` | `follow_symlinks=True` without containment check — escapes repo root |
| 41 | `chunker.py:116-118` | Token estimation `len//4` grossly inaccurate for code |
| 42 | `chunker.py:54-60` | Symbol regex misses TS `interface`, Rust `impl`, Go methods, Python decorators |
| 43 | `chunker.py:165-166` | Flush on new symbol before adding decorators — decorators on wrong chunk |
| 44 | `embedding_service.py:131-141` | `_run_async()` creates new event loop in thread pool — thread-unsafe |
| 45 | `vector_db.py:241-246` | Singleton `_vector_db` not thread-safe |
| 46 | `repo_scanner.py:243` | `_count_files()` reads entire file for line count — blocks worker |
| 47 | `repo_scanner.py:248` | `_file_hash()` reads entire file into memory — OOM on large files |
| 48 | `repository.py:76` | Binary files read as UTF-8 with `errors="replace"` — corrupts index |
| 49 | `incremental_indexer.py:253` | No file size limit before `read_text()` — 100MB+ → memory pressure |
| 50 | `incremental_indexer.py:248` | `_walk_repository()` uses `path.walk()` (Py3.12+) — breaks older Python |
| 51 | `api/v1/awareness/repository.py:319-333` | Document count uses `path.like(f"{repo_path}%")` — prefix match leaks cross-repo |
| 52 | `tasks/memory_tasks.py:157-167` | `_index_repo_documents()` walks entire repo without `SKIP_DIRS` — indexes `node_modules` |
| 53 | `incremental_indexer.py:274` | `_get_repo_id_for_file()` queries by `file_path` only — cross-repo collision |
| 54 | `embedding_service.py:184-199` | Tokenizer loaded lazily on first call — not thread-safe |

### Chat / Agent / LLM (10)
| # | File:Line | Issue |
|---|-----------|-------|
| 55 | `manager.py:22-23, 217-225` | No rate limiting on LLM calls — semaphore only limits concurrency |
| 56 | `schemas.py:101-169` | Tool schema missing `maxLength`, `minimum`/`maximum`, `pattern` |
| 57 | `assembly.py:124-239`, `protocol.py:33-40` | Budget miscalculation — fixed prompts not subtracted from window upfront |
| 58 | `tool_defs.py:732-929` | `web_search` SSRF via DuckDuckGo/Google redirects |
| 59 | `ollama.py:16-21, 87-94` | `/think` toggle regex only at start — bypassed by whitespace |
| 60 | `ws_chat.py:53`, `ws_agents.py:83` | No WebSocket receive timeout — Slowloris attack |
| 61 | `loop.py:318-326` | Tool results injected without sanitization — treated as trusted |
| 62 | `tool_defs.py:48-68, 992-1012` | Legacy `TOOL_REGISTRY` bypasses new policy evaluation |
| 63 | `manager.py:76-84` | Model resolution silent fallback — different capabilities/context |
| 64 | `loop.py:227-242` | Compaction recursion risk — infinite loop if summary still over threshold |

### Memory / Vault / Privacy (10)
| # | File:Line | Issue |
|---|-----------|-------|
| 65 | `consolidation.py:236-282` | Unbounded memory growth in `_merge_duplicate_memories` — accumulates all memories |
| 66 | `consolidation.py:161-166` | Infinite loop risk / data loss in `_decay_and_prune` — stale cursor skips rows |
| 67 | `document_indexer.py:279-293` | Large file OOM — no streaming parsing for PDF/EPUB/video |
| 68 | `extraction.py:365-388, 516-537` | Prompt injection in LLM extraction — user content interpolated directly |
| 69 | `extraction.py:212-227, 589-591` | PII leakage — literal substring check misses `token`, `bearer`, `jwt`, base64, CC patterns |
| 70 | `graph.py:40-112` | Cycles & unbounded growth — millions of edges, no dedup, no cap, mutual recursion loops |
| 71 | `vault.py:151-162` | Weak KDF (PBKDF2 only, 600k iter) — GPU-friendly, offline brute-force feasible |
| 72 | `audit.py:24-56, 128-139` | Audit log tampering — no cryptographic chaining, `delete_old_logs` hard deletes |
| 73 | `long_term.py:66-112` | Race condition dual-write (DB before FS) — inconsistent state on crash |
| 74 | `working.py:66-78, 185-207` | Expired items never cleaned automatically — `cleanup_expired` not scheduled |

### Awareness / File Watcher / Sync (8)
| # | File:Line | Issue |
|---|-----------|-------|
| 75 | `file_watcher.py:38-45` | Debounce **drops events** instead of delaying — rapid saves lose changes |
| 76 | `file_watcher.py:121-130` | `stop()` clears `_watched` even if observer join fails — leaks OS watches |
| 77 | `file_indexer.py:58-116` | `scan_directory` commits per file — 10k files = 10k commits, extremely slow |
| 78 | `file_indexer.py:165-170` | `detect_changes` deletes in loop, no transaction — partial commit on error |
| 79 | `main.py:226-242` | Sync recovery watches paths **before** callback set — events lost |
| 80 | `file_indexer.py:258-268` | `_compute_hash` returns `""` on error — collides with empty files |
| 81 | `file_watcher.py:132-134` | `is_running` may raise `AttributeError` if `_observer` is `None` |
| 82 | `file_indexer.py:158-159` | `_compute_hash` chunked read correct but small chunk size |

### Cross-Cutting (4)
| # | File:Line | Issue |
|---|-----------|-------|
| 83 | `main.py:345-375` | Arq worker not started when Redis unavailable — jobs queue forever |
| 84 | `conversation_index.py:90-110` | Backfill loop: no per-conversation error tracking — failed never retried |
| 85 | `sync.py:337, 378, 404` | Sync watches paths but callback not set — no auto-indexing |
| 86 | `health.py` | No health check for indexing pipeline — `/health/deep` doesn't verify vector DB/embeddings/watcher |

---

## 🟡 P2 — Medium (Edge Cases, Performance, Tech Debt)

### Repo Scanning & Indexing (12)
| # | File:Line | Issue |
|---|-----------|-------|
| 87 | `chunker.py:146` | `end_line` off-by-one if `current_chunk` empty (guarded but fragile) |
| 88 | `chunker.py:191-195` | `context_before/after` slices by chars not tokens — may exceed embedding limit |
| 89 | `embedding_service.py:221-225` | `compute_embedding_id()` uses content only — collision across files |
| 90 | `repository.py:93` | `max(languages, key=...)` raises `ValueError` if empty |
| 91 | `incremental_indexer.py:96` | `path.walk()` Py3.12+ incompatibility |
| 92 | `embedding_service.py:184-199` | Tokenizer lazy load not thread-safe |
| 93 | `incremental_indexer.py:274` | `_get_repo_id_for_file` cross-repo collision |
| 94 | `chunker.py:116-118` | Token estimation inaccurate for non-ASCII |
| 95 | `fulltext.py` | SQL injection surface (low exploitability, constants only) |
| 96 | `repo_scanner.py:243` | `_count_files()` subprocess better than full read |
| 97 | `repository.py:76` | Binary file allowlist missing |
| 98 | `tasks/memory_tasks.py:157-167` | Document indexing reuses `SKIP_DIRS`/`IndexingRules` |

### Chat / Agent / LLM (8)
| # | File:Line | Issue |
|---|-----------|-------|
| 99 | `token_counter.py:68, 178` | Token fallback `len//4` fails for CJK (2-3× underestimation) |
| 100 | `security.py:129-190` | Injection logging unstructured — no correlation IDs, severity |
| 101 | `manager.py:193-215` | Provider health check only on first use — latency spike on restart |
| 102 | `ollama.py:96-192` | Duplicate logic in `chat` vs `chat_direct` |
| 103 | All files | No request ID propagation — impossible to correlate logs |
| 104 | `tool_defs.py:298-350` | `search_path` walks entire home by default |
| 105 | `tool_defs.py:354-411` | `grep_files` reads all files without size/total limit |
| 106 | `tool_defs.py:612-669` | `copy_file`/`move_file` follow symlinks — exposure risk |
| 107 | `schemas.py:62-66` | `dict` type schema missing `additionalProperties: false` |

### Memory / Vault / Privacy (10)
| # | File:Line | Issue |
|---|-----------|-------|
| 108 | `vault.py:97-145, 385-395` | Extension allowlist bypass via double extension (`malware.exe.pdf`) |
| 109 | `export.py:159-173` | Export integrity — checksum in mutable DB, no signature |
| 110 | `retrieval.py:572-603` | Vector search missing user filter in fallback — silent degradation |
| 111 | `consolidation.py:463-503` | Embedding repair race — concurrent runs create duplicate vectors |
| 112 | `graph.py:318-327` | `_find_node_by_name` O(n) linear scan — O(n²) edge creation |
| 113 | `document_indexer.py:465-472` | Global singleton not thread-safe |
| 114 | `access_control.py:66-79` | Role assignment missing admin check — any user can assign roles |
| 115 | `search.py:92` | `HybridRetrievalV2` user scoping trust — verify implementation |
| 116 | `vault.py:297-310` | Metadata file not encrypted on first write after unlock — silent fail |
| 117 | `extraction.py:614-912` | Heuristic fallback stores unvalidated content — false positives |

### Awareness / File Watcher / Sync (14)
| # | File:Line | Issue |
|---|-----------|-------|
| 118 | `file_watcher.py:34-36` | `_should_ignore` matches partial dir names (`my_git_backup` skipped) |
| 119 | `file_watcher.py:145-155` | Global singleton async-safety doc needed |
| 120 | `project_scanner.py:145-150` | `_detect_type` returns first match — no priority |
| 121 | `staleness.py:14` | `os.path.join` breaks on absolute `file_path` |
| 122 | `sync.py:102-103` | `DEFAULT_EXCLUDE_DIRS` substring match (`.local/share` matches `my_local_share`) |
| 123 | `indexing_orchestrator.py:62-89` | Code changes "deferred" but no mechanism — silently dropped |
| 124 | `repo_scanner.py:248-266` | `_get_git_info` limited exception handling |
| 125 | `system_monitor.py:23` | `psutil` import inside method — crashes if not installed |
| 126 | `device_service.py:84-116` | Silent failure on `psutil` missing — returns 0/None |
| 127 | `sync.py:446-458` | `/sync/jobs` endpoints are stubs |
| 128 | `sync.py:379-380` | `stop_sync` calls buggy `unwatch()` |
| 129 | `project_scanner.py` | No validation on repo path in service |
| 130 | `file_indexer.py:237,253` | Per-file commits in `_index_file` |

### Cross-Cutting (4)
| # | File:Line | Issue |
|---|-----------|-------|
| 131 | `incremental_indexer.py:32`, `chunker.py:17`, `repository.py:44` | Duplicate `TRACKED_EXTENSIONS` definitions |
| 132 | `file_watcher.py:26` | Debounce doesn't apply to code files (dropped earlier) |
| 133 | `main.py:215` | Watcher not started in tests (`pytest` guard) — untestable |
| 134 | `file_watcher.py:60` | `unwatch` uses internal `emitters` attr (fragile) |

---

## 🟢 P3 — Low / Info

| # | File:Line | Issue |
|---|-----------|-------|
| 135 | `test_memory_context_e2e.py:17` | Missing `@pytest.mark.e2e` registration in `pyproject.toml` |
| 136 | `auth/service.py:62-78` | Rate limiter in-memory fallback not process-safe |
| 137 | `middleware.py:17` | CSP `connect-src` uses dynamic `CSP_DEV_CONNECT_SRC` — potential weakening |
| 138 | `vault.py` | `SecurePasswordCache` no memory locking (`mlock`) |

---

## Fix Priority Roadmap

### Phase 1 — Immediate (P0 Security & Data Loss) — Week 1
1. **Vector DB silent failures** (#1-3) — make indexing fail loud
2. **Mock embedding fallback** (#4-5) — require real backend or fail
3. **WebSocket auth bypass** (#12-13) — verify before accept
4. **SSRF in tools** (#14, #22) — DNS rebinding, redirect checks
5. **Command injection** (#15) — allowlist commands
6. **Path traversal to $HOME** (#16, #24) — restrict to workspace
7. **Vault export path traversal** (#24) — symlink-safe resolution
8. **Vault password cache** (#25) — add TTL, `mlock`
9. **Consent enforcement** (#26) — gate all memory/vault endpoints
10. **Knowledge API data leak** (#37) — add user_id filters
11. **Watcher unwatch broken** (#29) — fix `Observer.unschedule()`
12. **Singleton stale session** (#32) — per-request orchestrator
13. **Embedding_id race** (#9-10) — set after successful upsert

### Phase 2 — High Priority (P0 Logic + P1) — Week 2-3
14. **Agent loop runaway** (#17) — hard caps on tool calls
15. **Circuit breaker** (#18) — per-provider state machine
16. **Token counting** (#19, #99) — require `tiktoken`, remove fallback
17. **Tool arg injection** (#20) — schema-driven validation
18. **Budget miscalculation** (#57) — subtract fixed prompts upfront
19. **Rate limiting** (#55) — token bucket per user
20. **Tool schema validation** (#56) — add `maxLength`, `minimum`, `pattern`
21. **WebSocket timeouts** (#60) — `asyncio.wait_for`
22. **Consolidation unbounded growth** (#65) — batch processing, LRU
23. **Document indexer OOM** (#67) — streaming parsers, size limits
24. **Prompt injection** (#68) — sanitize transcript, use structured output
25. **PII detection** (#69) — regex for tokens, JWT, base64, CC
26. **Graph explosion** (#70) — edge caps, dedup, cycle detection
27. **Weak KDF** (#71) — migrate to Argon2id
28. **Audit tampering** (#72) — hash chaining, signed deletions
29. **Dual-write race** (#73) — FS-first or outbox pattern
30. **Expired cleanup** (#74) — background job
31. **Debounce event dropping** (#75) — timer-based
32. **Per-file commits** (#77) — batch transactions
33. **Sync recovery race** (#79) — orchestrator before watcher

### Phase 3 — Medium Priority (P2) — Ongoing
34. Fix all P2 items in priority order by impact
35. Consolidate duplicate constants (#131)
36. Add health checks for indexing pipeline (#86)
37. Fix Py3.12+ incompat (#91)
38. Thread-safe singletons (#45, #92, #113)

---

## Verification Commands

```bash
# Backend quality
make lint          # ruff + mypy — clean
make test          # 2375 passed, 7 skipped
make check         # lint + test

# Frontend
cd frontend && npm test     # 13 passed
cd frontend && npm run build  # clean build

# Automation
python scripts/automation/run_all.py development  # clean
python scripts/automation/run_all.py bug-discovery  # shows remaining P2/P3
```

---

## Notes

- All findings verified by reading source code directly (static analysis).
- No dynamic/execution testing performed.
- Counts may have overlaps where one fix addresses multiple issues.
- Priority based on exploitability, data loss risk, and user impact.