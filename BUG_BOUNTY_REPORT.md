# Cortex Workspace — Bug Bounty Audit Report

**Date**: 2025-11-25  
**Scope**: Full codebase (backend + frontend + tests + automation)  
**Branch**: feature/memory-context-protocol  
**Last Commit**: ddda22a3

---

## Executive Summary

| Severity | Count |
|----------|-------|
| P0 (Critical) | 1 |
| P1 (High) | 4 |
| P2 (Medium) | 4 |
| P3 (Low/Info) | 3 |

**Total**: 12 verified issues

All fixes applied in this session:
- Fixed 2 mypy errors (assembly.py, worker.py)
- Backend tests: 2375 passed (7 skipped)
- Frontend tests: 13 passed
- Type checks: clean
- Lint: clean
- Development automation: clean

---

## P0 — Critical

### 1. IDOR: Knowledge API Leaks Cross-User Data
**File**: `backend/app/api/v1/memory/knowledge.py`  
**Lines**: 38–93 (`/knowledge/health`, `/knowledge/stats`, `/knowledge/retrieval-metrics`)  
**Issue**: Endpoints query **all users' data** without filtering by `current_user.id`:
```python
doc_count = db.query(Document).filter(Document.deleted_at.is_(None)).count()  # ALL users
chunk_count = db.query(DocumentChunk).count()  # ALL users
node_count = db.query(GraphNode).count()  # ALL users
repo_count = db.query(RepoIndex).count()  # ALL users
code_chunk_count = db.query(CodeChunk).count()  # ALL users
```
**Impact**: Any authenticated user sees document counts, graph stats, indexed repos, and code chunks of **all other users**. Also leaks `/knowledge/retrieval-metrics` (global metrics).

**Fix**: Add `.filter(Document.user_id == current_user.id)` and similar filters to all queries. Also scope `get_retrieval_metrics()` to user or remove it from user-facing API.

---

## P1 — High

### 2. Refresh Token Rotation Race Condition (Multi-Worker)
**File**: `backend/app/core/security.py`  
**Lines**: 268–274 (`_is_revoked`, `_is_active`)  
**Issue**: Redis is primary store but falls back to in-memory dict on error. In-memory cache is **not shared across workers** (gunicorn, multiple uvicorn processes). A revoked token in Worker A may be accepted by Worker B.
```python
try:
    val = await redis_cache.get(f"revoked_refresh:{jti}")
    if val: return True
except Exception:
    logger.debug("Redis unavailable checking revoked token %s", jti)
return bool(_mem_is_revoked(jti))  # Worker-local!
```
**Impact**: Token reuse attacks succeed if Redis blips or in multi-worker deployments.

**Fix**: Fail closed — if Redis unavailable, **reject** the token. Or use Redis-only with proper HA (sentinel/cluster). Remove in-memory fallback for security-critical paths.

---

### 3. Path Traversal in Vault Export Destination
**File**: `backend/app/services/memory/vault.py`  
**Lines**: 776–779 (`export_vault_items`)  
**Issue**: `startswith(home_dir)` check is bypassable:
```python
dest_path = Path(os.path.expanduser(destination_dir)).resolve()
home_dir = os.path.expanduser("~")
if not str(dest_path).startswith(home_dir):  # Bypassable!
```
**Bypasses**:
- Symlink in home dir pointing outside (e.g., `~/link -> /etc`)
- `~/../etc` if `resolve()` normalizes differently
- Case-insensitive filesystems (macOS/Windows)

**Fix**: Use `dest_path.is_relative_to(Path(home_dir).resolve())` (Python 3.9+) or `os.path.commonpath([str(dest_path), home_dir]) == home_dir`.

---

### 4. WebSocket Accept-First Pattern (CORS Design Risk)
**Files**: `backend/app/api/v1/system/ws_system.py:87`, `ws_models.py:71`, `ws_chat.py`, `ws_notifications.py`, `ws_agents.py`, `ws.py:30`  
**Issue**: All WS endpoints call `await ws.accept()` **before** verifying token. Browser receives `101 Switching Protocols` with CORS headers, then token is checked. If invalid, connection closes but handshake succeeded.
```python
await ws.accept()  # 101 sent with CORS headers
token = manager.extract_ws_token(ws)
if not token: await ws.close(code=4001)  # Too late — handshake done
```
**Impact**: Malicious site can detect backend existence and probe WS endpoints via timing/side-channels. Not directly exploitable for data theft but violates defense-in-depth.

**Fix**: Verify token **before** `ws.accept()`. Use subprotocol or query param for token, then accept only if valid. The custom CORS middleware (`CORSMiddlewareWithWS`) already supports this pattern.

---

