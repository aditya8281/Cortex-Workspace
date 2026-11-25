# CORTEX System Design Document

## Overview

CORTEX is a local-first machine intelligence layer — a persistent AI brain on your machine. It combines a FastAPI backend with a Next.js 15/React 19 frontend, backed by PostgreSQL, Redis, Qdrant (vector DB), and Ollama (local LLM inference).

**Tech Stack:**
- **Backend:** FastAPI + SQLAlchemy 2.0 + Alembic + Pydantic
- **Frontend:** Next.js 15 App Router + React 19 + TypeScript + Tailwind CSS
- **Database:** PostgreSQL 16 (user-space, port 5435)
- **Cache:** Redis (port 6380) + in-memory embedding cache
- **Vector Store:** Qdrant (port 6333)
- **LLM:** Ollama (port 11434) — qwen3:8b (chat) + qwen3:1.7b (background) + nomic-embed-text (embeddings)
- **Background Jobs:** arq + Redis (10 workers, port 6380)

---

## System Architecture

```mermaid
graph TB
    subgraph Browser["🌐 Browser (Next.js 15 / React 19)"]
        UI[UI Pages]
        APIClient[apiFetch / SSE Proxy]
        State[React State / Context]
    end

    subgraph FrontendProxy["🔀 Next.js Proxy Layer"]
        APIProxy["/api/[...path] route handler"]
        SSEProxy["/sse/v1/... route handler"]
        StaticAssets["Static Assets / _next"]
    end

    subgraph Backend["🚀 FastAPI Backend (port 8000)"]
        API[FastAPI App]
        Auth[Auth Middleware]
        RateLimit[Rate Limiter]
        StreamMgr[StreamManager]
        Agents[Agent Loop]
        Memory[Memory Services]
        Indexing[Incremental Indexer]
        Graph[Graph Builder]
        Extraction[Memory Extraction]
    end

    subgraph DataLayer["💾 Data Layer"]
        PG[(PostgreSQL 16 :5435)]
        Redis[(Redis :6380)]
        Qdrant[(Qdrant :6333)]
        Ollama[(Ollama :11434)]
    end

    subgraph Background["⚙️ Background Workers (arq)"]
        Worker[arq Worker]
        IndexTask[index_repo_task]
        EmbedTask[embed_memory_task]
        GraphTask[build_graph_task]
        ExtractTask[extract_memory_task]
        ScanTask[scan_repo_task]
    end

    Browser --> FrontendProxy
    FrontendProxy --> Backend
    FrontendProxy --> SSEProxy
    Backend --> DataLayer
    Background --> DataLayer
    Background --> Ollama
    SSEProxy -.-> Backend
```

---

## Request Flow: Chat Message

```mermaid
sequenceDiagram
    participant User
    participant Frontend
    participant Proxy
    participant Backend
    participant StreamMgr
    participant Ollama
    participant DB

    User->>Frontend: Types message + hits Enter
    Frontend->>Proxy: POST /api/v1/conversations/{id}/messages
    Proxy->>Backend: POST /api/v1/conversations/{id}/messages
    Backend->>Backend: Validate conversation + user
    Backend->>Backend: Resolve model (user default → server default)
    Backend->>DB: Save user message (dual-write)
    Backend->>StreamMgr: Create buffer + register task
    Backend->>Arq: asyncio.create_task(_generate_response_task)
    Backend-->>Frontend: 200 {status: "generating"}
    Frontend->>Proxy: GET /api/v1/conversations/{id}/stream
    Proxy->>SSEProxy: GET /sse/v1/conversations/{id}/stream
    SSEProxy->>StreamMgr: get_or_create_buffer
    StreamMgr-->>SSEProxy: StreamBuffer (catch-up + live)
    SSEProxy-->>Proxy: StreamingResponse (text/event-stream)
    Proxy-->>Frontend: SSE stream

    par Generation Loop
        Backend->>Ollama: chat_stream (think=True)
        Ollama-->>Backend: thinking chunks + content chunks
        Backend->>StreamMgr: buffer.push(chunk)
        StreamMgr-->>SSEProxy: SSE events
    end

    Backend->>DB: Persist final message + tool calls
    StreamMgr->>StreamMgr: mark_done
    StreamMgr-->>SSEProxy: done event
    SSEProxy-->>Frontend: done event
```

