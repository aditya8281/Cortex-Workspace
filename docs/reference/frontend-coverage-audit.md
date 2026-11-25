# Backend → Frontend Coverage Audit

**Date:** 2026-11-24
**Scope:** every backend operation in the live OpenAPI spec vs. every API call in `frontend/src`.

## How the audit works

Two scripts, both runnable, both live:

| Script | Direction | Answers |
|--------|-----------|---------|
| `testing/e2e/t30_path_check.py` | frontend → backend | "Does every frontend call hit a real backend route?" |
| `testing/e2e/t31_backend_without_frontend.py` | backend → frontend | "Does every backend operation have a frontend call?" |

Both share `testing/e2e/audit_paths.py`, which extracts `apiFetch()` / `fetch()`
calls with a scanner (regex breaks on nested generics in the type argument and
on template literals containing nested template literals) and matches the
normalised path against the OpenAPI spec **including the HTTP method**.

```bash
uv run python3 testing/e2e/t30_path_check.py
uv run python3 testing/e2e/t31_backend_without_frontend.py
```

Current state: **296 frontend calls, 0 pointing at a route the backend does not
expose. 266 backend operations, 255 with a frontend call.**

Known audit limitation: a route fetched through a plain `<img src>` (the profile
avatar) is invisible to call extraction, so `GET /me/profile/photo` and
`GET /me/profile/photo/{user_id}` show as uncovered even though the Profile page
uses them.

## What the audit found

### 1. Wrong URL prefixes — every one of these was a 404

The frontend was written against path prefixes the backend never mounted. The
UI looked wired up but nothing behind it worked.

| Frontend called | Backend actually serves | Ops broken |
|----------------|------------------------|-----------|
| `/cognition/planning/*` | `/planning/*` | 6 |
| `/cognition/errors/*` | `/errors/*` | 5 |
| `/cognition/hypothesis/*` | `/hypothesis/*` | 6 |
| `/cognition/confidence/*` | `/confidence/*` | 3 |
| `/execution/workflows/*` | `/workflows/*` | 6 |
| `/attention/*`, `/context/*`, `/system/*` | `/awareness/attention/*`, `/awareness/context/*`, `/awareness/system/*` | 9 |

The backend is the contract (it has the tests), so the frontend was corrected.
`docs/reference/api.md` was wrong about the execution domain and has been fixed.

### 2. Wrong HTTP method

`revokeConsent` sent a **GET** to `POST /api/v1/privacy/consent/revoke` →
405 Method Not Allowed. Consent could never be revoked from the UI.

### 3. Field-level contract mismatch (not visible to a path audit)

The Agents page expected `run.input`, `run.token_usage`, `step.tool_name`,
`step.reasoning`, `agent.run_count`, `agent.tools`. The backend sends
`input_text`, has no `token_usage`, and calls them `action`, `thought`,
`observation`, `tools_json`. Opening the Agents page with a run in history
**crashed the whole page** (`Cannot read properties of undefined (reading
'toLocaleString')`). Fixed in `frontend/src/features/agents/api.ts` and its
components.

### 4. Backend features with no frontend at all

Built in this pass:

| Backend | Frontend surface |
|---------|------------------|
| `GET /memory/context/preview` | Memory → **Context preview** (blocks, token budget, dropped blocks, assembled prompt) |
| `GET/POST /memory`, `PUT /memory/{id}` | Memory → **Knowledge entries** (create, edit, delete) |
| `POST /memory/bulk-embed` | Memory → **Re-embed all** (after changing the embedding model) |
| `PUT /memory/context/preferences`, `PATCH /memory/context/preferences/{id}` | Memory → learned preferences are editable |
| `GET /me/profile` | **Profile page** — full profile (name, bio, languages, frameworks, contribution style) |
| `POST/DELETE /me/profile/photo` | **Profile page** — avatar upload/replace/remove |
| `GET /agents/metrics` | Agents → **Performance** panel |
| `GET/POST /agents/runs/{id}/feedback` | Agents → run detail rating + comment |
| `POST /planning/plan/{id}/step/{i}`, `/skip` | Cognition → plan step **Execute** / **Skip**, plus plan cancel |
| `DELETE /notifications/{id}` | Notifications → **Dismiss** |
| `GET /health/live`, `GET /health/ready` | System → **Liveness** / **Readiness** probes |
| `POST /auth/restore` | Login page → **Restore a deleted account** |
| `PUT /auth/me` | Settings → Vault tab → **Change vault password** (account password confirms) |
| `DELETE /auth/me` | Settings → Account tab → **Delete account** (password + type DELETE; 7-day restore) |
| `POST /awareness/repos/scan` | Brain → per-folder **Scan** (languages, framework, branch, lines) |

### 5. A backend feature that could not work as specified

`DELETE /api/v1/auth/me` soft-deletes the account, revokes the token and
promises a **7-day grace period** in which the account can be restored. But:

* `POST /api/v1/auth/restore` required a valid access token, and
* login rejects soft-deleted users (`User.deleted_at.is_(None)`).

Deleting an account therefore locked the user out permanently — the grace
period was unreachable. `POST /api/v1/auth/restore` now also accepts
`username` + `password`, so a deleted account can be recovered without a
session. Covered by `tests/api/test_auth.py::test_restore_with_username_after_token_revoked`.

## Deliberate gaps (no frontend, on purpose)

| Backend | Why |
|---------|-----|
| `GET /api/v1/users*` (6 ops) | Admin-only (`require_admin`). The product has no admin role in the UI yet; a public-admin console would leak other users' profile data. Build one when multi-user administration is a real requirement. |
| `GET /api/v1/metrics` | Prometheus text format for scraping, not a UI surface. |
| `GET /` | Service banner. |
| `GET /api/v1/conversations/{id}/stream` | The chat uses `POST /conversations/{id}/messages`, which streams over SSE. |
| `GET /api/v1/agents/runs/{id}/status`, `POST /api/v1/agents/runs/{id}/stream` | The Agents page subscribes to the `ws://agents` WebSocket and falls back to the REST run list. |
| `GET /api/v1/agents/runs/{id}/steps` | `GET /agents/runs/{id}` already returns `{run, steps}`. |
| `GET /api/v1/me/profile/photo`, `GET /api/v1/me/profile/photo/{user_id}` | Served through an `<img src>` on the Profile page — the audit only sees `apiFetch`/`fetch` calls. |