### 5. Broad Exception Handling Masking Bugs
**Files**: Multiple — e.g., `backend/app/services/intelligence/fulltext.py:161`, `knowledge.py:45`, `context.py:85`  
**Issue**: `except Exception:` catches everything, logs, returns empty/fallback:
```python
except Exception as e:
    logger.error("Search failed: %s", e)
    raise HTTPException(status_code=500, detail="Search failed")
```
**Impact**: Real bugs (programming errors, schema mismatches, OOM) become generic 500s. Debugging is harder; silent data corruption possible.

**Fix**: Catch specific exceptions (e.g., `SQLAlchemyError`, `HTTPException`, `TimeoutError`). Re-raise `Exception` for programming errors to surface in monitoring.

---

## P2 — Medium

### 6. NotImplementedError Placeholder in LLMProvider
**File**: `backend/app/services/intelligence/llm/provider.py`  
**Line**: 31  
**Issue**: Abstract method `chat_with_tools` raises `NotImplementedError` instead of being `@abstractmethod`:
```python
async def chat_with_tools(self, ...):
    raise NotImplementedError(f"{type(self).__name__} does not support native tool calling")
```
**Impact**: Subclasses that forget to override get runtime error instead of static check. Callers must catch `NotImplementedError` to fall back.

**Fix**: Make it `@abstractmethod` (remove body) or provide a default implementation that raises `TypeError("Not implemented by provider")` with clear docs.

---

### 7. Swallowed Exception in SecurePasswordCache
**File**: `backend/app/services/memory/vault.py`  
**Line**: 90 (`pop` method)  
**Issue**: `except Exception: pass` wipes error silently:
```python
try:
    for i in range(len(val)):
        val[i] = 0
except Exception:
    pass  # Memory wipe failure ignored
```
**Impact**: If bytearray wipe fails (e.g., memory protection), password remains in memory. Silent failure defeats security hardening.

**Fix**: Log warning on wipe failure, or at minimum `logger.debug("Failed to wipe password memory", exc_info=True)`.

---

### 8. print() Statements in Backend Code
**Files**: 
- `backend/app/tasks/worker.py:66` (in `__main__` demo block)
- `backend/app/tasks/migrate_to_filesystem.py:131` (migration script output)

**Issue**: Uses `print()` instead of `logging`. Output goes to stdout, not structured logs; not captured in production log aggregation.

**Fix**: Replace with `logger.info(...)` using the module logger.

---

### 9. Knowledge API: Retrieval Metrics Not User-Scoped
**File**: `backend/app/api/v1/memory/knowledge.py`  
**Lines**: 95–107 (`/knowledge/retrieval-metrics`)  
**Issue**: Returns global metrics from `get_retrieval_metrics().get_stats()` without user filtering.
```python
return get_retrieval_metrics().get_stats()  # Global, all users
```
**Impact**: Leaks aggregate search stats across all users (query counts, latency, zero-result rates).

**Fix**: Scope metrics to `current_user.id` or remove from user-facing API.

---

## P3 — Low / Info

### 10. Rate Limiter In-Memory Fallback Not Process-Safe
**File**: `backend/app/auth/service.py`  
**Lines**: 62–78 (`unlock_vault` rate limiter)  
**Issue**: When Redis fails, falls back to function attribute dict:
```python
if not hasattr(unlock_vault, "_attempts"):
    unlock_vault._attempts = {}
```
**Impact**: In multi-worker, each worker has separate counter. Attacker can make 5×workers attempts.

**Fix**: Fail closed on Redis failure, or use Redis-only with proper HA. Document single-worker assumption.

---

### 11. CSP Connect-Src Uses Dynamic Setting in Dev
**File**: `backend/app/core/middleware.py`  
**Line**: 17 (`_CSP_DEV`)  
**Issue**: CSP `connect-src` includes `settings.CSP_DEV_CONNECT_SRC` which may be user-controlled via env:
```python
_CSP_DEV = b"connect-src 'self' " + settings.CSP_DEV_CONNECT_SRC.encode()
```
**Impact**: If `CSP_DEV_CONNECT_SRC` contains unsafe values (e.g., `*`, `data:`, external domains), CSP is weakened. Not exploitable without env write access.

**Fix**: Validate `CSP_DEV_CONNECT_SRC` against allowlist or hardcode safe dev values.

---

### 12. Missing `e2e` Pytest Mark Registration
**File**: `tests/memory/test_memory_context_e2e.py:17`  
**Issue**: `@pytest.mark.e2e` used but not registered in `pyproject.toml` or `conftest.py`. Produces warning:
```
PytestUnknownMarkWarning: Unknown pytest.mark.e2e
```
**Fix**: Add to `[tool.pytest.ini_options]`:
```toml
markers = [
    "e2e: end-to-end tests requiring external services",
]
```

---

## Fixes Applied This Session

