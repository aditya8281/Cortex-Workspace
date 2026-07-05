Last updated: 2026-07-04

# CLAUDE.md — CORTEX Control Plane

This file is the **execution contract** for Claude Code. It defines what CORTEX is, what to do on entry, and what rules govern all work.

## What CORTEX Is

CORTEX is a local-first machine intelligence layer — a persistent AI brain on your machine. FastAPI backend + Next.js frontend. Encrypted vaults, knowledge graphs, vector search, LLM integration, autonomous agents. Not a chatbot. Not a repo assistant. An entire local AI brain ecosystem.

## Entry Protocol — MANDATORY

When entering this repository, Claude MUST do these in order:

### 1. Determine Active Development State

```bash
# Check what's currently being worked on
git log --oneline -5
git status

# Check backend API routes (what features exist)
ls backend/app/api/v1/

# Check frontend state
ls frontend/src/ 2>/dev/null || echo "Frontend not yet scaffolded"
```

### 2. Verify Governance Infrastructure

```bash
# Available slash commands
ls .claude/commands/project/

# Available skills
ls .claude/skills/
```

### 3. Check for Existing Work

```bash
# What's the current branch?
git branch --show-current

# What changed recently?
git log --oneline -10

# Any uncommitted work?
git status
```

## Authority Hierarchy

When documents conflict, this order governs:

