# JARVIS Architecture

JARVIS is a local-first personal assistant composed of a responsive, installable **Next.js 16** web/PWA frontend, a **FastAPI** backend, **SQLite** persistence, and a local **Ollama** AI runtime. It is configured by PUNITH J for budgeting, assignments, events, recovery, and productivity.

## System Overview

```text
Browser / Mobile PWA (Next.js 16, React 19, TypeScript)
  |
  | HTTP / POST-SSE / WebSocket
  v
Same-origin Next.js rewrites (local/LAN)  OR  HTTPS Tunnel / API URL (GitHub Pages)
  |
  v
FastAPI Backend (backend/app/main.py)
  |                                   |
  |                                   +--> SQLite (data/jarvis.db)
  v
Local Ollama Runtime (http://127.0.0.1:11434/api/chat, model: llama3.2:1b)
```

> **Note:** GitHub Pages hosts static frontend assets only (`output: "export"`). It does not run FastAPI or Ollama; remote access requires a separate HTTPS endpoint (e.g. `start-tunnel.sh` via Cloudflare Quick Tunnel).

## Repository Layout

```text
JARVIS/
├── .env.example                 # Template for frontend & backend env vars
├── .github/workflows/deploy.yml # GitHub Pages static build & deploy workflow
├── backend/
│   ├── pyproject.toml           # Python 3.13+ dependencies (uv)
│   ├── uv.lock                  # Locked Python dependency versions
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py              # FastAPI app, middleware, SQLite, routes, SSE/WS
│   │   └── jarvis_core.py       # Module prompts, regex guards, output scrubber
│   └── tests/
│       └── test_isolation.py    # Integration & isolation tests
├── data/                        # Gitignored local runtime data
│   ├── jarvis.db                # Active SQLite database (at repo root, NOT backend/data/)
│   ├── backups/                 # Pre-migration SQLite backups
│   └── memory/                  # Reserved local directory
├── docs/
│   ├── ARCHITECTURE.md          # This document
│   └── agent-reports/           # Phase-by-phase audit & verification reports
├── frontend/
│   ├── next.config.ts           # Static export toggle, basePath, API rewrites
│   ├── package.json             # Next.js 16.4.6, React 19.3.0, Tailwind 4.3.3
│   ├── app/
│   │   ├── layout.tsx           # Fonts (Manrope, Instrument Serif), viewport, metadata
│   │   ├── manifest.ts          # PWA web app manifest (force-static)
│   │   ├── globals.css          # Liquid Glass design tokens & responsive breakpoints
│   │   ├── page.tsx             # Shell, sidebar/dock, topbar, mounted module views
│   │   ├── components/
│   │   │   ├── Icon.tsx         # SVG icon set
│   │   │   ├── InstallAppButton.tsx # PWA install prompt & iOS fallback modal
│   │   │   └── ModuleChat.tsx   # Thread view, auto-scroll, floating glass composer
│   │   └── lib/
│   │       ├── glass.tsx        # Pointer specular tracking & Chromium refraction lens
│   │       ├── jarvis-chat.ts   # API adapter, SSE parser, auth header, useModuleChat
│   │       └── modules.ts       # Single source of truth for the 7 workspaces
│   └── public/                  # Icons, app-logo.png, service-worker.js
├── start-mobile.sh              # Builds prod frontend on 0.0.0.0:3000; FastAPI on loopback
└── start-tunnel.sh              # Exposes loopback backend over Cloudflare HTTPS Quick Tunnel
```

## Entry Points

- **Backend**: `uvicorn app.main:app --host 127.0.0.1 --port 8000` (from `backend/`).
- **Frontend (dev)**: `npm run dev` (from `frontend/`, proxies API traffic via `next.config.ts` rewrites).
- **Frontend (LAN/mobile PWA)**: `./start-mobile.sh` (runs `next build && next start -H 0.0.0.0 -p 3000`, FastAPI on `127.0.0.1:8000`).
- **Static export (GitHub Pages)**: `GITHUB_PAGES=true npm run build` (outputs to `frontend/out` with `basePath: "/Jarvis"`).
- **Mobile app**: Responsive PWA (no separate native Android/iOS/Flutter/React Native codebase). Mobile layout activates at `@media (max-width: 900px)` (collapsed rail) and `@media (max-width: 640px)` (floating bottom tab dock, safe-area insets).

## Workspaces (Isolated Modules)

| Workspace ID | Backend `apiId` | Primary SQLite Table(s) |
| --- | --- | --- |
| `overview` | `overview` | Cross-domain aggregate queries |
| `assistant` | `assistant` | `chat_messages` (`module_id='assistant'`), optional profile name |
| `budget` | `budget` | `budget_transactions` (exact integer paise) |
| `academics` (UI) / `assignments` (DB) | `academics` -> `assignments` | `assignments` |
| `events` | `events` | `events` |
| `recovery` | `recovery` | `recovery_logs` |
| `behaviour` | `behaviour` | `activity_logs` |

## API Routes (Baseline — Pre-Audit)

