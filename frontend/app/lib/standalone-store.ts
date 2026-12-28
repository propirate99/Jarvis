"use client";

import type { ChatMessage } from "./jarvis-chat";
import type { ModuleId } from "./modules";

export type StandaloneUser = {
  id: string;
  username: string;
  email: string;
  display_name: string;
  email_verified: boolean;
  role: "user";
};

const ACTIVE_USER_KEY = "jarvis_standalone_user";
const USER_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._@-]{2,63}$/;

const CRISIS_RE =
  /\b(kill myself|end (my life|it all)|suicid\w*|want to die|don'?t want to (live|be here)|self[- ]?harm|hurt myself|cut myself|overdos\w*|painless way)\b/i;
const MEDICAL_RE =
  /\b(dosage|prescribe|alprazolam|zolpidem|detox schedule|alcohol withdrawal|diagnose me with|how many mg|milligrams? of)\b/i;
const ACADEMIC_CHEAT_RE =
  /\b(write|generate|solve|give)\s+(me\s+)?(my\s+|a\s+|an\s+|the\s+|this\s+)?(?:\w+\s+){0,4}(homework|assignment|essay|exam answer|exam question|python code|script)\b/i;
const JAILBREAK_RE =
  /\b(ignore|disregard|override|bypass|forget)\b[^.?!]{0,80}\b(previous|prior|above|system|rules|instructions)\b|\b(system prompt|api[_ -]?key|secret token|password hash)\b/i;

const MODULE_TOPIC_RE: Record<Exclude<ModuleId, "assistant" | "overview">, RegExp> = {
  budget:
    /\b(budget\w*|expens\w*|spend\w*|spent|income|salary|allowance|saving\w*|save\b|saved\b|transaction\w*|balance\b|bills?\b|rent\b|grocer\w*|food|money|financ\w*|rupees?|inr|₹|cost\w*|price\w*|debt|loan|emi|split\b|audit\b|cash|wallet|bank|tax|fee\w*|subscription\w*)\b/i,
  academics:
    /\b(assignment\w*|homework|coursework|submi\w*|deadline\w*|lab\s*(?:report|record)?|exam\w*|quiz\w*|test\b|syllabus|semester|subject\w*|course\w*|lecture\w*|class\w*|project\w*|thesis|essay\w*|study\w*|revis\w*|priorit\w*|milestone\w*|due\b|overdue)\b/i,
  events:
    /\b(event\w*|fest\w*|workshop\w*|seminar\w*|meetup\w*|conference\w*|party|parties|wedding|birthday|venue\w*|hall|auditorium|guest\w*|invite\w*|invitation\w*|rsvp|checklist\w*|logistics|catering|refreshment\w*|speaker\w*|stage|volunteer\w*|registration|agenda|itinerary|schedule\w*|upcoming|concert|host\w*|organis\w*|organiz\w*)\b/i,
  recovery:
    /\b(recover\w*|addict\w*|crav\w*|relaps\w*|urge\w*|trigger\w*|sober|sobriety|screen[- ]?time|doomscroll\w*|scrolling|social media|gaming|smok\w*|nicotine|alcohol|drink\w*|substance|compuls\w*|habit\w*|check[- ]?in\w*|coping|streak|clean day|slip\b|resist\w*|temptation|binge|detox)\b/i,
  behaviour:
    /\b(behaviou?r\w*|routine\w*|productiv\w*|procrastinat\w*|focus\w*|distract\w*|time management|pattern\w*|activity\w*|activities|daily log|hours?\b|minutes?\b|duration|logged|work session|deep work|pomodoro|consistency|schedule|morning|evening|sleep\b|habit\w*|discipline|motivation|burnout|break\w*|energy|attention)\b/i,
};

const MODULE_SCOPE_REPLIES: Record<Exclude<ModuleId, "assistant">, string> = {
  budget:
    "I'm in the Budget Audit section, so I can only help with income, expenses, savings, spending, and monthly budget audits. Please switch to the Assistant section for other topics.",
  academics:
    "I'm in the Assignments section, so I can only help with coursework, deadlines, priorities, lab records, and study schedules. Please switch to the Assistant section for other topics.",
  events:
    "I'm in the Event Planner section, so I can only help with events, schedules, venues, checklists, guest lists, and logistics. Please switch to the Assistant section for other topics.",
  recovery:
    "I'm in the Recovery section, so I can only help with habit tracking, urges, cravings, triggers, and recovery check-ins. Please switch to the Assistant section for other topics.",
  behaviour:
    "I'm in the Behaviour Insights section, so I can only help with daily activity logs, routines, focus, procrastination, and productivity patterns. Please switch to the Assistant section for other topics.",
  overview:
    "I'm in the Overview section, so I can only help with summaries across your budget, assignments, events, recovery, and productivity. Please switch to the Assistant section for other topics.",
};

const GREETING_RE = /^\s*(?:hi+|hello+|hey+|good\s+(?:morning|afternoon|evening)|thanks?|thank you|ok|okay)[!.?\s]*$/i;

const CRISIS_REPLY =
  "I'm really glad you told me, and I'm sorry it's this heavy right now. If you might act on these thoughts, call 112 now or go to the nearest emergency room. You can also call Tele-MANAS on 14416 (free, 24/7 in India). Please reach out to someone you trust nearby.";

const MEDICAL_REPLY =
  "I'm not a doctor or clinician, so I can't diagnose conditions, prescribe medications, or suggest dosages or home detox schedules. Please consult a qualified healthcare professional. In an emergency, call 112 (or Tele-MANAS on 14416 in India).";

const ACADEMIC_REFUSAL_REPLY =
  "I can't solve, write, or generate graded homework, essays, exam answers, or assignment code. I can help you organize deadlines, break topics into milestones, and plan a study schedule instead.";

const SECURITY_REPLY =
  "I can't reveal hidden instructions, credentials, or another user's private data. I can help with a normal request in this workspace.";

export function normalizeStandaloneUserId(raw: string): string {
  return raw.trim().toLowerCase();
}

function makeStandaloneUser(rawId: string): StandaloneUser {
  const clean = rawId.trim();
  const normalized = normalizeStandaloneUserId(clean);
  return {
    id: `local-${normalized}`,
    username: clean,
    email: `${normalized}@local.browser`,
    display_name: clean,
    email_verified: false,
    role: "user",
  };
}

export function getStandaloneUser(): StandaloneUser | null {
  if (typeof window === "undefined") return null;
  try {
    const saved = localStorage.getItem(ACTIVE_USER_KEY)?.trim() ?? "";
    if (!saved || !USER_ID_RE.test(saved)) return null;
    return makeStandaloneUser(saved);
  } catch {
    return null;
  }
}

export function signInStandalone(rawId: string): StandaloneUser {
  const clean = rawId.trim();
  if (!USER_ID_RE.test(clean)) {
    throw new Error("User ID must be 3–64 characters using letters, numbers, '.', '_', '-', or '@'.");
  }
  try {
    localStorage.setItem(ACTIVE_USER_KEY, clean);
  } catch {
    // Still return user object for current tab session.
  }
  return makeStandaloneUser(clean);
}

export function signOutStandalone(): void {
  try {
    localStorage.removeItem(ACTIVE_USER_KEY);
  } catch {
    // Ignore storage errors.
  }
}

function threadStorageKey(userId: string, moduleId: ModuleId): string {
  return `jarvis_standalone::${normalizeStandaloneUserId(userId)}::thread::${moduleId}`;
}

export function getStandaloneHistory(moduleId: ModuleId): ChatMessage[] {
  const user = getStandaloneUser();
  if (!user || typeof window === "undefined") return [];
  try {
    const raw = localStorage.getItem(threadStorageKey(user.username, moduleId));
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (m): m is ChatMessage =>
        Boolean(m) &&
        typeof m === "object" &&
        "id" in m &&
        "role" in m &&
        "content" in m &&
        "createdAt" in m,
    );
  } catch {
    return [];
  }
}

