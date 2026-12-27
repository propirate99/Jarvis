# JARVIS Architecture

JARVIS is a purpose-built, local-first personal assistant composed of a Next.js frontend, a FastAPI backend, SQLite persistence, and a local AI runtime. It is specially configured and trained by PUNITH J for budgeting, assignments, events, recovery, and productivity.

## System Overview

```text
Browser
  |
  | HTTP / SSE / WebSocket
  v
Next.js 16 frontend
  |
  | Next.js rewrite or direct API URL
  v
FastAPI backend
  |                         |
  |                         +--> SQLite (backend/data/jarvis.db)
  |
  v
Local AI runtime
```

GitHub Pages may serve the static frontend, but it does not run the FastAPI or local AI services. A remote or LAN backend must be configured separately.

## Workspaces

Each sidebar workspace has its own:

- Frontend chat messages and draft state
- Backend chat thread
- SQLite conversation history
- System prompt
- Domain records, where applicable

| Workspace ID | API ID | Primary data |
| --- | --- | --- |
| `overview` | `overview` | Cross-domain summary metrics |
| `assistant` | `assistant` | General private conversation |
| `budget` | `budget` | Budget transactions |
| `assignments` | `academics` | Coursework assignments |
| `events` | `events` | Planned events |
| `recovery` | `recovery` | Habit and recovery logs |
| `behaviour` | `behaviour` | Activity and productivity logs |

The frontend module list is defined in `frontend/app/lib/modules.ts`. The backend prompt and module allow-list are defined in `backend/app/jarvis_core.py`.

## Frontend

The frontend keeps workspace state in mounted page instances. Switching tabs only changes the active workspace; it does not discard state in other workspaces or share drafts, loading indicators, errors, or messages.

The API adapter in `frontend/app/lib/jarvis-chat.ts` supports:

- SSE streaming
- POST fallback if streaming fails
- Health checks
- Per-workspace message history
- Per-workspace reset operations
- Direct API URLs, URL query overrides, and browser-local saved overrides

`frontend/next.config.ts` provides same-origin rewrites for local development and proxying to `NEXT_PUBLIC_JARVIS_API_URL`.

## Backend

FastAPI is implemented in `backend/app/main.py`. Startup initializes SQLite tables in `backend/data/jarvis.db`.

Main route groups include:

- `GET /health`
- `POST /chat/{module_id}`
- `GET /chat/{module_id}/stream`
- `GET /chat/{module_id}/messages`
- `POST /chat/{module_id}/reset`
- `GET /api/modules/{module_id}/threads/{thread_id}/messages`
- `POST /api/modules/{module_id}/threads/{thread_id}/chat`
- `GET /api/modules/{module_id}/threads/{thread_id}/stream`
- `DELETE /api/modules/{module_id}/threads/{thread_id}`
- `GET /modules/{module_id}/records`
- Budget, assignment, event, activity, recovery, overview, and profile routes

The API validates workspace IDs before reading or writing chat or domain data.

## Persistence

SQLite stores chat threads and module-scoped domain records:

- `chat_threads`
- `chat_messages`
- `budget_transactions`
- `assignments`
- `events`
- `recovery_logs`
- `activity_logs`
- `preferences`

Chat memory is keyed by module ID. A reset deletes only the selected workspace's messages.

## AI Execution

Each chat request passes the following to the isolated local AI prompt:

1. The workspace system prompt
2. Records from the active workspace
3. Recent turns from the active workspace
4. The current user message

The backend never includes conversation turns or domain records from another workspace. It also applies prechecks for identity questions, out-of-scope requests, and crisis language.

The backend sends chat requests to its configured local AI runtime.

## Safety Boundaries

- Assignment assistance does not solve or generate homework, essays, or code.
- Recovery support is not medical or clinical care.
- Detected self-harm language receives an immediate safety response.
- Domain answers are based on saved records or explicitly supplied user data rather than fabricated values.
