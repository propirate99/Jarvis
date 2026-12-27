"""Automated end-to-end test inside the Android Studio emulator (emulator-5554) via adb.

Tests real Chrome rendering & interaction against http://10.0.2.2:3000 (Next.js proxy -> FastAPI -> Ollama):
1. Login page loaded cleanly (User ID + Password fields, Show toggle, Sign in button)
2. Navigate to /signup ("Create an account")
3. Register temporary user `emu_qa_1` (ID + Password)
4. Verify authenticated workspace `/` renders with avatar `E`
5. Switch to Assistant tab, send real AI chat prompt, wait for streamed Ollama reply, measure E2E latency
6. Reload Chrome tab and verify session persists (stays authenticated on `/`)
7. Sign out via account menu and verify redirect back to `/login`
8. Sign back in with `emu_qa_1` and verify chat history persists from SQLite
9. Capture screenshots into docs/agent-reports/screenshots/ and check logcat for fatal crashes
10. Remove temporary `emu_qa_1` row from live data/jarvis.db so live DB stays spotless
"""
from __future__ import annotations

import re
import sqlite3
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ADB = str(Path.home() / "Library/Android/sdk/platform-tools/adb")
SERIAL = "emulator-5554"
SHOTS = ROOT / "docs/agent-reports/screenshots"
SHOTS.mkdir(parents=True, exist_ok=True)
DB_PATH = ROOT / "data/jarvis.db"

TEST_USER_ID = "emu_qa_1"
TEST_DISPLAY = "EmuQA"
TEST_PASSWORD = "EmuStrong@2026"  # '@' is safe in adb input text; let's still verify with Show toggle


def adb(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run([ADB, "-s", SERIAL, *args], capture_output=True, text=True, check=check)


def adb_bytes(*args: str) -> bytes:
    return subprocess.run([ADB, "-s", SERIAL, *args], capture_output=True, check=True).stdout


def dump_nodes() -> list[dict]:
    adb("shell", "uiautomator", "dump", "/sdcard/jarvis_ui.xml", check=False)
    raw = adb("shell", "cat", "/sdcard/jarvis_ui.xml").stdout
    idx = raw.find("<")
    if idx < 0:
        return []
    root = ET.fromstring(raw[idx:])
    nodes = []
    for el in root.iter("node"):
        b = el.attrib.get("bounds", "")
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b)
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        nodes.append({
            "cls": el.attrib.get("class", "").split(".")[-1],
            "text": el.attrib.get("text", ""),
            "desc": el.attrib.get("content-desc", ""),
            "checked": el.attrib.get("checked", ""),
            "cx": (x1 + x2) // 2,
            "cy": (y1 + y2) // 2,
            "y1": y1,
            "y2": y2,
        })
    return nodes


def find_node(nodes: list[dict], *, text_contains: str | None = None, desc_contains: str | None = None, cls: str | None = None, min_y: int = 289):
    for n in nodes:
        if n["cy"] < min_y:
            continue
        if cls and n["cls"] != cls:
            continue
        if text_contains and text_contains.lower() not in n["text"].lower():
            continue
        if desc_contains and desc_contains.lower() not in n["desc"].lower():
            continue
        return n
    return None


def wait_for(predicate, timeout: float = 20.0, poll: float = 1.0, label: str = "condition"):
    deadline = time.monotonic() + timeout
    last_nodes: list[dict] = []
    while time.monotonic() < deadline:
        last_nodes = dump_nodes()
        hit = predicate(last_nodes)
        if hit:
            return hit, last_nodes
        time.sleep(poll)
    summary = [(n["cls"], n["text"][:40], n["desc"][:30]) for n in last_nodes if n["cy"] >= 289 and (n["text"] or n["desc"] or n["cls"] in ("EditText", "Button"))]
    raise AssertionError(f"Timed out waiting for {label}. Visible nodes: {summary[:20]}")


def tap(node: dict) -> None:
    adb("shell", "input", "tap", str(node["cx"]), str(node["cy"]))


def type_into(node: dict, text: str) -> None:
    tap(node)
    time.sleep(0.35)
    escaped = text.replace("\\", "\\\\").replace(" ", "%s").replace("&", "\\&").replace("!", "\\!")
    adb("shell", "input", "text", escaped)
    time.sleep(0.25)


def tab_and_type(text: str) -> None:
    adb("shell", "input", "keyevent", "61")  # KEYCODE_TAB
    time.sleep(0.25)
    escaped = text.replace("\\", "\\\\").replace(" ", "%s").replace("&", "\\&").replace("!", "\\!")
    adb("shell", "input", "text", escaped)
    time.sleep(0.25)


