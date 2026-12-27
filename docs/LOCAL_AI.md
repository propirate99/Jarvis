# Local AI Setup & Latency Guide (`Ollama`)

JARVIS uses a local **Ollama** server implementing the `/api/chat` contract so conversations and personal records never leave your machine by default.

## 1. Verify Ollama & Installed Models

```bash
ollama --version
ollama list
```

Models available on this machine:
- `llama3.2:1b` (`1.3 GB`) — **default** (fastest TTFT, lowest memory footprint)
- `gemma2:2b` (`1.6 GB`) — optional higher-quality 2B model
- `llama3.2:3b` (`2.0 GB`) — optional 3B model (higher quality, higher latency)

Start Ollama if not already running:

```bash
ollama serve
```

Pull the default model (if setting up a fresh machine):

```bash
ollama pull llama3.2:1b
```

Verify the API contract directly:

```bash
curl -s http://127.0.0.1:11434/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"model":"llama3.2:1b","messages":[{"role":"user","content":"Say ok"}],"stream":false}'
```

## 2. Backend AI Configuration (Environment Variables)

| Variable | Default | Purpose |
| --- | --- | --- |
| `OLLAMA_MODEL` | `llama3.2:1b` | Local model tag to use (`llama3.2:1b`, `gemma2:2b`, `llama3.2:3b`) |
| `OLLAMA_CHAT_URL` | `http://127.0.0.1:11434/api/chat` | Ollama `/api/chat` endpoint |
| `OLLAMA_KEEP_ALIVE` | `30m` | Keeps model weights warm in memory between requests |
| `JARVIS_WARMUP_MODEL` | `false` | Set `true` to warm the model on FastAPI startup |
| `JARVIS_STREAM_LOOKAHEAD_CHARS` | `64` | Lookahead buffer size for streaming secret/leak scrubbing |
| `JARVIS_CHAT_RATE_LIMIT` | `30` | Max chat requests per IP per minute |

## 3. Running Backend + Frontend Locally

```bash
# Terminal 1: Backend (loopback only)
cd backend
export JARVIS_API_TOKEN="$(openssl rand -hex 32)"
export JARVIS_WARMUP_MODEL=true
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000

# Terminal 2: Frontend (same-origin proxy to 127.0.0.1:8000)
cd frontend
npm run dev
```

## 4. Exposing to a Phone or Emulator

### Option A — Same-LAN Wi-Fi (`start-mobile.sh`)

```bash
./start-mobile.sh
```

- FastAPI remains bound to `127.0.0.1:8000`.
- Next.js binds to `0.0.0.0:3000` and proxies `/api/*`, `/auth/*`, `/chat/*`, `/health`, and domain routes over the same origin.
- Prints the phone URL (e.g., `http://<MAC_LAN_IP>:3000`). Connect your phone to the same trusted Wi-Fi network.

### Option B — HTTPS Tunnel (`start-tunnel.sh`, Cloudflare Quick Tunnel)

```bash
./start-tunnel.sh
```

Requires `cloudflared` on `PATH` (installed at `/opt/homebrew/bin/cloudflared`). Useful for remote testing over real cellular data (4G/5G) and required for standalone HTTPS PWA installation.

## 5. Re-running the Latency Benchmark

```bash
# 30 short + 30 long local SSE requests + simulated 4G/3G RTT tests
backend/.venv/bin/python scripts/bench_latency.py --short 30 --long 30 --out tests/latency/optimized.json

# Test binding against your LAN interface
backend/.venv/bin/python scripts/bench_latency.py --short 10 --long 10 --port 8012 --lan-ip "$(ipconfig getifaddr en0)" --out tests/latency/lan.json
```

## 6. Latency Optimizations Implemented

1. **Sliding-window streaming scrubber:** Streams safe tokens immediately once past a `64`-character whitespace-aligned lookahead buffer, while aborting and emitting a `{"replace": ...}` event if any secret, prompt leak, model name, or unsafe output appears mid-stream.
2. **Pooled `httpx.AsyncClient`:** Reuses persistent keep-alive connections to Ollama across requests.
3. **Selective GZip middleware:** Compresses JSON responses `>=500 B` while bypassing `/stream` SSE routes so events are never buffered.
4. **Prompt & runtime tuning:** Trimmed conversation history window (`12 → 8` messages), set `num_ctx: 2048`, `num_predict: 200`, `keep_alive: "30m"`, and optional startup warmup (`JARVIS_WARMUP_MODEL=true`).
5. **UI perceived-start fix:** Fixed the typing/skeleton bubble in `ModuleChat.tsx` so pulsing feedback renders immediately while awaiting the first streamed token.
