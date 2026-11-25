# Speed, Crash and Tab-Switch Audit

**Date:** 2026-11-25 · measured on this machine (AMD Ryzen 7 7840HS, RTX 3050 6GB)

## What was actually slow, and what was actually broken

| # | Problem | Root cause | Status |
|---|---------|-----------|--------|
| 1 | `Failed to proxy … socket hang up` / `ECONNRESET` on every call | The proxy was a Next.js **rewrite**, so the backend URL was baked in when the dev server started. `start.sh` moves the backend to a free port (8000 → 8001 → 8002), rewrites `frontend/.env.local`, and the already-running dev server kept proxying to the old port. | **Fixed** — `/api/*` is now a route handler that reads the URL per request and falls back to any live backend (health probe). |
| 2 | Two backends running, one broken | `start.sh` started a second backend instead of adopting the running one; the old one kept the previous DSN, so every DB call 500'd. | **Fixed** — `start.sh` adopts a healthy backend/frontend instead of starting duplicates. |
| 3 | Every page load triggered a full model-library scrape | `AuthProvider` fired `POST /models/refresh` on mount; that scrapes ~100 model families from ollama.com with 10 concurrent requests. Every navigation remounted it. | **Fixed** — the refresh is on demand (Models page) and the backend makes it single-flight. |
| 4 | Model gave short answers / lost its memory | Ollama loaded qwen3:8b with a **4096**-token context (`OLLAMA_CONTEXT_LENGTH` default) while the app budgeted against the model's advertised 40960. Ollama truncates an oversized prompt **silently** — the system prompt (memory, tool rules) was cut, so the model answered from almost nothing. | **Fixed** — the provider requests `num_ctx` (16384) per call and reports the context the server actually serves. |
| 5 | No thinking block | The provider sent `"think": False` on every request, so reasoning models never produced one — regardless of what the UI offered. | **Fixed** — thinking is enabled for models whose Ollama capabilities include `thinking` (`/no_think` still opts out per turn). The UI already rendered the block. |
| 6 | Answers capped at ~1500 words | `LLM_MAX_TOKENS` was 2048, shared with the thinking tokens. | **Fixed** — 4096. |
| 7 | Indexing progress invisible after a tab switch | Indexing is a backend job (it survives tab switches), but the UI never polled it, so the folder list looked frozen. | **Fixed** — the Brain page polls folders that are still working every 2s and shows `indexing… N/M files`; it resumes when you come back. |
| 8 | Chat generation died when the tab changed | It does not: the generation is a backend task writing into a replayable `StreamBuffer`, and the client re-subscribes on return. | Verified working — no change needed. |

## The real bottleneck is the model, not the app

Backend latency for everything the pages call (measured, warm):

```
/api/v1/awareness/repos            3 ms      /api/v1/models/installed   25 ms
/api/v1/memory/knowledge/health    5 ms      /api/v1/system/metrics    195 ms
/api/v1/privacy/vault/status       2 ms      /api/v1/conversations      5 ms
/api/v1/health/live                1 ms      (everything else          1-25 ms)
```

Tab switching: **~100 ms warm**, 1–2.5 s the *first* time each page is opened —
that gap is Next.js compiling the route on demand in dev mode
(`✓ Compiled /_error in 1584ms (6282 modules)`), not application work. For
day-to-day use run the production build (`npm run build && npm start`), which
removes the compile step entirely.

Generation speed is the wall: **qwen3:8b on this machine runs ≈13 tokens/s**
(RTX 3050 6GB with the model at ~6 GB, spilling to CPU). A 4096-token answer
therefore takes ~5 minutes, and thinking consumes part of that budget. Nothing
in the app can change that — a smaller model (`qwen3:1.7b`, ~4× faster) or more
VRAM would.

## Remaining improvement opportunities (not yet done)