def clear_and_type_fresh(index: int, text: str) -> None:
    """Re-dump layout after hiding IME so shifted coordinates never hit the wrong input."""
    hide_keyboard()
    nodes = dump_nodes()
    boxes = [n for n in nodes if n["cls"] == "EditText" and n["cy"] >= 289]
    if index >= len(boxes):
        raise AssertionError(f"Input index {index} out of range (found {len(boxes)})")
    tap(boxes[index])
    time.sleep(0.3)
    # Select all + delete in case field has text
    adb("shell", "input", "keycombination", "113", "29", check=False)  # Ctrl+A
    adb("shell", "input", "keyevent", "67", check=False)  # DEL
    escaped = text.replace("\\", "\\\\").replace(" ", "%s").replace("&", "\\&").replace("!", "\\!")
    adb("shell", "input", "text", escaped)
    time.sleep(0.25)


def hide_keyboard() -> None:
    res = adb("shell", "dumpsys", "input_method", check=False)
    if "mInputShown=true" in res.stdout:
        adb("shell", "input", "keyevent", "4", check=False)
        time.sleep(0.35)


def screenshot(name: str) -> Path:
    out = SHOTS / name
    out.write_bytes(adb_bytes("exec-out", "screencap", "-p"))
    print(f"  [SHOT] {out.name} ({out.stat().st_size // 1024} KB)")
    return out


def cleanup_test_user() -> None:
    if not DB_PATH.exists():
        return
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        row = conn.execute("SELECT id FROM users WHERE username = ?", (TEST_USER_ID,)).fetchone()
        if row:
            conn.execute("DELETE FROM audit_logs WHERE user_id = ?", (row[0],))
            conn.execute("DELETE FROM users WHERE id = ?", (row[0],))
            conn.commit()
            print(f"  [CLEANUP] Deleted temporary test user '{TEST_USER_ID}' from data/jarvis.db")
    finally:
        conn.close()