---

## Request Flow: Document Indexing

```mermaid
sequenceDiagram
    participant User
    participant Frontend
    participant Proxy
    participant Backend
    participant Arq
    participant Indexer
    participant Qdrant
    participant DB

    User->>Frontend: Clicks "Index this folder"
    Frontend->>Proxy: POST /awareness/repos/{id}/index
    Proxy->>Backend: POST /awareness/repos/{id}/index
    Backend->>Arq: enqueue_task(index_repo_task)
    Backend-->>Frontend: 200 {status: "queued", job_id}
    Arq->>Indexer: asyncio.to_thread(indexer.index_repo)
    Indexer->>DB: Scan files + chunk
    Indexer->>Embedding: embed_batch (ONNX/Ollama)
    Indexer->>Qdrant: upsert (cortex_code / cortex_docs)
    Indexer->>DB: DocumentIndexer (non-code files)
    Indexer->>Graph: build_graph_task
    Arq-->>DB: Update RepoIndex status
    Frontend->>Proxy: GET /awareness/repos/{id}/status (polling)
    Proxy->>Backend: GET /awareness/repos/{id}/status
    Backend-->>Frontend: {status, files_indexed, chunks}
```

---

## Background Task Architecture

```mermaid
graph TB
    subgraph Arq["arq Worker (10 concurrent)"]
        Worker[Worker Process]
        Queue[(Redis Queue)]
    end

    subgraph Tasks["Task Types"]
        IndexTask[index_repo_task]
        EmbedTask[embed_memory_task]
        GraphTask[build_graph_task]
        ExtractTask[extract_memory_task]
        ScanTask[scan_repo_task]
    end

    subgraph Workers["Worker Threads (asyncio.to_thread)"]
        IndexThread[IncrementalIndexer]
        EmbedThread[MemoryManager.update]
        GraphThread[GraphBuilder]
        ExtractThread[MemoryExtractionService]
    end

    API[FastAPI] -->|enqueue_task| Queue
    Queue --> Worker
    Worker -->|asyncio.to_thread| Workers
    Workers -->|asyncio.to_thread| IndexThread
    Workers -->|asyncio.to_thread| EmbedThread
    Workers -->|asyncio.to_thread| GraphThread
    Workers -->|asyncio.to_thread| ExtractThread
    Workers --> DB[(PostgreSQL)]
    Workers --> Qdrant[(Qdrant)]
    Workers --> Ollama
```

**Key insight:** All blocking work (file I/O, parsing, embedding, DB writes) runs in `asyncio.to_thread` worker threads. The async arq worker stays free to accept new jobs and the FastAPI event loop stays responsive.

---

## Caching Architecture

```mermaid
graph TB
    subgraph Frontend["Frontend (React)"]
        APIClient[apiFetch]
        GetCache[GET Cache Map]
    end

    subgraph Backend["FastAPI Backend"]
        RedisCache[RedisCache (async)]
        EmbeddingCache[EmbeddingCacheService (PG)]
    end

    subgraph Redis["Redis :6380"]
        RateLimit[(Rate Limit Buckets)]
        AuthTokens[(Auth Tokens)]
        StreamBuffers[(Stream Buffers)]
    end

    subgraph PG["PostgreSQL :5435"]
        EmbeddingCacheTable[(embedding_cache table)]
    end

    Frontend -->|GET| Backend
    Backend -->|GET / SET| Redis
    Backend -->|GET / SET| PG
    EmbeddingCache -->|query / insert| PG
    RateLimit -->|incr / get| Redis
    AuthTokens -->|get / set| Redis
```

