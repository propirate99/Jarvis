import { useCallback, useEffect, useRef, useState } from "react";
import { MODULE_BY_ID } from "./modules";
import type { ModuleId } from "./modules";
import {
  getStandaloneHistory,
  resetStandaloneThread,
  sendStandaloneTurn,
} from "./standalone-store";

export type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  /** ISO timestamp, shown as a small time under each bubble */
  createdAt: string;
};

/* =====================================================================
   BACKEND ADAPTER
   These four functions are the ONLY place the UI talks to FastAPI.
   If your endpoints differ, change them here and nowhere else.
   Every call takes a moduleId, so there is no global conversation.

   DESIGN NOTE:
   Local browsers use the same-origin Next.js proxy, keeping the API bound
   to loopback. Hosted GitHub Pages uses an explicitly configured HTTPS API.
   ===================================================================== */

/**
 * Backend API URL resolution:
 * 1. NEXT_PUBLIC_API_URL environment variable if provided at build time (e.g., via GitHub Actions)
 * 2. Query parameter override (?api=https://... or ?backend=...) saved silently to localStorage
 * 3. Stored localStorage URL ("jarvis_api_url")
 * 4. Same-origin Next.js proxy for local/LAN use
 */
function normalizeApiUrl(value: string): string {
  const url = new URL(value.trim(), window.location.href);
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    throw new Error("The JARVIS API URL must use HTTP or HTTPS.");
  }
  if (url.username || url.password) {
    throw new Error("Do not put credentials in the JARVIS API URL.");
  }
  const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (url.protocol === "http:" && !loopback) {
    throw new Error("Remote JARVIS backends must use HTTPS.");
  }
  url.search = "";
  url.hash = "";
  return url.toString().replace(/\/+$/, "");
}

function safeNormalizeApiUrl(value: string): string | null {
  try {
    return normalizeApiUrl(value);
  } catch {
    return null;
  }
}

export function isStaticPagesHost(): boolean {
  if (typeof window === "undefined") return false;
  return window.location.hostname.toLowerCase().endsWith(".github.io");
}

export function setConfiguredApiUrl(rawUrl: string): string {
  const cleanUrl = normalizeApiUrl(rawUrl);
  try {
    localStorage.setItem("jarvis_api_url", cleanUrl);
  } catch {
    // Storage may be disabled; caller can still use ?api= query parameter.
  }
  return cleanUrl;
}

export function clearConfiguredApiUrl(): void {
  try {
    localStorage.removeItem("jarvis_api_url");
  } catch {
    // Ignore storage errors.
  }
}

export function getSavedApiUrl(): string {
  if (typeof window === "undefined") return "";
  try {
    return localStorage.getItem("jarvis_api_url")?.trim() || "";
  } catch {
    return "";
  }
}

export function getApiBase(): string {
  const envUrl =
    process.env.NEXT_PUBLIC_API_URL ||
    process.env.NEXT_PUBLIC_JARVIS_API_URL ||
    process.env.NEXT_PUBLIC_JARVIS_API;

  if (typeof window === "undefined") {
    return envUrl ? envUrl.trim().replace(/\/+$/, "") : "http://127.0.0.1:8000";
  }

  // Check URL query parameter: ?api=https://... or ?backend=...
  let queryApi: string | null = null;
  try {
    const params = new URLSearchParams(window.location.search);
    queryApi = params.get("api") || params.get("backend");
  } catch {
    // The browser URL is unavailable; continue with configured fallbacks.
  }
  if (queryApi?.trim()) {
    const cleanUrl = safeNormalizeApiUrl(queryApi);
    if (cleanUrl) {
      try {
        localStorage.setItem("jarvis_api_url", cleanUrl);
      } catch {
        // The URL remains usable for this page even when storage is disabled.
      }
      return cleanUrl;
    }
  }

  // Check silently stored localStorage URL
  let storedUrl: string | null = null;
  try {
    storedUrl = localStorage.getItem("jarvis_api_url");
  } catch {
    // Continue to the configured URL if storage is disabled.
  }
  if (storedUrl?.trim()) {
    const cleanStored = safeNormalizeApiUrl(storedUrl);
    if (cleanStored) return cleanStored;
    try {
      localStorage.removeItem("jarvis_api_url");
    } catch {
      // Ignore storage errors.
    }
  }

  // Build-time env URL fallback
  if (envUrl && envUrl.trim()) {
    const cleanEnv = safeNormalizeApiUrl(envUrl);
    if (cleanEnv) return cleanEnv;
  }

  // Use the same-origin proxy for local, LAN, emulator, and tunneled/full-stack hosts.
  // Static GitHub Pages has no backend unless configured above.
  return "";
}

