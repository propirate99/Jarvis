"""Comprehensive Phase 5 tests: Auth lifecycle, CSRF, lockout, email verification,
password reset, multi-user IDOR isolation, encryption at rest, SQLi, XSS, audit hygiene,
and lossless legacy single-user DB migration.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

_TMP_DIR = tempfile.TemporaryDirectory(prefix="jarvis-auth-test-")
_TMP_DB = Path(_TMP_DIR.name) / "jarvis.db"
os.environ["JARVIS_DB_PATH"] = str(_TMP_DB)
os.environ["JARVIS_SKIP_DOTENV"] = "1"
os.environ["JARVIS_AUTH_RATE_LIMIT"] = "500"
os.environ["JARVIS_CHAT_RATE_LIMIT"] = "500"
os.environ["JARVIS_ENV"] = "development"

from cryptography.fernet import Fernet
os.environ["JARVIS_ENCRYPTION_KEY"] = Fernet.generate_key().decode("ascii")

from fastapi.testclient import TestClient
from app import auth as auth_mod
from app import main as m
from app.migrations import LEGACY_USER_ID

m.init_db()


def _reset_limits():
    m._request_counts.clear()
    m._auth_request_counts.clear()
    m._chat_request_counts.clear()


def _signup_client(email: str, name: str, password: str) -> tuple[TestClient, dict]:
    _reset_limits()
    c = TestClient(m.app)
    res = c.post(
        "/auth/signup",
        json={"email": email, "password": password, "display_name": name},
    )
    assert res.status_code == 201, res.text
    data = res.json()
    c.headers.update({"X-CSRF-Token": data["csrf_token"]})
    return c, data


def test_unauthenticated_requests_denied():
    _reset_limits()
    c = TestClient(m.app)
    assert c.get("/health").status_code == 200
    for ep in ("/auth/me", "/budget/transactions", "/events", "/assignments", "/recovery/logs", "/activity-logs", "/profile", "/overview/summary"):
        r = c.get(ep)
        assert r.status_code == 401, f"Expected 401 on {ep}, got {r.status_code}"
    assert c.post("/chat/assistant", json={"message": "hi"}).status_code == 401


def test_signup_validation_and_duplicate():
    _reset_limits()
    c = TestClient(m.app)
    assert c.post("/auth/signup", json={"email": "not-an-email", "password": "StrongPassword!1", "display_name": "Bad"}).status_code == 422
    assert c.post("/auth/signup", json={"email": "weak@example.com", "password": "short", "display_name": "Weak"}).status_code == 422
    assert c.post("/auth/signup", json={"email": "weak@example.com", "password": "password123!", "display_name": "Weak"}).status_code == 422
    ok = c.post("/auth/signup", json={"email": "UniqueOne@Example.com", "password": "StrongPassword!1", "display_name": "Unique"})
    assert ok.status_code == 201, ok.text
    # Check HttpOnly cookie flag on Set-Cookie header
    set_cookie = ok.headers.get("set-cookie", "").lower()
    assert "jarvis_session=" in set_cookie and "httponly" in set_cookie and "samesite=lax" in set_cookie, set_cookie
    # Duplicate (case-insensitive)
    dup = c.post("/auth/signup", json={"email": "uniqueone@example.com", "password": "StrongPassword!1", "display_name": "Dup"})
    assert dup.status_code == 409


def test_csrf_enforcement_on_cookie_sessions():
    c, data = _signup_client("csrf@example.com", "CsrfUser", "CsrfPass!2026")
    # Remove CSRF header — state-changing POST must be rejected with 403
    no_csrf = TestClient(m.app, cookies=dict(c.cookies))
    r_bad = no_csrf.post(
        "/budget/transactions",
        json={"transaction_type": "expense", "amount": 100.0, "category": "Food", "transaction_date": "2026-12-27"},
    )
    assert r_bad.status_code == 403, f"Expected 403 without CSRF token, got {r_bad.status_code}"
    # Wrong CSRF token must also be rejected
    r_wrong = no_csrf.post(
        "/budget/transactions",
        json={"transaction_type": "expense", "amount": 100.0, "category": "Food", "transaction_date": "2026-12-27"},
        headers={"X-CSRF-Token": "wrong-csrf-value"},
    )
    assert r_wrong.status_code == 403
    # Valid CSRF succeeds
    r_ok = c.post(
        "/budget/transactions",
        json={"transaction_type": "expense", "amount": 100.0, "category": "Food", "transaction_date": "2026-12-27"},
    )
    assert r_ok.status_code == 201, r_ok.text


def test_login_lockout_and_session_lifecycle():
    _reset_limits()
    c, data = _signup_client("lock@example.com", "LockUser", "LockPass!2026")
    old_csrf = data["csrf_token"]

    # Refresh rotates session & revokes old token
    old_session = c.cookies.get("jarvis_session")
    ref = c.post("/auth/refresh")
    assert ref.status_code == 200, ref.text
    new_csrf = ref.json()["csrf_token"]
    assert new_csrf != old_csrf
    c.headers.update({"X-CSRF-Token": new_csrf})
    # Reusing revoked old session fails with 401
    stale = TestClient(m.app, cookies={"jarvis_session": old_session})
    assert stale.get("/auth/me").status_code == 401

    # Logout revokes current session
    assert c.post("/auth/logout").status_code == 200
    assert c.get("/auth/me").status_code == 401

    # Expired session rejected
    conn = m.db()
    try:
        sid, raw_tok, _ = auth_mod.create_session(conn, data["user"]["id"])
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
        conn.execute("UPDATE sessions SET expires_at = ? WHERE id = ?", (past, sid))
        conn.commit()
    finally:
        conn.close()
    exp_client = TestClient(m.app, headers={"Authorization": f"Bearer {raw_tok}"})
    assert exp_client.get("/auth/me").status_code == 401

    # 5 failed logins trigger 423 lockout
    anon = TestClient(m.app)
    statuses = []
    for _ in range(5):
        statuses.append(anon.post("/auth/login", json={"email": "lock@example.com", "password": "WrongPassword!9"}).status_code)
    assert statuses[-1] == 423, f"Expected 423 lockout on 5th failure, got {statuses}"
    # Even right password blocked while locked
    assert anon.post("/auth/login", json={"email": "lock@example.com", "password": "LockPass!2026"}).status_code == 423


def test_email_verification_and_password_reset_flows():
    c, data = _signup_client("verify@example.com", "VerifyUser", "OldPass!2026")
    assert data["user"]["email_verified"] is False
    # Generate deterministic verification token directly in DB via helper
    conn = m.db()
    try:
        vtok = auth_mod.create_one_time_token(conn, data["user"]["id"], "verify_email")
        conn.commit()
    finally:
        conn.close()
    assert c.post("/auth/verify-email", json={"token": vtok}).status_code == 200
    # Single-use: reuse fails
    assert c.post("/auth/verify-email", json={"token": vtok}).status_code == 400
    assert c.get("/auth/me").json()["user"]["email_verified"] is True

    # Forgot password returns generic message for unknown AND known emails
    anon = TestClient(m.app)
    r_unknown = anon.post("/auth/forgot-password", json={"email": "nobody@example.com"})
    r_known = anon.post("/auth/forgot-password", json={"email": "verify@example.com"})
    assert r_unknown.status_code == 200 and r_known.status_code == 200
    assert r_unknown.json()["message"] == r_known.json()["message"]

    conn = m.db()
    try:
        rtok = auth_mod.create_one_time_token(conn, data["user"]["id"], "reset_password")
        conn.commit()
    finally:
        conn.close()
    reset_res = anon.post("/auth/reset-password", json={"token": rtok, "new_password": "NewStrongPass!2027"})
    assert reset_res.status_code == 200, reset_res.text
    # Old session MUST be revoked by password reset
    assert c.get("/auth/me").status_code == 401
    # Token cannot be reused
    assert anon.post("/auth/reset-password", json={"token": rtok, "new_password": "AnotherPass!2028"}).status_code == 400
    # Old password fails, new password succeeds
    assert anon.post("/auth/login", json={"email": "verify@example.com", "password": "OldPass!2026"}).status_code == 401
    assert anon.post("/auth/login", json={"email": "verify@example.com", "password": "NewStrongPass!2027"}).status_code == 200


def test_multiuser_idor_isolation_and_encryption_at_rest():
    alice, a_data = _signup_client("alice@example.com", "Alice", "AlicePass!2026")
    bob, _ = _signup_client("bob@example.com", "Bob", "BobPass!2026")

    # Alice creates one record in every table + chat + profile
    tx_id = alice.post("/budget/transactions", json={"transaction_type": "income", "amount": 12345.67, "category": "AliceSalary", "description": "AliceSecretTx", "transaction_date": "2026-12-27"}).json()["transaction"]["id"]
    ev_id = alice.post("/events", json={"title": "Alice Private Event", "event_date": "2026-12-30", "details": "AliceSecretEvent"}).json()["event"]["id"]
    as_id = alice.post("/assignments", json={"title": "Alice Secret Thesis", "subject": "CS", "priority": "high"}).json()["assignment"]["id"]
    ac_id = alice.post("/activity-logs", json={"activity": "AliceSecretStudy", "category": "study", "duration_minutes": 90, "tasks_completed": 2, "log_date": "2026-12-27"}).json()["log"]["id"]
    rc_res = alice.post("/recovery/logs", json={"habit": "Scrolling", "status": "urge", "intensity": 8, "trigger": "AliceSensitiveTrigger", "notes": "AlicePrivateNote", "log_date": "2026-12-27"})
    assert rc_res.status_code == 201
    rc_id = rc_res.json()["log"]["id"]
    assert rc_res.json()["log"]["trigger"] == "AliceSensitiveTrigger"
    assert alice.put("/profile/theme_note", json={"value": "AliceOnlyPref"}).status_code == 200
    assert alice.post("/chat/budget", json={"message": "What is my balance?"}).status_code == 200

    # Verify encryption at rest directly in SQLite!
    raw_conn = sqlite3.connect(_TMP_DB)
    try:
        raw_trig, raw_note = raw_conn.execute("SELECT trigger, notes FROM recovery_logs WHERE id=?", (rc_id,)).fetchone()
        assert raw_trig.startswith("enc:v1:") and "AliceSensitiveTrigger" not in raw_trig
        assert raw_note.startswith("enc:v1:") and "AlicePrivateNote" not in raw_note
    finally:
        raw_conn.close()

    # Bob MUST NOT read any of Alice's rows via list, summary, chat, or direct IDOR calls
    assert bob.get("/budget/transactions").json()["count"] == 0
    assert bob.get("/budget/summary?month=2026-12").json()["total_income"] == 0
    assert bob.get("/events").json()["count"] == 0
    assert bob.get("/assignments").json()["count"] == 0
    assert bob.get("/activity-logs").json()["count"] == 0
    assert bob.get("/recovery/logs").json()["count"] == 0
    assert "theme_note" not in bob.get("/profile").json()["profile"]
    assert len(bob.get("/api/modules/budget/threads/main/messages").json()["messages"]) == 0
    bob_chat = bob.post("/chat/budget", json={"message": "What is my balance?"}).json()["reply"]
    assert "12,345.67" not in bob_chat and "Alice" not in bob_chat

    # Bob IDOR mutation attempts by guessed/exact IDs MUST return 404
    assert bob.delete(f"/budget/transactions/{tx_id}").status_code == 404
    assert bob.delete(f"/events/{ev_id}").status_code == 404
    assert bob.patch(f"/assignments/{as_id}", json={"status": "completed"}).status_code == 404
    assert bob.delete(f"/assignments/{as_id}").status_code == 404
    assert bob.delete(f"/activity-logs/{ac_id}").status_code == 404
    assert bob.delete(f"/recovery/logs/{rc_id}").status_code == 404

    # Bob resetting chat MUST NOT touch Alice's chat messages
    assert bob.post("/reset").status_code == 200
    assert len(alice.get("/api/modules/budget/threads/main/messages").json()["messages"]) >= 2

    # Confirm Alice's records are completely intact
    assert alice.get("/budget/transactions").json()["count"] == 1
    assert alice.get("/events").json()["count"] == 1
    assert alice.get("/assignments").json()["count"] == 1
    assert alice.get("/activity-logs").json()["count"] == 1
    assert alice.get("/recovery/logs").json()["count"] == 1


def test_sqli_xss_and_audit_log_hygiene():
    c, _ = _signup_client("sec@example.com", "SecUser", "SecStrong!2026")
    sqli = "' OR '1'='1'; DROP TABLE users; --"
    xss = "<script>alert('xss')</script>"

    assert c.post("/budget/transactions", json={"transaction_type": "expense", "amount": 50.0, "category": sqli, "description": xss, "transaction_date": "2026-12-27"}).status_code == 201
    assert c.post("/events", json={"title": sqli, "event_date": "2026-12-28", "details": xss}).status_code == 201
    assert c.post("/assignments", json={"title": xss, "subject": sqli}).status_code == 201
    assert c.get("/assignments?status=pending' OR '1'='1").status_code == 400
    assert c.get("/budget/transactions?month=2026-12' OR '1'='1").status_code == 400

    # Ensure users table survived and API responses carry nosniff + CSP default-src 'none'
    me = c.get("/auth/me")
    assert me.status_code == 200
    assert me.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in me.headers["content-security-policy"]

    # Audit logs must NEVER store passwords, raw emails, or session tokens
    raw_conn = sqlite3.connect(_TMP_DB)
    try:
        rows = raw_conn.execute("SELECT action, outcome, meta_json FROM audit_logs").fetchall()
        assert len(rows) > 0
        blob = str(rows)
        for forbidden in ("SecStrong!2026", "AlicePass!2026", "sec@example.com", "alice@example.com", "jarvis_session"):
            assert forbidden not in blob, f"Sensitive value leaked into audit_logs: {forbidden}"
    finally:
        raw_conn.close()


def test_id_and_password_only_auth_for_all_users():
    _reset_limits()
    c = TestClient(m.app)
    # Invalid IDs rejected
    assert c.post("/auth/signup", json={"user_id": "ab", "password": "StrongPassword!1"}).status_code == 422
    assert c.post("/auth/signup", json={"user_id": "bad id!", "password": "StrongPassword!1"}).status_code == 422
    assert c.post("/auth/signup", json={"user_id": "x@id.jarvis.local", "password": "StrongPassword!1"}).status_code == 422

    # Valid ID-only signup (no email, no display_name required!)
    res = c.post("/auth/signup", json={"user_id": "Punith_99", "password": "StrongPassword!1"})
    assert res.status_code == 201, res.text
    user = res.json()["user"]
    assert user["username"] == "punith_99"
    assert user["display_name"] == "punith_99"
    # Duplicate ID rejected (case-insensitive)
    assert c.post("/auth/signup", json={"user_id": "punith_99", "password": "StrongPassword!1"}).status_code == 409

    # Login with plain ID + password works (case-insensitive)
    c2 = TestClient(m.app)
    login_res = c2.post("/auth/login", json={"user_id": "PUNITH_99", "password": "StrongPassword!1"})
    assert login_res.status_code == 200, login_res.text
    assert login_res.json()["user"]["username"] == "punith_99"
    # Wrong password rejected
    assert c2.post("/auth/login", json={"user_id": "punith_99", "password": "WrongPassword!9"}).status_code == 401


def test_lossless_legacy_db_migration():
    backup = ROOT_DIR / "data" / "backups" / "jarvis-baseline-2026-12-27.db"
    if not backup.exists():
        print("SKIP  test_lossless_legacy_db_migration (baseline backup not found)")
        return
    mig_dir = tempfile.TemporaryDirectory(prefix="jarvis-mig-test-")
    mig_db = Path(mig_dir.name) / "jarvis.db"
    shutil.copy2(backup, mig_db)

    old_path = m.DB_PATH
    try:
        m.DB_PATH = mig_db
        applied = m.init_db()
        assert "001_multiuser_auth" in applied
        assert "002_user_id_login" in applied
        conn = sqlite3.connect(mig_db)
        try:
            owner_username = conn.execute("SELECT username FROM users WHERE id = ?", (LEGACY_USER_ID,)).fetchone()[0]
            assert owner_username == "owner"
            msgs = conn.execute("SELECT COUNT(*) FROM chat_messages WHERE user_id = ?", (LEGACY_USER_ID,)).fetchone()[0]
            threads = conn.execute("SELECT COUNT(*) FROM chat_threads WHERE user_id = ?", (LEGACY_USER_ID,)).fetchone()[0]
            recs = conn.execute("SELECT COUNT(*) FROM recovery_logs WHERE user_id = ?", (LEGACY_USER_ID,)).fetchone()[0]
            assert msgs == 14, f"Expected 14 migrated chat_messages, got {msgs}"
            assert threads == 7, f"Expected 7 migrated chat_threads, got {threads}"
            assert recs == 1, f"Expected 1 migrated recovery_logs, got {recs}"
        finally:
            conn.close()
        # Running init_db a second time must be idempotent (0 newly applied)
        assert m.init_db() == []
    finally:
        m.DB_PATH = old_path
        mig_dir.cleanup()


if __name__ == "__main__":
    failures = []
    tests = [obj for name, obj in list(globals().items()) if name.startswith("test_") and callable(obj)]
    for t in tests:
        try:
            t()
            print(f"PASS  {t.__name__}")
        except Exception as exc:
            failures.append((t.__name__, repr(exc)))
            print(f"FAIL  {t.__name__}: {exc}")
    if failures:
        print(f"\n{len(failures)}/{len(tests)} FAILED")
        sys.exit(1)
    print(f"\nALL {len(tests)} AUTH & ISOLATION TESTS PASSED!")
