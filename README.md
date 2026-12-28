# JARVIS

JARVIS is a local-first personal assistant for budgeting, assignments, events, recovery, and daily routines. Its responsive, installable Next.js app connects to a FastAPI backend that stores workspace data in SQLite and streams replies from a locally configured AI runtime. Data stays on your machine unless you intentionally configure a remote API or tunnel.

## Live Deployment & Mini-Project Report

- **Live Web App (GitHub Pages):** [https://propirate99.github.io/Jarvis/](https://propirate99.github.io/Jarvis/)
- **Mini-Project Report (PDF):** [JARVIS_Mini_Project_Report_PUNITH_J_4VZ24CS078.pdf](docs/report/JARVIS_Mini_Project_Report_PUNITH_J_4VZ24CS078.pdf)
- **Mini-Project Report (Word `.docx`):** [JARVIS_Mini_Project_Report_PUNITH_J_4VZ24CS078.docx](docs/report/JARVIS_Mini_Project_Report_PUNITH_J_4VZ24CS078.docx)
- **Author:** PUNITH J (`4VZ24CS078`) — B.E. CS&E, 5th Semester, Artificial Intelligence (`BCS515B`), VTU CPGS Mysuru (`2026–2027`)

## Features

- Isolated conversation memory for every workspace
- Budget, assignment, event, recovery, and activity record management
- Filtered Server-Sent Events and WebSocket chat
- SQLite persistence
- Deterministic record queries for reliable financial and personal-data answers
- Mobile and LAN access
- Installable web app for supported browsers and mobile home screens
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
- **AI:** Purpose-built JARVIS assistant
- **Storage:** SQLite
- **Deployment:** GitHub Pages, Cloudflare Quick Tunnels

## Prerequisites

- Python 3.13 or newer
- Node.js 20 or newer
- npm
- [uv](https://docs.astral.sh/uv/) for the Python environment
- A running local AI runtime

## Quick Start

### 1. Start the local AI runtime

Start and configure the local AI runtime used by the backend, keeping the provider and model details private.

### 2. Start the backend

```bash
cd backend
uv sync
export JARVIS_API_TOKEN="$(openssl rand -hex 32)"
printf 'JARVIS access key (keep private): %s\n' "$JARVIS_API_TOKEN"
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Enter the access key in the browser prompt when JARVIS first connects. It is kept only in that browser tab. The health endpoint is available at [http://127.0.0.1:8000/health](http://127.0.0.1:8000/health); API routes and documentation require the key.

### 3. Start the frontend

In a separate terminal:

```bash
cd frontend
npm ci
npm run dev
```

Open [http://localhost:3000](http://localhost:3000).

## Configuration

The backend requires `JARVIS_API_TOKEN` to be at least 32 characters; generate one with `openssl rand -hex 32`. The mobile helper generates an ephemeral key if one is not supplied, prints it in the terminal, and keeps the backend bound to loopback behind the Next.js proxy.

| Variable | Used by | Default | Purpose |
| --- | --- | --- | --- |
| `NEXT_PUBLIC_JARVIS_API_URL` | Frontend | `http://127.0.0.1:8000` | FastAPI backend URL |
| `NEXT_PUBLIC_API_URL` | Frontend | — | Alternate backend URL override |
| `JARVIS_API_TOKEN` | Backend | Required | Shared bearer key for all data and chat APIs |
| `JARVIS_BACKEND_URL` | Frontend server | `http://127.0.0.1:8000` | Internal Next.js rewrite target; not exposed to the browser |
| `JARVIS_ALLOWED_DEV_ORIGINS` | Frontend | — | Comma-separated additional Next.js development origins |
| `JARVIS_WEB_ORIGIN` | Backend | — | Additional allowed web origin |
| `GITHUB_PAGES` | Frontend | `false` | Enables static GitHub Pages export |

Database data is stored in `backend/data/jarvis.db`. Do not commit local databases or exported records.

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

On macOS, the mobile helper exposes the frontend on the LAN while keeping the API bound to loopback and proxying API calls through the frontend:

```bash
./start-mobile.sh
```

To expose the local backend through a Cloudflare Quick Tunnel:

```bash
./start-tunnel.sh
```

`cloudflared` must be installed and available on `PATH`.
The tunnel link contains no access key; enter the key printed by the server startup. Use the tunnel for remote access rather than exposing the backend port directly.

## Deployment

The GitHub Actions workflow builds and deploys the static frontend to GitHub Pages on pushes to `main`. Configure `NEXT_PUBLIC_API_URL` or `NEXT_PUBLIC_JARVIS_API_URL` as a repository variable or secret when the hosted UI must call a remotely accessible FastAPI backend.

GitHub Pages hosts static frontend assets only. When no backend URL is configured, it runs in standalone User-ID-only browser mode (no password required, data isolated per User ID on the device). When connected to a hosted FastAPI backend (see [docs/HOSTING_RENDER.md](docs/HOSTING_RENDER.md)), password-protected multi-device sync is enabled automatically.

The deployed HTTPS site can be installed from supported browsers using the **Install** control in the app header. On iPhone or iPad, open it in Safari and choose **Share → Add to Home Screen**. The app shell can launch offline, but backend features still require an API connection.

## Safety and Privacy

- JARVIS stores domain records and chat history in local SQLite.
- Workspace chats are isolated in the backend and frontend.
- Every API and WebSocket operation requires the shared bearer key; failed or unconfigured access is denied. Requests are rate-limited, large declared request bodies are rejected, API responses are marked non-cacheable, and CORS is restricted to explicit origins.
- Chat prompts treat messages and saved records as untrusted data. Jailbreak-pattern requests and credential-shaped model outputs are blocked as defense in depth; no prompt filter can guarantee that a language model is immune to every jailbreak.
- Generated replies are buffered until output filtering finishes, so a credential-shaped token is never sent as an early stream fragment.
- The mobile helper binds the API to loopback. The shared access key is not an account system; only use LAN mode on a trusted network, and use HTTPS when accessing JARVIS remotely.
- The assistant is not a medical, clinical, or emergency service.
- Recovery content should not replace professional care.

## License

This repository's original source code and documentation are licensed under the MIT License; see [LICENSE](LICENSE). Third-party dependencies, fonts, and assets remain under their respective licenses.
