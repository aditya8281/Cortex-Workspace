# E2E Product Validation — Progress Log

Branch: `feature/memory-context-protocol` · Backend: :8000 · Frontend: :3000
Test identities (both created through the real registration flow):
`e2e_qa_20261123` (id 14, primary) · `e2e_qa_iso_b` (id 15, isolation).

Harness: `testing/e2e/` — `client.py` (cookie-persisting HTTP client with auto
token refresh + CSRF), `memlib.py` (conversation/SSE + DB snapshot helpers),
`t01_auth.py`, `t02_agent.py`, `t03_agent_deep.py`, `t05_isolation.py`,
`t20_memory_autonomous.py`, `t21_memory_pipeline.py`, `t22_sse_proxy.py`,
`browser_check.js`, `browser_memory.js`, `browser_chat_reply.js`.

## Feature coverage

| Feature | Real API tested | Real user workflow | Result |
|---|---|---|---|
| Authentication (register/login/logout/refresh/me/username-check) | Yes | Yes | Pass 13/13 |
| Auth rate limiting | Yes | Yes | Pass |
| CSRF protection | Yes | Yes | Pass |
| Conversations (create/list/get/rename/delete/stream) | Yes | Yes | Pass |
| Agent tool calls (TOOL_CALL) | Yes | Yes | Pass |
| Agent memory (extraction → storage → recall) | Yes | Yes | Pass |
| Cross-conversation recall | Yes | Yes | Pass |
| Autonomous memory formation (no "remember this") | Yes | Yes | Pass 20/20 |
| Contradiction resolution (preference supersession) | Yes | Yes | Pass |
| Duplicate detection (preference dedup) | Yes | Yes | Pass |
| Hypothetical / secret rejection | Yes | Yes | Pass |
| Fact → long-term memory + injection | Yes | Yes | Pass 4/4 |
| Deletion (episodic + long-term) | Yes | Yes | Pass |
| Consolidation (periodic merge/decay/prune) | Yes | — | Pass (85 runs) |
| Persistence across logout/login and app restart | Yes | Yes | Pass |
| User isolation (search, repos, memories) | Yes | Yes | Pass 3/3 |
| Background job execution (arq) | Yes | Yes | Pass |
| Execution tools API (list/execute) | Yes | Yes | Pass |
| Frontend: all 24 routes load, no 4xx/5xx | — | Yes | Pass |
| Frontend: Memory page (list/search/delete) | Yes | Yes | Pass |
| Frontend: Notifications page (unread → mark read) | Yes | Yes | Pass |
| Frontend: chat sends + renders agent reply | Yes | Yes | Pass |
| Memory domain full sweep (9 phases, ~120 calls) | Yes | — | Pass (exit 0) |
| File lifecycle (index → retrieve → vault upload → delete) | Yes | Yes | Pass 11/11 |
| PDF ingestion (multi-page, parse → chunk → embed → retrieve) | Yes | — | Pass |
| Tool approval flow (request → approve → execute) | Yes | Yes | Pass 10/10 |
| Conversation cancel mid-generation | Yes | Yes | Pass |
| Document ownership isolation (two accounts) | Yes | — | Pass 5/5 |
| Agents / tools / planning / workflows / models / notifications / privacy / users | Yes | — | Pass 48/48 |
| Awareness / errors / hypothesis / privacy / profile / sync / confidence / working memory | Yes | — | Pass 76/76 |
| Agent runs (start → steps → complete → notify) | Yes | Yes | Pass |
| **API operation coverage** (live OpenAPI) | — | — | **264/264 mapped to a suite** |
| **Frontend route coverage** | — | — | **24/24 mapped, 0 “Coming soon” placeholders** |

## Bugs found and fixed

