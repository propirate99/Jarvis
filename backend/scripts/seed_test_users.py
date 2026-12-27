"""Seed isolated test users into a target JARVIS SQLite database.

Usage:
    JARVIS_DB_PATH=/tmp/dev-jarvis.db backend/.venv/bin/python backend/scripts/seed_test_users.py
Refuses to run against a production environment (JARVIS_ENV=production).
"""
from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.auth import fmt_dt, hash_password, utc_now
from app.crypto import encrypt_field
from app.main import DATA_DIR, db, init_db
from app.migrations import seed_user_threads

TEST_USERS = [
    ("alice", "alice@id.jarvis.local", "Alice Tester", "AliceJarvis!2026"),
    ("bob", "bob@id.jarvis.local", "Bob Tester", "BobJarvis!2026"),
]


def seed() -> None:
    if os.environ.get("JARVIS_ENV", "development").strip().lower() == "production":
        raise SystemExit("Refusing to seed test users in production.")
    init_db()
    conn = db()
    try:
        for username, email, name, password in TEST_USERS:
            existing = conn.execute("SELECT id FROM users WHERE username = ? OR email = ?", (username, email)).fetchone()
            if existing:
                uid = existing["id"]
            else:
                uid = secrets.token_urlsafe(12)
                now = fmt_dt(utc_now())
                conn.execute(
                    """INSERT INTO users(id, username, email, password_hash, display_name, email_verified, role, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, 1, 'user', ?, ?)""",
                    (uid, username, email, hash_password(password), name, now, now),
                )
            seed_user_threads(conn, uid)
            # Sample isolated records (idempotent by checking count)
            b_cnt = conn.execute("SELECT COUNT(*) FROM budget_transactions WHERE user_id = ?", (uid,)).fetchone()[0]
            if b_cnt == 0:
                conn.execute(
                    """INSERT INTO budget_transactions(user_id, transaction_type, amount_paise, category, description, transaction_date)
                       VALUES (?, 'income', ?, 'Allowance', ?, date('now'))""",
                    (uid, 1500000 if "alice" in email else 2200000, f"{name} monthly allowance"),
                )
            r_cnt = conn.execute("SELECT COUNT(*) FROM recovery_logs WHERE user_id = ?", (uid,)).fetchone()[0]
            if r_cnt == 0:
                conn.execute(
                    """INSERT INTO recovery_logs(user_id, habit, status, intensity, trigger, notes, log_date)
                       VALUES (?, 'Late scrolling', 'managed', 5, ?, ?, date('now'))""",
                    (uid, encrypt_field(f"{name} private trigger", DATA_DIR), encrypt_field(f"{name} reflection", DATA_DIR)),
                )
        conn.commit()
        print("Seeded test users (User IDs): alice, bob")
    finally:
        conn.close()


if __name__ == "__main__":
    seed()
