# Phase 5 Report — Login Page and Per-User Database

**Date:** 2026-12-27  
**Branch:** `agent/full-audit-2026-12-27`

## 1. Summary

Replaced the single shared `JARVIS_API_TOKEN` `window.prompt()` access model with a complete multi-user authentication and per-user SQLite isolation architecture, preserving the exact Liquid Glass design system (`Manrope`, `Instrument Serif`, gold/dark/light tokens, `.surface`, `.glass`, `.primary`, `.backdrop`).

## 2. Authentication & Security Controls Implemented

- **Backend auth (`backend/app/auth.py`, `backend/app/main.py`):**
  - Password hashing with **Argon2id** (`argon2-cffi`), constant-time dummy verification on unknown emails to prevent enumeration.
  - Password policy: 10–128 chars, uppercase + lowercase + digit + symbol, common weak password denylist.
  - Account lockout after `5` consecutive failed logins (`15 min`, HTTP `423`), plus IP rate limit (`JARVIS_AUTH_RATE_LIMIT`, default `15/min`).
  - Opaque 256-bit sessions (`secrets.token_urlsafe(32)`) stored only as **SHA-256** digests in `sessions`.
  - Web cookies: `HttpOnly`, `SameSite=Lax` (auto `None; Secure` for explicit cross-origin HTTPS), `Path=/`, `Max-Age=7d`, `Secure` on HTTPS.
  - **CSRF protection:** Per-session `csrf_token` validated via `hmac.compare_digest` (`X-CSRF-Token` header) on all state-changing cookie-authenticated requests.
  - **Session rotation:** `POST /auth/refresh` rotates both session token and CSRF token and revokes the previous session.
  - **Email verification & forgot/reset password:** Single-use SHA-256 hashed expiring tokens (`auth_tokens`); reset revokes **all** existing sessions. Pluggable SMTP delivery (`SMTP_*` env vars); falls back to gitignored `0600` `data/mail-outbox/` in local dev (never logged to stdout).
  - **CORS & Security Headers:** Explicit `ALLOWED_ORIGINS` allowlist (`allow_credentials=True`), `Origin` validation on mutations and WebSockets, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, HSTS on HTTPS, CSP (`default-src 'none'` on API; restrictive CSP on Next.js server).
- **Frontend auth & UI (`frontend/app/`):**
  - Added `/login`, `/signup` (live password rule hints), `/forgot-password`, `/reset-password`, `/verify-email` using shared `AuthShell` matching existing Liquid Glass tokens verbatim.
  - Client-side **Zod** validation (`frontend/app/lib/auth.tsx`).
  - **Route protection:** Unauthenticated users visiting `/` are redirected to `/login`; authenticated users visiting `/login` or `/signup` are redirected to `/`.
  - Topbar profile button shows the authenticated user's real initial with an accessible dropdown menu (name, email, verification status, resend verification, Sign out).
  - Removed `window.prompt()` completely; `jarvis-chat.ts` uses `credentials: "include"` + `X-CSRF-Token`.

## 3. Multi-User SQLite Database & Migrations

- **Versioned migrations:** `backend/migrations/001_multiuser_auth.sql` + idempotent runner `backend/app/migrations.py` tracking `schema_migrations`.
- **Tables:** `users`, `sessions`, `auth_tokens`, `audit_logs`, `chat_threads` (PK `(user_id, module_id)`), `chat_messages`, `budget_transactions`, `events`, `assignments`, `activity_logs`, `recovery_logs`, `preferences` (PK `(user_id, key)`), `schema_migrations`.
- **Tenant isolation:** Every user-owned table has indexed `user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE`; **100% of queries** bind `WHERE user_id = ?` from the authenticated session (`require_user`). SQLite has no native RLS, so authorization is enforced server-side on every endpoint (including IDOR deletes/patches returning `404`).
- **Encryption at rest:** `backend/app/crypto.py` uses **Fernet** (`JARVIS_ENCRYPTION_KEY`) to encrypt `recovery_logs.trigger` and `recovery_logs.notes` (`enc:v1:...`), keeping legacy plaintext rows readable.
- **Audit logging:** `audit_logs` records auth and destructive actions without passwords, raw emails, tokens, or prompt text.
- **Lossless upgrade:** Verified against `data/backups/jarvis-baseline-2026-12-27.db` — all `14 chat_messages`, `7 chat_threads`, and `1 recovery_logs` preserved intact under `legacy-local-owner`. Pre-Phase-5 backup saved to `data/backups/jarvis-pre-phase5-2026-12-27.db`.
- **Seed script:** `backend/scripts/seed_test_users.py` creates isolated `alice@jarvis.local` and `bob@jarvis.local` test users (refuses to run in production).

## 4. Test Evidence

- `backend/tests/test_auth_and_isolation.py` → **`8/8 PASSED`**:
  - Unauthenticated access denied (`401` on all protected endpoints)
  - Signup validation, duplicate rejection, `HttpOnly` + `SameSite=Lax` cookies
  - CSRF enforcement (`403` missing/invalid token)
  - Session refresh rotation, logout revocation, expired session rejection, 5-failure lockout (`423`)
  - Single-use email verification & forgot/reset password (generic anti-enumeration, revokes all sessions)
  - Full Alice vs. Bob IDOR isolation across all 7 tables, chat, profile, and summaries + direct SQLite ciphertext check on `recovery_logs`
  - SQL injection (`' OR '1'='1; DROP TABLE users; --`), XSS header checks, and PII-free `audit_logs` check
  - Lossless legacy DB migration test (`14` messages, `7` threads, `1` recovery log preserved; idempotent rerun)
- `backend/tests/test_isolation.py` → **`ALL TESTS PASSED`**
- `backend/tests/test_phase2_regressions.py` → **`ALL 11 PHASE 2 REGRESSION TESTS PASSED`**
- `backend/scripts/seed_test_users.py` → verified cleanly on temp DB
- `frontend`: `npm run lint` (0 errors, 0 warnings), `npx tsc --noEmit` (0 errors), `npm run build` (10/10 routes), `GITHUB_PAGES=true npm run build` (10/10 static routes, 0 warnings).

## 5. Pending / Flagged Items

- **Live `data/jarvis.db` migration:** Not yet run against the active `data/jarvis.db` (waiting for next startup or explicit user approval before modifying the live DB file). Backup is already stored at `data/backups/jarvis-pre-phase5-2026-12-27.db`.
- **SMTP credentials:** Not configured; verification and reset links use the gitignored `0600` local outbox until `SMTP_HOST`/`SMTP_USER`/`SMTP_PASSWORD` are supplied.
- **Google OAuth:** Not configured (no client ID/secret); email + password with Argon2id is implemented.
- **Native Keychain/Keystore:** Because the mobile app is a responsive web PWA, browsers protect sessions via `HttpOnly` + `SameSite` + `Secure` cookies rather than native Keychain/Keystore storage.
- **Static export security headers:** GitHub Pages ignores `next.config.ts` `headers()`; CSP/HSTS/X-Frame-Options on the API are enforced directly by FastAPI, and static hosting headers rely on GitHub Pages defaults unless fronted by Cloudflare/custom proxy.
