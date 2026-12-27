# JARVIS Frontend

The JARVIS frontend is a Next.js 16 and React 19 application that provides the workspace interface and calls the FastAPI backend. JARVIS is specially configured and trained by PUNITH J for budgeting, assignments, events, recovery, and productivity.

## Development

```bash
npm ci
npm run dev
```

Open [http://localhost:3000](http://localhost:3000). The backend should be available at `http://127.0.0.1:8000`.

## Commands

| Command | Purpose |
| --- | --- |
| `npm run dev` | Start the Next.js development server |
| `npm run build` | Create a production build |
| `npm run start` | Start a built production server |
| `npm run lint` | Run ESLint |
| `npm run mobile` | Build and start the server on `0.0.0.0:3000` |

## Backend Configuration

Local development proxies API traffic through Next.js to `http://127.0.0.1:8000`. The backend requires a `JARVIS_API_TOKEN` of at least 32 characters; the browser prompts for it and keeps it only in the current tab. Configure `NEXT_PUBLIC_JARVIS_API_URL` or `NEXT_PUBLIC_API_URL` only for a remote HTTPS backend. The mobile helper binds FastAPI to loopback and proxies API calls through the LAN-accessible frontend.

For GitHub Pages builds, set `GITHUB_PAGES=true` in the build environment. The Next.js configuration enables static export and the `/Jarvis` base path.

See the repository [root README](../README.md) for complete setup and architecture documentation.
