from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Literal

import httpx
from fastapi import Depends, FastAPI, HTTPException, Path as FastPath, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.auth import (
    AuthUser,
    LOCKOUT_MINUTES,
    MAX_FAILED_LOGINS,
    clear_auth_cookies,
    consume_one_time_token,
    create_one_time_token,
    create_session,
    dummy_verify,
    extract_raw_token,
    fmt_dt,
    hash_password,
    log_audit,
    lookup_session,
    parse_dt,
    public_user_dict,
    send_auth_email,
    set_auth_cookies,
    user_row_to_public,
    utc_now,
    validate_email,
    validate_password_policy,
    validate_user_id,
    verify_csrf,
    verify_password,
)
from app.crypto import decrypt_field, encrypt_field
from app.jarvis_core import (
    ALLOWED_MODULES,
    MODULE_SYSTEM_PROMPTS,
    SECURITY_SYSTEM_RULES,
    format_module_records,
    is_safe_prefix_for_stream,
    precheck,
    sanitize_user_text,
    scrub,
)
from app.migrations import run_migrations, seed_user_threads

# ============================================================
# JARVIS — local-first multi-user isolated assistant backend
# ============================================================

APP_NAME = "JARVIS"
MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2:1b").strip() or "llama3.2:1b"
OLLAMA_CHAT_URL = os.environ.get("OLLAMA_CHAT_URL", "http://127.0.0.1:11434/api/chat").strip()
OLLAMA_KEEP_ALIVE = os.environ.get("OLLAMA_KEEP_ALIVE", "30m").strip() or "30m"
HISTORY_TURN_LIMIT = 8
STREAM_LOOKAHEAD_CHARS = int(os.environ.get("JARVIS_STREAM_LOOKAHEAD_CHARS", "64"))

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if os.environ.get("JARVIS_SKIP_DOTENV", "").strip() != "1":
    _dotenv_path = PROJECT_ROOT / "backend" / ".env"
    if _dotenv_path.exists():
        try:
            from dotenv import load_dotenv
            load_dotenv(_dotenv_path, override=False)
        except ImportError:
            pass
DATA_DIR = PROJECT_ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
_env_db_path = os.environ.get("JARVIS_DB_PATH", "").strip()
DB_PATH = Path(_env_db_path).expanduser() if _env_db_path else (DATA_DIR / "jarvis.db")
if _env_db_path:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)


def _db_data_dir() -> Path:
    return DB_PATH.parent


ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "https://propirate99.github.io",
]
_jarvis_web_origin = os.environ.get("JARVIS_WEB_ORIGIN", "").strip()
if _jarvis_web_origin:
    for _orig in _jarvis_web_origin.split(","):
        _cleaned = _orig.strip().rstrip("/")
        if _cleaned and _cleaned not in ALLOWED_ORIGINS:
            ALLOWED_ORIGINS.append(_cleaned)

# ----------------------------------------------------------------
# Lifespan & shared pooled HTTP client for Ollama keep-alive reuse
# ----------------------------------------------------------------
_http_client: httpx.AsyncClient | None = None


def _get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=5.0, read=90.0, write=10.0, pool=5.0),
            limits=httpx.Limits(max_keepalive_connections=10, max_connections=20, keepalive_expiry=120.0),
        )
    return _http_client


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _http_client
    init_db()
    _http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(connect=5.0, read=90.0, write=10.0, pool=5.0),
        limits=httpx.Limits(max_keepalive_connections=10, max_connections=20, keepalive_expiry=120.0),
    )
    if os.environ.get("JARVIS_WARMUP_MODEL", "").strip().lower() in {"1", "true", "yes"}:
        try:
            await _http_client.post(
                OLLAMA_CHAT_URL,
                json={
                    "model": MODEL,
                    "messages": [{"role": "user", "content": "ok"}],
                    "stream": False,
                    "keep_alive": OLLAMA_KEEP_ALIVE,
                    "options": {"num_predict": 1},
                },
                timeout=30.0,
            )
        except Exception:
            pass
    try:
        yield
    finally:
        if _http_client is not None and not _http_client.is_closed:
            await _http_client.aclose()
        _http_client = None


app = FastAPI(
    title=APP_NAME,
    description="Local-first multi-user assistant with isolated chat state, memory, and per-user data isolation",
    version="3.0.0",
    lifespan=lifespan,
)

# ----------------------------------------------------------------
# Rate limiting, request size enforcement, and security headers
# ----------------------------------------------------------------
MAX_REQUEST_BYTES = 64 * 1024
RATE_LIMIT_REQUESTS = 120
AUTH_RATE_LIMIT_REQUESTS = int(os.environ.get("JARVIS_AUTH_RATE_LIMIT", "15"))
CHAT_RATE_LIMIT_REQUESTS = int(os.environ.get("JARVIS_CHAT_RATE_LIMIT", "30"))
RATE_LIMIT_WINDOW_SECONDS = 60

_request_counts: dict[str, tuple[float, int]] = {}
_auth_request_counts: dict[str, tuple[float, int]] = {}
_chat_request_counts: dict[str, tuple[float, int]] = {}
THREAD_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

PUBLIC_PATHS = {
    "/",
    "/health",
    "/auth/signup",
    "/auth/login",
    "/auth/forgot-password",
    "/auth/reset-password",
    "/auth/verify-email",
}


def _prune_rate_limits(now: float) -> None:
    """Drop expired rate-limit windows without wiping active client counters."""
    for bucket in (_request_counts, _auth_request_counts, _chat_request_counts):
        expired = [key for key, (start, _) in bucket.items() if now - start >= RATE_LIMIT_WINDOW_SECONDS]
        for key in expired:
            bucket.pop(key, None)


def _check_bucket(bucket: dict[str, tuple[float, int]], key: str, limit: int, now: float) -> bool:
    start, count = bucket.get(key, (now, 0))
    if now - start >= RATE_LIMIT_WINDOW_SECONDS:
        start, count = now, 0
    if count >= limit:
        return False
    bucket[key] = (start, count + 1)
    return True


def _client_ip(request: Request) -> str:
    if os.environ.get("JARVIS_TRUST_PROXY", "").strip().lower() in {"1", "true", "yes"}:
        cf_ip = request.headers.get("cf-connecting-ip", "").strip()
        if cf_ip:
            return cf_ip
        xff = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if xff:
            return xff
    return request.client.host if request.client else "unknown"


def _is_chat_path(path: str) -> bool:
    return (
        path == "/chat"
        or path.startswith("/chat/")
        or path.endswith("/chat")
        or path.endswith("/stream")
    )


def _is_origin_allowed(origin: str | None) -> bool:
    if not origin:
        return True
    cleaned = origin.strip().rstrip("/")
    allowed = {o.rstrip("/") for o in ALLOWED_ORIGINS}
    return cleaned in allowed


def _is_https_request(request: Request) -> bool:
    return (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
    )


def _add_security_headers(response: Response, request: Request) -> None:
    path = request.url.path
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if _is_https_request(request):
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if path not in {"/docs", "/redoc"}:
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    if path != "/health":
        response.headers["Cache-Control"] = "no-store"


@app.middleware("http")
async def protect_api(request: Request, call_next):
    response: Response | None = None
    path = request.url.path

    if path != "/health" and request.method != "OPTIONS":
        client_ip = _client_ip(request)
        now = time.monotonic()
        if len(_request_counts) > 10_000 or len(_auth_request_counts) > 10_000 or len(_chat_request_counts) > 10_000:
            _prune_rate_limits(now)

        if not _check_bucket(_request_counts, client_ip, RATE_LIMIT_REQUESTS, now):
            response = JSONResponse(status_code=429, content={"detail": "Too many requests. Please wait and try again."})
        elif path.startswith("/auth/") and request.method == "POST" and not _check_bucket(_auth_request_counts, client_ip, AUTH_RATE_LIMIT_REQUESTS, now):
            response = JSONResponse(status_code=429, content={"detail": "Too many authentication attempts. Please wait and try again."})
        elif _is_chat_path(path) and request.method == "POST" and not _check_bucket(_chat_request_counts, client_ip, CHAT_RATE_LIMIT_REQUESTS, now):
            response = JSONResponse(status_code=429, content={"detail": "Too many chat requests. Please wait a moment."})

        # Enforce strict Origin check on state-changing requests that include Origin
        if response is None and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            if origin and not _is_origin_allowed(origin):
                response = JSONResponse(status_code=403, content={"detail": "Origin is not allowed."})

        # Enforce request body size limit (both declared Content-Length and streaming/chunked)
        if response is None:
            content_length = request.headers.get("content-length")
            if content_length:
                try:
                    too_large = int(content_length) > MAX_REQUEST_BYTES
                except ValueError:
                    too_large = True
                if too_large:
                    response = JSONResponse(status_code=413, content={"detail": "Request body is too large."})
            elif request.method in {"POST", "PUT", "PATCH"}:
                chunks: list[bytes] = []
                total_bytes = 0
                async for chunk in request.stream():
                    total_bytes += len(chunk)
                    if total_bytes > MAX_REQUEST_BYTES:
                        response = JSONResponse(status_code=413, content={"detail": "Request body is too large."})
                        break
                    chunks.append(chunk)
                if response is None:
                    request._body = b"".join(chunks)

    if response is None:
        response = await call_next(request)

    _add_security_headers(response, request)
    return response