### Cache Layers

| Layer | Scope | TTL | Invalidation |
|-------|-------|-----|--------------|
| Frontend GET cache | Per-component | 5s | Tab switch / manual refresh |
| Redis (general) | Cross-request | Configurable | TTL / explicit delete |
| Embedding Cache (PG) | Content-hash + model | Until model change | Model version bump |
| Stream Buffers | Per conversation | Until done | `mark_done()` |

**Frontend GET Cache:** 5s TTL, in-flight request deduplication. Live endpoints (`/system/metrics`, `/notifications`, `/awareness/repos/browse`) opt out with `noCache: true`.

---

## Embedding Pipeline

```mermaid
flowchart TD
    A[File/Chunk] --> B{Backend}
    B --> C[EmbeddingService]
    C --> D{Backend Available?}
    D -->|ONNX| E[ONNX Runtime<br/>local, no network]
    D -->|Ollama| F[Ollama /api/embeddings<br/>local HTTP]
    D -->|Fallback| G[Deterministic Mock<br/>SHA256-based]
    E --> H[Vector<br/>(768 dim)]
    F --> H
    G --> H
    H --> I{Cache Hit?}
    I -->|Hit| J[Return Cached]
    I -->|Miss| K[Store in PG<br/>content_hash + model]
    K --> L[Return Vector]
    J --> L
    L --> M[Qdrant upsert<br/>cortex_code / cortex_docs]
```

**Embedding Backends (in priority order):**
1. **ONNX Runtime** — local, no network, fastest
2. **Ollama `/api/embeddings`** — local HTTP, uses Ollama's embedding models
3. **Mock** — deterministic SHA256 hash (dev only)

**Cache Key:** `content_hash + model_name + model_version` → stored in `embedding_cache` table (PostgreSQL).

---

## Retrieval Pipeline (Hybrid)

```mermaid
flowchart TD
    A[User Query] --> B[HybridRetrievalV2.retrieve]
    B --> C[Repo Scope<br/>user-owned repos]
    C --> D[Vector Search<br/>Qdrant]
    B --> E[Fulltext Search<br/>PostgreSQL tsvector]
    B --> F[Graph Search<br/>Neo4j-style edges]
    D --> G[RRF Merge<br/>k=60]
    E --> G
    F --> G
    G --> H[Dedupe by File]
    H --> I[MMR Rerank<br/>diversity=0.3]
    I --> J[Top-k Results]
    J --> K[Context Assembly<br/>for LLM]
```

**Sources:** `vector` (Qdrant), `fulltext` (PostgreSQL tsvector), `graph` (knowledge graph edges)

**Merge:** Reciprocal Rank Fusion (RRF) → dedupe by file → Maximal Marginal Relevance (MMR) rerank

**User scoping:** All searches filtered by `user_id` via `repo_scope` (owned repo IDs only).

---

## Context Assembly (Memory Context Protocol)

```mermaid
flowchart TD
    A[User Message] --> B[ContextAssemblyService]
    B --> C[Providers<br/>priority order]
    C --> D[Profile<br/>priority=50]
    C --> E[Preferences<br/>priority=50]
    C --> F[Memories<br/>priority=40]
    C --> G[Past Conversations<br/>priority=30]
    C --> H[RAG<br/>priority=10]
    D --> I[Render Blocks]
    E --> I
    F --> I
    G --> I
    H --> I
    I --> J[Token Budget<br/>fit_to_window]
    J --> K[System Prompt]
    K --> L[LLM Call]
```

### Provider Priority (higher = closer to prompt)

| Provider | Priority | Trust Frame |
|----------|----------|-------------|
| RAG | 10 | `<UNTRUSTED_SOURCE_DATA>` |
| Past Conversations | 30 | `<PAST_CONVERSATIONS>` |
| Memories | 40 | `<USER_MEMORY>` |
| Preferences | 50 | `<USER_MEMORY>` |
| Profile | 50 | `<USER_MEMORY>` |

