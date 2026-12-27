"""Authentication, session management, CSRF protection, password policy,
email/reset token handling, and PII-safe audit logging for JARVIS.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import smtplib
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Optional

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import HTTPException, Request, Response

logger = logging.getLogger("jarvis.auth")

SESSION_COOKIE_NAME = "jarvis_session"
CSRF_COOKIE_NAME = "jarvis_csrf"
SESSION_TTL_DAYS = int(os.environ.get("JARVIS_SESSION_TTL_DAYS", "7"))
VERIFY_TOKEN_TTL_HOURS = 24
RESET_TOKEN_TTL_MINUTES = 30
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,253}\.[A-Za-z]{2,}$")
USER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._@\-]{2,63}$")
COMMON_WEAK_PASSWORDS = {
    "password", "password1!", "password123", "qwerty123!", "admin123!",
    "letmein123!", "welcome123!", "1234567890", "jarvis123!", "changeme123!",
}

_ph = PasswordHasher()
# Precomputed dummy Argon2id hash so unknown-email login checks take similar time
_DUMMY_HASH = _ph.hash("dummy-timing-shield-never-used-A1!")


@dataclass(frozen=True)
class AuthUser:
    id: str
    username: str
    email: str
    display_name: str
    email_verified: bool
    role: str
    session_id: str
    csrf_token: str
    auth_method: str  # "cookie" or "bearer"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def fmt_dt(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def parse_dt(value: str) -> datetime:
    if value.endswith("Z"):
        value = value[:-1]
    if "T" in value:
        return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def hash_ip(ip: str | None) -> str | None:
    if not ip:
        return None
    salt = os.environ.get("JARVIS_IP_HASH_SALT", "jarvis-local-ip-hash")
    return hashlib.sha256(f"{salt}:{ip}".encode("utf-8")).hexdigest()[:24]


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def dummy_verify(password: str) -> None:
    try:
        _ph.verify(_DUMMY_HASH, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        pass


def validate_user_id(value: str) -> str:
    cleaned = value.strip().lower()
    if not cleaned or len(cleaned) < 3 or len(cleaned) > 64:
        raise HTTPException(status_code=422, detail="User ID must be 3 to 64 characters long.")
    if cleaned.endswith("@id.jarvis.local"):
        raise HTTPException(status_code=422, detail="Choose a different User ID.")
    if not USER_ID_RE.fullmatch(cleaned):
        raise HTTPException(
            status_code=422,
            detail="User ID must start with a letter or number and use only letters, numbers, '.', '_', '-', or '@'.",
        )
    return cleaned


def validate_email(email: str) -> str:
    cleaned = email.strip().lower()
    if len(cleaned) > 254 or not EMAIL_RE.fullmatch(cleaned):
        raise HTTPException(status_code=422, detail="Enter a valid email address.")
    return cleaned


def validate_password_policy(password: str) -> None:
    if len(password) < 10:
        raise HTTPException(status_code=422, detail="Password must be at least 10 characters long.")
    if len(password) > 128:
        raise HTTPException(status_code=422, detail="Password must be at most 128 characters long.")
    if password.lower() in COMMON_WEAK_PASSWORDS:
        raise HTTPException(status_code=422, detail="Choose a less common password.")
    checks = (
        any(c.islower() for c in password),
        any(c.isupper() for c in password),
        any(c.isdigit() for c in password),
        any(not c.isalnum() and not c.isspace() for c in password),
    )
    if not all(checks):
        raise HTTPException(
            status_code=422,
            detail="Password must include uppercase, lowercase, a number, and a symbol.",
        )


def log_audit(
    conn: sqlite3.Connection,
    action: str,
    outcome: str,
    user_id: str | None = None,
    resource_type: str | None = None,
    resource_id: str | int | None = None,
    meta: dict | None = None,
) -> None:
    """Record security-relevant audit event without PII, tokens, or prompt text."""
    safe_meta = json.dumps(meta, separators=(",", ":")) if meta else None
    conn.execute(
        """INSERT INTO audit_logs(user_id, action, resource_type, resource_id, outcome, meta_json, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            user_id,
            action,
            resource_type,
            str(resource_id) if resource_id is not None else None,
            outcome,
            safe_meta,
            fmt_dt(utc_now()),
        ),
    )