| # | Expected | Actual | Root cause | Fix |
|---|---|---|---|---|
| 1 | Registration works | 500 "Registration failed" | Env broken at session start: PG/Redis/Qdrant killed at 15:22, backend left degraded | Restarted PG(5435)/Redis(6380)/Qdrant(6333); backend healthy |
| 2 | `POST /auth/refresh` + `/auth/logout` accept the frontend's body-less calls | 422 — frontend logout was a **no-op** (token never revoked, cookies never cleared) | Backend required a JSON body on refresh/logout; every caller sends none | Made body optional in `backend/app/auth/router.py` |
| 3 | Page navigation must not log the user out | `/auth/me` rate-limited at 10/min → 429 → `setUser(null)` → user appears logged out | One shared auth rate-limit bucket for every `/auth/*` path | Split buckets in `backend/app/core/rate_limit.py` (cred 10/min, read 100/min; `ws-token` moved to read) |
| 4 | Any safe GET issues the CSRF cookie | `/auth/*` GETs never issued it → first POST could 403 | CSRF middleware returned early for exempt paths before issuing the cookie | `backend/app/core/csrf.py` now issues the cookie on all safe methods |
| 5 | Tool registry lists the product's real tools | `/tools/list` → `[]`, `/tools/execute` → 404 always | `register_default_tools()` never called; execution registry disconnected from the agent's 22-tool catalog | Bridge in `backend/app/services/execution/tool_registry.py` |
| 6 | Tool execution returns a result | 500 ResponseValidationError | Agent tools return strings; response schema declared `result: dict` | Coerce to `{"output": ...}` in `backend/app/services/execution/engine.py` |
| 7 | Chat shows each sentence once, executes only real tools | Duplicated visible text; bogus `tool_call` for tool `"I"`; no-arg `TOOL_CALL` never closed | Rolling window re-pushed already-streamed text; unknown names executed; no-paren directive never terminated | Rewrote the streaming state machine in `backend/app/api/v1/interaction/conversations.py` |
| 8 | Search returns only the caller's own indexed content | `/memory/search` (GET+POST) and `/memory/search/answer` searched **every user's repos** | `HybridRetrievalV2.retrieve()` called without `user_id` → `_repo_scope` returned `None` | Pass `user_id=current_user.id` in `backend/app/api/v1/memory/search.py` |
| 9 | Queued background jobs execute | Repo index stuck at "pending" forever; job id sat in `arq:queue` | No arq worker was ever started (not by `start.sh`, not by the app lifespan) | Start the arq worker in the FastAPI lifespan (`backend/app/main.py`) |
| 10 | Learned preferences are stored once | 9 preference rows for 4 facts | Vector dedup compared `title\ncontent` against `key\nvalue`; model-generated keys diluted similarity below the 0.92 threshold | Embed/search on the preference *value* only; threshold 0.85 (validated: same-pref 0.89–0.96 vs different-pref 0.46–0.66) |
| 11 | A changed preference replaces the old one | Old "roses" preference stayed active next to the new "lilies" one | No supersession logic at all | Revision-gated supersession in `backend/app/services/memory/extraction.py`: an explicit revision marker + shared topic words retires the old row |
| 12 | Weak topic matching must not fire | Generic word "over" made "Prefer PostgreSQL over MySQL" supersede the flowers preference | Topic words included filler | Generic-word stoplist + singularization + best-overlap-only (ambiguous ties supersede nothing) |
| 13 | Durable facts are not dropped | "User has two cats" rejected as ungrounded | Grounding required ≥2 significant words; short facts match only one | Grounding now needs one *distinctive* (non-generic) word |
| 14 | The model's own mislabelled pairs are coerced, not discarded | `fact`+`topic`, `fact`+`project` records rejected → "learning Rust" lost | Strict category/kind validation | Coerce topical kinds to `preference`, keep the topical kind; prompt also guides the model |
| 15 | Only the user's own statements become memories | Assistant's answer stored as a user fact ("Portugal Capital Answer Given"), injected into every query as a *core* memory | Extraction transcript included assistant messages | Extract from user messages only |
| 16 | Hypotheticals and secrets are not remembered | "If I ever won the lottery I'd buy a boat in Norway" stored as an event; password/API key mentioned in chat | No guard | Conditional + sensitive markers rejected in both the LLM and heuristic paths; prompt guidance added |
| 17 | Constraints carry their value into the prompt | Context showed "Database preference" with no value | `providers.py` rendered `constraint` preferences as the key only | Render `label: value` like style preferences |
| 18 | Agents page works | Every agents call 404'd (`/cognition/agents`) | Frontend used a path that does not exist | `frontend/src/features/agents/api.ts` → `/agents` |
| 19 | Cognition task list works | 404 `/cognition/planning/plans` | Wrong path | → `/planning/plans` |
| 20 | Execution Tool Registry panel works | 404 `/execution/tools/list` | Wrong path | → `/tools/list` |
| 21 | Project scan works | 422 on `/awareness/project/scan` | Endpoint requires `project_path`; frontend sent none | Frontend passes the user's `storage_root`; button scans the typed path |
| 22 | Memory page exists | `/memory` was a "Coming soon" placeholder although the whole memory API existed | Page never built | Real page: long-term facts, learned preferences, episodes, search, delete |
| 23 | Unknown long-term-memory category is a 4xx | `POST /memory/long-term-memory` with `category=architecture` → **500** + connection reset | Service raised a bare `ValueError`; the endpoint never validated it | Category validated with `Literal[...]` → 422 naming the allowed values |
| 24 | Memory graph endpoints work | `GET /memory/graph/node/{id}/connections` → **500**; `/memory/graph/path/...` → 500 | Handlers returned ORM `MemoryNode` rows inside a plain dict → not serializable | Serialize via `MemoryNodeResponse` |
| 25 | Memory graph stays inside the caller's graph | `/graph/node/{id}/connections` and `/graph/path/...` traversed every user's nodes | Service walked the graph without an owner filter | `get_connections`/`find_path` accept `user_id` and filter edges/nodes by owner |
| 26 | Creating an edge with unknown nodes is a 4xx | `POST /memory/graph/edge` → **500** + connection reset | No existence check → foreign-key violation | Endpoint verifies both nodes exist and belong to the caller → 404 |
| 27 | Memory search finds memories by natural query | `GET /memory/episodic/search?query=payment service production` missed *"deployed the payment service **to** production"* | Raw substring `ILIKE` of the whole query | Token-AND matching in episodic + semantic search |
| 28 | Vault file search works | `POST /privacy/vault/search` → **500** + connection reset | Endpoint returned a bare list; the response model declares `{"results": [...]}` | Wrap the results in the declared shape |
| 29 | Repo status reports the chunk count | `total_chunks: 0` for a fully indexed repo | Indexer set the count to chunks *created this run*, so a re-index of unchanged files reset it | Count the repo's actual `code_chunks` rows |
| 30 | Duplicate agent name is explained | Any creation error returned a generic "Failed to create agent" | `IntegrityError` was swallowed | Duplicate names now return 409 naming the agent |
| 31 | Learned facts are treated as facts | Agent answered *"No, you don't currently own any pets"* / *"hypothetically owns two cats"* despite `KNOWN FACTS — Pet Ownership: User has two cats` | Every context block was wrapped in `<UNTRUSTED_SOURCE_DATA>` ("Extract factual information only"), so the agent discounted the user's own memories | Trust split in `assembly.py`: learned memory (`profile`/`preferences`/`memories`) renders in `<USER_MEMORY>` as the user's prior statements; retrieved third-party content stays untrusted |
| 32 | Earlier conversations cannot contradict a memory | The agent's own earlier wrong answer was fed back as context and overrode the memory | Conversation summaries were built from **both** roles and injected as "PAST CONVERSATIONS" | Summarizer now summarizes the user's side; past-conversation blocks carry an instruction that assistant replies are not facts |
| 33 | Hypotheticals are never stored | *"Would buy a boat in Norway if ever wins the lottery"* was stored (the guard only matched "if i ever") | Literal marker list was too narrow | Conditional-clause patterns added (`if ever`, `were to`, `someday`, `if <pronoun> … would/win`, …) — verified 5/5 hypotheticals caught, 0/4 real preferences misflagged |
| 34 | The app starts promptly | Startup took **3.5 minutes** before the port was bound | The library scrape (~270 page fetches + regex parsing) ran on the API event loop and starved the lifespan | Scrape moved to its own thread/loop — startup now **5 s** |
| 35 | An agent run completes | Run stayed `running` forever; the UI never stopped spinning | The legacy Planner→Executor path completed its steps but never called `_finalize_run` | Legacy path finalizes the run (status, output, completion time, notification) |
| 36 | Starting a run creates one run | Every request created **two** rows — the returned one stayed `pending` while the work ran on a duplicate | The API created a run and `run_agent` created another | `run_agent` accepts the existing run; the background worker reuses it |
| 37 | Notifications are ever created | The list was always empty | `create_notification()` had **no callers** and no producer existed | Agent-run completion now notifies the owner; `/notifications` page added (was a 404 route) |
| 38 | Search returns relevant documents | Every query returned the same documents (scores were RRF rank positions: 0.0164, 0.0161 …) and the agent cited them for unrelated questions | No similarity floor, and the reported score was a rank, not a relevance | Vector hits below `RAG_MIN_VECTOR_SCORE` (0.5) are dropped; the score now reflects relevance (0.755 for a match, nothing for an unrelated query) |
| 39 | The agent keeps its instructions | The agent refused tool calls ("I cannot access real-time data") and ignored memory — while the same prompt called the tool when sent directly | The context window came from the catalog's family default (4096) instead of the model's real window (40960) → budget `4096−2048−5959 < 0` → **the assembler returned an empty system prompt**: no personality, no tool rules, no memory | Window resolution now prefers the provider's live value; the budget always reserves room for the protocol prompt; the assembler never returns an empty prompt |
| 40 | Past conversations don't teach the agent to refuse | Each refusal was summarised ("the assistant explained that it could not access real-time data") and injected back as context — a self-reinforcing loop | The summarizer summarised **both** roles | Summaries are built from the user's turns only |
| 41 | The user's own statements win | A retrieved document ("vector_db: Qdrant") overrode the user's stated memory ("CockroachDB for the Orion project") | Retrieved content came last in the prompt and preferences were not ranked by relevance | User memory renders last, an explicit precedence rule was added, preferences are ranked by overlap with the question, and the RAG block states it is background material — not the user's own choices |
| 42 | Documents (PDF, DOCX, text) can be ingested | The document indexer was **dead code** — nothing called it, so only source-code files were ever indexed. A folder of PDFs indexed to "0 files" with no error | The orchestrator that routes non-code files to the document indexer had no callers | The repo index task now indexes non-code files through the document indexer; a multi-page PDF is parsed, chunked, embedded and retrieved (verified: all 3 pages come back) |
| 43 | Indexed documents belong to their owner | Documents had **no owner** — the payload carried none and retrieval queried the whole `cortex_docs` collection | `documents` had no `user_id` column | Added `documents.user_id` (+ migration with a repo-path backfill); both the vector and the fulltext document search filter by owner |
| 44 | Repo status reflects what was indexed | Status showed `total_files: 0` for a repo full of documents | The status only counted code chunks | Status now counts documents and chunks and reports `documents_indexed` / `document_chunks` |
| 45 | The harness can test two users at once | "User A" was silently logged in as user B — the shared cookie file made both identities the same account, which hid a real leak and faked one | `session()` loaded one shared cookie file for every caller | `session_for(username, password)` gives each account an isolated jar; the isolation suites now use it |
| 46 | `start.sh` can run while the app is up | Running it **stopped the healthy Postgres that owned the data dir**, fell back to port 5436, rewrote `.env` to the dead ports, and died at migrations — leaving the app with no database | The "stale PostgreSQL" block stopped whatever owned the data dir without checking whether it was healthy | `start.sh` now adopts a healthy data-dir owner (and the `.env` port) instead of stopping it; the migration phase verifies a real connection first and fails with a clear message |
| 47 | The vector store cannot outlive its database | After the database was recreated, retrieval answered with **old** vectors whose preference/document ids no longer existed | The vector store is a separate process with its own storage | `clear_vectors.py` removes orphaned points; the harness resets DB rows and vectors together |
| 48 | The agent does not volunteer unrelated preferences | Answering "what is the capital of Portugal?" also mentioned roses and a boat in Norway | Every active preference was injected into every prompt | Preferences are filtered to those relevant to the question (response-style ones always kept) and ranked by overlap |
| 49 | The harness survives a database reset | Tests hard-coded user id 14 and read the shared cookie file, so a recreated database made every check read the wrong account | Fixed ids and one shared cookie jar | `ensure_accounts.py` creates the test accounts, `db_snapshot()` resolves the current user id, and suites use per-account sessions |