| Priority | Document | Purpose |
|----------|----------|---------|
| 1 | **CLAUDE.md** (this file) | Execution contract — what Claude does |
| 2 | **.agents/plans/GUIDE.md** | Constitution — architecture principles, what to build |
| 3 | **AGENTS.md** | Agent behavior rules — security, API patterns |
| 4 | **.agents/plans/IMPLEMENTATION_STEPS.md** | Implementation guide — execution order |
| 5 | **.agents/plans/versions/vX/Phase-N.md** | Active phase plan — current work |
| 6 | **docs/** | Reference — detailed docs for specific domains |

**Rule:** If a topic appears in multiple files, the higher-priority document wins. Lower documents reference, not duplicate.

## What CORTEX Is Building

CORTEX is built across 14 executable versions (v1.01–v1.14), preceded by a baseline snapshot (v1.0). After v1.14, major milestone versions (v2–v6) extend into advanced capabilities.

### Executable Versions

| Version | Name | What It Delivers | Status |
|---------|------|------------------|--------|
| **v1.0** | Snapshot | Current state baseline | ✅ |
| **v1.01** | Foundation | Repository restructure, project skeleton, CI/CD | ✅ |
| **v1.02** | The Brain | Streaming agent loop, tool policy, context compaction, MCP | ✅ |
| **v1.03** | The Memory | Embeddings pipeline, vector store, RAG retrieval, knowledge graph | ✅ |
| **v1.04** | The Awareness | File indexing, code intelligence, change tracking | ✅ |
| **v1.05** | The Vault | Fernet encryption, secure password cache, vault CLI | ✅ |
| **v1.06** | The Developer | Skills, hooks, commands, developer ecosystem | ✅ |
| **v1.07** | The Interaction | SSE streaming UI, chat interface, agent dashboard | ✅ |
| **v1.08** | Awareness Expansion | Desktop, terminal, browser, clipboard, workspace, notifications, calendar, email, and system resource awareness | Next |
| **v1.09** | The Knowledge | Knowledge management (directory ingestion, sync, search, graph) + Learning (preferences, workflows, habits, feedback, personalization, patterns, anomaly detection) + Cross-conversation memory (archive, semantic search, date purge) + Memory upgrades (SM-2 forgetting, consolidation, compression, dynamic budget, semantic scoring, prospective memory) | In planning — 18 phases, 108 tasks |
| **v1.10** | Planning & Orchestration | Task decomposition, scheduling, parallel execution, goal management, workflow orchestration | — |
| **v1.11** | Interaction & Communication | Voice, command palette, proactive assistance, multi-modal, ambient intelligence | — |
| **v1.12** | The Developer | Multi-language AST engine (17 languages), LSP integration (diagnostics, completion, hover, goto-def, find-refs), code-aware agent tools (rename, extract, find-refs, format, lint, edit), agent-in-the-loop coding protocol (write→review→test→rewrite cycles), subagent delegation system (decompose, dispatch, parallel fan-out, result synthesis), code understanding & review, doc/test generation, refactoring with blast radius, debug analysis, security/performance/dependency analysis, git intelligence, CI/CD integration | In planning — 11 phases, 23 capabilities |
| **v1.13** | The Optimizer | Performance tuning, caching strategy, monitoring | — |
| **v1.14** | The Polished | UI polish, accessibility, documentation completeness | — |

### Milestone Versions (Reference)

| Version | Name | Focus |
|---------|------|-------|
| **v2** | The Architecture | Provider/MCP abstraction, plugin system, memory architecture |
| **v3** | The Desktop | Tauri shell, TUI, performance optimization |
| **v4** | The Automaton | Scheduler, MCP server, research, sessions |
| **v5** | The Workspace | Email, calendar, tasks, notes, documents, contacts |
| **v6** | The Ecosystem | Marketplace, graph intelligence, cross-encoder, polish |

**Current state:** v1.01–v1.07 complete. v1.09 (The Knowledge) in planning — 18 phases, 108 tasks, 28 capabilities. v1.12 (The Developer) in planning — 11 phases, 23 capabilities. Backend production-ready. Frontend fully built — 28 pages (19 real + 9 Coming Soon), 84 components. Next: v1.08 (Awareness Expansion).

## Execution Contract

### Before ANY Work

1. **Skill discovery** — check `.claude/skills/` for applicable skills. **Skill-first ALWAYS**
2. **Branch** — create `feat/<topic>` from `main`

### During Work

1. **TDD when applicable** — write test, verify fail, implement, verify pass
2. **Skill-first** — check for applicable skills before every significant action
3. **Frontend = design excellence** — invoke brainstorming + writing-plans + UI review for any frontend work
4. **Use MCP servers** — context7 for docs, sequential-thinking for reasoning, playwright for visual testing
5. **Create skills for repeated patterns** — invoke `superpowers:writing-skills` when workflow repeats 2+ times
6. **Commit frequently** — after each logical unit
7. **Run hooks on change** — `make hooks-onchange`
8. **Follow architecture** — file placement rules, ownership checks, API conventions

### After Work

1. **Run tests** — `make test` + `cd frontend && npm test` (if frontend exists)
2. **Run lint** — `make lint` + `make format`
3. **Reflection** — use `/project:reflect` before marking complete
4. **Merge** — after all checks pass

### Completion Criteria (for any component)

- [ ] Tests passing
- [ ] Lint clean
- [ ] Build succeeds
- [ ] Documentation updated (if applicable)
- [ ] ADR created (if architectural decision)

## Architecture Constraints

These rules are immutable.

### Backend (`backend/app/`)

**Framework:** FastAPI + sync SQLAlchemy 2.0 + Alembic

- **Auth:** JWT access (30min) + refresh (7-day) in httpOnly cookies. CSRF double-submit.
- **DB:** `get_db()` generator. `DynamicSessionLocal` factory. Migrations at startup.
- **Services:** Constructor injection. Global singletons: `llm_manager`, `redis_cache`, `download_manager`.
- **Embeddings:** ONNX → Ollama → mock. 768-dim in Qdrant.
- **RAG:** HybridRetrievalV2 — vector + fulltext + graph via RRF + MMR.
- **Vault:** Fernet-encrypted per-user. SecurePasswordCache.
- **Middleware:** CORS → RequestLogging → GZip → RequestSizeLimit → RateLimit → CSRF → HTTPS redirect.
- **Ownership:** `resource.user_id == current_user.id` on ALL user-scoped endpoints.
- **Routes:** Specific before parameterized. `response_model=` on all decorators.

### Frontend (`frontend/`)

**Framework:** Next.js 15 App Router + React 19 + TypeScript + Tailwind CSS

- **Build:** Run via `/project:design` — builds from scratch in 13 phases.
- **Auth:** `AuthProvider` bootstraps via `GET /me`. Auto token refresh on 401.
- **Proxy:** Client → Next.js API route → FastAPI. Same-origin, no CORS.
- **State:** React Context for auth. Component-local everywhere else.
- **Design:** DESIGN.md tokens. Dark-only. Geist font. Tonal elevation.
- **SSE:** `ReadableStream` line-by-line for chat/agent streaming.
- **Responsive:** Desktop 240px sidebar, tablet overlay, mobile bottom tabs.

### File Placement

| Type | Location |
|------|----------|
| Models | `backend/app/models/` |
| Schemas | `backend/app/schemas/` |
| Routers | `backend/app/api/v1/` |
| Services | `backend/app/services/` |
| Core | `backend/app/core/` (config, security, middleware, DB, Redis) |
| Agents | `backend/app/agents/` (agent system, run manager) |
| Tasks | `backend/app/tasks/` |
| Frontend Features | `frontend/src/features/<module>/` |
| Frontend Shared | `frontend/src/shared/` |
| Tests | `tests/` (project root) |
| Migrations | `migrations/versions/` |
| Docs | `docs/` |
| ADRs | `docs/decisions/` |
| Skills | `.claude/skills/` |
| Hooks | `.claude/hooks/` |

### Forbidden Paths

`.trae/`, `.codex/`, `.cortex_bootstrap/`, `skills-lock.json` — must never exist.

## Commands

```bash
make install        # Install all deps
make dev            # Backend hot reload (:8000)
make dev-frontend   # Frontend dev server (:3000)
make dev-full       # Both
make test           # Backend pytest
make lint           # ruff + mypy
make format         # ruff format
make check          # lint + test
make migrate        # Apply Alembic migrations
make migration m=X  # Create migration
make hooks          # Run all hooks
make hooks-push     # Pre-push hooks
make hooks-merge    # Pre-merge hooks (all)
make design         # Rebuild frontend from scratch
./start.sh          # Self-contained launcher
```

## Mandatory Workflow

```
Branch → Skill Discovery → Brainstorm → Plan → Implement → Test → Validate → Review → Reflect → Merge
```

Every significant task follows this.

### Quick Start — Frontend Build

```
/project:design          → Rebuild entire frontend from scratch (13 phases)
/project:design resume   → Continue from last built phase
/project:design validate → Just verify build passes
/project:design polish   → Final quality pass
```

### Skill-First Architecture

```text
Commands (orchestrate)
    ↓
Workflows (coordinate)
    ↓
Skills (contain reusable intelligence)
    ↓
Hooks (enforce quality automatically)
```

- **Commands** are thin orchestrators. They invoke skills and compose workflows.
- **Skills** (in `.claude/skills/`) contain reusable intelligence.
- **Discovery is automatic.** Every command starts with `cortex-repo-discovery`.

### CORTEX Skills Reference

| Skill | When to Use |
|-------|-------------|
| `cortex-repo-discovery` | First step of every command — find repo root, set CWD |
| `cortex-repository-intelligence` | Before planning or analysis — discover git state, phase, repo structure |
| `cortex-repo-health-scan` | Weekly health check, before release, quality concerns |
| `cortex-ecosystem-integration` | After significant changes — verify ecosystem coherence |
| `cortex-architecture-drift` | Before big changes — check architecture alignment |
| `cortex-adversarial-challenge` | Before major decisions — poke holes in approach |
| `cortex-system-validation` | Before merge — run full test/lint/build verification |
| `cortex-engineering-review` | Before push — code quality, patterns, correctness |
| `cortex-progress-tracker` | After completing work — update progress.md |
| `cortex-post-reflection` | Before completion — systematic reflection framework |
| `cortex-documentation-consistency` | After structural changes — verify doc accuracy |

### Mandatory Reviews

| Review | When | Command |
|--------|------|---------|
| Full audit (code, security, forensics) | Before push / after major work | `/project:audit` |
| Verification (pass/fail) | Before merge | `/project:verify` |
| Reflection | Before completion | `/project:reflect` |
| Architecture | Before big changes | `/project:architecture` |
| Health | Weekly | `/project:health` |
| Release | Before release | `/project:release` |
| Frontend design | Before merge | `/impeccable polish` |

### Clarification Rules

**MUST ask human:** Irreversible decisions, multiple valid paths, scope ambiguity, >2 subsystems affected, new technology proposed.

**MAY proceed:** Well-defined tasks, established patterns, mechanical changes, test/doc updates.

**COMMIT RULE:** Always make git msg one line in standard manner. Never add any co-authored-by text.

## Strategic Commands

### Core Workflow

| Command | When | Purpose |
|---------|------|---------|
| `/project:start` | Session start | Launcher — health checks, auto-resolve, drop into dev |
| `/project:cortex` | During implementation | Core execution workflow for concrete tasks |
| `/project:update` | Before significant changes | Transforms ideas into approved plans |
| `/project:design` | Frontend work | Rebuilds frontend from scratch in phases |

### Verification & Quality

| Command | When | Purpose |
|---------|------|---------|
| `/project:audit` | During/after audits | Full forensics — code, WS, routes, config, type safety |
| `/project:verify` | Before merge | Automated pass/fail (tests, lint, build) |
| `/project:release` | Before release | Release readiness gate |
| `/project:health` | Weekly | Ecosystem health — skills, docs, governance |

### Analysis & Planning

| Command | When | Purpose |
|---------|------|---------|
| `/project:architecture` | Before big changes | Architecture alignment check |
| `/project:feature-gap` | During planning | Roadmap vs codebase gap analysis |
| `/project:ideas` | Weekly | Innovation and opportunity discovery |

### Ecosystem Evolution

| Command | When | Purpose |
|---------|------|---------|
| `/project:improve` | Weekly/after work | Analyzes feedback log, proposes ecosystem improvements |
| `/project:reflect` | Before completion | Reflection framework |
| `/project:prompt` | Before complex work | Ecosystem-aware prompt generation |

## Feedback Loop (Self-Improvement)

Every command reads `.claude/ecosystem/feedback.json` on entry (last 10 entries for that command) and appends its outcome on exit. This creates an evolving ecosystem — commands adapt based on accumulated experience.

**How it works:**
1. Command reads recent learnings → adapts behavior if patterns exist
2. Command executes → observes outcomes
3. Command appends entry (outcome, learnings, suggestions) → log grows
4. `/project:improve` analyzes ALL entries → proposes command/skill improvements quarterly

**Feedback log:** `.claude/ecosystem/feedback.json`

## Common Gotchas

- `start.sh` uses port 5435 (user-space PG). `docker-compose.yml` uses 5432. Different.
- `conftest.py` compiles `JSONB → JSON` for SQLite. Real DB uses JSONB.
- `migrations/env.py` imports all models for Alembic autogenerate.
- Route order: specific routes before parameterized (e.g., `/models/installed` before `/models/{id}`).
- `cortexCode` Rust crate: `cargo build --release` in `crates/code-intel/` before Python use.
- **Dynamic ports**: `start.sh` assigns ports dynamically (e.g., `:7000` if `:8000` busy). CORS auto-accepts any `localhost:PORT` in dev mode. `.env.local` must stay in sync with actual backend port — `start.sh` handles this.
- **CORS for dev**: ANY `localhost:PORT` origin is accepted when `ENV=development`. No need to add specific ports.
- **WS protocol**: CORS middleware must echo `sec-websocket-protocol` back for browser WS connections. The `CORSMiddlewareWithWS` class handles this.
- **`.env.local` determines proxy destination**: Next.js reads `CORTEX_BACKEND_URL` from `.env.local` to rewrite `/api/*` to the backend. If `.env.local` points to wrong port, all API calls return 404.

## Docs Protocol (Ecosystem Rule)

**Every major change MUST update corresponding docs.** This is enforced by:

1. **Post-commit hook** (`.git/hooks/post-commit`): After each commit, checks if code changed without corresponding doc updates. Emits warnings if mismatches found.
2. **On-change hook** (`docs-consistency`): Runs during development to verify docs stay accurate.
3. **Pre-push hook**: Full docs consistency check before push.

### Code-to-Doc Mapping

| When You Change | Update These |
|-----------------|-------------|
| Backend config/config.py | `docs/reference/api.md`, `CLAUDE.md` |
| Models or migrations | `docs/reference/database.md` |
| API routes | `docs/reference/api.md` |
| Backend services/agents | `docs/architecture/overview.md` |
| Frontend pages/layout | `docs/architecture/overview.md`, `PRODUCT.md`, `STATUS.md` |
| Skills/commands/hooks | `CLAUDE.md` |

Run `make hooks` to check everything before pushing.

## Testing

Tests at project root in `tests/`. SQLite in-memory, mocked external services. No real Postgres/Redis/Qdrant needed.

Frontend: Vitest + jsdom + React Testing Library.

> **Note:** Frontend pages make API calls through Next.js proxy (`/api/*` → backend). Direct `fetch("http://localhost:PORT/...")` bypasses proxy — always use relative URLs. See `start.sh` for dynamic port assignment logic.

## Codebase Metrics

| Metric | Value |
|--------|-------|
| Backend Python files | 425 |
| Backend LoC | 46,733 |
| Frontend TSX/TS files | 149 |
| Frontend LoC | 17,348 |
| Test files | 194 |
| Test LoC | 21,784 |
| Backend tests | 2,077 collected |
| API endpoint files | 59 (10 domains) |
| Frontend pages | 19 real + 9 Coming Soon |
| Frontend components | 72 feature + 12 shared UI |
| Database migrations | 17 active |
| Documentation files | 32 |
| Git commits | 791 |
| OpenAPI routes | 260+ registered

## Environment

Required: `SECRET_KEY`, `DATABASE_URL` (port 5435), `APP_NAME`, `API_V1_PREFIX`. Optional: `REDIS_URL`, `CORTEX_ROOT`, `MEMORY_PATH`, `VAULT_PATH`.

## Reference Documents

| Topic | Location |
|-------|----------|
| Architecture | `docs/architecture/overview.md` |
| Design System | `DESIGN.md` |
| Product Definition | `PRODUCT.md` |
| API Reference | `docs/reference/api.md` |
| Database Schema | `docs/reference/database.md` |
| Governance | `docs/guides/governance.md` |
| ADRs | `docs/decisions/` |
| Memory Domain | `docs/domains/memory.md` |
