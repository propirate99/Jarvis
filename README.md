# JARVIS 1B

JARVIS 1B is a local-first personal assistant with a Next.js interface and a FastAPI backend. It organizes conversations and records into isolated workspaces for overview, general assistance, budgeting, assignments, events, recovery, and behaviour.

The default AI runtime is a local [Ollama](https://ollama.com/) instance running `llama3.2:1b`. No chat or domain data leaves the machine unless you explicitly configure a remote backend or tunnel.

## Features

- Isolated conversation memory for every workspace
- Budget, assignment, event, recovery, and activity record management
- Server-Sent Events and WebSocket streaming
- SQLite persistence
- Deterministic record queries for reliable financial and personal-data answers
- Mobile and LAN access
- Optional Cloudflare tunnel and GitHub Pages deployment
- Crisis-language safeguards and academic-scope guardrails

## Workspaces

| Workspace | Purpose |
| --- | --- |
| Overview | Cross-domain summaries and a view of what needs attention |
| Assistant | General help with separate private conversation memory |
| Budget audit | Income, expenses, categories, and monthly balance calculations |
| Assignments | Coursework deadlines, priorities, and study planning |
| Event planner | Saved events, dates, venues, and logistics |
| Recovery | Habit and urge check-ins with supportive, non-clinical guidance |
| Behaviour | Activity logs and objective routine or focus summaries |

## Tech Stack

- **Frontend:** Next.js 16, React 19, TypeScript
- **Backend:** FastAPI, Python 3.13+, Pydantic
- **AI:** Ollama, `llama3.2:1b`
- **Storage:** SQLite
- **Deployment:** GitHub Pages, Cloudflare Quick Tunnels

## Prerequisites

- Python 3.13 or newer
- Node.js 20 or newer
- npm
- [uv](https://docs.astral.sh/uv/) for the Python environment
- [Ollama](https://ollama.com/) running on the local machine

## Quick Start

### 1. Start Ollama

```bash
ollama pull llama3.2:1b
ollama serve
```

Keep Ollama running while using JARVIS.

### 2. Start the backend

```bash
cd backend
uv sync
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Backend API documentation is available at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs). The health endpoint is [http://127.0.0.1:8000/health](http://127.0.0.1:8000/health).

### 3. Start the frontend

In a separate terminal:

```bash
cd frontend
npm ci
npm run dev
```

Open [http://localhost:3000](http://localhost:3000).

## Configuration

Copy `.env.example` to `.env` or export the variables in your shell. This project does not require secrets for local use.

| Variable | Used by | Default | Purpose |
| --- | --- | --- | --- |
| `NEXT_PUBLIC_JARVIS_API_URL` | Frontend | `http://127.0.0.1:8000` | FastAPI backend URL |
| `NEXT_PUBLIC_API_URL` | Frontend | — | Alternate backend URL override |
| `JARVIS_ALLOWED_DEV_ORIGINS` | Frontend | — | Comma-separated additional Next.js development origins |
| `JARVIS_WEB_ORIGIN` | Backend | — | Additional allowed web origin |
| `GITHUB_PAGES` | Frontend | `false` | Enables static GitHub Pages export |

The backend connects to Ollama at `http://127.0.0.1:11434/api/chat`. Database data is stored in `backend/data/jarvis.db`.

## Project Structure

```text
Jarvis/
├── backend/
│   ├── app/
│   │   ├── main.py          # FastAPI routes and SQLite integration
│   │   └── jarvis_core.py   # Prompts, guards, and deterministic logic
│   └── tests/
├── frontend/
│   └── app/
│       ├── page.tsx         # Workspace interface
│       ├── components/      # Shared UI components
│       └── lib/             # API and workspace state
├── docs/
│   └── ARCHITECTURE.md
├── start-mobile.sh
└── start-tunnel.sh
```

## Running Tests

```bash
cd backend
uv run python tests/test_isolation.py
```

```bash
cd frontend
npm run lint
npm run build
```

## Mobile and LAN Access

On macOS, the mobile helper starts the backend and frontend on the network interface:

```bash
./start-mobile.sh
```

To expose the local backend through a Cloudflare Quick Tunnel:

```bash
./start-tunnel.sh
```

`cloudflared` must be installed and available on `PATH`.

## Deployment

The GitHub Actions workflow builds and deploys the static frontend to GitHub Pages on pushes to `main`. Configure `NEXT_PUBLIC_API_URL` or `NEXT_PUBLIC_JARVIS_API_URL` as a repository variable or secret when the hosted UI must call a remotely accessible FastAPI backend.

GitHub Pages hosts static frontend assets only. It does not run Ollama or the FastAPI backend.

## Safety and Privacy

- JARVIS stores domain records and chat history in local SQLite.
- Workspace chats are isolated in the backend and frontend.
- The assistant is not a medical, clinical, or emergency service.
- Recovery content should not replace professional care.