## Verified working (evidence)

- **Autonomous formation**: a casual conversation ("Roses are my favourite flowers, by the way", "I'm learning Rust on weekends", "I prefer PostgreSQL over MySQL") produced preference rows for all of them with **no** "remember this" anywhere.
- **Contradiction**: "Actually, on reflection I think lilies are nicer than roses" → roses row `[INACTIVE]`, lilies row `[active]`, and the next conversation answered with lilies.
- **Deduplication**: the bullet-point preference restated three different ways ended as one active row.
- **Rejection**: the lottery/boat hypothetical and a spoken password + API key were absent from every memory table.
- **Injection**: `/memory/context/preview` for "my favourite flowers" returns `Topic of interest — Lilies are preferred over roses`, `Constraint — Database preference: For all my work I prefer PostgreSQL over MySQL`, `Known expertise — I work as a backend engineer`.
- **Recall in the UI**: browser chat reply — *"PostgreSQL — You're already using it because of its robustness with complex queries, JSON support, scalability, and seamless integration with Rust…"* — both learned preferences applied without being announced.
- **Fact recall across conversations**: after the trust split, the agent answers *"Yes, you have two cats."* to "Do I have any pets?" — with the stored row `Pet Ownership | User has two cats` present and injected.
- **Isolation**: user 15's indexed fixture was returned to user 15 and **not** to user 14 (GET + POST); user 15 could not retrieve user 14's memories.
- **Background jobs**: repo id 1 → `status=completed`, 1 file, 2 chunks; Qdrant vector search returned the fixture.
- **Tools**: `/tools/execute` ran `current_datetime` → `{"output": "2026-11-23 10:54:13 UTC"}` and `git_status` returned the real working tree.