**Trust Framing:** User-owned memory (`<USER_MEMORY>`) is treated as fact. Retrieved content (`<UNTRUSTED_SOURCE_DATA>`) carries explicit distrust instructions.

---

## Memory Extraction (Background)

```mermaid
sequenceDiagram
    participant User
    participant Frontend
    participant Backend
    participant ExtractTask
    participant Ollama
    participant DB

    User->>Frontend: Sends message
    Frontend->>Backend: POST /conversations/{id}/messages
    Backend->>Arq: schedule_memory_extraction
    Backend-->>Frontend: 200 {status: "generating"}
    par Extraction (background)
        Arq->>ExtractTask: asyncio.to_thread
        ExtractTask->>DB: Load user messages
        ExtractTask->>Ollama: chat (think=True, small model)
        Ollama-->>ExtractTask: JSON (preferences, facts, etc.)
        ExtractTask->>DB: Upsert preferences/memories
        ExtractTask->>DB: record_retained_memory_usage
    end
    Backend-->>User: Response stream
```

**Guardrails:**
- **Semaphore(1)**: Only one extraction at a time (GPU bottleneck)
- **Per-conversation deduplication**: New turn cancels pending extraction for same conversation
- **Background model**: `LLM_BACKGROUND_MODEL=qwen3:1.7b` (3.3× faster, 1.36 GB vs 5.23 GB)
- **User preference**: Falls back to `LLM_BACKGROUND_MODEL` env → model param

---

## Indexing Pipeline

```mermaid
flowchart TD
    A[User adds folder] --> B[POST /awareness/repos]
    B --> C[RepoIndex row<br/>status=pending]
    C --> D[POST /awareness/repos/{id}/index]
    D --> E[arq.enqueue(index_repo_task)]
    E --> F[index_repo_task<br/>asyncio.to_thread]
    F --> G[IncrementalIndexer<br/>scan + chunk + embed]
    G --> H[Qdrant upsert<br/>cortex_code]
    G --> H2[DocumentIndexer<br/>non-code files]
    G --> H3[GraphBuilder<br/>build_graph_task]
    G --> H4[Repo status<br/>completed/failed]
    H4 --> H5[UI polls /repos/{id}/status]
```

**Incremental Indexing:**
- SHA256 per chunk → skip unchanged files
- Per-file SHA256 in `file_indices` table
- Force re-index ignores hash check

---

## Authentication & Sessions

```mermaid
sequenceDiagram
    participant User
    participant Frontend
    participant Backend
    participant Redis

    User->>Frontend: username + password
    Frontend->>Backend: POST /auth/login
    Backend->>DB: verify password
    Backend->>Redis: store refresh_token (jti, 7d)
    Backend->>Frontend: Set-Cookie (access 30m, refresh 7d)

    loop Request
        Frontend->>Backend: GET /api/... (cookie)
        Backend->>Redis: validate access token
        alt Expired
            Frontend->>Backend: POST /auth/refresh
            Backend->>Redis: validate refresh jti
            Backend->>Redis: revoke old, issue new
            Backend->>Frontend: new cookies
        else Valid
            Backend-->>Frontend: 200 OK
        end
    end
```

**Cookies:** `access_token` (30 min), `refresh_token` (7 days), `cortex_csrf` (double-submit CSRF)

---

## Rate Limiting

```mermaid
flowchart TD
    A[Request] --> B{WebSocket?}
    B -->|Yes| C[Pass Through]
    B -->|No| D[Get Bucket]
    D --> E{Path}
    E -->|/auth/login<br/>/auth/register<br/>/auth/refresh<br/>/auth/logout| F[cred bucket<br/>10/min]
    E -->|/auth/me<br/>/auth/check-username<br/>/auth/ws-token| G[read bucket<br/>100/min]
    E -->|/api/v1/*| H[api bucket<br/>240/min]
    F --> I{Count > Limit?}
    G --> I
    H --> I
    I -->|Yes| J[429 Too Many Requests]
    I -->|No| K[Increment + Allow]
```