class SelectiveGZipMiddleware:
    """Compress JSON/text API responses >=500B while never buffering SSE streams."""

    def __init__(self, inner_app, minimum_size: int = 500):
        self._app = inner_app
        self._gzip = GZipMiddleware(inner_app, minimum_size=minimum_size)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path", "").endswith("/stream"):
            await self._app(scope, receive, send)
            return
        await self._gzip(scope, receive, send)


app.add_middleware(SelectiveGZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-CSRF-Token"],
)

DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "budget": (
        "budget", "expense", "expenses", "spending", "spent", "income",
        "savings", "transaction", "transactions", "allowance", "bill",
        "bills", "money audit", "financial audit", "save money", "purchase",
    ),
    "assignments": (
        "assignment", "assignments", "homework", "coursework", "submission",
        "deadline", "lab record", "exam schedule", "study schedule", "syllabus",
        "academic task", "college work", "pending work",
    ),
    "events": (
        "event", "events", "event plan", "event planning", "college fest",
        "workshop", "meetup", "guest list", "invitation", "venue", "party planning",
    ),
    "recovery": (
        "addiction", "recovery", "craving", "relapse", "urge", "trigger",
        "screen time", "doomscrolling", "scrolling addiction", "social media addiction",
        "gaming addiction", "quit smoking", "compulsive habit", "recovery progress",
        "habit tracker", "habit tracking",
    ),
    "behaviour": (
        "behaviour", "behavior", "routine", "productivity", "procrastination",
        "focus", "daily habits", "time management", "my patterns", "productivity pattern",
        "activity log", "daily activity", "work pattern",
    ),
}


# ============================================================
# Database & Migration Layer
# ============================================================

def db() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH, timeout=10.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def init_db() -> list[str]:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = db()
    try:
        connection.execute("PRAGMA journal_mode = WAL")
        applied = run_migrations(connection)
        connection.commit()
        return applied
    finally:
        connection.close()


# ============================================================
# Auth Dependencies
# ============================================================

def _authenticate_request(request: Request, enforce_csrf: bool = True) -> AuthUser:
    raw_token, method = extract_raw_token(request.cookies, request.headers.get("authorization", ""))
    if not raw_token:
        raise HTTPException(status_code=401, detail="Authentication required.")

    connection = db()
    try:
        user = lookup_session(connection, raw_token, method)
        if user is None:
            raise HTTPException(status_code=401, detail="Session expired or invalid. Please sign in again.")
        connection.commit()
    finally:
        connection.close()

    if enforce_csrf:
        verify_csrf(request, user)
    return user


def require_user(request: Request) -> AuthUser:
    return _authenticate_request(request, enforce_csrf=True)


def require_user_no_csrf(request: Request) -> AuthUser:
    return _authenticate_request(request, enforce_csrf=False)


# ============================================================
# Validators & Helpers
# ============================================================

def validate_thread_id(thread_id: str) -> str:
    cleaned = thread_id.strip()
    if not THREAD_ID_RE.fullmatch(cleaned):
        raise HTTPException(status_code=422, detail="Invalid thread_id.")
    return cleaned


def validate_module_id(module_id: str) -> str:
    mod = module_id.lower().strip()
    if mod not in ALLOWED_MODULES:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid module_id '{module_id}'. Must be one of {sorted(ALLOWED_MODULES)}.",
        )
    return "assignments" if mod == "academics" else mod


def money_to_paise(value: Decimal | float | int) -> int:
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        raise HTTPException(status_code=422, detail="Enter a valid amount.")
    if not amount.is_finite() or amount <= 0:
        raise HTTPException(status_code=422, detail="Amount must be greater than zero.")
    return int(amount * 100)


def money_from_paise(value: int) -> float:
    return round(value / 100, 2)


def date_value(value: date) -> str:
    return value.isoformat()


def validate_month(month: str | None) -> str:
    selected = month or date.today().strftime("%Y-%m")
    if not re.fullmatch(r"\d{4}-\d{2}", selected):
        raise HTTPException(status_code=400, detail="Month must use YYYY-MM format.")
    try:
        date.fromisoformat(f"{selected}-01")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid month.")
    return selected


# ============================================================
# Schemas
# ============================================================

class SignupRequest(BaseModel):
    user_id: str | None = Field(default=None, min_length=1, max_length=254)
    email: str | None = Field(default=None, min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=128)
    display_name: str | None = Field(default=None, max_length=80)


class LoginRequest(BaseModel):
    user_id: str | None = Field(default=None, min_length=1, max_length=254)
    email: str | None = Field(default=None, min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class ForgotPasswordRequest(BaseModel):
    user_id: str | None = Field(default=None, min_length=1, max_length=254)
    email: str | None = Field(default=None, min_length=1, max_length=254)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=10, max_length=256)
    new_password: str = Field(min_length=1, max_length=128)


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=10, max_length=256)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class BudgetCreate(BaseModel):
    transaction_type: Literal["income", "expense"]
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    category: str = Field(min_length=1, max_length=80)
    transaction_date: date
    description: str | None = Field(default=None, max_length=500)