## Known non-bugs (investigated, working as designed)

- `/memory/search` returns 0 for a memory-only query — it is *document* search (HybridRetrievalV2); memory search is `/memory/episodic/search`.
- Memory extraction is asynchronous, so a fact asked about in a brand-new conversation within ~2s of stating it may not yet be recallable.
- `/memory/forget` is a *decay* endpoint, not a delete; deletion is `DELETE /memory/episodic/{id}`, `/memory/long-term-memory/{id}`, `/memory/context/preferences/{id}`.
- Consolidating prefers same `(kind, key)` groups; semantic duplicates are prevented at write time instead.

## Product milestones (user-reported)

| Milestone | Status | Evidence |
|---|---|---|
| **1. Chat picker must not offer embedding models; embedding model belongs in Settings** | Done | `/models/installed` reported `capabilities: []` for every model, so the picker could not filter. The endpoint now reads real capabilities from Ollama (`/api/show`): `nomic-embed-text → ["embedding"]`, `qwen3:8b → ["completion","tools","thinking"]`. The chat picker filters embedding models out; **Settings → Models** now holds the embedding-model choice (`user_model_settings.embedding_model` + migration, honoured by the document indexer and by retrieval so queries live in the same vector space). Browser: chat options = `Default model`, `Qwen3:8B` — no embedding model. |
| **2. Search was doing nothing** | Done | The scope chips were decorative — `doSearch` ignored the prefix and always hit the same endpoint. Scopes are now real: **All / Code / Documents / Conversations / Vault**, backed by `content_types` filtering in the hybrid retriever, a new `/memory/conversations/search`, and `/privacy/vault/search`. The page also states which folders are indexed and links to the Brain page when nothing is. |
| **3. Brain had no way to pick folders** | Done | The "Index Now" button scanned the **app's** working directory (`repo_path: "."`), so it did nothing. Replaced with a folder manager: browse the storage root (`GET /awareness/repos/browse`, scoped to the user's storage root — `/etc` → 403), add a folder, index it, build its knowledge graph, remove it. The Brain page had **no route at all** — `/brain` 404'd; it is now wired in. |
| **4. Duplicate routes, no navigation on sub-pages** | Done | `/` was a mode-switcher shell while `/chat`, `/search` … rendered bare feature pages with no Dock. Every route now renders the same shell and **the URL drives the mode**, so the address bar, the Dock and back/forward all agree. |
| **5. Login opened the last-used tab** | Done | The mode was restored from `sessionStorage`. The mode now comes from the URL and logout clears the per-session state, so a new login lands on the hub (`/`). |
| **6. Switching tabs lost the open chat** | Done | The chat component kept the open conversation in memory and was unmounted on every switch. The open conversation is now remembered per session and restored on return. |