| Area | Idea | Expected gain |
|------|------|---------------|
| Page data | Cache each page's payload in a shared store so a tab switch re-renders from cache and refreshes in the background | ~100 ms → ~10 ms per switch |
| Dev mode | `next build && next start` for daily use, or `modularizeImports` to cut the 6282-module compile | removes the 1-2.5 s first-visit compile |
| `/system/metrics` | 195 ms of psutil sampling per call; cache for 1 s | 195 ms → ~5 ms on the Systems page |
| Model catalog | The catalog is re-fetched from the network on every Models page visit | cache with a TTL |
| Polling | The Systems page polls logs every 5 s and probes every 15 s even when the tab is hidden | pause polling on `document.hidden` |
| Indexing | Indexing is serial per repo; several folders could be indexed in parallel by the arq worker | n× faster for many folders |
| Extraction | Memory extraction runs inline after a conversation turn | move to the queue so the reply is never delayed |

## Why jobs now survive tab switches

```
browser tab  ──POST /conversations/{id}/messages──►  backend task
     ▲                                                      │
     │  SSE GET /conversations/{id}/stream                 │  writes into
     └────── replay + live tail ◄── StreamBuffer ◄─────────┘  a buffer
```

The buffer keeps the whole turn, so a client that disconnects (tab switch,
reload, crash) loses nothing: the next subscriber gets every chunk that was
produced plus the live remainder. Indexing is a plain arq job — the same
guarantee, with the Brain page polling its status while it runs.

## Follow-up round (2026-11-25, later)

| Problem | Root cause | Fix |
|---------|-----------|-----|
| `429 Too Many Requests` floods on `/awareness/repos` | The Brain polling effect depended on `folders`, and the poll itself updated `folders` → every poll restarted the effect and fired another request immediately: a tight loop | The interval is created once and reads the folder list from a ref; polls every 3 s and skips hidden tabs |
| One `/health/live` call per API request | The proxy re-probed the backend on every request | The resolved backend is cached for 60 s; a failed request invalidates it and re-resolves once |
| Memory extraction competed with the user's next reply | Every reply scheduled its own extraction LLM call — they piled up on one GPU | One extraction at a time (semaphore) and a newer turn replaces the pending one for that conversation |
| 100/min API limit was hit by ordinary use | The UI issues 5–14 calls per page | General bucket raised to 240/min; credential endpoints keep the strict 10/min bucket |
| Tab switches refetched everything | Each page remounts on switch | Short-lived GET cache (5 s) with in-flight dedupe; live endpoints (notifications, system metrics, repo status, conversations) opt out with `noCache` |

Measured after: 0 × 429 across a full run (112 requests), tab switch ~60 ms
warm, 98 → 80 API calls across ten pages.

## Second follow-up round (2026-11-25)

| Problem | Root cause | Fix |
|---------|-----------|-----|
| **The backend went silent while a folder was indexing** (socket hang ups, "very slow during a process") | `index_repo_task` and friends are `async def` but called **synchronous** indexers — the whole job ran on the event loop, so the API answered nothing until it finished | Every background task now runs its blocking work in a worker thread with its own session (`asyncio.to_thread`). Measured: **10 ms worst-case API latency while 56 files index** (was: no response at all) |
| Indexing failed with `null value in column "chunk_id"` | Deleting old chunks made the ORM null the graph node's FK before the database cascade ran — and `chunk_id` is `NOT NULL` | `passive_deletes=True` on the graph relationships, so the database cascade handles it |
| One account's folder blocked another's | `repo_indexes.repo_path` was unique globally, and the duplicate check was not user-scoped | Unique constraint moved to `(user_id, repo_path)` (migration `d202607250001`) and the check scoped to the user |
| Background learning competed with the user's reply | Extraction made its own LLM call per reply, all on one GPU | `LLM_BACKGROUND_MODEL` (set to `qwen3:1.7b`) — background work uses the small model; `LLM_DEFAULT_MODEL` pins the chat model so installing another one no longer changes it silently |
| Page data still refetched on every tab switch | Several pages used raw `fetch()` and bypassed the GET cache | Brain, Vault and Search now use `apiFetch`, so their page data is cached |

Measured after: index job 21.6 s for 56 files, API responsive throughout
(10 ms worst case), and the job completes instead of failing.