class EventCreate(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    event_date: date
    event_time: str | None = Field(default=None, max_length=40)
    details: str | None = Field(default=None, max_length=1000)


class AssignmentCreate(BaseModel):
    title: str = Field(min_length=1, max_length=180)
    subject: str | None = Field(default=None, max_length=100)
    due_date: date | None = None
    priority: Literal["low", "medium", "high"] = "medium"
    description: str | None = Field(default=None, max_length=1000)


class AssignmentUpdate(BaseModel):
    status: Literal["pending", "in_progress", "completed"]


class ActivityCreate(BaseModel):
    activity: str = Field(min_length=1, max_length=100)
    category: str = Field(default="general", max_length=60)
    duration_minutes: int = Field(gt=0, le=1440)
    tasks_completed: int = Field(default=0, ge=0, le=1000)
    log_date: date
    notes: str | None = Field(default=None, max_length=1000)


class RecoveryCreate(BaseModel):
    habit: str = Field(min_length=1, max_length=120)
    status: Literal["urge", "managed", "slip", "success"]
    intensity: int | None = Field(default=None, ge=0, le=10)
    trigger: str | None = Field(default=None, max_length=300)
    notes: str | None = Field(default=None, max_length=1000)
    log_date: date


class PreferenceUpdate(BaseModel):
    value: str = Field(min_length=1, max_length=200)


# ============================================================
# Authentication Endpoints
# ============================================================

@app.post("/auth/signup", status_code=201)
def signup(payload: SignupRequest, request: Request, response: Response):
    raw_identifier = (payload.user_id or payload.email or "").strip()
    if not raw_identifier:
        raise HTTPException(status_code=422, detail="Enter a User ID.")
    if payload.user_id is None and payload.email is not None:
        # Backward compatibility for API clients sending `email`
        username = validate_email(payload.email)
        stored_email = username
    else:
        username = validate_user_id(raw_identifier)
        stored_email = username if "@" in username else f"{username}@id.jarvis.local"

    validate_password_policy(payload.password)
    raw_name = payload.display_name if payload.display_name and payload.display_name.strip() else username
    display_name = sanitize_user_text(raw_name, max_len=80) or username

    connection = db()
    try:
        existing = connection.execute(
            "SELECT id FROM users WHERE username = ? OR email = ?",
            (username, stored_email),
        ).fetchone()
        if existing:
            log_audit(connection, "auth.signup", "denied", resource_type="user", meta={"reason": "id_exists"})
            connection.commit()
            raise HTTPException(status_code=409, detail="An account with this ID already exists.")

        user_id = secrets.token_urlsafe(12)
        now = fmt_dt(utc_now())
        pw_hash = hash_password(payload.password)
        connection.execute(
            """INSERT INTO users(id, username, email, password_hash, display_name, email_verified, role, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 0, 'user', ?, ?)""",
            (user_id, username, stored_email, pw_hash, display_name, now, now),
        )
        seed_user_threads(connection, user_id)
        connection.execute(
            "INSERT INTO preferences(user_id, key, value, updated_at) VALUES (?, 'name', ?, ?)",
            (user_id, display_name, now),
        )

        email_sent = False
        if "@" in username and not username.endswith("@id.jarvis.local"):
            verify_token = create_one_time_token(connection, user_id, "verify_email")
            email_sent = send_auth_email(stored_email, "verify_email", verify_token, _db_data_dir())

        _sid, raw_session, csrf_token = create_session(
            connection,
            user_id,
            user_agent=request.headers.get("user-agent"),
            client_ip=_client_ip(request),
        )
        log_audit(connection, "auth.signup", "success", user_id=user_id, resource_type="user", resource_id=user_id)
        connection.commit()

        user_row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        set_auth_cookies(response, request, raw_session, csrf_token)
        return {
            "user": user_row_to_public(user_row),
            "csrf_token": csrf_token,
            "email_verification_sent": email_sent,
        }
    finally:
        connection.close()


@app.post("/auth/login")
def login(payload: LoginRequest, request: Request, response: Response):
    raw_identifier = (payload.user_id or payload.email or "").strip().lower()
    if not raw_identifier or len(raw_identifier) > 254:
        raise HTTPException(status_code=422, detail="Enter your User ID.")
    connection = db()
    try:
        row = connection.execute(
            "SELECT * FROM users WHERE username = ? OR email = ?",
            (raw_identifier, raw_identifier),
        ).fetchone()
        if row is None:
            dummy_verify(payload.password)
            log_audit(connection, "auth.login", "denied", meta={"reason": "invalid_credentials"})
            connection.commit()
            raise HTTPException(status_code=401, detail="Invalid ID or password.")

        now = utc_now()
        if row["locked_until"]:
            locked_until = parse_dt(row["locked_until"])
            if locked_until > now:
                log_audit(connection, "auth.login", "denied", user_id=row["id"], meta={"reason": "account_locked"})
                connection.commit()
                raise HTTPException(status_code=423, detail="Account temporarily locked due to repeated failed attempts. Try again later.")

        if not verify_password(row["password_hash"], payload.password):
            failed = int(row["failed_login_count"]) + 1
            locked_until_str = None
            if failed >= MAX_FAILED_LOGINS:
                locked_until_str = fmt_dt(now + timedelta(minutes=LOCKOUT_MINUTES))
                failed = 0
            connection.execute(
                "UPDATE users SET failed_login_count = ?, locked_until = ?, updated_at = ? WHERE id = ?",
                (failed, locked_until_str, fmt_dt(now), row["id"]),
            )
            log_audit(connection, "auth.login", "denied", user_id=row["id"], meta={"reason": "wrong_password", "locked": bool(locked_until_str)})
            connection.commit()
            if locked_until_str:
                raise HTTPException(status_code=423, detail="Account temporarily locked due to repeated failed attempts. Try again later.")
            raise HTTPException(status_code=401, detail="Invalid ID or password.")

        connection.execute(
            "UPDATE users SET failed_login_count = 0, locked_until = NULL, updated_at = ? WHERE id = ?",
            (fmt_dt(now), row["id"]),
        )
        _sid, raw_session, csrf_token = create_session(
            connection,
            row["id"],
            user_agent=request.headers.get("user-agent"),
            client_ip=_client_ip(request),
        )
        log_audit(connection, "auth.login", "success", user_id=row["id"], resource_type="session")
        connection.commit()

        set_auth_cookies(response, request, raw_session, csrf_token)
        return {
            "user": user_row_to_public(row),
            "csrf_token": csrf_token,
        }
    finally:
        connection.close()


@app.post("/auth/logout")
def logout(request: Request, response: Response, user: AuthUser = Depends(require_user)):
    connection = db()
    try:
        connection.execute(
            "UPDATE sessions SET revoked_at = ? WHERE id = ? AND user_id = ?",
            (fmt_dt(utc_now()), user.session_id, user.id),
        )
        log_audit(connection, "auth.logout", "success", user_id=user.id, resource_type="session", resource_id=user.session_id)
        connection.commit()
    finally:
        connection.close()
    clear_auth_cookies(response, request)
    return {"status": "signed_out"}


@app.post("/auth/refresh")
def refresh_session(request: Request, response: Response, user: AuthUser = Depends(require_user)):
    """Rotate session token and CSRF token, revoking the old session."""
    connection = db()
    try:
        now_str = fmt_dt(utc_now())
        connection.execute(
            "UPDATE sessions SET revoked_at = ? WHERE id = ? AND user_id = ?",
            (now_str, user.session_id, user.id),
        )
        _sid, raw_session, csrf_token = create_session(
            connection,
            user.id,
            user_agent=request.headers.get("user-agent"),
            client_ip=_client_ip(request),
        )
        log_audit(connection, "auth.refresh", "success", user_id=user.id, resource_type="session")
        connection.commit()
    finally:
        connection.close()
    set_auth_cookies(response, request, raw_session, csrf_token)
    return {"user": public_user_dict(user), "csrf_token": csrf_token}


@app.get("/auth/me")
def get_me(user: AuthUser = Depends(require_user_no_csrf)):
    return {"user": public_user_dict(user), "csrf_token": user.csrf_token}


@app.get("/auth/csrf")
def get_csrf(user: AuthUser = Depends(require_user_no_csrf)):
    return {"csrf_token": user.csrf_token}


@app.post("/auth/verify-email")
def verify_email(payload: VerifyEmailRequest):
    connection = db()
    try:
        user_id = consume_one_time_token(connection, payload.token.strip(), "verify_email")
        if not user_id:
            log_audit(connection, "auth.verify_email", "denied", meta={"reason": "invalid_or_expired"})
            connection.commit()
            raise HTTPException(status_code=400, detail="Verification link is invalid or has expired.")
        connection.execute(
            "UPDATE users SET email_verified = 1, updated_at = ? WHERE id = ?",
            (fmt_dt(utc_now()), user_id),
        )
        log_audit(connection, "auth.verify_email", "success", user_id=user_id, resource_type="user", resource_id=user_id)
        connection.commit()
        return {"status": "verified"}
    finally:
        connection.close()


@app.post("/auth/resend-verification")
def resend_verification(user: AuthUser = Depends(require_user)):
    if user.email_verified:
        return {"status": "already_verified"}
    connection = db()
    try:
        raw = create_one_time_token(connection, user.id, "verify_email")
        log_audit(connection, "auth.resend_verification", "success", user_id=user.id)
        connection.commit()
    finally:
        connection.close()
    sent = send_auth_email(user.email, "verify_email", raw, _db_data_dir())
    return {"status": "sent" if sent else "unavailable"}


@app.post("/auth/forgot-password")
def forgot_password(payload: ForgotPasswordRequest):
    raw_identifier = (payload.user_id or payload.email or "").strip().lower()
    if not raw_identifier or len(raw_identifier) > 254:
        raise HTTPException(status_code=422, detail="Enter your User ID.")
    connection = db()
    try:
        row = connection.execute(
            "SELECT id, email FROM users WHERE username = ? OR email = ?",
            (raw_identifier, raw_identifier),
        ).fetchone()
        if row:
            raw = create_one_time_token(connection, row["id"], "reset_password")
            log_audit(connection, "auth.forgot_password", "success", user_id=row["id"])
            connection.commit()
            if not str(row["email"]).endswith("@id.jarvis.local"):
                send_auth_email(row["email"], "reset_password", raw, _db_data_dir())
        else:
            log_audit(connection, "auth.forgot_password", "success", meta={"matched": False})
            connection.commit()
    finally:
        connection.close()
    # Always return generic message to prevent ID enumeration
    return {"status": "ok", "message": "If an account exists for that ID, a password reset link has been prepared."}


@app.post("/auth/reset-password")
def reset_password(payload: ResetPasswordRequest):
    validate_password_policy(payload.new_password)
    connection = db()
    try:
        user_id = consume_one_time_token(connection, payload.token.strip(), "reset_password")
        if not user_id:
            log_audit(connection, "auth.reset_password", "denied", meta={"reason": "invalid_or_expired"})
            connection.commit()
            raise HTTPException(status_code=400, detail="Reset link is invalid or has expired.")
        now = fmt_dt(utc_now())
        connection.execute(
            """UPDATE users
               SET password_hash = ?, failed_login_count = 0, locked_until = NULL, updated_at = ?
               WHERE id = ?""",
            (hash_password(payload.new_password), now, user_id),
        )
        # Revoke ALL existing sessions upon password reset
        connection.execute(
            "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
            (now, user_id),
        )
        log_audit(connection, "auth.reset_password", "success", user_id=user_id, resource_type="user", resource_id=user_id)
        connection.commit()
        return {"status": "password_reset"}
    finally:
        connection.close()


# ============================================================
# Per-User Scoped Domain Record Queries
# ============================================================

def budget_record(row: sqlite3.Row) -> dict:
    item = dict(row)
    item.pop("user_id", None)
    item["amount"] = money_from_paise(item.pop("amount_paise"))
    return item


def recovery_record(row: sqlite3.Row) -> dict:
    item = dict(row)
    item.pop("user_id", None)
    data_dir = _db_data_dir()
    item["trigger"] = decrypt_field(item.get("trigger"), data_dir)
    item["notes"] = decrypt_field(item.get("notes"), data_dir)
    return item


def clean_row(row: sqlite3.Row) -> dict:
    item = dict(row)
    item.pop("user_id", None)
    return item


def budget_summary(user_id: str, month: str) -> dict:
    connection = db()
    try:
        totals = connection.execute(
            """SELECT
                 COALESCE(SUM(CASE WHEN transaction_type='income' THEN amount_paise ELSE 0 END),0) income,
                 COALESCE(SUM(CASE WHEN transaction_type='expense' THEN amount_paise ELSE 0 END),0) expenses,
                 COUNT(*) count
               FROM budget_transactions
               WHERE user_id=? AND substr(transaction_date,1,7)=?""",
            (user_id, month),
        ).fetchone()
        groups = connection.execute(
            """SELECT category, SUM(amount_paise) total
               FROM budget_transactions
               WHERE user_id=? AND transaction_type='expense' AND substr(transaction_date,1,7)=?
               GROUP BY category ORDER BY total DESC""",
            (user_id, month),
        ).fetchall()
        income = int(totals["income"])
        expenses = int(totals["expenses"])
        return {
            "month": month,
            "has_data": int(totals["count"]) > 0,
            "transaction_count": int(totals["count"]),
            "total_income": money_from_paise(income),
            "total_expenses": money_from_paise(expenses),
            "remaining_balance": money_from_paise(income - expenses),
            "expense_by_category": [
                {"category": r["category"], "total": money_from_paise(int(r["total"]))}
                for r in groups
            ],
        }
    finally:
        connection.close()


def get_productivity_summary_dict(user_id: str, log_date_str: str) -> dict:
    connection = db()
    try:
        totals = connection.execute(
            """SELECT COALESCE(SUM(duration_minutes),0) minutes,
                      COALESCE(SUM(tasks_completed),0) tasks,
                      COUNT(*) entries
               FROM activity_logs WHERE user_id=? AND log_date=?""",
            (user_id, log_date_str),
        ).fetchone()
        groups = connection.execute(
            """SELECT activity, category, SUM(duration_minutes) minutes,
                      SUM(tasks_completed) tasks
               FROM activity_logs WHERE user_id=? AND log_date=?
               GROUP BY activity, category ORDER BY minutes DESC""",
            (user_id, log_date_str),
        ).fetchall()
        return {
            "date": log_date_str,
            "has_data": int(totals["entries"]) > 0,
            "entry_count": int(totals["entries"]),
            "total_minutes": int(totals["minutes"]),
            "total_hours": round(int(totals["minutes"]) / 60, 2),
            "tasks_completed": int(totals["tasks"]),
            "activities": [dict(r) for r in groups],
        }
    finally:
        connection.close()


def get_overview_metrics_dict(user_id: str) -> dict:
    today_str = date.today().isoformat()
    current_month = today_str[:7]
    connection = db()
    try:
        b_totals = connection.execute(
            """SELECT
                 COALESCE(SUM(CASE WHEN transaction_type='income' THEN amount_paise ELSE 0 END),0) income,
                 COALESCE(SUM(CASE WHEN transaction_type='expense' THEN amount_paise ELSE 0 END),0) expenses
               FROM budget_transactions WHERE user_id=? AND substr(transaction_date,1,7)=?""",
            (user_id, current_month),
        ).fetchone()
        balance = money_from_paise(int(b_totals["income"]) - int(b_totals["expenses"]))

        a_count = connection.execute(
            "SELECT COUNT(*) FROM assignments WHERE user_id=? AND status != 'completed'",
            (user_id,),
        ).fetchone()[0]
        e_count = connection.execute(
            "SELECT COUNT(*) FROM events WHERE user_id=? AND event_date >= ?",
            (user_id, today_str),
        ).fetchone()[0]
        r_count = connection.execute(
            "SELECT COUNT(*) FROM recovery_logs WHERE user_id=? AND log_date = ?",
            (user_id, today_str),
        ).fetchone()[0]
        act_totals = connection.execute(
            "SELECT COALESCE(SUM(duration_minutes),0) FROM activity_logs WHERE user_id=? AND log_date = ?",
            (user_id, today_str),
        ).fetchone()[0]

        return {
            "current_month": current_month,
            "today": today_str,
            "monthly_balance": balance,
            "pending_assignments": int(a_count),
            "upcoming_events": int(e_count),
            "today_recovery_checkins": int(r_count),
            "today_focus_hours": round(int(act_totals) / 60, 2),
        }
    finally:
        connection.close()


# ============================================================
# Per-User + Per-Module Isolated Chat Memory
# ============================================================

def get_recent_messages(user_id: str, module_id: str, limit: int = HISTORY_TURN_LIMIT) -> list[dict[str, str]]:
    connection = db()
    try:
        rows = connection.execute(
            """SELECT role, content FROM chat_messages
               WHERE user_id = ? AND module_id = ?
               ORDER BY id DESC LIMIT ?""",
            (user_id, module_id, limit),
        ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]
    finally:
        connection.close()


def save_chat_turn(user_id: str, module_id: str, user_msg: str, assistant_msg: str) -> tuple[int, str]:
    connection = db()
    try:
        seed_user_threads(connection, user_id)
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        connection.execute(
            "INSERT INTO chat_messages (user_id, module_id, role, content, created_at) VALUES (?, ?, 'user', ?, ?)",
            (user_id, module_id, user_msg, now_iso),
        )
        cursor = connection.execute(
            "INSERT INTO chat_messages (user_id, module_id, role, content, created_at) VALUES (?, ?, 'assistant', ?, ?)",
            (user_id, module_id, assistant_msg, now_iso),
        )
        connection.execute(
            "UPDATE chat_threads SET updated_at = CURRENT_TIMESTAMP WHERE user_id = ? AND module_id = ?",
            (user_id, module_id),
        )
        connection.commit()
        return int(cursor.lastrowid or 0), now_iso
    finally:
        connection.close()


def fetch_module_records_slice(user_id: str, module_id: str) -> dict:
    """Load ONLY the active user's active module records."""
    if module_id == "budget":
        month = date.today().strftime("%Y-%m")
        summary = budget_summary(user_id, month)
        if not summary["has_data"]:
            return {}
        return {
            f"Summary for {month}": [
                f"Total Income: ₹{summary['total_income']:,.2f}",
                f"Total Expenses: ₹{summary['total_expenses']:,.2f}",
                f"Remaining Balance: ₹{summary['remaining_balance']:,.2f}",
            ],
            "Expense Categories": [
                f"{c['category']}: ₹{c['total']:,.2f}" for c in summary["expense_by_category"]
            ],
        }
    if module_id == "behaviour":
        today_str = date.today().isoformat()
        summary = get_productivity_summary_dict(user_id, today_str)
        if not summary["has_data"]:
            return {}
        return {
            f"Today's Activity ({today_str})": [
                f"Total Hours: {summary['total_hours']}h ({summary['total_minutes']} mins)",
                f"Tasks Completed: {summary['tasks_completed']}",
            ],
            "Activity Breakdown": [
                f"{a['activity']} ({a['category']}): {round(a['minutes']/60, 2)}h" for a in summary["activities"]
            ],
        }
    if module_id == "overview":
        metrics = get_overview_metrics_dict(user_id)
        return {
            "Executive Snapshot": [
                f"Monthly Net Balance: ₹{metrics['monthly_balance']:,.2f}",
                f"Pending Assignments: {metrics['pending_assignments']}",
                f"Upcoming Events: {metrics['upcoming_events']}",
                f"Today's Recovery Check-ins: {metrics['today_recovery_checkins']}",
                f"Today's Focus Hours: {metrics['today_focus_hours']}h",
            ]
        }

    connection = db()
    try:
        if module_id in ("assignments", "academics"):
            rows = connection.execute(
                """SELECT title, subject, due_date, priority, status
                   FROM assignments WHERE user_id=? AND status != 'completed'
                   ORDER BY due_date IS NULL, due_date ASC LIMIT 15""",
                (user_id,),
            ).fetchall()
            if not rows:
                return {}
            return {
                "Pending Assignments": [
                    f"{r['title']} ({r['subject'] or 'General'}) - Priority: {r['priority']} - Due: {r['due_date'] or 'None'} - Status: {r['status']}"
                    for r in rows
                ]
            }
        if module_id == "events":
            rows = connection.execute(
                """SELECT title, event_date, event_time, details
                   FROM events WHERE user_id=? AND event_date >= ?
                   ORDER BY event_date ASC, event_time ASC LIMIT 10""",
                (user_id, date.today().isoformat()),
            ).fetchall()
            if not rows:
                return {}
            return {
                "Upcoming Events": [
                    f"{r['title']} on {r['event_date']}" + (f" at {r['event_time']}" if r["event_time"] else "") + (f" ({r['details']})" if r["details"] else "")
                    for r in rows
                ]
            }
        if module_id == "recovery":
            rows = connection.execute(
                """SELECT habit, status, intensity, trigger, log_date
                   FROM recovery_logs WHERE user_id=?
                   ORDER BY log_date DESC, id DESC LIMIT 10""",
                (user_id,),
            ).fetchall()
            if not rows:
                return {}
            data_dir = _db_data_dir()
            items = []
            for r in rows:
                trig = decrypt_field(r["trigger"], data_dir)
                items.append(
                    f"{r['log_date']}: {r['habit']} - Status: {r['status']}"
                    + (f" (Intensity: {r['intensity']}/10)" if r["intensity"] is not None else "")
                    + (f" Trigger: {trig}" if trig else "")
                )
            return {"Recent Recovery Logs": items}
        if module_id == "assistant":
            name_row = connection.execute(
                "SELECT value FROM preferences WHERE user_id=? AND key='name'",
                (user_id,),
            ).fetchone()
            if name_row:
                return {"Profile": [f"User Name: {name_row[0]}"]}
            return {}
        return {}
    finally:
        connection.close()


def is_record_query(module_id: str, message: str) -> bool:
    text = message.lower().strip()
    patterns = {
        "budget": (
            "audit my monthly budget", "audit my budget", "budget summary",
            "show my budget", "show budget", "monthly expenses", "my expenses",
            "my income", "list transactions", "show transactions",
            "how much have i spent", "how much did i spend", "spending summary",
            "budget records", "what is my balance", "remaining balance", "my balance",
        ),
        "events": (
            "show all events", "show my events", "show events", "list events",
            "what events", "which events", "saved events", "upcoming events",
            "events in the database", "events in database", "event database",
            "retrieve events",
        ),
        "assignments": (
            "show my assignments", "show all assignments", "list assignments",
            "pending assignments", "what assignments", "which assignments",
            "my assignments", "due assignments", "upcoming deadlines",
            "check my assignments", "assignment list", "check my pending assignments",
        ),
        "academics": (
            "show my assignments", "show all assignments", "list assignments",
            "pending assignments", "what assignments", "which assignments",
            "my assignments", "due assignments", "upcoming deadlines",
            "check my assignments", "assignment list", "check my pending assignments",
        ),
        "behaviour": (
            "analyse my daily productivity", "analyze my daily productivity",
            "my daily productivity", "daily productivity", "productivity summary",
            "activity logs", "activity summary", "time logged", "my activities",
            "review my productivity", "show my activity", "how much time did i spend",
        ),
        "recovery": (
            "show my recovery", "list recovery", "recent recovery",
            "recovery records", "recovery check-ins", "recovery check ins",
            "recovery logs", "recovery history", "my recovery records", "track my recovery",
        ),
        "overview": (
            "status", "overview", "executive summary", "dashboard summary", "how am i doing",
            "summary of all areas", "what's pending", "briefing",
        ),
        "assistant": (
            "who are you", "what can you do", "what can you help me with",
        ),
    }
    return any(phrase in text for phrase in patterns.get(module_id, ()))


# ============================================================
# Health & Service Info
# ============================================================

@app.get("/")
def home():
    return {
        "assistant": APP_NAME,
        "status": "online",
        "architecture": "multi-user-isolated",
        "modules": sorted(ALLOWED_MODULES),
    }


@app.get("/health")
def health():
    connection = db()
    try:
        connection.execute("SELECT 1")
    finally:
        connection.close()
    return {
        "status": "healthy",
        "assistant": APP_NAME,
        "database": "connected",
        "modules": sorted(ALLOWED_MODULES),
        "isolation": "per-user-and-module",
    }


# ============================================================
# Chat Execution & Streaming (Per-User & Per-Module Isolated)
# ============================================================

async def execute_isolated_chat(user_id: str, module_id: str, message: str) -> dict:
    mod_id = validate_module_id(module_id)
    message = sanitize_user_text(message, max_len=4000)
    if not message:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    has_history = bool(get_recent_messages(user_id, mod_id, limit=1))
    pre = precheck(message, module_id=mod_id, has_history=has_history)
    if pre is not None:
        reply, keep = pre
        created_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        msg_id = 0
        if keep:
            msg_id, created_at = save_chat_turn(user_id, mod_id, message, reply)
        return {
            "id": msg_id,
            "module_id": mod_id,
            "assistant": APP_NAME,
            "allowed": True,
            "reply": reply,
            "created_at": created_at,
            "role": "assistant",
            "source": "guard",
        }

    if is_record_query(mod_id, message):
        if mod_id == "budget":
            summary = budget_summary(user_id, date.today().strftime("%Y-%m"))
            if not summary["has_data"]:
                reply = f"There are no budget transactions saved for {summary['month']}. Add real income and expense records before asking for an audit."
            else:
                lines = [
                    f"Income: ₹{summary['total_income']:,.2f}",
                    f"Expenses: ₹{summary['total_expenses']:,.2f}",
                    f"Balance: ₹{summary['remaining_balance']:,.2f}",
                ]
                if summary["expense_by_category"]:
                    lines.append("Spending by category:")
                    lines.extend(f"• {r['category']}: ₹{r['total']:,.2f}" for r in summary["expense_by_category"])
                lines.append("Calculated only from records saved in your JARVIS database.")
                reply = "\n".join(lines)
            msg_id, created_at = save_chat_turn(user_id, mod_id, message, reply)
            return {"id": msg_id, "module_id": mod_id, "assistant": APP_NAME, "allowed": True, "reply": reply, "created_at": created_at, "role": "assistant", "budget": summary}

        if mod_id in ("assignments", "academics"):
            connection = db()
            try:
                assignments = [clean_row(r) for r in connection.execute(
                    "SELECT * FROM assignments WHERE user_id=? AND status != 'completed' ORDER BY due_date IS NULL, due_date ASC, id DESC",
                    (user_id,),
                ).fetchall()]
            finally:
                connection.close()
            if assignments:
                lines = [f"• {a['title']} ({a.get('subject') or 'General'}) — {a['status']} — due {a['due_date'] or 'no deadline set'}" for a in assignments]
                reply = "Your saved pending assignments:\n" + "\n".join(lines)
            else:
                reply = "There are no pending assignments saved in your database. Add your coursework and deadlines in Assignments."
            msg_id, created_at = save_chat_turn(user_id, mod_id, message, reply)
            return {"id": msg_id, "module_id": mod_id, "assistant": APP_NAME, "allowed": True, "reply": reply, "created_at": created_at, "role": "assistant", "assignments": assignments}

        if mod_id == "events":
            connection = db()
            try:
                events = [clean_row(r) for r in connection.execute(
                    "SELECT * FROM events WHERE user_id=? ORDER BY event_date ASC, event_time ASC, id ASC",
                    (user_id,),
                ).fetchall()]
            finally:
                connection.close()
            if events:
                lines = [f"• {e['title']} — {e['event_date']}" + (f" at {e['event_time']}" if e["event_time"] else "") for e in events]
                reply = "Saved events:\n" + "\n".join(lines)
            else:
                reply = "There are no events saved in your database yet. I won't invent any."
            msg_id, created_at = save_chat_turn(user_id, mod_id, message, reply)
            return {"id": msg_id, "module_id": mod_id, "assistant": APP_NAME, "allowed": True, "reply": reply, "created_at": created_at, "role": "assistant", "events": events}

        if mod_id == "recovery":
            connection = db()
            try:
                logs = [recovery_record(r) for r in connection.execute(
                    "SELECT * FROM recovery_logs WHERE user_id=? ORDER BY log_date DESC, id DESC LIMIT 10",
                    (user_id,),
                ).fetchall()]
            finally:
                connection.close()
            if not logs:
                reply = "I don't have any recovery records saved yet. You can record a check-in in the Recovery workspace."
            else:
                counts: dict[str, int] = {}
                for item in logs:
                    counts[item["status"]] = counts.get(item["status"], 0) + 1
                reply = "Your recent saved check-ins: " + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) + ". This is a record summary, not a clinical assessment."
            msg_id, created_at = save_chat_turn(user_id, mod_id, message, reply)
            return {"id": msg_id, "module_id": mod_id, "assistant": APP_NAME, "allowed": True, "reply": reply, "created_at": created_at, "role": "assistant", "recovery_logs": logs}

        if mod_id == "behaviour":
            summary = get_productivity_summary_dict(user_id, date.today().isoformat())
            if not summary["has_data"]:
                reply = "I don't have activity records for today yet. Add your actual activities and durations in Behaviour Insights before I analyse your day."
            else:
                reply = (
                    f"Today's saved activity: {summary['total_hours']} hours across {summary['entry_count']} records; "
                    f"{summary['tasks_completed']} tasks marked completed."
                )
                for item in summary["activities"]:
                    reply += f"\n• {item['activity']}: {round(item['minutes']/60, 2)} hours"
            msg_id, created_at = save_chat_turn(user_id, mod_id, message, reply)
            return {"id": msg_id, "module_id": mod_id, "assistant": APP_NAME, "allowed": True, "reply": reply, "created_at": created_at, "role": "assistant", "productivity": summary}

        if mod_id == "overview":
            metrics = get_overview_metrics_dict(user_id)
            reply = (
                f"Executive Briefing ({metrics['today']}):\n"
                f"• Monthly Net Balance: ₹{metrics['monthly_balance']:,.2f}\n"
                f"• Pending Assignments: {metrics['pending_assignments']}\n"
                f"• Upcoming Events: {metrics['upcoming_events']}\n"
                f"• Today's Recovery Check-ins: {metrics['today_recovery_checkins']}\n"
                f"• Today's Focus Hours: {metrics['today_focus_hours']}h\n"
                f"All metrics are sourced directly from your isolated JARVIS workspace records."
            )
            msg_id, created_at = save_chat_turn(user_id, mod_id, message, reply)
            return {"id": msg_id, "module_id": mod_id, "assistant": APP_NAME, "allowed": True, "reply": reply, "created_at": created_at, "role": "assistant", "overview": metrics}

        if mod_id == "assistant":
            reply = "I am JARVIS, your private personal assistant, specially configured by PUNITH J for budgeting, assignments, events, recovery, and productivity. This is your general conversation tab with its own isolated memory."
            msg_id, created_at = save_chat_turn(user_id, mod_id, message, reply)
            return {"id": msg_id, "module_id": mod_id, "assistant": APP_NAME, "allowed": True, "reply": reply, "created_at": created_at, "role": "assistant"}

    # Step 3: Local Ollama AI Runtime (isolated user & module slice)
    records_slice = fetch_module_records_slice(user_id, mod_id)
    records_block = format_module_records(mod_id, records_slice)
    module_history = get_recent_messages(user_id, mod_id, limit=HISTORY_TURN_LIMIT)

    prompt_content = MODULE_SYSTEM_PROMPTS.get(mod_id, MODULE_SYSTEM_PROMPTS["overview"]) + "\n" + SECURITY_SYSTEM_RULES
    messages = [{"role": "system", "content": prompt_content}]
    if records_slice:
        messages.append({"role": "user", "content": records_block})
        messages.append({"role": "assistant", "content": "Noted. I will treat those records strictly as reference data."})
    messages.extend(module_history)
    messages.append({"role": "user", "content": message})

    try:
        client = _get_http_client()
        response = await client.post(
            OLLAMA_CHAT_URL,
            json={
                "model": MODEL,
                "messages": messages,
                "stream": False,
                "keep_alive": OLLAMA_KEEP_ALIVE,
                "options": {"num_predict": 200, "num_ctx": 2048, "temperature": 0.25},
            },
        )
        response.raise_for_status()
        result = response.json()
        raw_reply = result.get("message", {}).get("content", "I couldn't form a response. Please try again.")
        reply, keep = scrub(raw_reply, module_id=mod_id)
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail=f"Local AI timed out for module '{mod_id}'. Please retry.")
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="The local AI service is offline or unreachable.")

    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    msg_id = 0
    if keep:
        msg_id, created_at = save_chat_turn(user_id, mod_id, message, reply)

    return {
        "id": msg_id,
        "module_id": mod_id,
        "assistant": APP_NAME,
        "allowed": True,
        "reply": reply,
        "created_at": created_at,
        "role": "assistant",
    }