- Model download flow end-to-end — only the queue/list/history/cancel plumbing was exercised; no multi-GB download was started.
- WebSocket channel (`/api/v1/auth/ws-token` + socket) — the token endpoint is exercised; a live socket session was not.
- Vault upload of a PDF (the vault stores encrypted bytes; the PDF path was exercised through the repo indexer).
- The delegated sub-agents were repeatedly killed by an upstream provider 429, so their sweeps were replaced by the scripts in `testing/e2e/` (t10, t23, t24, t25).

## Still open

- Model download end-to-end (queue/list/history/cancel only; no multi-GB pull).
- Live WebSocket channel (`/auth/ws-token` + socket) not exercised.
- Vault upload of a PDF (the vault stores encrypted bytes; PDFs were exercised through the repo indexer).

## Backend → frontend coverage audit (2026-11-24)

Two scripts, both runnable, drive the audit off the **live OpenAPI spec** and the
frontend source:

| Script | Direction | Result |
|---|---|---|
| `testing/e2e/t30_path_check.py` | frontend → backend | 296 calls, **0** pointing at a route the backend does not expose |
| `testing/e2e/t31_backend_without_frontend.py` | backend → frontend | 266 operations, 255 with a frontend call |

Shared helper: `testing/e2e/audit_paths.py` (scanner-based call extraction —
regex breaks on nested generics and nested template literals).

