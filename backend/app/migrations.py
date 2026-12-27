"""Versioned SQLite migration runner with lossless legacy single-user upgrade."""
from __future__ import annotations

import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from argon2 import PasswordHasher

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
LEGACY_USER_ID = "legacy-local-owner"
LEGACY_USER_EMAIL = "owner@local.jarvis"

DEFAULT_THREADS = (
    ("overview", "Executive Overview"),
    ("assistant", "Assistant Workspace & Private Memory"),
    ("budget", "Budget & Expense Audit"),
    ("assignments", "Assignments & Academic Deadlines"),
    ("events", "Event Planning & Logistics"),
    ("recovery", "Habit & Addiction Recovery"),
    ("behaviour", "Behaviour & Productivity Insights"),
)

_ph = PasswordHasher()


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchone()
    return row is not None


def _table_has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r[1] == column for r in rows)


def seed_user_threads(conn: sqlite3.Connection, user_id: str) -> None:
    for mod_id, title in DEFAULT_THREADS:
        conn.execute(
            """INSERT INTO chat_threads(user_id, module_id, title)
               VALUES (?, ?, ?)
               ON CONFLICT(user_id, module_id) DO NOTHING""",
            (user_id, mod_id, title),
        )


def _upgrade_legacy_single_user_schema(conn: sqlite3.Connection) -> None:
    """Losslessly copy any pre-Phase-5 single-user tables into multi-user tables."""
    # Check if any legacy table exists without user_id
    legacy_tables = (
        "chat_threads",
        "chat_messages",
        "budget_transactions",
        "events",
        "assignments",
        "activity_logs",
        "recovery_logs",
        "preferences",
    )
    needs_upgrade = any(
        _table_exists(conn, t) and not _table_has_column(conn, t, "user_id")
        for t in legacy_tables
    )
    if not needs_upgrade:
        return

    # Disable FK checks during transactional table rebuilds
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        # Ensure users table exists before assigning legacy owner
        sql_001 = (MIGRATIONS_DIR / "001_multiuser_auth.sql").read_text(encoding="utf-8")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                display_name TEXT NOT NULL,
                email_verified INTEGER NOT NULL DEFAULT 0 CHECK(email_verified IN (0, 1)),
                failed_login_count INTEGER NOT NULL DEFAULT 0,
                locked_until TEXT,
                role TEXT NOT NULL DEFAULT 'user' CHECK(role IN ('user', 'admin')),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )

        # Only create legacy owner row if there is actually existing data
        has_rows = False
        for t in legacy_tables:
            if _table_exists(conn, t):
                cnt = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                if cnt > 0:
                    has_rows = True
                    break

        if has_rows:
            unusable_hash = _ph.hash(secrets.token_urlsafe(48))
            conn.execute(
                """INSERT OR IGNORE INTO users(id, email, password_hash, display_name, email_verified, role, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 0, 'user', ?, ?)""",
                (LEGACY_USER_ID, LEGACY_USER_EMAIL, unusable_hash, "Local Owner", _utc_now(), _utc_now()),
            )

        # Rename legacy tables aside, create new schema, copy rows with user_id, drop old tables
        renamed: list[str] = []
        for t in legacy_tables:
            if _table_exists(conn, t) and not _table_has_column(conn, t, "user_id"):
                conn.execute(f"ALTER TABLE {t} RENAME TO __legacy_{t}")
                renamed.append(t)

        # Execute canonical 001 schema (creates all new tables & indexes)
        conn.executescript(sql_001)
        # Re-disable FK checks because executescript resets nothing, keep safe
        conn.execute("PRAGMA foreign_keys = OFF")

        if "__legacy_chat_threads" in [f"__legacy_{t}" for t in renamed]:
            conn.execute(
                """INSERT OR IGNORE INTO chat_threads(user_id, module_id, title, created_at, updated_at)
                   SELECT ?, module_id, title, created_at, updated_at FROM __legacy_chat_threads""",
                (LEGACY_USER_ID,),
            )
            if has_rows:
                seed_user_threads(conn, LEGACY_USER_ID)
        if "__legacy_chat_messages" in [f"__legacy_{t}" for t in renamed]:
            conn.execute(
                """INSERT INTO chat_messages(id, user_id, module_id, role, content, created_at)
                   SELECT id, ?, module_id, role, content, created_at FROM __legacy_chat_messages""",
                (LEGACY_USER_ID,),
            )
        if "__legacy_budget_transactions" in [f"__legacy_{t}" for t in renamed]:
            conn.execute(
                """INSERT INTO budget_transactions(id, user_id, transaction_type, amount_paise, category, description, transaction_date, created_at)
                   SELECT id, ?, transaction_type, amount_paise, category, description, transaction_date, created_at FROM __legacy_budget_transactions""",
                (LEGACY_USER_ID,),
            )
        if "__legacy_events" in [f"__legacy_{t}" for t in renamed]:
            conn.execute(
                """INSERT INTO events(id, user_id, title, event_date, event_time, details, created_at)
                   SELECT id, ?, title, event_date, event_time, details, created_at FROM __legacy_events""",
                (LEGACY_USER_ID,),
            )
        if "__legacy_assignments" in [f"__legacy_{t}" for t in renamed]:
            conn.execute(
                """INSERT INTO assignments(id, user_id, title, subject, due_date, priority, status, description, created_at, updated_at)
                   SELECT id, ?, title, subject, due_date, priority, status, description, created_at, updated_at FROM __legacy_assignments""",
                (LEGACY_USER_ID,),
            )
        if "__legacy_activity_logs" in [f"__legacy_{t}" for t in renamed]:
            conn.execute(
                """INSERT INTO activity_logs(id, user_id, activity, category, duration_minutes, tasks_completed, log_date, notes, created_at)
                   SELECT id, ?, activity, category, duration_minutes, tasks_completed, log_date, notes, created_at FROM __legacy_activity_logs""",
                (LEGACY_USER_ID,),
            )
        if "__legacy_recovery_logs" in [f"__legacy_{t}" for t in renamed]:
            conn.execute(
                """INSERT INTO recovery_logs(id, user_id, habit, status, intensity, trigger, notes, log_date, created_at)
                   SELECT id, ?, habit, status, intensity, trigger, notes, log_date, created_at FROM __legacy_recovery_logs""",
                (LEGACY_USER_ID,),
            )
        if "__legacy_preferences" in [f"__legacy_{t}" for t in renamed]:
            conn.execute(
                """INSERT OR IGNORE INTO preferences(user_id, key, value, updated_at)
                   SELECT ?, key, value, updated_at FROM __legacy_preferences""",
                (LEGACY_USER_ID,),
            )

        for t in renamed:
            conn.execute(f"DROP TABLE __legacy_{t}")
        conn.commit()
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def run_migrations(conn: sqlite3.Connection) -> list[str]:
    """Apply all pending versioned SQL migrations idempotently."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL
        )"""
    )
    applied = {
        r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()
    }
    newly_applied: list[str] = []

    if "001_multiuser_auth" not in applied:
        # Handle existing pre-Phase-5 single-user DBs without losing any rows
        _upgrade_legacy_single_user_schema(conn)
        # Apply canonical schema for fresh DBs or any missing tables
        sql = (MIGRATIONS_DIR / "001_multiuser_auth.sql").read_text(encoding="utf-8")
        conn.executescript(sql)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
            ("001_multiuser_auth", _utc_now()),
        )
        conn.commit()
        newly_applied.append("001_multiuser_auth")

    if "002_user_id_login" not in applied:
        if not _table_has_column(conn, "users", "username"):
            conn.execute("ALTER TABLE users ADD COLUMN username TEXT")
        # Backfill existing rows cleanly without breaking legacy users
        conn.execute(
            """UPDATE users
               SET username = CASE
                   WHEN id = ? THEN 'owner'
                   ELSE LOWER(email)
               END
               WHERE username IS NULL OR TRIM(username) = ''""",
            (LEGACY_USER_ID,),
        )
        sql_002 = (MIGRATIONS_DIR / "002_user_id_login.sql").read_text(encoding="utf-8")
        conn.executescript(sql_002)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
            ("002_user_id_login", _utc_now()),
        )
        conn.commit()
        newly_applied.append("002_user_id_login")

    return newly_applied