export function isStaticBackendMissing(): boolean {
  return isStaticPagesHost() && !getApiBase();
}

export function isStandaloneMode(): boolean {
  return isStaticBackendMissing();
}

export function getWsBase(): string {
  const api = getApiBase();
  return api.replace(/^http:/, "ws:").replace(/^https:/, "wss:");
}

export function getBackendUrls() {
  const base = getApiBase();
  const origin =
    base || (typeof window !== "undefined" ? window.location.origin : "http://127.0.0.1:8000");
  return {
    httpUrl: origin,
    wsUrl: origin.replace(/^https:/, "wss:").replace(/^http:/, "ws:"),
  };
}

const THREAD = "main";
let memoryCsrfToken = "";

export function setCsrfToken(token: string): void {
  memoryCsrfToken = token;
}

export function clearCsrfToken(): void {
  memoryCsrfToken = "";
}

export function getCsrfToken(): string {
  if (memoryCsrfToken) return memoryCsrfToken;
  if (typeof document !== "undefined") {
    const match = document.cookie.match(/(?:^|;\s*)jarvis_csrf=([^;]+)/);
    if (match?.[1]) return decodeURIComponent(match[1]);
  }
  return "";
}

const threadPath = (moduleId: ModuleId) =>
  `/api/modules/${MODULE_BY_ID[moduleId].apiId}/threads/${THREAD}`;

async function authorizedFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const headers = new Headers(init?.headers);
  const method = (init?.method ?? "GET").toUpperCase();
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = getCsrfToken();
    if (csrf && !headers.has("X-CSRF-Token")) {
      headers.set("X-CSRF-Token", csrf);
    }
  }

  const response = await fetch(input, {
    ...init,
    headers,
    credentials: "include",
    cache: "no-store",
  });
  if (response.status === 401 && typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("jarvis:unauthorized"));
  }
  return response;
}

async function responseError(response: Response): Promise<Error> {
  const data: unknown = await response.json().catch(() => ({}));
  const detail = data && typeof data === "object" && "detail" in data ? data.detail : undefined;
  return new Error(typeof detail === "string" ? detail : `Request failed (${response.status})`);
}

export async function fetchHistory(moduleId: ModuleId): Promise<ChatMessage[]> {
  if (isStandaloneMode()) {
    return getStandaloneHistory(moduleId);
  }
  const data = await http<RawMessage[] | { messages?: RawMessage[] }>(`${threadPath(moduleId)}/messages`);
  const list = Array.isArray(data) ? data : data.messages ?? [];
  return list.map((raw) => normalise(raw, "assistant"));
}

/**
 * sendTurn — Authenticated SSE response with automatic POST fallback.
 */