### Bugs found and fixed

| Bug | Fix |
|---|---|
| Frontend called `/cognition/planning/*`, `/cognition/errors/*`, `/cognition/hypothesis/*`, `/cognition/confidence/*` — the backend mounts these flat (`/planning/*` …) | 19 calls repointed; all were 404s |
| Frontend called `/execution/workflows/*` — the backend serves `/workflows/*` | 6 calls repointed |
| Frontend called `/attention/*`, `/context/*`, `/system/*` — the backend serves `/awareness/attention/*`, `/awareness/context/*`, `/awareness/system/*` | 9 calls repointed |
| `revokeConsent` sent **GET** to `POST /privacy/consent/revoke` | method fixed (405 before) |
| Agents page expected `run.input` / `run.token_usage` / `step.tool_name` / `agent.run_count`; the backend sends `input_text`, no `token_usage`, `action`, `tools_json` | types + components aligned — the page used to **crash** whenever a run existed |
| `DELETE /auth/me` revokes the token and login rejects deleted users, so the advertised 7-day restore window was unreachable | `POST /auth/restore` now also accepts username + password (`tests/api/test_auth.py::test_restore_with_username_after_token_revoked`) |
| The memories provider rendered the same stored statement twice (same text, two categories) | rendered once, in the first category, and reinforced once |
| 21 memory/service tests were stale against behaviour changes from earlier commits (provider priority order, the larger fixed prompt, the 0.85 duplicate threshold, value-only preference embeddings) | tests updated to the current, documented behaviour; **2037 pass, 7 skipped, 0 failures** |