async def stream_isolated_chat(user_id: str, module_id: str, message: str):
    mod_id = validate_module_id(module_id)
    message = sanitize_user_text(message, max_len=4000)
    if not message:
        yield "data: " + json.dumps({"error": "Message cannot be empty."}) + "\n\n"
        return

    has_history = bool(get_recent_messages(user_id, mod_id, limit=1))
    pre = precheck(message, module_id=mod_id, has_history=has_history)
    if pre is not None or is_record_query(mod_id, message):
        result = await execute_isolated_chat(user_id, mod_id, message)
        reply = result.get("reply", "")
        yield "data: " + json.dumps({"delta": reply}) + "\n\n"
        yield "data: " + json.dumps({"done": True, "id": result.get("id", 0), "created_at": result.get("created_at", "")}) + "\n\n"
        yield "data: [DONE]\n\n"
        return

    records_slice = fetch_module_records_slice(user_id, mod_id)
    records_block = format_module_records(mod_id, records_slice)
    module_history = get_recent_messages(user_id, mod_id, limit=HISTORY_TURN_LIMIT)

    prompt_content = MODULE_SYSTEM_PROMPTS.get(mod_id, MODULE_SYSTEM_PROMPTS["overview"]) + "\n" + SECURITY_SYSTEM_RULES
    ollama_messages = [{"role": "system", "content": prompt_content}]
    if records_slice:
        ollama_messages.append({"role": "user", "content": records_block})
        ollama_messages.append({"role": "assistant", "content": "Noted. I will treat those records strictly as reference data."})
    ollama_messages.extend(module_history)
    ollama_messages.append({"role": "user", "content": message})

    full_reply_parts: list[str] = []
    emitted_len = 0
    aborted_by_guard = False
    final_reply = ""
    keep = True
    try:
        client = _get_http_client()
        async with client.stream(
            "POST",
            OLLAMA_CHAT_URL,
            json={
                "model": MODEL,
                "messages": ollama_messages,
                "stream": True,
                "keep_alive": OLLAMA_KEEP_ALIVE,
                "options": {"num_predict": 200, "num_ctx": 2048, "temperature": 0.25},
            },
        ) as resp:
            resp.raise_for_status()
            async for raw_line in resp.aiter_lines():
                raw_line = raw_line.strip()
                if not raw_line:
                    continue
                try:
                    chunk = json.loads(raw_line)
                except json.JSONDecodeError:
                    continue
                token = chunk.get("message", {}).get("content", "")
                if token:
                    full_reply_parts.append(token)
                    accumulated = "".join(full_reply_parts)

                    if not is_safe_prefix_for_stream(accumulated, module_id=mod_id):
                        final_reply, keep = scrub(accumulated, module_id=mod_id)
                        if emitted_len == 0:
                            yield "data: " + json.dumps({"delta": final_reply}) + "\n\n"
                        else:
                            yield "data: " + json.dumps({"replace": final_reply}) + "\n\n"
                        aborted_by_guard = True
                        break

                    safe_end = len(accumulated) - STREAM_LOOKAHEAD_CHARS
                    if safe_end > emitted_len:
                        cut = accumulated.rfind(" ", emitted_len, safe_end)
                        if cut == -1:
                            cut = accumulated.rfind("\n", emitted_len, safe_end)
                        if cut > emitted_len:
                            delta = accumulated[emitted_len:cut]
                            yield "data: " + json.dumps({"delta": delta}) + "\n\n"
                            emitted_len = cut
                if chunk.get("done"):
                    break
    except httpx.TimeoutException:
        yield "data: " + json.dumps({"error": f"Local AI timed out for '{mod_id}'. Please retry."}) + "\n\n"
        yield "data: [DONE]\n\n"
        return
    except httpx.HTTPError:
        yield "data: " + json.dumps({"error": "The local AI service is offline or unreachable."}) + "\n\n"
        yield "data: [DONE]\n\n"
        return

    if not aborted_by_guard:
        raw_reply = "".join(full_reply_parts)
        final_reply, keep = scrub(raw_reply, module_id=mod_id)
        if not keep:
            if emitted_len == 0:
                yield "data: " + json.dumps({"delta": final_reply}) + "\n\n"
            else:
                yield "data: " + json.dumps({"replace": final_reply}) + "\n\n"
        elif len(final_reply) > emitted_len:
            yield "data: " + json.dumps({"delta": final_reply[emitted_len:]}) + "\n\n"

    msg_id = 0
    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if keep and final_reply:
        msg_id, created_at = save_chat_turn(user_id, mod_id, message, final_reply)

    yield "data: " + json.dumps({"done": True, "id": msg_id, "created_at": created_at}) + "\n\n"
    yield "data: [DONE]\n\n"