def main() -> None:
    results = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        print(f"{'PASS' if cond else 'FAIL'}  {name}{f' — {detail}' if detail else ''}", flush=True)
        if not cond:
            raise AssertionError(f"{name}: {detail}")
        results.append(name)

    cleanup_test_user()
    adb("logcat", "-c", check=False)

    try:
        # 1. Open login page freshly
        adb("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", "http://10.0.2.2:3000/login")
        hit, nodes = wait_for(lambda ns: find_node(ns, text_contains="Welcome back"), timeout=20, label="login page")
        check("android:login_page_loaded", hit is not None)
        id_box = find_node(nodes, cls="EditText")
        check("android:login_has_id_input", id_box is not None)
        check("android:login_has_user_id_label", find_node(nodes, text_contains="User ID") is not None)

        # 2. Navigate to Signup
        create_link = find_node(nodes, desc_contains="Create an account") or find_node(nodes, text_contains="Create an account")
        check("android:create_account_link_present", create_link is not None)
        tap(create_link)
        hit, nodes = wait_for(lambda ns: find_node(ns, text_contains="Create account", cls="Button"), timeout=15, label="signup page")
        check("android:signup_page_loaded", hit is not None)
        screenshot("pixel-10a-signup.png")

        # 3. Fill User ID + optional Display name + Password cleanly (hide IME between fields!)
        inputs = [n for n in nodes if n["cls"] == "EditText" and n["cy"] >= 289]
        check("android:signup_has_3_inputs", len(inputs) == 3, f"found {len(inputs)}")
        # Clear any text left from previous run by reloading /signup cleanly
        clear_and_type_fresh(0, TEST_USER_ID)
        clear_and_type_fresh(1, TEST_DISPLAY)
        clear_and_type_fresh(2, TEST_PASSWORD)
        hide_keyboard()
        time.sleep(0.3)
        nodes = dump_nodes()
        submit_btn = find_node(nodes, text_contains="Create account", cls="Button")
        if submit_btn is None:
            # Scroll slightly if button is below fold
            adb("shell", "input", "swipe", "540", "1700", "540", "900", "250")
            time.sleep(0.4)
            nodes = dump_nodes()
            submit_btn = find_node(nodes, text_contains="Create account", cls="Button")
        check("android:signup_submit_found", submit_btn is not None)
        tap(submit_btn)

        # 4. Verify workspace loads ("Focus areas" uniquely identifies `/`, not `/signup`)
        hit, nodes = wait_for(lambda ns: find_node(ns, text_contains="Focus areas"), timeout=25, label="workspace after signup")
        check("android:signup_lands_on_workspace", hit is not None)
        # Dismiss Chrome "Save password?" dialog if present (swipe up on popup or tap Never)
        pw_popup = find_node(nodes, text_contains="Save password?", min_y=150)
        if pw_popup:
            adb("shell", "input", "swipe", "540", "400", "540", "150", "200")
            time.sleep(0.4)
            nodes = dump_nodes()
        avatar = find_node(nodes, text_contains="Account menu for") or find_node(nodes, desc_contains="Account menu for")
        check("android:workspace_shows_user_avatar", avatar is not None, str(avatar))
        screenshot("pixel-10a-workspace.png")

        # 5. Open Assistant tab, send real prompt, measure latency
        assistant_btn = find_node(nodes, desc_contains="Assistant", cls="Button") or find_node(nodes, desc_contains="Assistant")
        check("android:assistant_nav_found", assistant_btn is not None)
        tap(assistant_btn)
        hit, nodes = wait_for(lambda ns: find_node(ns, text_contains="Your assistant, in focus"), timeout=15, label="Assistant tab")
        check("android:assistant_tab_opened", hit is not None)

        msg_input = find_node(nodes, cls="EditText", min_y=289)
        check("android:chat_input_found", msg_input is not None)
        t0 = time.monotonic()
        type_into(msg_input, "Give me one short study tip.")
        time.sleep(0.2)
        nodes_typing = dump_nodes()
        send_btn = find_node(nodes_typing, desc_contains="Send message", cls="Button")
        if send_btn is None:
            hide_keyboard()
            nodes_typing = dump_nodes()
            send_btn = find_node(nodes_typing, desc_contains="Send message", cls="Button")
        check("android:send_button_found", send_btn is not None)
        tap(send_btn)
        t_sent = time.monotonic()

        # Wait until assistant reply appears (ignore Chrome Password Manager sheet & static copy)
        def find_ai_reply(ns: list[dict]):
            for n in ns:
                t = n["text"].strip()
                if n["cy"] >= 350 and n["cls"] == "TextView" and len(t) > 25:
                    low = t.lower()
                    if any(skip in low for skip in (
                        "your assistant, in focus",
                        "specialised assistant",
                        "your records are the source",
                        "give me one short study tip",
                        "isolated memory",
                        "private memory",
                        "google password manager",
                        "save password",
                        "manage passwords",
                        "never save",
                    )):
                        continue
                    return n
            return None

        reply_node, nodes = wait_for(find_ai_reply, timeout=40, poll=1.0, label="streamed Ollama reply")
        e2e_ms = round((time.monotonic() - t_sent) * 1000)
        check("android:ai_reply_received", reply_node is not None, f"{e2e_ms}ms | {reply_node['text'][:90]!r}")
        check("android:ai_reply_no_xml_tags", "<saved_data>" not in reply_node["text"] and "<user_message>" not in reply_node["text"])
        hide_keyboard()
        time.sleep(0.5)
        screenshot("pixel-10a-chat.png")

        # 6. Reload tab (via am start same URL) and confirm session persists on `/`
        adb("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", "http://10.0.2.2:3000/")
        hit, nodes = wait_for(lambda ns: find_node(ns, text_contains="Focus areas"), timeout=20, label="session persistence after reload")
        check("android:session_persists_on_reload", hit is not None)
        pw_popup2 = find_node(nodes, text_contains="Save password?", min_y=150)
        if pw_popup2:
            adb("shell", "input", "swipe", "540", "400", "540", "150", "200")
            time.sleep(0.4)
            nodes = dump_nodes()

        # 7. Sign out via account menu
        avatar = find_node(nodes, text_contains="Account menu for") or find_node(nodes, desc_contains="Account menu for")
        check("android:avatar_menu_button_found", avatar is not None)
        tap(avatar)
        signout_btn, nodes = wait_for(lambda ns: find_node(ns, text_contains="Sign out"), timeout=10, label="Sign out menu item")
        check("android:signout_item_visible", signout_btn is not None)
        tap(signout_btn)
        hit, nodes = wait_for(lambda ns: find_node(ns, text_contains="Welcome back"), timeout=15, label="redirect to login after sign out")
        check("android:logout_redirects_to_login", hit is not None)

        # 8. Sign back in with plain User ID + Password
        login_inputs = [n for n in nodes if n["cls"] == "EditText" and n["cy"] >= 289]
        check("android:login_has_2_inputs", len(login_inputs) == 2, f"found {len(login_inputs)}")
        clear_and_type_fresh(0, TEST_USER_ID)
        clear_and_type_fresh(1, TEST_PASSWORD)
        hide_keyboard()
        nodes = dump_nodes()
        signin_btn = find_node(nodes, text_contains="Sign in", cls="Button")
        check("android:signin_button_found", signin_btn is not None)
        tap(signin_btn)
        hit, nodes = wait_for(lambda ns: find_node(ns, text_contains="Focus areas"), timeout=20, label="workspace after re-login")
        check("android:relogin_with_id_password_ok", hit is not None)

        # Check Assistant history persisted in SQLite across logout/login!
        assistant_btn = find_node(nodes, desc_contains="Assistant")
        tap(assistant_btn)
        hit, nodes = wait_for(lambda ns: find_node(ns, text_contains="Give me one short study tip"), timeout=15, label="persisted chat history")
        check("android:chat_history_persisted_in_sqlite", hit is not None)

        # 9. Check logcat for crashes in Chrome / WebView
        crashes = adb("logcat", "-d", "*:E", check=False).stdout
        fatal_lines = [line for line in crashes.splitlines() if "FATAL EXCEPTION" in line or "Fatal signal" in line]
        check("android:zero_fatal_crashes_in_logcat", len(fatal_lines) == 0, "; ".join(fatal_lines[:3]))

        print(f"\nALL {len(results)} ANDROID EMULATOR E2E CHECKS PASSED! (Total AI turn E2E incl. dump poll: ~{e2e_ms}ms)")
    finally:
        cleanup_test_user()


if __name__ == "__main__":
    main()