**Buckets:** `cred` (10/min), `read` (100/min), `auth` (10/min), `api` (240/min)

---

## Database Schema (Key Tables)

```mermaid
erDiagram
    USERS ||--o{ REPO_INDEXES : owns
    USERS ||--o{ CONVERSATIONS : owns
    USERS ||--o{ USER_MODEL_SETTINGS : configures
    USERS ||--o{ USER_PREFERENCES : learns
    REPO_INDEXES ||--o{ CODE_CHUNKS : contains
    REPO_INDEXES ||--o{ INDEXED_FILES : contains
    REPO_INDEXES ||--o{ GRAPH_NODES : builds
    REPO_INDEXES ||--o{ GRAPH_EDGES : connects
    CODE_CHUNKS ||--o{ GRAPH_NODES : maps
    CONVERSATIONS ||--o{ CONVERSATION_MESSAGES : contains
    CONVERSATIONS ||--o{ AGENT_RUNS : spawns
    AGENT_RUNS ||--o{ AGENT_STEPS : executes
    USER_PREFERENCES ||--o{ LONG_TERM_MEMORIES : learns_from
    DOCUMENTS ||--o{ DOCUMENT_CHUNKS : chunks
```

---

## Frontend Architecture

```mermaid
graph TB
    subgraph App["Next.js 15 App Router"]
        Layout[app/layout.tsx<br/>AuthProvider + ModeView]
        Pages[app/*/page.tsx]
    end

    subgraph Shared["shared/"]
        APIClient[apiFetch<br/>cache + 401 retry]
        Auth[AuthProvider<br/>bootstrap + refresh]
        UI[UI Primitives<br/>Button, Card, Modal...]
        Icons[SVG Icons]
        WS[useWebSocket<br/>reconnect + auth]
    end

    subgraph Features["features/*"]
        Chat[chat/page.tsx<br/>Streaming + tools]
        Brain[Brain<br/>Indexing + Graph]
        Vault[Vault<br/>Encrypted files]
        Models[Models<br/>Download + Picker]
        Search[Search<br/>Hybrid scopes]
        Settings[Settings<br/>Models + Vault + Profile]
    end

    Layout -->|provides| Auth
    Layout -->|renders| Pages
    Pages -->|import| Features
    Features -->|use| APIClient
    Features -->|use| Auth
    APIClient -->|fetch| Backend
    Auth -->|bootstrap| Backend
```

**Key Components:**

| Component | Responsibility |
|-----------|----------------|
| `apiFetch` | GET cache (5s), 401 refresh, CSRF, SSE proxy |
| `AuthProvider` | Bootstrap `/auth/me`, auto-refresh, logout |
| `ModeView` | URL-driven mode (hub/chat/search/...) + Dock |
| `ChatPage` | Streaming SSE, tool events, thinking blocks |
| `BrainPage` | Folder indexing, graph viz, knowledge entries |
| `SearchPage` | Hybrid scopes (Code/Docs/Conversations/Vault) |

---

## LLM Integration (Ollama)

```mermaid
flowchart TD
    A[Chat Request] --> B[OllamaProvider]
    B --> C{Model}
    C -->|chat| D[stream:False<br/>think:enabled]
    C -->|stream| E[stream:True<br/>think:enabled]
    D --> F[Ollama /api/chat]
    E --> F[Ollama /api/chat<br/>stream]
    F --> G{Response}
    G -->|thinking field| H[thinking chunks]
    G -->|content| I[content chunks]
    H --> J[thinking SSE events]
    I --> J[content SSE events]
```

**Model Resolution:**
1. Conversation `model` field → exact match
2. User's `default_model` (Settings) → `resolve_model_id`
3. `LLM_DEFAULT_MODEL` env → provider default
4. Provider `default_model()` → first chat-capable model

**Thinking:** Enabled for models with `thinking` capability (`qwen3:8b`, `qwen3:1.7b`, etc.). Opt-out with `/no_think` prefix.