SSE_HEADERS = {
    "Cache-Control": "no-cache, no-store",
    "X-Accel-Buffering": "no",
}


@app.post("/chat/{module_id}")
async def chat_module(payload: ChatRequest, module_id: str = FastPath(...), user: AuthUser = Depends(require_user)):
    return await execute_isolated_chat(user.id, module_id, payload.message)


@app.post("/chat/{module_id}/stream")
async def chat_module_stream(payload: ChatRequest, module_id: str = FastPath(...), user: AuthUser = Depends(require_user)):
    return StreamingResponse(stream_isolated_chat(user.id, module_id, payload.message), media_type="text/event-stream", headers=SSE_HEADERS)


@app.post("/api/modules/{module_id}/threads/{thread_id}/stream")
async def api_thread_stream(payload: ChatRequest, module_id: str, thread_id: str = "main", user: AuthUser = Depends(require_user)):
    validate_thread_id(thread_id)
    return StreamingResponse(stream_isolated_chat(user.id, module_id, payload.message), media_type="text/event-stream", headers=SSE_HEADERS)


@app.websocket("/ws")
@app.websocket("/ws/{module_id}")
async def websocket_chat_endpoint(websocket: WebSocket, module_id: str = "overview"):
    origin = websocket.headers.get("origin")
    if origin and not _is_origin_allowed(origin):
        await websocket.close(code=4403, reason="Origin not allowed.")
        return

    raw_token, method = extract_raw_token(websocket.cookies, websocket.headers.get("authorization", ""))
    if not raw_token:
        await websocket.close(code=4401, reason="Authentication required.")
        return

    connection = db()
    try:
        user = lookup_session(connection, raw_token, method)
        connection.commit()
    finally:
        connection.close()
    if user is None:
        await websocket.close(code=4401, reason="Session expired or invalid.")
        return

    try:
        safe_default_module = validate_module_id(module_id)
    except HTTPException:
        await websocket.close(code=4400, reason="Invalid module_id.")
        return

    await websocket.accept()
    try:
        await websocket.send_json({"type": "connected", "status": "online", "module_id": safe_default_module, "assistant": APP_NAME})
        while True:
            raw_text = await websocket.receive_text()
            if len(raw_text.encode("utf-8")) > MAX_REQUEST_BYTES:
                await websocket.send_json({"type": "error", "error": "Payload is too large."})
                continue
            try:
                data = json.loads(raw_text)
            except json.JSONDecodeError:
                data = {"message": raw_text}

            if not isinstance(data, dict):
                await websocket.send_json({"type": "error", "error": "Expected a JSON object payload."})
                continue
            if data.get("type", "chat") == "ping":
                await websocket.send_json({"type": "pong"})
                continue

            raw_target_module = data.get("module_id", safe_default_module)
            if not isinstance(raw_target_module, str):
                await websocket.send_json({"type": "error", "error": "module_id must be a string."})
                continue
            try:
                target_module = validate_module_id(raw_target_module)
            except HTTPException as exc:
                await websocket.send_json({"type": "error", "error": str(exc.detail)})
                continue

            user_msg = data.get("message", "")
            if not isinstance(user_msg, str) or not user_msg.strip():
                await websocket.send_json({"type": "error", "error": "Message cannot be empty."})
                continue
            if len(user_msg) > 4000:
                await websocket.send_json({"type": "error", "error": "Message cannot exceed 4000 characters."})
                continue

            async for sse_chunk in stream_isolated_chat(user.id, target_module, user_msg.strip()):
                if sse_chunk.startswith("data: "):
                    body = sse_chunk[6:].strip()
                    if body == "[DONE]":
                        await websocket.send_json({"type": "done"})
                    else:
                        try:
                            parsed = json.loads(body)
                        except json.JSONDecodeError:
                            continue
                        if "delta" in parsed:
                            await websocket.send_json({"type": "delta", "token": parsed["delta"]})
                        elif "replace" in parsed:
                            await websocket.send_json({"type": "replace", "content": parsed["replace"]})
                        elif "done" in parsed:
                            await websocket.send_json({"type": "meta", **parsed})
                        elif "error" in parsed:
                            await websocket.send_json({"type": "error", "error": parsed["error"]})
    except WebSocketDisconnect:
        return
    except Exception:
        await websocket.close(code=1011, reason="Internal server error.")
        return


