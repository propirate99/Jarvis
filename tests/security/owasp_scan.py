"""Lightweight OWASP-style dynamic security scanner against running local JARVIS servers.

Checks: security headers, cookie attributes, CORS origin reflection, unauthenticated
access on every OpenAPI route, CSRF enforcement, HTTP TRACE, path traversal, SQLi probes,
rate limiting, and oversized request handling.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
PUBLIC_ALLOW = {"/", "/health", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc",
                "/auth/signup", "/auth/login", "/auth/forgot-password", "/auth/reset-password", "/auth/verify-email"}


def wait_ok(url: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=2.0).status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for {url}")


def main() -> None:
    tmp_dir = tempfile.TemporaryDirectory(prefix="jarvis-owasp-")
    port = 8015
    base = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        "JARVIS_DB_PATH": str(Path(tmp_dir.name) / "jarvis.db"),
        "JARVIS_ENV": "development",
        "JARVIS_AUTH_RATE_LIMIT": "20",
        "JARVIS_CHAT_RATE_LIMIT": "30",
    }
    proc = subprocess.Popen(
        [str(ROOT / "backend/.venv/bin/uvicorn"), "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(ROOT / "backend"),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    findings: list[dict] = []
    checks_passed = 0

    def record(name: str, ok: bool, detail: str = "") -> None:
        nonlocal checks_passed
        if ok:
            checks_passed += 1
            print(f"PASS  {name}")
        else:
            findings.append({"check": name, "detail": detail})
            print(f"FAIL  {name}: {detail}")

    try:
        wait_ok(f"{base}/health")
        c = httpx.Client(base_url=base, timeout=10.0)

        # 1. Security headers on API
        r = c.get("/health")
        hdrs = {k.lower(): v for k, v in r.headers.items()}
        for h, expected in (
            ("x-content-type-options", "nosniff"),
            ("x-frame-options", "DENY"),
            ("referrer-policy", "no-referrer"),
            ("permissions-policy", "camera=(), microphone=(), geolocation=()"),
            ("content-security-policy", "default-src 'none'; frame-ancestors 'none'"),
        ):
            record(f"header:{h}", hdrs.get(h) == expected, f"got={hdrs.get(h)!r}")

        # 2. CORS must NOT reflect evil origins or emit wildcard with credentials
        evil = c.options(
            "/budget/transactions",
            headers={"Origin": "https://attacker.example", "Access-Control-Request-Method": "GET"},
        )
        acao = evil.headers.get("access-control-allow-origin", "")
        record("cors:reject_evil_origin", acao not in ("*", "https://attacker.example"), f"acao={acao!r}")

        # 3. Every non-public OpenAPI endpoint MUST reject unauthenticated requests (401/403)
        schema = c.get("/openapi.json").json()
        unauth_leaks = []
        for path, ops in schema["paths"].items():
            if path in PUBLIC_ALLOW:
                continue
            sample_path = (
                path.replace("{module_id}", "assistant")
                .replace("{thread_id}", "main")
                .replace("{transaction_id}", "1")
                .replace("{event_id}", "1")
                .replace("{assignment_id}", "1")
                .replace("{log_id}", "1")
                .replace("{key}", "name")
            )
            for method in ops.keys():
                if method.lower() not in ("get", "post", "put", "patch", "delete"):
                    continue
                resp = c.request(method.upper(), sample_path, json={} if method.lower() in ("post", "put", "patch") else None)
                if resp.status_code not in (401, 403):
                    unauth_leaks.append(f"{method.upper()} {sample_path} -> {resp.status_code}")
        record("authz:all_protected_openapi_routes_require_auth", len(unauth_leaks) == 0, "; ".join(unauth_leaks))

        # 4. Cookie flags & CSRF check
        reg = c.post("/auth/signup", json={"email": "owasp@example.com", "password": "OwaspStrong!2026", "display_name": "Owasp"})
        record("auth:signup_201", reg.status_code == 201, f"status={reg.status_code}")
        sc = reg.headers.get("set-cookie", "").lower()
        record("cookie:httponly_samesite", "httponly" in sc and "samesite=lax" in sc, sc)
        csrf_tok = reg.json()["csrf_token"]
        bad_csrf = c.post("/events", json={"title": "x", "event_date": "2026-12-29"})
        record("csrf:missing_header_blocked_403", bad_csrf.status_code == 403, f"status={bad_csrf.status_code}")

        # 5. HTTP TRACE disabled
        tr = c.request("TRACE", "/health")
        record("http:trace_disabled", tr.status_code in (400, 405, 501), f"status={tr.status_code}")

        # 6. Path traversal & SQLi query probes
        trav = c.get("/modules/%2e%2e%2fetc%2fpasswd/records", headers={"X-CSRF-Token": csrf_tok})
        record("path:traversal_blocked", trav.status_code in (400, 404, 422), f"status={trav.status_code}")
        sqli = c.get("/budget/transactions?month=2026-12%27%20OR%201=1--")
        record("sqli:month_param_rejected", sqli.status_code == 400, f"status={sqli.status_code}")

        # 7. Evil Origin rejected on authenticated mutation
        origin_bad = c.post(
            "/events",
            json={"title": "evil", "event_date": "2026-12-29"},
            headers={"X-CSRF-Token": csrf_tok, "Origin": "https://evil.example"},
        )
        record("origin:mutation_evil_origin_403", origin_bad.status_code == 403, f"status={origin_bad.status_code}")

        # 8. Oversized request rejected (413)
        big = c.post("/chat/assistant", content=b'{"message":"' + b"A" * 70_000 + b'"}', headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_tok})
        record("dos:oversized_body_413", big.status_code == 413, f"status={big.status_code}")

        # 9. Auth rate limit triggers 429
        got_429 = False
        for _ in range(25):
            resp = c.post("/auth/login", json={"email": "nobody@example.com", "password": "BadPassword!1"})
            if resp.status_code == 429:
                got_429 = True
                break
        record("ratelimit:auth_429", got_429, "did not trigger 429 within 25 requests")

        report = {"passed": checks_passed, "failed": len(findings), "findings": findings}
        out_path = ROOT / "tests/security/owasp-results.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nOWASP SCAN: {checks_passed} passed, {len(findings)} failed")
        if findings:
            sys.exit(1)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        tmp_dir.cleanup()


if __name__ == "__main__":
    main()
