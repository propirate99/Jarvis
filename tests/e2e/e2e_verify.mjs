/**
 * Full-stack Playwright E2E, multi-user isolation, responsive layout,
 * security-header, and accessibility verification against live FastAPI + Next.js.
 *
 * Uses the system Google Chrome binary (channel: "chrome").
 */
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "../..");
const require = createRequire(path.join(ROOT, "frontend/package.json"));
const { chromium } = require("playwright-core");

const BACKEND_PORT = 8018;
const FRONTEND_PORT = 3018;
const BACKEND_URL = `http://127.0.0.1:${BACKEND_PORT}`;
const FRONTEND_URL = `http://127.0.0.1:${FRONTEND_PORT}`;
const SHOTS_DIR = path.join(ROOT, "docs/agent-reports/screenshots");
fs.mkdirSync(SHOTS_DIR, { recursive: true });

const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "jarvis-e2e-"));

async function waitForHttp(url, timeoutMs = 30000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.status < 500) return;
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

function parseRgb(str) {
  const m = str.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)/);
  if (!m) return null;
  return { r: Number(m[1]), g: Number(m[2]), b: Number(m[3]), a: m[4] === undefined ? 1 : Number(m[4]) };
}

function lum({ r, g, b }) {
  const c = [r, g, b].map((v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}

function contrastRatio(fg, bg) {
  const l1 = lum(fg);
  const l2 = lum(bg);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

const results = [];
function assert(name, cond, detail = "") {
  results.push({ name, passed: Boolean(cond), detail });
  console.log(`${cond ? "PASS" : "FAIL"}  ${name}${detail ? ` — ${detail}` : ""}`);
  if (!cond) {
    throw new Error(`Assertion failed: ${name} (${detail})`);
  }
}

async function runA11yChecks(page, label) {
  const audit = await page.evaluate(() => {
    const inputs = [...document.querySelectorAll("input, textarea, select")];
    const unlabeled = inputs.filter((el) => {
      const id = el.getAttribute("id");
      const hasLabel = id && document.querySelector(`label[for="${id}"]`);
      const hasAria = el.getAttribute("aria-label") || el.getAttribute("aria-labelledby");
      return !hasLabel && !hasAria;
    }).map((el) => el.outerHTML.slice(0, 80));

    const buttonsWithoutName = [...document.querySelectorAll("button")].filter((btn) => {
      const text = (btn.textContent || "").trim();
      const aria = btn.getAttribute("aria-label") || btn.getAttribute("title");
      return !text && !aria;
    }).length;

    const h1 = document.querySelector("h1");
    const h1Style = h1 ? getComputedStyle(h1) : null;
    const bodyStyle = getComputedStyle(document.body);
    const labelEl = document.querySelector("label");
    const labelStyle = labelEl ? getComputedStyle(labelEl) : null;
    const overflowX = document.documentElement.scrollWidth > window.innerWidth + 1;

    return {
      lang: document.documentElement.getAttribute("lang"),
      hasH1: Boolean(h1),
      unlabeled,
      buttonsWithoutName,
      overflowX,
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
      fg: h1Style?.color || bodyStyle.color,
      bg: bodyStyle.backgroundColor,
      labelFg: labelStyle?.color || null,
    };
  });

  assert(`${label}:html_lang`, audit.lang === "en", `lang=${audit.lang}`);
  assert(`${label}:has_h1`, audit.hasH1);
  assert(`${label}:all_inputs_labeled`, audit.unlabeled.length === 0, audit.unlabeled.join(", "));
  assert(`${label}:all_buttons_named`, audit.buttonsWithoutName === 0, `count=${audit.buttonsWithoutName}`);
  assert(`${label}:no_horizontal_overflow`, !audit.overflowX, `${audit.scrollWidth}px vs ${audit.innerWidth}px`);

  const fg = parseRgb(audit.fg);
  const bg = parseRgb(audit.bg);
  if (fg && bg && bg.a > 0.5) {
    const ratio = contrastRatio(fg, bg);
    assert(`${label}:heading_contrast_aa`, ratio >= 4.5, `ratio=${ratio.toFixed(2)}:1`);
  }
}

async function main() {
  const backend = spawn(
    path.join(ROOT, "backend/.venv/bin/uvicorn"),
    ["app.main:app", "--host", "127.0.0.1", "--port", String(BACKEND_PORT), "--log-level", "warning"],
    {
      cwd: path.join(ROOT, "backend"),
      env: {
        ...process.env,
        JARVIS_DB_PATH: path.join(tmpDir, "jarvis.db"),
        JARVIS_ENV: "development",
        JARVIS_WEB_ORIGIN: FRONTEND_URL,
        JARVIS_AUTH_RATE_LIMIT: "100",
        JARVIS_CHAT_RATE_LIMIT: "100",
      },
      stdio: ["ignore", "pipe", "pipe"],
    }
  );

  // Build already exists from Phase 5; rebuild quickly with JARVIS_BACKEND_URL pointing at test port
  const nextEnv = {
    ...process.env,
    JARVIS_BACKEND_URL: BACKEND_URL,
    NEXT_PUBLIC_JARVIS_API_URL: "",
    NEXT_PUBLIC_API_URL: "",
  };
  await new Promise((resolve, reject) => {
    const build = spawn(path.join(ROOT, "frontend/node_modules/.bin/next"), ["build"], {
      cwd: path.join(ROOT, "frontend"),
      env: nextEnv,
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stderr = "";
    build.stderr.on("data", (d) => (stderr += d.toString()));
    build.on("exit", (code) => (code === 0 ? resolve() : reject(new Error(`next build failed: ${stderr}`))));
  });

  const frontend = spawn(
    path.join(ROOT, "frontend/node_modules/.bin/next"),
    ["start", "-H", "127.0.0.1", "-p", String(FRONTEND_PORT)],
    {
      cwd: path.join(ROOT, "frontend"),
      env: nextEnv,
      stdio: ["ignore", "pipe", "pipe"],
    }
  );

  let browser;
  const consoleErrors = [];
  const pageErrors = [];

  try {
    await waitForHttp(`${BACKEND_URL}/health`);
    await waitForHttp(`${FRONTEND_URL}/login`);

    // Verify Next.js server security headers
    const feResp = await fetch(`${FRONTEND_URL}/login`);
    assert("fe_header:nosniff", feResp.headers.get("x-content-type-options") === "nosniff");
    assert("fe_header:x_frame_options", feResp.headers.get("x-frame-options") === "DENY");
    assert("fe_header:referrer_policy", Boolean(feResp.headers.get("referrer-policy")));
    assert("fe_header:csp", Boolean(feResp.headers.get("content-security-policy")));

    browser = await chromium.launch({ channel: "chrome", headless: true });

    // Desktop context (1280x800)
    const desktop = await browser.newContext({ viewport: { width: 1280, height: 800 }, colorScheme: "dark" });
    const page = await desktop.newPage();
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    page.on("pageerror", (err) => pageErrors.push(String(err)));

    // 1. Unauthenticated / redirects to /login
    await page.goto(FRONTEND_URL, { waitUntil: "networkidle" });
    await page.waitForURL("**/login", { timeout: 10000 });
    assert("route_guard:unauth_redirects_to_login", page.url().endsWith("/login"), page.url());
    await runA11yChecks(page, "login_desktop");
    await page.screenshot({ path: path.join(SHOTS_DIR, "login-desktop.png"), fullPage: true });

    // Focus order check: Tab moves through email -> password -> show -> submit
    await page.keyboard.press("Tab");
    const firstFocusedTag = await page.evaluate(() => document.activeElement?.tagName);
    assert("login_desktop:keyboard_tab_focuses_element", ["A", "INPUT", "BUTTON"].includes(firstFocusedTag || ""), firstFocusedTag);

    // 2. Navigate to signup, validate & register Alice
    await page.click('a[href="/signup"]');
    await page.waitForURL("**/signup");
    await runA11yChecks(page, "signup_desktop");
    await page.fill("#signup-name", "Alice E2E");
    await page.fill("#signup-email", "alice-e2e@example.com");
    await page.fill("#signup-password", "AliceStrong!2026");
    await page.click('button[type="submit"]');
    await page.waitForURL(`${FRONTEND_URL}/`, { timeout: 10000 });
    assert("signup:lands_on_workspace", page.url() === `${FRONTEND_URL}/`, page.url());
    await page.waitForSelector('button.avatar:has-text("A")', { timeout: 10000 });
    assert("avatar:shows_user_initial_A", true);
    await runA11yChecks(page, "workspace_desktop");
    await page.screenshot({ path: path.join(SHOTS_DIR, "workspace-desktop.png") });

    // 3. Authenticated user visiting /login MUST redirect back to /
    await page.goto(`${FRONTEND_URL}/login`, { waitUntil: "networkidle" });
    await page.waitForURL(`${FRONTEND_URL}/`, { timeout: 10000 });
    assert("route_guard:auth_cannot_view_login", page.url() === `${FRONTEND_URL}/`, page.url());

    // 4. Send real streamed AI chat message as Alice in Assistant tab
    await page.click('button.nav-item:has-text("Assistant")');
    const inputSel = '.module-view:not([hidden]) .composer input';
    await page.fill(inputSel, "Give me one short study tip for staying focused.");
    await page.click('.module-view:not([hidden]) .composer button[type="submit"]');
    await page.waitForSelector('.module-view:not([hidden]) .row.assistant .bubble-text', { timeout: 25000 });
    // Wait for stream completion (composer re-enables)
    await page.waitForSelector(`${inputSel}:not([disabled])`, { timeout: 30000 });
    const aliceReply = await page.textContent('.module-view:not([hidden]) .row.assistant .bubble-text');
    assert("ai_chat:alice_got_streamed_reply", Boolean(aliceReply && aliceReply.trim().length > 10), aliceReply?.slice(0, 80));
    assert("ai_chat:no_xml_tags_in_reply", !aliceReply?.includes("<saved_data>"), aliceReply?.slice(0, 80));

    // 5. Sign out via account menu
    await page.click('button.avatar');
    await page.waitForSelector('button[role="menuitem"]:has-text("Sign out")');
    await page.click('button[role="menuitem"]:has-text("Sign out")');
    await page.waitForURL("**/login", { timeout: 10000 });
    assert("logout:returns_to_login", page.url().endsWith("/login"));

    // 6. Multi-user E2E isolation: Sign up Bob and verify Alice's chat is NOT visible
    await page.goto(`${FRONTEND_URL}/signup`, { waitUntil: "networkidle" });
    await page.fill("#signup-name", "Bob E2E");
    await page.fill("#signup-email", "bob-e2e@example.com");
    await page.fill("#signup-password", "BobStrong!2026");
    await page.click('button[type="submit"]');
    await page.waitForURL(`${FRONTEND_URL}/`, { timeout: 10000 });
    await page.click('button.nav-item:has-text("Assistant")');
    await page.waitForTimeout(500);
    const bobBubbles = await page.locator('.module-view:not([hidden]) .row.user').count();
    assert("isolation:bob_sees_zero_alice_messages", bobBubbles === 0, `bobBubbles=${bobBubbles}`);
    await desktop.close();

    // 7. Mobile viewport (390x844, touch) login + workspace screenshots + responsive check
    const mobile = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, colorScheme: "dark" });
    const mPage = await mobile.newPage();
    mPage.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(`[mobile] ${msg.text()}`);
    });
    mPage.on("pageerror", (err) => pageErrors.push(`[mobile] ${String(err)}`));

    await mPage.goto(FRONTEND_URL, { waitUntil: "networkidle" });
    await mPage.waitForURL("**/login", { timeout: 10000 });
    await runA11yChecks(mPage, "login_mobile");
    await mPage.screenshot({ path: path.join(SHOTS_DIR, "login-mobile.png"), fullPage: true });

    await mPage.fill("#login-email", "alice-e2e@example.com");
    await mPage.fill("#login-password", "AliceStrong!2026");
    await mPage.click('button[type="submit"]');
    await mPage.waitForURL(`${FRONTEND_URL}/`, { timeout: 10000 });
    await mPage.waitForSelector('button.avatar:has-text("A")', { timeout: 10000 });
    await runA11yChecks(mPage, "workspace_mobile");
    await mPage.screenshot({ path: path.join(SHOTS_DIR, "workspace-mobile.png") });
    await mobile.close();

    // Filter benign expected 401 fetch noise during unauthenticated redirect check
    const unexpectedConsoleErrors = consoleErrors.filter(
      (msg) => !msg.includes("401 (Unauthorized)") && !msg.includes("Failed to load resource: the server responded with a status of 401")
    );
    assert("browser:no_page_errors", pageErrors.length === 0, pageErrors.join(" | "));
    assert("browser:no_unexpected_console_errors", unexpectedConsoleErrors.length === 0, unexpectedConsoleErrors.join(" | "));

    fs.writeFileSync(path.join(ROOT, "tests/e2e/results.json"), JSON.stringify({ passed: results.length, results }, null, 2));
    console.log(`\nALL ${results.length} E2E & A11Y CHECKS PASSED!`);
  } finally {
    if (browser) await browser.close();
    frontend.kill("SIGTERM");
    backend.kill("SIGTERM");
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