def fetch_module_chat_messages(user_id: str, module_id: str, limit: int = 100) -> dict:
    mod_id = validate_module_id(module_id)
    connection = db()
    try:
        rows = connection.execute(
            """SELECT id, module_id, role, content, created_at
               FROM chat_messages
               WHERE user_id = ? AND module_id = ?
               ORDER BY id ASC LIMIT ?""",
            (user_id, mod_id, int(limit)),
        ).fetchall()
        return {"module_id": mod_id, "messages": [dict(r) for r in rows]}
    finally:
        connection.close()


def do_reset_module_chat(user_id: str, module_id: str) -> dict:
    mod_id = validate_module_id(module_id)
    connection = db()
    try:
        cursor = connection.execute("DELETE FROM chat_messages WHERE user_id = ? AND module_id = ?", (user_id, mod_id))
        connection.execute("UPDATE chat_threads SET updated_at = CURRENT_TIMESTAMP WHERE user_id = ? AND module_id = ?", (user_id, mod_id))
        log_audit(connection, "chat.reset", "success", user_id=user_id, resource_type="chat_thread", resource_id=mod_id)
        connection.commit()
        return {
            "status": "success",
            "module_id": mod_id,
            "deleted_count": cursor.rowcount,
            "message": f"Isolated conversation memory for '{mod_id}' cleared.",
        }
    finally:
        connection.close()