def create_session(
    conn: sqlite3.Connection,
    user_id: str,
    user_agent: str | None = None,
    client_ip: str | None = None,
) -> tuple[str, str, str]:
    """Create a DB-backed opaque session. Returns (session_id, raw_session_token, csrf_token)."""
    session_id = secrets.token_urlsafe(16)
    raw_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(24)
    now = utc_now()
    expires = now + timedelta(days=SESSION_TTL_DAYS)
    conn.execute(
        """INSERT INTO sessions(id, user_id, token_hash, csrf_token, expires_at, created_at, last_used_at, user_agent, ip_hash)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            session_id,
            user_id,
            hash_token(raw_token),
            csrf_token,
            fmt_dt(expires),
            fmt_dt(now),
            fmt_dt(now),
            (user_agent or "")[:200] or None,
            hash_ip(client_ip),
        ),
    )
    return session_id, raw_token, csrf_token


def cookie_settings(request: Request) -> tuple[bool, str]:
    """Determine Secure flag and SameSite attribute for auth cookies."""
    forced_secure = os.environ.get("JARVIS_COOKIE_SECURE", "").strip().lower()
    forwarded_proto = request.headers.get("x-forwarded-proto", "").lower()
    is_https = request.url.scheme == "https" or forwarded_proto == "https"
    secure = forced_secure in {"1", "true", "yes"} or (forced_secure != "false" and is_https)
    samesite = os.environ.get("JARVIS_COOKIE_SAMESITE", "none" if secure and os.environ.get("JARVIS_CROSS_ORIGIN_COOKIES", "").lower() in {"1", "true"} else "lax").strip().lower()
    if samesite == "none" and not secure:
        samesite = "lax"
    return secure, samesite


def set_auth_cookies(response: Response, request: Request, raw_token: str, csrf_token: str) -> None:
    secure, samesite = cookie_settings(request)
    max_age = SESSION_TTL_DAYS * 24 * 3600
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        max_age=max_age,
        httponly=True,
        secure=secure,
        samesite=samesite,  # type: ignore[arg-type]
        path="/",
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=max_age,
        httponly=False,
        secure=secure,
        samesite=samesite,  # type: ignore[arg-type]
        path="/",
    )


def clear_auth_cookies(response: Response, request: Request) -> None:
    secure, samesite = cookie_settings(request)
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/", httponly=True, secure=secure, samesite=samesite)  # type: ignore[arg-type]
    response.delete_cookie(key=CSRF_COOKIE_NAME, path="/", httponly=False, secure=secure, samesite=samesite)  # type: ignore[arg-type]


def lookup_session(
    conn: sqlite3.Connection,
    raw_token: str,
    auth_method: str,
) -> Optional[AuthUser]:
    if not raw_token or len(raw_token) < 20:
        return None
    digest = hash_token(raw_token)
    row = conn.execute(
        """SELECT s.id AS session_id, s.csrf_token, s.expires_at, s.revoked_at,
                  u.id AS user_id, u.username, u.email, u.display_name, u.email_verified, u.role
           FROM sessions s
           JOIN users u ON u.id = s.user_id
           WHERE s.token_hash = ?""",
        (digest,),
    ).fetchone()
    if row is None or row["revoked_at"] is not None:
        return None
    if parse_dt(row["expires_at"]) <= utc_now():
        return None
    conn.execute(
        "UPDATE sessions SET last_used_at = ? WHERE id = ?",
        (fmt_dt(utc_now()), row["session_id"]),
    )
    return AuthUser(
        id=row["user_id"],
        username=row["username"] or row["email"],
        email=row["email"],
        display_name=row["display_name"],
        email_verified=bool(row["email_verified"]),
        role=row["role"],
        session_id=row["session_id"],
        csrf_token=row["csrf_token"],
        auth_method=auth_method,
    )


def extract_raw_token(cookies: dict[str, str], authorization: str) -> tuple[str | None, str]:
    if authorization.startswith("Bearer "):
        tok = authorization.removeprefix("Bearer ").strip()
        if tok:
            return tok, "bearer"
    cookie_tok = cookies.get(SESSION_COOKIE_NAME)
    if cookie_tok:
        return cookie_tok, "cookie"
    return None, "none"


def create_one_time_token(conn: sqlite3.Connection, user_id: str, purpose: str) -> str:
    """Create a single-use SHA-256 hashed auth token for verify_email or reset_password."""
    raw = secrets.token_urlsafe(32)
    now = utc_now()
    ttl = timedelta(hours=VERIFY_TOKEN_TTL_HOURS) if purpose == "verify_email" else timedelta(minutes=RESET_TOKEN_TTL_MINUTES)
    # Invalidate prior unused tokens for same user & purpose
    conn.execute(
        "UPDATE auth_tokens SET used_at = ? WHERE user_id = ? AND purpose = ? AND used_at IS NULL",
        (fmt_dt(now), user_id, purpose),
    )
    conn.execute(
        """INSERT INTO auth_tokens(id, user_id, token_hash, purpose, expires_at, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (secrets.token_urlsafe(12), user_id, hash_token(raw), purpose, fmt_dt(now + ttl), fmt_dt(now)),
    )
    return raw


def consume_one_time_token(conn: sqlite3.Connection, raw_token: str, purpose: str) -> Optional[str]:
    if not raw_token or len(raw_token) < 20:
        return None
    digest = hash_token(raw_token)
    now = utc_now()
    row = conn.execute(
        """SELECT id, user_id, expires_at, used_at FROM auth_tokens
           WHERE token_hash = ? AND purpose = ?""",
        (digest, purpose),
    ).fetchone()
    if row is None or row["used_at"] is not None:
        return None
    if parse_dt(row["expires_at"]) <= now:
        return None
    conn.execute(
        "UPDATE auth_tokens SET used_at = ? WHERE id = ?",
        (fmt_dt(now), row["id"]),
    )
    return str(row["user_id"])


def send_auth_email(
    recipient: str,
    purpose: str,
    raw_token: str,
    data_dir: Path,
) -> bool:
    """Send verification or reset link via SMTP when configured, else write 0600 local dev outbox."""
    app_url = os.environ.get("JARVIS_APP_URL", "http://localhost:3000").rstrip("/")
    route = "verify-email" if purpose == "verify_email" else "reset-password"
    subject = "Verify your JARVIS account" if purpose == "verify_email" else "Reset your JARVIS password"
    link = f"{app_url}/{route}?token={raw_token}"
    body = (
        f"Hello,\n\nUse the link below to {'verify your email' if purpose == 'verify_email' else 'reset your password'} for JARVIS:\n"
        f"{link}\n\nThis link is single-use and will expire automatically. If you did not request it, you can ignore this message.\n"
    )

    smtp_host = os.environ.get("SMTP_HOST", "").strip()
    if smtp_host:
        smtp_port = int(os.environ.get("SMTP_PORT", "587"))
        smtp_user = os.environ.get("SMTP_USER", "").strip()
        smtp_pass = os.environ.get("SMTP_PASSWORD", "").strip()
        smtp_from = os.environ.get("SMTP_FROM", smtp_user or "no-reply@jarvis.local")
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = smtp_from
        msg["To"] = recipient
        msg.set_content(body)
        try:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as smtp:
                smtp.starttls()
                if smtp_user and smtp_pass:
                    smtp.login(smtp_user, smtp_pass)
                smtp.send_message(msg)
            return True
        except Exception:
            logger.error("SMTP delivery failed for purpose=%s", purpose)
            return False

    # Development fallback: never log tokens to stdout; write strictly to 0600 gitignored outbox
    if os.environ.get("JARVIS_ENV", "development").strip().lower() != "production":
        outbox = data_dir / "mail-outbox"
        outbox.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(outbox, 0o700)
        except OSError:
            pass
        stamp = utc_now().strftime("%Y%m%dT%H%M%S")
        entry = outbox / f"{stamp}-{purpose}-{secrets.token_hex(4)}.txt"
        entry.write_text(f"Subject: {subject}\n\n{body}", encoding="utf-8")
        try:
            os.chmod(entry, 0o600)
        except OSError:
            pass
        return True
    return False


def public_user_dict(user: AuthUser) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "display_name": user.display_name,
        "email_verified": user.email_verified,
        "role": user.role,
    }


def user_row_to_public(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "username": row["username"] or row["email"],
        "email": row["email"],
        "display_name": row["display_name"],
        "email_verified": bool(row["email_verified"]),
        "role": row["role"],
    }


def verify_csrf(request: Request, user: AuthUser) -> None:
    if user.auth_method != "cookie":
        return
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    provided = request.headers.get("x-csrf-token", "").strip()
    if not provided or not hmac.compare_digest(provided, user.csrf_token):
        raise HTTPException(status_code=403, detail="Invalid or missing CSRF token.")