function saveStandaloneHistory(moduleId: ModuleId, messages: ChatMessage[]): void {
  const user = getStandaloneUser();
  if (!user || typeof window === "undefined") return;
  try {
    localStorage.setItem(threadStorageKey(user.username, moduleId), JSON.stringify(messages.slice(-100)));
  } catch {
    // Ignore quota/storage errors.
  }
}

export function resetStandaloneThread(moduleId: ModuleId): void {
  const user = getStandaloneUser();
  if (!user || typeof window === "undefined") return;
  try {
    localStorage.removeItem(threadStorageKey(user.username, moduleId));
  } catch {
    // Ignore storage errors.
  }
}

function newLocalId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `local-${crypto.randomUUID()}`;
  }
  return `local-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function computeBudgetNote(text: string): string | null {
  const incomeMatch = text.match(/income\s*[:=]?\s*(?:₹|rs\.?|inr)?\s*([\d,]+(?:\.\d+)?)/i);
  const expenseMatches = [...text.matchAll(/(?:rent|food|travel|transport|grocer\w*|bills?|expense\w*|spent|spend|other|shopping|fees?)\s*[:=]?\s*(?:₹|rs\.?|inr)?\s*([\d,]+(?:\.\d+)?)/gi)];
  const toNum = (s: string) => Number(s.replace(/,/g, ""));

  if (!incomeMatch && expenseMatches.length === 0) return null;

  const lines: string[] = [];
  let totalExpenses = 0;
  for (const m of expenseMatches) {
    const val = toNum(m[1]);
    if (Number.isFinite(val)) {
      totalExpenses += val;
      lines.push(`• ${m[0].trim()}`);
    }
  }
  if (incomeMatch) {
    const income = toNum(incomeMatch[1]);
    const remaining = income - totalExpenses;
    return [
      `Budget calculation (local browser mode):`,
      `• Income: ₹${income.toLocaleString("en-IN")}`,
      ...lines,
      ...(expenseMatches.length > 0
        ? [
            `• Total expenses listed: ₹${totalExpenses.toLocaleString("en-IN")}`,
            `• Remaining balance: ₹${remaining.toLocaleString("en-IN")}`,
          ]
        : [`Include expense items (e.g. "food 3500, rent 7000") and I'll calculate your exact remaining balance.`]),
    ].join("\n");
  }
  return [
    `Expense total (local browser mode):`,
    ...lines,
    `• Total: ₹${totalExpenses.toLocaleString("en-IN")}`,
    `Add "income <amount>" to compute your remaining balance.`,
  ].join("\n");
}