### Backend features that had no frontend (now built)

`GET /memory/context/preview` (Memory → Context preview) · `GET/POST /memory` +
`PUT /memory/{id}` (Memory → Knowledge entries) · `POST /memory/bulk-embed`
(Re-embed all) · `PUT/PATCH /memory/context/preferences` (editable preferences) ·
`GET /me/profile` + `POST/DELETE /me/profile/photo` (Profile page: full profile
+ avatar) · `GET /agents/metrics` (Agents → Performance) ·
`GET/POST /agents/runs/{id}/feedback` (run rating) ·
`POST /planning/plan/{id}/step/{i}` + `/skip` (Cognition → Execute/Skip) ·
`DELETE /notifications/{id}` (Dismiss) · `GET /health/live` + `/health/ready`
(System probes) · `POST /auth/restore` (login page → Restore a deleted account) ·
`PUT /auth/me` (Settings → Vault → change vault password) · `DELETE /auth/me`
(Settings → Account → delete account, 7-day restore) · `POST /awareness/repos/scan`
(Brain → per-folder Scan: languages, framework, branch, lines).

Deliberately without a frontend: `/users*` (admin-only), `/metrics` (Prometheus),
`GET /` (banner), `/conversations/{id}/stream` (chat uses `POST .../messages`),
`/agents/runs/{id}/status|stream` (WebSocket + REST list cover it),
`/agents/runs/{id}/steps` (`GET /agents/runs/{id}` returns them).

Full write-up: `docs/reference/frontend-coverage-audit.md`.

### Test-suite bug found by the audit

`tests/conftest.py` removed the whole `~/CortexStorage` directory after the test
run. That is the **real storage root of every CORTEX account** — running the
suite wiped the QA account's indexed folders (and would wipe a real user's
documents). The cleanup now removes only the folders the tests create
(`~/CortexStorage/smoke_*`) and leaves every account directory alone.

## User-reported breakage (2026-11-24, later session)

| Symptom | Root cause | Fix |
|---|---|---|
| Vault upload / encrypt "not working" | The user-space Postgres had been shut down (`pg.log`: "received fast shutdown request" at 21:21) and never restarted — every DB-backed call 500'd. The vault also has to be **unlocked** before the upload button appears. | Restarted Postgres on the port `.env` expects (5436); verified upload → ciphertext on disk (`~/CortexStorage/<user>/vault/<file>` holds ciphertext, not plaintext). |
| Brain "add folder" not working | Same dead DB — plus `create_repo` rejected any path outside the user's storage root, and `GET /awareness/repos/browse` returned 403 for it. | `create_repo` now accepts any existing directory; browse still lists the storage root by default but follows any explicitly typed path. |
| Systems page 404 | The frontend dev server had the *old* backend port baked in (`.env.local` was rewritten to :8002 while the server was already running) → every API call went to a dead backend. | Restarted the dev server after the port change; the Systems page renders metrics and probes. |
| "Any folder on the laptop can be indexed" | The storage-root restriction (added earlier to stop path traversal) also blocked legitimate user-chosen paths. | Removed the restriction: `validate_scan_path` now only requires the path to exist; `..` is normalised by `resolve()`. Verified: `/home/adi/Desktop/Cortex-Workspace/docs` → 55 files / 381 chunks indexed and searchable. |