export async function sendTurn(
  moduleId: ModuleId,
  message: string,
  onDelta?: (token: string) => void,
  onReplace?: (text: string) => void
): Promise<ChatMessage> {
  if (isStandaloneMode()) {
    const msg = await sendStandaloneTurn(moduleId, message);
    onReplace?.(msg.content);
    return msg;
  }
  const streamPath = `${threadPath(moduleId)}/stream`;
  const directUrl = `${getApiBase()}${streamPath}`;
  const fallbackPost = async () => {
    const data = await http<RawMessage>(`${threadPath(moduleId)}/chat`, {
      method: "POST",
      body: JSON.stringify({ message }),
    });
    return normalise({ ...data, role: "assistant" }, "assistant");
  };

  let response: Response;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 130_000);
  let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
  try {
    try {
      response = await authorizedFetch(directUrl, {
        method: "POST",
        headers: { Accept: "text/event-stream", "Content-Type": "application/json" },
        body: JSON.stringify({ message }),
        signal: controller.signal,
      });
    } catch (caught) {
      if (caught instanceof TypeError) return await fallbackPost();
      throw caught;
    }
    if (!response.ok) {
      await response.body?.cancel().catch(() => undefined);
      throw await responseError(response);
    }
    if (!response.body) return await fallbackPost();

    let accumulated = "";
    let finalId = newId("m");
    let finalCreatedAt = new Date().toISOString();
    let buffer = "";
    let receivedDone = false;
    let receivedMetaDone = false;
    const decoder = new TextDecoder();
    reader = response.body.getReader();

    function processEvent(event: string): boolean {
      const data = event
        .split(/\r?\n/)
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trimStart())
        .join("\n");
      if (!data) return false;
      if (data === "[DONE]") return true;
      let chunk: {
        delta?: string;
        replace?: string;
        done?: boolean;
        id?: number;
        created_at?: string;
        error?: string;
      };
      try {
        chunk = JSON.parse(data) as typeof chunk;
      } catch {
        return false;
      }
      if (chunk.error) throw new Error(chunk.error);
      if (typeof chunk.replace === "string") {
        accumulated = chunk.replace;
        onReplace?.(chunk.replace);
      } else if (chunk.delta) {
        accumulated += chunk.delta;
        onDelta?.(chunk.delta);
      }
      if (chunk.done) {
        receivedMetaDone = true;
        if (chunk.id) finalId = String(chunk.id);
        if (chunk.created_at) finalCreatedAt = toIso(chunk.created_at);
      }
      return false;
    }

    while (!receivedDone) {
      const { value, done } = await reader.read();
      buffer = (buffer + decoder.decode(value, { stream: !done })).replace(/\r\n/g, "\n");
      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        receivedDone = processEvent(buffer.slice(0, boundary));
        buffer = buffer.slice(boundary + 2);
        if (receivedDone) break;
        boundary = buffer.indexOf("\n\n");
      }
      if (done) {
        if (buffer.trim()) receivedDone = processEvent(buffer);
        if (!receivedDone && !receivedMetaDone) {
          throw new Error("The connection stopped before JARVIS finished replying. Please retry.");
        }
        break;
      }
    }

    return {
      id: finalId,
      role: "assistant",
      content: accumulated,
      createdAt: finalCreatedAt,
    };
  } catch (caught) {
    if (controller.signal.aborted) {
      throw new Error("JARVIS took too long to respond. Please try again.");
    }
    throw caught;
  } finally {
    clearTimeout(timeout);
    await reader?.cancel().catch(() => undefined);
  }
}

export async function resetThread(moduleId: ModuleId): Promise<void> {
  if (isStandaloneMode()) {
    resetStandaloneThread(moduleId);
    return;
  }
  await http(threadPath(moduleId), { method: "DELETE" });
}

export async function checkHealth(): Promise<void> {
  if (isStandaloneMode()) {
    return;
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 3500);
  try {
    const base = getApiBase();
    const directUrl = `${base}/health`;
    try {
      const response = await fetch(directUrl, { signal: controller.signal, cache: "no-store" });
      if (response.ok) return;
    } catch {
      // Direct call failed, fallback to Next.js proxy rewrite when distinct
    }
    if (directUrl !== "/health") {
      const proxyResponse = await fetch("/health", { signal: controller.signal, cache: "no-store" });
      if (proxyResponse.ok) return;
    }
    throw new Error("Health check failed");
  } finally {
    clearTimeout(timer);
  }
}