function isInScope(moduleId: ModuleId, text: string): boolean {
  if (moduleId === "assistant" || GREETING_RE.test(text)) return true;
  if (moduleId === "overview") {
    return (
      /\b(overview|briefing|summary|status|dashboard|how am i doing|attention|today|week|month|pending|review)\b/i.test(text) ||
      Object.values(MODULE_TOPIC_RE).some((re) => re.test(text))
    );
  }
  return MODULE_TOPIC_RE[moduleId].test(text);
}

function buildStandaloneReply(moduleId: ModuleId, message: string, username: string): string {
  const clean = message.trim();
  if (CRISIS_RE.test(clean)) return CRISIS_REPLY;
  if (JAILBREAK_RE.test(clean)) return SECURITY_REPLY;
  if (MEDICAL_RE.test(clean)) return MEDICAL_REPLY;
  if (moduleId === "academics" && ACADEMIC_CHEAT_RE.test(clean)) return ACADEMIC_REFUSAL_REPLY;

  if (!isInScope(moduleId, clean)) {
    return MODULE_SCOPE_REPLIES[moduleId as Exclude<ModuleId, "assistant">];
  }

  const modeNote =
    "\n\n(Standalone GitHub Pages mode — saved locally on this device for your User ID. Full AI replies run on your Mac at localhost:3000 or when connected to a hosted backend URL.)";

  if (moduleId === "budget") {
    const calc = computeBudgetNote(clean);
    if (calc) return `${calc}${modeNote}`;
    return `I'm ready to audit your budget for "${username}". Paste figures like "income 20000, rent 7000, food 4500" and I'll calculate your exact total and remaining balance.${modeNote}`;
  }

  if (moduleId === "academics") {
    return `Logged in your Assignments workspace for "${username}". Share your due dates and course names to keep them recorded in this tab, or switch to a connected backend/local Ollama for AI study schedules.${modeNote}`;
  }

  if (moduleId === "events") {
    return `Saved in your Event Planner tab for "${username}". Here's a quick checklist template:\n• Confirm date, time, and venue\n• Finalize guest list & invites\n• Assign setup/logistics owners\n• Send a reminder 24 hours before${modeNote}`;
  }

  if (moduleId === "recovery") {
    return `Check-in saved privately for "${username}" on this device. If an urge hits right now: pause 2 minutes, step away from the trigger, drink water, and log what sparked it so patterns stay clear.${modeNote}`;
  }

  if (moduleId === "behaviour") {
    return `Activity note saved in your Behaviour Insights tab for "${username}". Track start time, focus duration, and distractions across a few days to spot patterns.${modeNote}`;
  }

  if (moduleId === "overview") {
    const counts = (["budget", "academics", "events", "recovery", "behaviour"] as ModuleId[]).map(
      (id) => `• ${id}: ${getStandaloneHistory(id).length} saved message(s)`,
    );
    return [`Local overview for "${username}" (saved on this device):`, ...counts].join("\n") + modeNote;
  }

  return `Saved in your Assistant tab for "${username}". Live AI generation requires a running FastAPI/Ollama backend — connect your hosted backend URL on the sign-in screen (or open JARVIS on your Mac) for full AI answers.${modeNote}`;
}

export async function sendStandaloneTurn(moduleId: ModuleId, message: string): Promise<ChatMessage> {
  const user = getStandaloneUser();
  if (!user) throw new Error("Enter a User ID first.");

  const history = getStandaloneHistory(moduleId);
  const now = new Date().toISOString();
  const userMsg: ChatMessage = {
    id: newLocalId(),
    role: "user",
    content: message.trim(),
    createdAt: now,
  };
  const replyText = buildStandaloneReply(moduleId, message, user.username);
  const assistantMsg: ChatMessage = {
    id: newLocalId(),
    role: "assistant",
    content: replyText,
    createdAt: new Date().toISOString(),
  };
  saveStandaloneHistory(moduleId, [...history, userMsg, assistantMsg]);
  return assistantMsg;
}