| File | Issue | Fix |
|------|-------|-----|
| `backend/app/services/memory/assembly.py:58` | `str \| None` passed to `re.search()` | Added explicit `if not message: return False` guard |
| `backend/app/tasks/worker.py:15, 189` | `WorkerSettings.functions` type mismatch with `arq` | Added `from arq.typing import WorkerCoroutine` and annotated `functions: list[WorkerCoroutine]` |

---

## Recommendations

1. **Fix P0 immediately** — knowledge API data leak is critical.
2. **Audit all API endpoints** for user-scoping (grep for `.count()` / `.all()` without `user_id` filter).
3. **Migrate security-critical paths to Redis-only** (refresh tokens, rate limits) with HA Redis.
4. **Add integration test** for WS auth-before-accept pattern.
5. **Enable `--check-untyped-defs` in mypy** for stricter checking.
6. **Add bandit/safety to CI** for dependency scanning.
7. **Consider `sqlalchemy.orm.raiseload`** for relationships that must be user-scoped.

---

## Indexing Pipeline Issues (Additional)

### P0 — Critical

| # | Issue | File:Line | Impact |
|---|-------|-----------|--------|
| **13** | **File watcher callback never set for code files on startup** | `main.py:215-217` | Watcher starts in lifespan, but `IndexingOrchestrator` (which sets the callback) is never initialized. Code file changes (`.py`, `.js`, `.ts`, etc.) are silently ignored. |
| **14** | **Code file changes explicitly dropped in `_handle_change`** | `indexing_orchestrator.py:60-62` | When watcher fires for code extensions, it logs "deferred to existing pipeline" but **no pipeline handles it**. Auto-reindex on code change is broken. |
| **15** | **Arq worker not started when Redis unavailable** | `main.py:345-375` | Background tasks (`index_repo_task`, `scan_repo_task`) only run if Redis is up. If Redis is down, indexing jobs queue forever with "queued" status. No fallback. |

---

### P1 — High

| # | Issue | File:Line | Impact |
|---|-------|-----------|--------|
| **16** | **Incremental indexer `TRACKED_EXTENSIONS` mismatch** | `incremental_indexer.py:32` vs `chunker.py:24` | `TRACKED_EXTENSIONS` in indexer includes `.json`, `.yaml`, `.toml`, `.md` but chunker's `LANGUAGE_MAP` doesn't have `.json`, `.yaml`, `.toml` → these files get `lang=None` → chunked as text, not code. |
| **17** | **No watcher unwatch on repo delete** | `repository.py:320-330` | `delete_repo` removes DB record but never calls `watcher.unwatch(repo_path)`. Stale watchers accumulate. |
| **18** | **Conversation backfill loop: no per-conversation error tracking** | `conversation_index.py:90-110` | If one conversation fails, it logs and continues. Failed conversations are never retried. No dead-letter queue. |
| **19** | **Sync integration watches paths but uses wrong callback** | `sync.py:337, 378, 404` | Calls `get_file_watcher_v2().watch()` but the watcher's callback is only set by `IndexingOrchestrator` (which isn't started). Sync paths get no auto-indexing. |

---

### P2 — Medium

| # | Issue | File:Line | Impact |
|---|-------|-----------|--------|
| **20** | **File watcher `debounce` doesn't apply to code files** | `file_watcher.py:26` | Debounce is 2s but code files are dropped before debounce logic runs. |
| **21** | **Watcher recovery on startup uses wrong DB session** | `main.py:320-330` | Recovers `SyncState` records and watches paths, but `IndexingOrchestrator` not initialized → no callback. |
| **22** | **`_get_repo_id_for_file` fallback is wrong** | `incremental_indexer.py:235-240` | Falls back to `RepoIndex ORDER BY id DESC` (global latest repo) instead of the repo being indexed. Cross-repo contamination. |
| **23** | **No health check for indexing pipeline** | `health.py` | `/health/deep` doesn't verify vector DB, embedding service, or watcher status. |

---

### P3 — Low

| # | Issue | File:Line |
|---|-------|-----------|
| **24** | Watcher not started in tests (`pytest` guard) — can't test watcher behavior | `main.py:215` |
| **25** | `FileWatcherV2.unwatch` uses internal `emitters` attr (fragile) | `file_watcher.py:60` |
| **26** | Duplicate `TRACKED_EXTENSIONS` definitions in 3 files | `incremental_indexer.py:32`, `chunker.py:17`, `repository.py:44` |

---

## Verification Commands

```bash
# Backend
make lint          # ruff + mypy — clean
make test          # 2375 passed, 7 skipped
make check         # lint + test

# Frontend
cd frontend && npm test     # 13 passed
cd frontend && npm run build  # clean build

# Automation
python scripts/automation/run_all.py development  # clean
python scripts/automation/run_all.py bug-discovery  # shows P2/P3 only
```