# Phase 4 Report — Local AI + Latency Testing

**Date:** 2026-12-27  
**Branch:** `agent/full-audit-2026-12-27`  
**Local AI backend:** Ollama (`llama3.2:1b`, `http://127.0.0.1:11434/api/chat`), documented in [`docs/LOCAL_AI.md`](../LOCAL_AI.md)  
**Benchmark harness:** `scripts/bench_latency.py` (30 short + 30 long local SSE requests + 10 simulated 4G + 10 simulated 3G; plus 40 LAN-IP requests on `10.215.25.233`)

> **Mobile Hardware Note:** No physical phone or Android/iOS emulator is attached to this host. We validated LAN reachability directly on `http://10.215.25.233:8012` and modeled 4G (`+120 ms` RTT) and 3G (`+350 ms` RTT) conditions in the benchmark script. Phase 6 also validates the built UI across mobile viewports.

## 1. Root Cause of Baseline Slowness

Prior commit `8d0ccff` buffered the **entire** Ollama SSE stream before emitting a single `delta` event, making Time-to-First-Token (`TTFT`) equal to total generation time (`1.4 s – 3.4 s`). In addition:
- `httpx.AsyncClient` was instantiated fresh on every request (no keep-alive pooling).
- No GZip compression existed for JSON endpoints.
- `ModuleChat.tsx` had a bug where the `"Thinking locally"` indicator never rendered while waiting on the empty assistant placeholder bubble.

## 2. Optimizations Applied

1. **Sliding-window streaming scrubber (`backend/app/main.py`):** Streams safe prose once outside a `64`-char whitespace-aligned lookahead buffer (`JARVIS_STREAM_LOOKAHEAD_CHARS`). If any secret, model leak, prompt leak, code block in assignments, or dosage in recovery appears mid-stream, generation halts immediately and emits `{"replace": ...}` (or `{"delta": ...}` if nothing flushed yet). `test_streaming_does_not_emit_unscrubbed_tokens` continues to pass with zero secret bytes leaked.
2. **Pooled `httpx.AsyncClient`:** Shared lifespan client with persistent keep-alive connections (`max_keepalive_connections=10`, `max_connections=20`).
3. **Selective GZip middleware:** Compresses JSON/text responses `>= 500 B` while bypassing `/stream` SSE paths to prevent chunk buffering.
4. **Prompt & runtime tuning:** Trimmed history window (`12 → 8` turns), set `num_ctx: 2048`, `num_predict: 200`, `keep_alive: "30m"`, configurable `OLLAMA_MODEL` / `OLLAMA_CHAT_URL`, and optional `JARVIS_WARMUP_MODEL=true`.
5. **Frontend perceived-speed fix:** Fixed `ModuleChat.tsx` to display the pulsing typing skeleton immediately inside pending empty assistant bubbles (`<50 ms` perceived feedback) and added `onReplace` handling in `frontend/app/lib/jarvis-chat.ts`.

## 3. Before vs. After Latency Table (`llama3.2:1b`)

| Scenario (n) | Metric | Before | After | Speedup | Target |
| --- | --- | --- | --- | --- | --- |
| `short_local` (30) | TTFT p50 | `1,438.2 ms` | **`242.6 ms`** | **5.9× (−83%)** | PASS (<1,500 ms) |
| `short_local` (30) | TTFT p95 | `3,130.8 ms` | **`312.0 ms`** | **10.0× (−90%)** | PASS |
| `short_local` (30) | TTFT p99 | `3,359.1 ms` | **`321.1 ms`** | **10.5× (−90%)** | PASS |
| `short_local` (30) | Total p50 / p95 | `1,438.5 / 3,131.0 ms` | `1,622.6 / 2,903.5 ms` | Comparable (mean chars 437→496) | — |
| `long_local` (30) | TTFT p50 | `3,306.2 ms` | **`241.8 ms`** | **13.7× (−93%)** | PASS (<1,500 ms) |
| `long_local` (30) | TTFT p95 | `3,423.4 ms` | **`486.5 ms`** | **7.0× (−86%)** | PASS |
| `long_local` (30) | TTFT p99 | `3,453.5 ms` | **`514.5 ms`** | **6.7× (−85%)** | PASS |
| `short_sim_4g` (10) | TTFT p50 | `1,981.0 ms` | **`390.1 ms`** | **5.1× (−80%)** | **PASS (<1.5 s)** |
| `short_sim_4g` (10) | TTFT p95 | `2,853.7 ms` | **`469.7 ms`** | **6.1× (−84%)** | **PASS** |
| `short_sim_3g` (10) | TTFT p50 | `2,213.3 ms` | **`642.2 ms`** | **3.4× (−71%)** | PASS |
| `short_sim_3g` (10) | TTFT p95 | `2,795.5 ms` | **`693.9 ms`** | **4.0× (−75%)** | PASS |
| `lan_10.215.25.233` short (10) | TTFT p50 / p95 | — | **`322.5 / 383.1 ms`** | — | PASS |
| `lan_10.215.25.233` long (10) | TTFT p50 / p95 | — | **`354.3 / 515.1 ms`** | — | PASS |
| `lan_4g` short (10) | TTFT p50 / p95 | — | **`435.5 / 515.7 ms`** | — | PASS |
| `lan_3g` short (10) | TTFT p50 / p95 | — | **`640.4 / 713.6 ms`** | — | PASS |

**Errors:** `0 / 80` baseline, `0 / 80` optimized, `0 / 40` LAN.  
**Targets:** First token `< 1.5 s` (**achieved: `390 ms` p50 / `470 ms` p95 on simulated 4G**); perceived response start `< 2.0 s` (**achieved: immediate pulsing indicator `< 50 ms`, streamed words at `~390 ms`**).

## 4. Test Artifacts

- Baseline JSON: [`tests/latency/baseline.json`](../../tests/latency/baseline.json)
- Optimized JSON: [`tests/latency/optimized.json`](../../tests/latency/optimized.json)
- LAN JSON: [`tests/latency/lan.json`](../../tests/latency/lan.json)
- Regression checks: `test_isolation.py` and `test_phase2_regressions.py` all passed; `eslint` and `tsc --noEmit` returned 0 errors/warnings.

## 5. Residual Notes

- **Real cellular device measurement:** Physical phone over live 4G/5G via `start-tunnel.sh` remains pending device availability.
- **Cold-start latency:** First request after Ollama model eviction takes `~2–4 s` unless `JARVIS_WARMUP_MODEL=true` and `OLLAMA_KEEP_ALIVE=30m` are active.
- **Mid-stream scrub edge case:** If a model ever emitted a forbidden keyword past the 64-char window, `replace` clears the visible bubble immediately, though bytes already sent over SSE briefly appeared on the wire. Raising `JARVIS_STREAM_LOOKAHEAD_CHARS` trades latency for stricter wire-level holdback.