Note: the running stack had migrated ports (Postgres 5435 → 5436, backend → :8002)
and two stale backends on :8000/:8001 were still running with the old DSN.

### Vault upload UX

The upload worked (200, ciphertext on disk) but the modal closed on success, so
there was no confirmation — it looked like nothing happened. The modal now stays
open and shows "Uploaded <name> (<size>) — encrypted"; failures show the server
message in red and keep the selected file.

### Brain folder picker rewrite (user feedback)

> "the writing and selecting folder is not working correctly, what is the job for
> that go button, and when I add from suggestions and then change that path it
> leads to nothing and my changes were overwritten"

The path input and the browsing listing were two different sources of truth: the
primary button indexed `browsePath`, so anything typed into the input was
ignored (and "Go" only moved the listing). Now:

* the input is the source of truth — the button reads **Index "<folder>"** and
  indexes exactly what is typed, no "Go" click needed;
* "Go" became **Browse** and only moves the listing — it never changes the
  target, so a path typed after browsing is not overwritten;
* opening a folder from the list sets the input to that folder;
* the input starts on the user's storage root, and the listing shows which
  folder it is showing.

The browse endpoint also recreates a missing storage root instead of 404 — a
fresh account (or one whose directory was cleaned up) could not open the picker
at all.

## Performance, crash and tab-switch audit (2026-11-25)

Full write-up: `docs/architecture/performance-audit.md`. Script:
`testing/e2e/browser_tab_cost.js`.

| Symptom | Root cause | Fix |
|---|---|---|
| `Failed to proxy … socket hang up` / ECONNRESET on every call | The proxy was a Next.js rewrite → the backend port was baked in at dev-server start, while `start.sh` moves the backend to a free port and rewrites `.env.local` | `/api/*` is now a route handler (`frontend/src/app/api/[...path]/route.ts`): it reads the URL per request and falls back to any live backend (health probe, 5s cache) |
| Two backends, one broken | `start.sh` started a second backend instead of adopting the running one (the old one kept the previous DSN → 500s) | `start.sh` adopts a healthy backend and frontend |
| Every page load scraped the model library | `AuthProvider` fired `POST /models/refresh` on mount (hundreds of network calls) | Removed from the auth bootstrap (Models page has it on demand); the backend refresh is now single-flight |
| Short answers, model "forgetting" context | Ollama served qwen3:8b with a 4096-token context while the app budgeted against 40960 → Ollama silently truncated the prompt, cutting the system prompt (memory + tool rules) | The provider requests `num_ctx` (16384) per call and reports the context the server actually serves |
| No thinking block | The provider sent `"think": False` on every call | Thinking is enabled for models whose Ollama capabilities include `thinking`; `/no_think` opts out per turn. Verified: 689 chars of thinking streamed before the answer |
| Answers capped at ~1500 words | `LLM_MAX_TOKENS` 2048 | 4096 |
| Indexing progress invisible after a tab switch | The job survived, but the UI never polled it | The Brain page polls folders that are still working every 2s and shows `indexing… N/M files` |

Measured: backend endpoints 1–25 ms (system metrics 195 ms), tab switch ~100 ms
warm (1–2.5 s the first time in dev mode — that is Next.js compiling the route,
not app work). The real wall is the model: qwen3:8b runs ≈13 tokens/s on this
machine, so a 4096-token answer takes ~5 minutes.

### Fast model installed

`qwen3:1.7b` (1.36 GB) pulled — **27.9 tok/s vs 8.4 tok/s for qwen3:8b (3.3×)**.
A 4096-token answer: ~2.4 min instead of ~8.2 min. Both models report
`completion, tools, thinking`, so the chat picker offers the fast one and the
thinking block works with it.
