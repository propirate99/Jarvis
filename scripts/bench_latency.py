"""Benchmark JARVIS SSE endpoint latency (TTFT, Total, p50/p95/p99) against local Ollama.

Runs 60 requests (30 short prompts + 30 long prompts) against a live uvicorn server
(started temporarily on port 8011 or specified via --url) and saves JSON results.
Also optionally runs simulated 4G / 3G RTT+bandwidth shaping in client timing.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]

SHORT_PROMPTS = [
    "Give me 2 quick tips to stop procrastinating on study blocks.",
    "Suggest a 3-item checklist for a small workshop.",
    "How should I split ₹10000 between food, travel, and savings?",
    "Give me one practical habit to reduce evening doomscrolling.",
    "How do I prioritize three assignments due next week?",
    "Suggest a simple morning routine for better focus.",
]

LONG_PROMPTS = [
    (
        "I am a college student trying to balance coursework, a modest monthly allowance, "
        "a campus workshop I am helping coordinate next month, and late-night scrolling urges. "
        "Give me a concise weekly structure that keeps my study hours realistic, sets aside time "
        "for workshop planning milestones, tracks my weekly spending categories accurately, "
        "and adds a simple wind-down routine before midnight without making unrealistic promises."
    ),
    (
        "I have four upcoming subjects to revise over the next two weeks, including lab records, "
        "reading summaries, and exam revision sheets. I tend to waste 90 minutes each afternoon "
        "switching between chat apps and videos before starting work. Outline a realistic 4-day "
        "focus schedule with short breaks, concrete milestone checkpoints, and distraction guards "
        "that fit within 3 focused study hours per day."
    ),
    (
        "We are planning a 120-person technical workshop on a Saturday in a college auditorium. "
        "We need registration check-in, speaker tech checks, refreshment distribution, Q&A timing, "
        "certificate prep, and post-event feedback collection. Give me a crisp hour-by-hour "
        "logistics checklist covering venue setup, volunteers, contingencies, and wrap-up."
    ),
]


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(s[int(k)], 1)
    return round(s[f] + (s[c] - s[f]) * (k - f), 1)


def summarize(label: str, ttfts: list[float], totals: list[float], tokens: list[int]) -> dict:
    return {
        "label": label,
        "count": len(totals),
        "ttft_ms": {
            "min": round(min(ttfts), 1) if ttfts else 0.0,
            "mean": round(statistics.mean(ttfts), 1) if ttfts else 0.0,
            "p50": percentile(ttfts, 50),
            "p95": percentile(ttfts, 95),
            "p99": percentile(ttfts, 99),
            "max": round(max(ttfts), 1) if ttfts else 0.0,
        },
        "total_ms": {
            "min": round(min(totals), 1) if totals else 0.0,
            "mean": round(statistics.mean(totals), 1) if totals else 0.0,
            "p50": percentile(totals, 50),
            "p95": percentile(totals, 95),
            "p99": percentile(totals, 99),
            "max": round(max(totals), 1) if totals else 0.0,
        },
        "mean_chars": round(statistics.mean(tokens), 1) if tokens else 0.0,
    }


def wait_for_health(url: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{url}/health", timeout=2.0)
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"Server at {url} did not become healthy in {timeout}s")


def run_batch(client: httpx.Client, url: str, token: str, prompts: list[str], count: int, label: str, extra_rtt_ms: float = 0.0) -> dict:
    ttfts: list[float] = []
    totals: list[float] = []
    chars: list[int] = []
    errors = 0

    for i in range(count):
        msg = prompts[i % len(prompts)]
        # Reset thread every 4 turns to avoid runaway history variance across samples
        if i % 4 == 0:
            client.delete(f"{url}/api/modules/assistant/threads/main")
        t0 = time.perf_counter()
        if extra_rtt_ms > 0:
            time.sleep(extra_rtt_ms / 1000.0)  # simulated one-trip handshake/upload RTT
        ttft = None
        total_chars = 0
        try:
            with client.stream(
                "POST",
                f"{url}/api/modules/assistant/threads/main/stream",
                json={"message": msg},
                headers={"Accept": "text/event-stream"},
                timeout=120.0,
            ) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if not line.startswith("data: "):
                        continue
                    payload = line[6:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("error"):
                        errors += 1
                        break
                    delta = chunk.get("delta", "")
                    if delta:
                        if ttft is None:
                            ttft = (time.perf_counter() - t0) * 1000.0
                        total_chars += len(delta)
            total_ms = (time.perf_counter() - t0) * 1000.0
            if ttft is not None:
                ttfts.append(ttft)
                totals.append(total_ms)
                chars.append(total_chars)
            else:
                errors += 1
        except Exception as exc:
            errors += 1
            print(f"  [{label} #{i+1}] ERROR: {exc}", flush=True)
            continue

        if (i + 1) % 10 == 0 or i == 0:
            print(f"  [{label} {i+1:02d}/{count}] ttft={ttft:.1f}ms total={total_ms:.1f}ms chars={total_chars}", flush=True)

    res = summarize(label, ttfts, totals, chars)
    res["errors"] = errors
    return res


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--short", type=int, default=30)
    parser.add_argument("--long", type=int, default=30)
    parser.add_argument("--port", type=int, default=8011)
    parser.add_argument("--lan-ip", default="")
    parser.add_argument("--out", default=str(ROOT / "tests/latency/results.json"))
    args = parser.parse_args()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    tmp_dir = tempfile.TemporaryDirectory(prefix="jarvis-bench-")
    token = "bench-only-jarvis-access-token-32-chars-minimum"
    env = {
        **os.environ,
        "JARVIS_DB_PATH": str(Path(tmp_dir.name) / "jarvis.db"),
        "JARVIS_API_TOKEN": token,
        "JARVIS_CHAT_RATE_LIMIT": "5000",
    }

    host = args.lan_ip or "127.0.0.1"
    base_url = f"http://{host}:{args.port}"
    proc = subprocess.Popen(
        [
            str(ROOT / "backend/.venv/bin/uvicorn"),
            "app.main:app",
            "--host",
            host,
            "--port",
            str(args.port),
            "--log-level",
            "warning",
        ],
        cwd=str(ROOT / "backend"),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        wait_for_health(base_url)
        with httpx.Client() as client:
            reg = client.post(
                f"{base_url}/auth/signup",
                json={"email": "bench@example.com", "password": "BenchStrong!2026", "display_name": "Bench"},
            )
            reg.raise_for_status()
            client.cookies.update(reg.cookies)
            client.headers.update({"X-CSRF-Token": reg.json()["csrf_token"]})
            token = ""
            # Warmup 1 call (don't count cold load inside short batch)
            print("Warming up local Ollama model...", flush=True)
            t_cold = time.perf_counter()
            run_batch(client, base_url, token, SHORT_PROMPTS[:1], 1, "warmup")
            print(f"Warmup done in {(time.perf_counter()-t_cold)*1000:.0f}ms\n", flush=True)

            print(f"Running {args.short} short prompts (Wi-Fi/local)...", flush=True)
            short_res = run_batch(client, base_url, token, SHORT_PROMPTS, args.short, "short_local")

            print(f"Running {args.long} long prompts (Wi-Fi/local)...", flush=True)
            long_res = run_batch(client, base_url, token, LONG_PROMPTS, args.long, "long_local")

            # Simulated 4G (+120ms RTT overhead) & 3G (+350ms RTT overhead) on 10 short requests each
            print("Running 10 simulated 4G requests (+120ms RTT)...", flush=True)
            sim_4g = run_batch(client, base_url, token, SHORT_PROMPTS, 10, "short_sim_4g", extra_rtt_ms=120.0)

            print("Running 10 simulated 3G requests (+350ms RTT)...", flush=True)
            sim_3g = run_batch(client, base_url, token, SHORT_PROMPTS, 10, "short_sim_3g", extra_rtt_ms=350.0)

        report = {
            "base_url": base_url,
            "short_local": short_res,
            "long_local": long_res,
            "short_sim_4g": sim_4g,
            "short_sim_3g": sim_3g,
        }
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print("\n=== SUMMARY ===")
        print(json.dumps(report, indent=2))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        tmp_dir.cleanup()


if __name__ == "__main__":
    main()