/* ---------- plumbing (no need to touch) ---------- */
let idSeq = 0;
function newId(prefix: string): string {
  idSeq += 1;
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${idSeq}-${Math.random().toString(36).slice(2, 8)}`;
}

type RawMessage = {
  id?: string | number;
  role?: string;
  content?: string;
  reply?: string;
  text?: string;
  created_at?: string;
  createdAt?: string;
  timestamp?: string;
};

async function http<T>(path: string, init?: RequestInit): Promise<T> {
  const base = getApiBase();
  const directUrl = `${base}${path}`;
  let response: Response;
  try {
    response = await authorizedFetch(directUrl, {
      ...init,
      headers: { "Content-Type": "application/json", ...init?.headers },
    });
  } catch (caught) {
    if (!(caught instanceof TypeError) || directUrl === path) throw caught;
    // If direct connection fails, fall back to Next.js proxy rewrite
    response = await authorizedFetch(path, {
      ...init,
      headers: { "Content-Type": "application/json", ...init?.headers },
    });
  }
  if (!response.ok) throw await responseError(response);
  const data: unknown = await response.json();
  return data as T;
}

// SQLite writes "2026-11-22 12:34:56" in UTC with no zone, which browsers read as local time.
function toIso(value: string | undefined): string {
  if (!value) return new Date().toISOString();
  return /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}/.test(value) ? `${value.replace(" ", "T")}Z` : value;
}

function normalise(raw: RawMessage, fallbackRole: ChatMessage["role"]): ChatMessage {
  return {
    id: String(raw.id ?? `m-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`),
    role: raw.role === "user" ? "user" : raw.role === "assistant" ? "assistant" : fallbackRole,
    content: raw.content ?? raw.reply ?? raw.text ?? "",
    createdAt: toIso(raw.created_at ?? raw.createdAt ?? raw.timestamp),
  };
}

/* =====================================================================
   useModuleChat(moduleId)
   One call per module page. All state lives inside that call, so a draft,
   a spinner, an error or a reset in one module cannot reach another one.

   The filtered SSE reply is appended when generation and output checks finish.
   ===================================================================== */
export function useModuleChat(moduleId: ModuleId, active: boolean) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const historyLoaded = useRef(false);

  // Load saved history on first open, and retry after the user returns to the tab.
  useEffect(() => {
    if (!active || historyLoaded.current) return;
    let cancelled = false;
    fetchHistory(moduleId)
      .then((history) => {
        if (cancelled) return;
        historyLoaded.current = true;
        setMessages((previous) => (previous.length === 0 ? history : previous));
        setNotice("");
      })
      .catch(() => {
        if (!cancelled) setNotice("Couldn't load the saved conversation. Return to this tab to retry.");
      });
    return () => {
      cancelled = true;
    };
  }, [active, moduleId]);

  const send = useCallback(
    async (text?: string) => {
      const message = (text ?? draft).trim();
      if (!message || loading) return;

      setError("");
      setNotice("");

      // Immediately show the user bubble.
      setMessages((previous) => [
        ...previous,
        { id: newId("local"), role: "user", content: message, createdAt: new Date().toISOString() },
      ]);
      setDraft("");
      setLoading(true);

      // Insert an empty assistant bubble that we'll fill token-by-token.
      const streamId = newId("stream");
      setMessages((previous) => [
        ...previous,
        { id: streamId, role: "assistant", content: "", createdAt: new Date().toISOString() },
      ]);

      try {
        const reply = await sendTurn(
          moduleId,
          message,
          (token) => {
            // Append each streamed token to the placeholder bubble.
            setMessages((previous) =>
              previous.map((msg) =>
                msg.id === streamId ? { ...msg, content: msg.content + token } : msg
              )
            );
          },
          (replaced) => {
            setMessages((previous) =>
              previous.map((msg) =>
                msg.id === streamId ? { ...msg, content: replaced } : msg
              )
            );
          }
        );

        // Replace the stream placeholder with the finalised message (correct id/timestamp).
        setMessages((previous) =>
          previous.map((msg) => (msg.id === streamId ? reply : msg))
        );
      } catch (caught) {
        // Remove the empty placeholder on error.
        setMessages((previous) => previous.filter((msg) => msg.id !== streamId));
        setError(caught instanceof Error ? caught.message : "Could not reach the local JARVIS service.");
      } finally {
        setLoading(false);
      }
    },
    [draft, loading, moduleId]
  );

  const reset = useCallback(async () => {
    if (loading) return;
    try {
      await resetThread(moduleId);
      setMessages([]);
      setError("");
      setNotice("Conversation cleared.");
    } catch {
      setNotice("Couldn't clear this conversation on the backend. Your visible chat was kept.");
    }
  }, [loading, moduleId]);

  return { messages, draft, setDraft, loading, error, notice, send, reset };
}