@app.get("/chat/{module_id}/messages")
def get_module_chat_messages(module_id: str = FastPath(...), limit: int = Query(default=100, ge=1, le=500), user: AuthUser = Depends(require_user)):
    return fetch_module_chat_messages(user.id, module_id=module_id, limit=limit)


@app.post("/chat/{module_id}/reset")
def reset_module_chat(module_id: str = FastPath(...), user: AuthUser = Depends(require_user)):
    return do_reset_module_chat(user.id, module_id=module_id)


@app.get("/api/modules/{module_id}/threads/{thread_id}/messages")
def get_thread_messages(module_id: str, thread_id: str = "main", limit: int = Query(default=100, ge=1, le=500), user: AuthUser = Depends(require_user)):
    validate_thread_id(thread_id)
    return fetch_module_chat_messages(user.id, module_id=module_id, limit=limit)


@app.post("/api/modules/{module_id}/threads/{thread_id}/chat")
async def post_thread_chat(payload: ChatRequest, module_id: str, thread_id: str = "main", user: AuthUser = Depends(require_user)):
    validate_thread_id(thread_id)
    return await execute_isolated_chat(user.id, module_id, payload.message)


@app.delete("/api/modules/{module_id}/threads/{thread_id}")
def delete_thread(module_id: str, thread_id: str = "main", user: AuthUser = Depends(require_user)):
    validate_thread_id(thread_id)
    return do_reset_module_chat(user.id, module_id=module_id)


@app.post("/chat")
async def chat_legacy(payload: ChatRequest, user: AuthUser = Depends(require_user)):
    message = payload.message.strip()
    detected = "overview"
    text = message.lower()
    for domain, kws in DOMAIN_KEYWORDS.items():
        if any(kw in text for kw in kws):
            detected = domain
            break
    return await execute_isolated_chat(user.id, detected, message)


@app.post("/reset")
def reset_all_chats(user: AuthUser = Depends(require_user)):
    connection = db()
    try:
        connection.execute("DELETE FROM chat_messages WHERE user_id = ?", (user.id,))
        log_audit(connection, "chat.reset_all", "success", user_id=user.id)
        connection.commit()
        return {"status": "success", "message": "All your module chat histories cleared."}
    finally:
        connection.close()


# ============================================================
# Per-User Scoped Domain CRUD Endpoints
# ============================================================

@app.get("/modules/{module_id}/records")
def get_module_records(module_id: str = FastPath(...), user: AuthUser = Depends(require_user)):
    mod_id = validate_module_id(module_id)
    if mod_id == "budget":
        month = date.today().strftime("%Y-%m")
        summary = budget_summary(user.id, month)
        connection = db()
        try:
            txs = [budget_record(r) for r in connection.execute(
                "SELECT * FROM budget_transactions WHERE user_id=? ORDER BY transaction_date DESC, id DESC LIMIT 50",
                (user.id,),
            ).fetchall()]
        finally:
            connection.close()
        return {"module_id": mod_id, "summary": summary, "transactions": txs}

    if mod_id == "behaviour":
        summary = get_productivity_summary_dict(user.id, date.today().isoformat())
        connection = db()
        try:
            logs = [clean_row(r) for r in connection.execute(
                "SELECT * FROM activity_logs WHERE user_id=? ORDER BY log_date DESC, id DESC LIMIT 50",
                (user.id,),
            ).fetchall()]
        finally:
            connection.close()
        return {"module_id": mod_id, "summary": summary, "logs": logs}

    if mod_id == "overview":
        return {"module_id": mod_id, "metrics": get_overview_metrics_dict(user.id)}

    if mod_id == "assistant":
        return {"module_id": mod_id, "status": "active"}

    connection = db()
    try:
        if mod_id in ("assignments", "academics"):
            rows = connection.execute(
                "SELECT * FROM assignments WHERE user_id=? ORDER BY due_date IS NULL, due_date ASC, id DESC",
                (user.id,),
            ).fetchall()
            return {"module_id": mod_id, "assignments": [clean_row(r) for r in rows]}
        if mod_id == "events":
            rows = connection.execute(
                "SELECT * FROM events WHERE user_id=? ORDER BY event_date ASC, event_time ASC, id ASC",
                (user.id,),
            ).fetchall()
            return {"module_id": mod_id, "events": [clean_row(r) for r in rows]}
        if mod_id == "recovery":
            rows = connection.execute(
                "SELECT * FROM recovery_logs WHERE user_id=? ORDER BY log_date DESC, id DESC LIMIT 50",
                (user.id,),
            ).fetchall()
            return {"module_id": mod_id, "logs": [recovery_record(r) for r in rows]}
    finally:
        connection.close()
    raise HTTPException(status_code=400, detail="Unhandled module")


@app.get("/overview/summary")
def get_overview_summary(user: AuthUser = Depends(require_user)):
    return {"metrics": get_overview_metrics_dict(user.id)}


@app.get("/budget/summary")
def get_budget_summary(month: str | None = Query(default=None), user: AuthUser = Depends(require_user)):
    return budget_summary(user.id, validate_month(month))


@app.get("/budget/transactions")
def get_budget_transactions(month: str | None = Query(default=None), user: AuthUser = Depends(require_user)):
    connection = db()
    try:
        if month:
            selected = validate_month(month)
            rows = connection.execute(
                """SELECT * FROM budget_transactions WHERE user_id=? AND substr(transaction_date,1,7)=?
                   ORDER BY transaction_date DESC, id DESC""",
                (user.id, selected),
            ).fetchall()
        else:
            selected = None
            rows = connection.execute(
                "SELECT * FROM budget_transactions WHERE user_id=? ORDER BY transaction_date DESC, id DESC",
                (user.id,),
            ).fetchall()
        records = [budget_record(r) for r in rows]
        return {"transactions": records, "count": len(records), "month": selected}
    finally:
        connection.close()