| Method & Path | Purpose | Auth (Baseline) |
| --- | --- | --- |
| `GET /` | Service banner | `JARVIS_API_TOKEN` bearer |
| `GET /health` | Health & DB connectivity check | Public |
| `POST /chat` | Legacy keyword-routed chat | `JARVIS_API_TOKEN` bearer |
| `POST /chat/{module_id}` | Isolated module chat (non-streaming) | `JARVIS_API_TOKEN` bearer |
| `POST /chat/{module_id}/stream` | Isolated module chat (POST SSE) | `JARVIS_API_TOKEN` bearer |
| `GET /chat/{module_id}/messages` | Fetch module chat history | `JARVIS_API_TOKEN` bearer |
| `POST /chat/{module_id}/reset` | Clear module chat history | `JARVIS_API_TOKEN` bearer |
| `POST /reset` | Clear all chat histories | `JARVIS_API_TOKEN` bearer |
| `GET /api/modules/{module_id}/threads/{thread_id}/messages` | RESTful thread history | `JARVIS_API_TOKEN` bearer |
| `POST /api/modules/{module_id}/threads/{thread_id}/chat` | RESTful thread chat | `JARVIS_API_TOKEN` bearer |
| `POST /api/modules/{module_id}/threads/{thread_id}/stream` | RESTful thread SSE chat | `JARVIS_API_TOKEN` bearer |
| `DELETE /api/modules/{module_id}/threads/{thread_id}` | RESTful thread reset | `JARVIS_API_TOKEN` bearer |
| `WS /ws`, `WS /ws/{module_id}` | WebSocket chat streaming | `JARVIS_API_TOKEN` bearer header |
| `GET /modules/{module_id}/records` | Module-scoped records bundle | `JARVIS_API_TOKEN` bearer |
| `GET /overview/summary` | Cross-domain snapshot | `JARVIS_API_TOKEN` bearer |
| `GET /budget/summary`, `GET/POST /budget/transactions`, `DELETE /budget/transactions/{id}` | Budget CRUD & monthly audit | `JARVIS_API_TOKEN` bearer |
| `GET/POST /events`, `DELETE /events/{id}` | Events CRUD | `JARVIS_API_TOKEN` bearer |
| `GET/POST /assignments`, `PATCH/DELETE /assignments/{id}` | Assignments CRUD | `JARVIS_API_TOKEN` bearer |
| `GET /productivity/summary`, `GET/POST /activity-logs`, `DELETE /activity-logs/{id}` | Activity & productivity CRUD | `JARVIS_API_TOKEN` bearer |
| `GET/POST /recovery/logs`, `DELETE /recovery/logs/{id}` | Recovery check-ins CRUD | `JARVIS_API_TOKEN` bearer |
| `GET /profile`, `PUT /profile/{key}` | Key/value preferences | `JARVIS_API_TOKEN` bearer |

## Auth Flow (Baseline)

- All HTTP endpoints except `/health` and `OPTIONS` preflight require `Authorization: Bearer <JARVIS_API_TOKEN>` (minimum 32 chars). Fails closed with HTTP `503` if unset or short, HTTP `401` if invalid/missing.
- WebSocket endpoints check the `Authorization` header (browser `WebSocket` API cannot set custom headers — bug flagged for Phase 2/5).
- Frontend stores the shared access key in `sessionStorage` per origin via `window.prompt()`. There is **no** multi-user account system yet (to be implemented in Phase 5).

## Database Access (Baseline)

- Single SQLite file at `<repo_root>/data/jarvis.db` (note: older docs incorrectly wrote `backend/data/jarvis.db`).
- Raw `sqlite3.connect(DB_PATH)` per call with `PRAGMA foreign_keys = ON` and parameterized `?` queries.
- Tables: `chat_threads`, `chat_messages`, `budget_transactions`, `events`, `assignments`, `activity_logs`, `recovery_logs`, `preferences`.
- No `user_id` column, no schema migrations table, no WAL mode, no busy timeout (addressed in Phase 2 & 5).

## AI Call Path (Baseline)

1. `precheck(message)` in `backend/app/jarvis_core.py`: checks `CRISIS_RE`, `JAILBREAK_RE`, `IDENTITY_RE`, `OFFTOPIC_RE`.
2. `is_record_query(mod_id, message)`: returns deterministic SQLite-backed summary without invoking the LLM.
3. Otherwise builds messages: `[system prompt + SECURITY_SYSTEM_RULES, system RECORDS block, last 12 module messages, user message]`.
4. Sends POST to `http://127.0.0.1:11434/api/chat` (`MODEL = "llama3.2:1b"`, `keep_alive: "10m"`, `num_predict: 220`, `temperature: 0.25`).
5. Runs `scrub(raw_reply)` against `LEAK_RE` and `SECRET_RE`. Currently `stream_isolated_chat()` buffers the **entire** Ollama response before emitting a single SSE delta — destroying Time-To-First-Token (addressed in Phase 4).

## Environment Variables Used

| Variable | Side | Default | Purpose |
| --- | --- | --- | --- |
| `JARVIS_API_TOKEN` | Backend | Required (min 32 chars) | Shared bearer access key (baseline) |
| `JARVIS_WEB_ORIGIN` | Backend | `""` | Additional allowed CORS origin |
| `JARVIS_BACKEND_URL` | Frontend server | `http://127.0.0.1:8000` | Next.js rewrite destination |
| `JARVIS_ALLOWED_DEV_ORIGINS` | Frontend server | `""` | Comma-separated Next.js `allowedDevOrigins` |
| `NEXT_PUBLIC_API_URL` | Frontend client | — | Build-time remote backend URL |
| `NEXT_PUBLIC_JARVIS_API_URL` | Frontend client | `http://127.0.0.1:8000` | Alternate build-time backend URL (set in `frontend/.env.local`) |
| `NEXT_PUBLIC_JARVIS_API` | Frontend client | — | Legacy alternate env var name |
| `GITHUB_PAGES` / `GITHUB_ACTIONS` | Frontend build | `false` | Enables `output: "export"` and `basePath: "/Jarvis"` |
| `NEXT_PUBLIC_BASE_PATH` | Frontend build | `""` (or `/Jarvis` on Pages) | Prefix for manifest/icon/SW paths |