**Context Window:** Provider queries `/api/show` for actual `context_length` (Ollama default 4096 vs advertised 40960). Requests `num_ctx=16384` per call.

---

## Model Settings (Per User)

| Setting | Storage | Fallback | UI |
|---------|---------|----------|----|
| `default_model` | `user_model_settings.default_model` | `LLM_DEFAULT_MODEL` | Chat Models picker |
| `background_model` | `user_model_settings.background_model` | `LLM_BACKGROUND_MODEL` | Chat Models picker |
| `embedding_model` | `user_model_settings.embedding_model` | `LLM_CONTEXT_SIZE` | Embedding picker (separate) |

**Resolution Order (Chat):**
1. Conversation `model` field → exact match
2. User `default_model` → `resolve_model_id`
3. Provider `default_model()` → first chat-capable model

**Background Extraction:** Uses `background_model` (prefers small `qwen3:1.7b`), runs at most 1 at a time, newer turn replaces pending.

---

## Vault (Encrypted File Storage)

```mermaid
sequenceDiagram
    participant User
    participant Frontend
    participant Backend
    participant FS

    User->>Frontend: Enters vault password
    Frontend->>Backend: POST /privacy/vault/unlock
    Backend->>FS: Derive key (PBKDF2) → unlock
    Backend-->>Frontend: unlocked=true
    User->>Frontend: Drag & drop file
    Frontend->>Backend: POST /privacy/vault/files/upload (multipart)
    Backend->>FS: Encrypt (Fernet) → write .bin + .metadata
    Backend-->>Frontend: {path, size}
    User->>Frontend: Clicks file
    Frontend->>Backend: GET /privacy/vault/files/download/{path}
    Backend->>FS: Decrypt → stream
    Backend-->>Frontend: application/octet-stream
```