@app.post("/budget/transactions", status_code=201)
def create_budget_transaction(payload: BudgetCreate, user: AuthUser = Depends(require_user)):
    category = payload.category.strip()
    if not category:
        raise HTTPException(status_code=422, detail="Category cannot be blank.")
    amount_paise = money_to_paise(payload.amount)
    connection = db()
    try:
        cursor = connection.execute(
            """INSERT INTO budget_transactions
               (user_id, transaction_type, amount_paise, category, description, transaction_date)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                user.id,
                payload.transaction_type,
                amount_paise,
                category,
                payload.description.strip() if payload.description else None,
                date_value(payload.transaction_date),
            ),
        )
        connection.commit()
        row = connection.execute(
            "SELECT * FROM budget_transactions WHERE id=? AND user_id=?",
            (cursor.lastrowid, user.id),
        ).fetchone()
        return {"status": "saved", "transaction": budget_record(row)}
    finally:
        connection.close()


@app.delete("/budget/transactions/{transaction_id}")
def delete_budget_transaction(transaction_id: int = FastPath(..., gt=0), user: AuthUser = Depends(require_user)):
    connection = db()
    try:
        cursor = connection.execute(
            "DELETE FROM budget_transactions WHERE id=? AND user_id=?",
            (transaction_id, user.id),
        )
        if cursor.rowcount == 0:
            log_audit(connection, "budget.delete", "denied", user_id=user.id, resource_type="budget_transaction", resource_id=transaction_id)
            connection.commit()
            raise HTTPException(status_code=404, detail="Transaction not found.")
        log_audit(connection, "budget.delete", "success", user_id=user.id, resource_type="budget_transaction", resource_id=transaction_id)
        connection.commit()
        return {"status": "deleted", "id": transaction_id}
    finally:
        connection.close()


@app.get("/events")
def get_events(user: AuthUser = Depends(require_user)):
    connection = db()
    try:
        rows = connection.execute(
            "SELECT * FROM events WHERE user_id=? ORDER BY event_date ASC, event_time ASC, id ASC",
            (user.id,),
        ).fetchall()
        events = [clean_row(r) for r in rows]
        return {"events": events, "count": len(events)}
    finally:
        connection.close()


@app.post("/events", status_code=201)
def create_event(payload: EventCreate, user: AuthUser = Depends(require_user)):
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="Event title cannot be blank.")
    event_time = (payload.event_time.strip() or None) if payload.event_time else None
    connection = db()
    try:
        cursor = connection.execute(
            "INSERT INTO events(user_id, title, event_date, event_time, details) VALUES(?, ?, ?, ?, ?)",
            (user.id, title, date_value(payload.event_date), event_time, payload.details.strip() if payload.details else None),
        )
        connection.commit()
        row = connection.execute("SELECT * FROM events WHERE id=? AND user_id=?", (cursor.lastrowid, user.id)).fetchone()
        return {"status": "saved", "event": clean_row(row)}
    finally:
        connection.close()


@app.delete("/events/{event_id}")
def delete_event(event_id: int = FastPath(..., gt=0), user: AuthUser = Depends(require_user)):
    connection = db()
    try:
        cursor = connection.execute("DELETE FROM events WHERE id=? AND user_id=?", (event_id, user.id))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Event not found.")
        log_audit(connection, "event.delete", "success", user_id=user.id, resource_type="event", resource_id=event_id)
        connection.commit()
        return {"status": "deleted", "id": event_id}
    finally:
        connection.close()


@app.get("/assignments")
def get_assignments(status: str | None = Query(default=None), user: AuthUser = Depends(require_user)):
    allowed = {"pending", "in_progress", "completed"}
    if status and status not in allowed:
        raise HTTPException(status_code=400, detail="Invalid assignment status.")
    connection = db()
    try:
        if status:
            rows = connection.execute(
                "SELECT * FROM assignments WHERE user_id=? AND status=? ORDER BY due_date IS NULL, due_date ASC, id DESC",
                (user.id, status),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM assignments WHERE user_id=? ORDER BY due_date IS NULL, due_date ASC, id DESC",
                (user.id,),
            ).fetchall()
        records = [clean_row(r) for r in rows]
        return {"assignments": records, "count": len(records)}
    finally:
        connection.close()


@app.post("/assignments", status_code=201)
def create_assignment(payload: AssignmentCreate, user: AuthUser = Depends(require_user)):
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="Assignment title cannot be blank.")
    connection = db()
    try:
        cursor = connection.execute(
            """INSERT INTO assignments(user_id, title, subject, due_date, priority, description)
               VALUES(?, ?, ?, ?, ?, ?)""",
            (
                user.id,
                title,
                payload.subject.strip() if payload.subject else None,
                date_value(payload.due_date) if payload.due_date else None,
                payload.priority,
                payload.description.strip() if payload.description else None,
            ),
        )
        connection.commit()
        row = connection.execute("SELECT * FROM assignments WHERE id=? AND user_id=?", (cursor.lastrowid, user.id)).fetchone()
        return {"status": "saved", "assignment": clean_row(row)}
    finally:
        connection.close()


@app.patch("/assignments/{assignment_id}")
def update_assignment(payload: AssignmentUpdate, assignment_id: int = FastPath(..., gt=0), user: AuthUser = Depends(require_user)):
    connection = db()
    try:
        cursor = connection.execute(
            "UPDATE assignments SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=?",
            (payload.status, assignment_id, user.id),
        )
        connection.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Assignment not found.")
        row = connection.execute("SELECT * FROM assignments WHERE id=? AND user_id=?", (assignment_id, user.id)).fetchone()
        return {"status": "updated", "assignment": clean_row(row)}
    finally:
        connection.close()


@app.delete("/assignments/{assignment_id}")
def delete_assignment(assignment_id: int = FastPath(..., gt=0), user: AuthUser = Depends(require_user)):
    connection = db()
    try:
        cursor = connection.execute("DELETE FROM assignments WHERE id=? AND user_id=?", (assignment_id, user.id))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Assignment not found.")
        log_audit(connection, "assignment.delete", "success", user_id=user.id, resource_type="assignment", resource_id=assignment_id)
        connection.commit()
        return {"status": "deleted", "id": assignment_id}
    finally:
        connection.close()


@app.get("/productivity/summary")
def get_productivity_summary(log_date: date | None = Query(default=None), user: AuthUser = Depends(require_user)):
    return get_productivity_summary_dict(user.id, date_value(log_date or date.today()))


@app.get("/activity-logs")
def get_activity_logs(log_date: date | None = Query(default=None), user: AuthUser = Depends(require_user)):
    connection = db()
    try:
        if log_date:
            rows = connection.execute(
                "SELECT * FROM activity_logs WHERE user_id=? AND log_date=? ORDER BY id DESC",
                (user.id, date_value(log_date)),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM activity_logs WHERE user_id=? ORDER BY log_date DESC, id DESC LIMIT 100",
                (user.id,),
            ).fetchall()
        records = [clean_row(r) for r in rows]
        return {"logs": records, "count": len(records)}
    finally:
        connection.close()


@app.post("/activity-logs", status_code=201)
def create_activity_log(payload: ActivityCreate, user: AuthUser = Depends(require_user)):
    activity = payload.activity.strip()
    if not activity:
        raise HTTPException(status_code=422, detail="Activity cannot be blank.")
    connection = db()
    try:
        cursor = connection.execute(
            """INSERT INTO activity_logs(user_id, activity, category, duration_minutes, tasks_completed, log_date, notes)
               VALUES(?, ?, ?, ?, ?, ?, ?)""",
            (
                user.id,
                activity,
                payload.category.strip() or "general",
                payload.duration_minutes,
                payload.tasks_completed,
                date_value(payload.log_date),
                payload.notes.strip() if payload.notes else None,
            ),
        )
        connection.commit()
        row = connection.execute("SELECT * FROM activity_logs WHERE id=? AND user_id=?", (cursor.lastrowid, user.id)).fetchone()
        return {"status": "saved", "log": clean_row(row)}
    finally:
        connection.close()


@app.delete("/activity-logs/{log_id}")
def delete_activity_log(log_id: int = FastPath(..., gt=0), user: AuthUser = Depends(require_user)):
    connection = db()
    try:
        cursor = connection.execute("DELETE FROM activity_logs WHERE id=? AND user_id=?", (log_id, user.id))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Activity log not found.")
        log_audit(connection, "activity.delete", "success", user_id=user.id, resource_type="activity_log", resource_id=log_id)
        connection.commit()
        return {"status": "deleted", "id": log_id}
    finally:
        connection.close()


@app.get("/recovery/logs")
def get_recovery_logs(log_date: date | None = Query(default=None), user: AuthUser = Depends(require_user)):
    connection = db()
    try:
        if log_date:
            rows = connection.execute(
                "SELECT * FROM recovery_logs WHERE user_id=? AND log_date=? ORDER BY id DESC",
                (user.id, date_value(log_date)),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM recovery_logs WHERE user_id=? ORDER BY log_date DESC, id DESC LIMIT 100",
                (user.id,),
            ).fetchall()
        records = [recovery_record(r) for r in rows]
        return {"logs": records, "count": len(records)}
    finally:
        connection.close()


@app.post("/recovery/logs", status_code=201)
def create_recovery_log(payload: RecoveryCreate, user: AuthUser = Depends(require_user)):
    habit = payload.habit.strip()
    if not habit:
        raise HTTPException(status_code=422, detail="Habit cannot be blank.")
    data_dir = _db_data_dir()
    enc_trigger = encrypt_field(payload.trigger.strip(), data_dir) if payload.trigger else None
    enc_notes = encrypt_field(payload.notes.strip(), data_dir) if payload.notes else None
    connection = db()
    try:
        cursor = connection.execute(
            """INSERT INTO recovery_logs(user_id, habit, status, intensity, trigger, notes, log_date)
               VALUES(?, ?, ?, ?, ?, ?, ?)""",
            (user.id, habit, payload.status, payload.intensity, enc_trigger, enc_notes, date_value(payload.log_date)),
        )
        connection.commit()
        row = connection.execute("SELECT * FROM recovery_logs WHERE id=? AND user_id=?", (cursor.lastrowid, user.id)).fetchone()
        return {"status": "saved", "log": recovery_record(row)}
    finally:
        connection.close()


@app.delete("/recovery/logs/{log_id}")
def delete_recovery_log(log_id: int = FastPath(..., gt=0), user: AuthUser = Depends(require_user)):
    connection = db()
    try:
        cursor = connection.execute("DELETE FROM recovery_logs WHERE id=? AND user_id=?", (log_id, user.id))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Recovery log not found.")
        log_audit(connection, "recovery.delete", "success", user_id=user.id, resource_type="recovery_log", resource_id=log_id)
        connection.commit()
        return {"status": "deleted", "id": log_id}
    finally:
        connection.close()


@app.get("/profile")
def get_profile(user: AuthUser = Depends(require_user)):
    connection = db()
    try:
        rows = connection.execute(
            "SELECT key, value FROM preferences WHERE user_id=? ORDER BY key",
            (user.id,),
        ).fetchall()
        return {"profile": {r["key"]: r["value"] for r in rows}}
    finally:
        connection.close()


@app.put("/profile/{key}")
def set_profile_value(key: str, payload: PreferenceUpdate, user: AuthUser = Depends(require_user)):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", key):
        raise HTTPException(status_code=400, detail="Invalid profile key.")
    value = payload.value.strip()
    if not value:
        raise HTTPException(status_code=422, detail="Profile value cannot be blank.")
    connection = db()
    try:
        connection.execute(
            """INSERT INTO preferences(user_id, key, value) VALUES(?, ?, ?)
               ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value, updated_at=CURRENT_TIMESTAMP""",
            (user.id, key, value),
        )
        connection.commit()
        return {"status": "saved", "key": key, "value": value}
    finally:
        connection.close()