**Encryption:** Fernet (AES-128) + PBKDF2 (100k iterations, user's vault password)

---

## Search Scopes

| Scope | Endpoint | Source |
|-------|----------|--------|
| All | `/memory/search` + `/memory/conversations/search` + `/privacy/vault/search` | Hybrid + Vault |
| Code | `/memory/search?content_types=["code"]` | `cortex_code` (Qdrant) |
| Documents | `/memory/search?content_types=["documents"]` | `cortex_docs` (Qdrant) |
| Conversations | `/memory/conversations/search` | `cortex_conversations` (Qdrant) |
| Vault | `/privacy/vault/search` | Encrypted filenames + metadata |

---

## Configuration (`.env`)

```bash
# Core
DATABASE_URL=postgresql+psycopg2://cortex:cortex@127.0.0.1:5435/cortex
REDIS_URL=redis://127.0.0.1:6380/0
QDRANT_HOST=127.0.0.1
QDRANT_PORT=6333
OLLAMA_BASE_URL=http://localhost:11434

# LLM
LLM_PROVIDER=ollama
LLM_DEFAULT_MODEL=qwen3:8b
LLM_BACKGROUND_MODEL=qwen3:1.7b
LLM_MAX_TOKENS=4096
LLM_REQUEST_CONTEXT_LENGTH=16384

# Auth
SECRET_KEY=<32+ chars>
JWT_ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30
REFRESH_TOKEN_EXPIRE_DAYS=7

# Rate Limiting
RATE_LIMIT_ENABLED=true
RATE_LIMIT_REQUESTS=240
RATE_LIMIT_WINDOW_SECONDS=60

# Paths
CORTEX_ROOT=/home/adi/CortexMemory
```

---

## Startup Sequence (`start.sh`)

```mermaid
flowchart TD
    A[Phase 1: Config] --> B[Phase 2: Services]
    B --> C[Phase 3: Migrations]
    C --> D[Phase 4: Launch]
    D --> E[Adopt Existing Backend?]
    E -->|Yes| F[Curl /health/live]
    E -->|No| G[Start uvicorn]
    F -->|OK| H[Adopt Backend]
    F -->|Fail| G
    G --> I[Start Frontend]
```

**Port Adoption:** `start.sh` checks 8000-8003 for healthy backend, 3000-3003 for frontend. Adopts if healthy, else starts new.

---

## Key Files Reference

| Path | Purpose |
|---------|---------|
| `backend/app/main.py` | App factory, lifespan, worker startup |
| `backend/app/api/v1/interaction/conversations.py` | Chat + streaming endpoints |
| `backend/app/services/intelligence/hybrid_retrieval.py` | Retrieval pipeline |
| `backend/app/services/memory/extraction.py` | Memory extraction (background) |
| `backend/app/services/memory/incremental_indexer.py` | Incremental indexing |
| `backend/app/services/memory/graph.py` | Knowledge graph builder |
| `backend/app/services/intelligence/embedding_service.py` | Embedding backends |
| `backend/app/services/memory/stream_manager.py` | SSE buffering + replay |
| `backend/app/tasks/memory_tasks.py` | arq background tasks |
| `backend/app/services/intelligence/llm/manager.py` | Model resolution + context window |
| `backend/app/services/intelligence/llm/ollama.py` | Ollama provider (think, num_ctx) |
| `frontend/src/shared/api/client.ts` | `apiFetch` + GET cache |
| `frontend/src/shared/auth/AuthProvider.tsx` | Auth bootstrap + refresh |
| `frontend/src/features/chat/page.tsx` | Chat UI + streaming + tools |
| `frontend/src/features/brain/FolderIndexManager.tsx` | Folder indexing UI |
| `frontend/src/features/settings/page.tsx` | Model pickers (default/bg/embedding) |
| `frontend/src/app/api/[...path]/route.ts` | Runtime proxy (self-healing) |

---

## Monitoring & Health

```mermaid
flowchart TD
    A[GET /health/live] --> B{DB + Redis<br/>+ Ollama + Qdrant}
    B -->|All OK| C[200 {status: healthy}]
    B -->|Any Fail| D[503 {status: degraded}]
    E[GET /health/ready] --> F{DB only}
    F -->|OK| G[200 {status: ready}]
    F -->|Fail| H[503 {status: not_ready}]
    I[GET /metrics] --> J[Prometheus metrics<br/>requests, latency, tokens]
```

---

## Deployment Notes

| Component | Run Command |
|-----------|-------------|
| Postgres | `pg_ctl -D CortexMemory/postgres/data -l pg.log -o "-p 5435" start` |
| Redis | `redis-server --port 6380 --daemonize yes` |
| Qdrant | `QDRANT__SERVICE__HTTP_PORT=6333 QDRANT__STORAGE__STORAGE_PATH=CortexMemory/qdrant qdrant` |
| Ollama | `ollama serve` |
| Backend | `uv run uvicorn backend.app.main:app --host 0.0.0.0 --port 8000` |
| Frontend | `cd frontend && PORT=3000 npm run dev` |
| Background | `uv run uvicorn backend.app.main:app` (arq worker auto-starts) |

**Production:** `cd frontend && npm run build && npm start` (port 3000), backend behind nginx with SSE proxy config.

---

## Summary

| Concern | Solution |
|---------|----------|
| **Blocking indexing** | `asyncio.to_thread` in arq tasks |
| **Proxy ECONNRESET** | Runtime proxy with 60s cache + fallback |
| **Model context truncation** | `num_ctx=16384` per request, report served window |
| **Thinking blocks** | `think=true` for capable models, `/no_think` opt-out |
| **Long answers** | `LLM_MAX_TOKENS=4096` |
| **Background learning** | `LLM_BACKGROUND_MODEL=qwen3:1.7b` + semaphore |
| **Tab switch latency** | 5s GET cache + in-flight dedupe |
| **Rate limits** | 240/min API, 10/min auth, 5s cache TTL |

---

*Document generated from live codebase analysis. All diagrams reflect actual implementation.*