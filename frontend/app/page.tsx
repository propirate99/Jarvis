"use client";

import { useEffect, useRef, useState } from "react";
import type { CSSProperties } from "react";
import Image from "next/image";
import { useRouter } from "next/navigation";
import { Icon } from "./components/Icon";
import { InstallAppButton } from "./components/InstallAppButton";
import { ModuleChat } from "./components/ModuleChat";
import { useAuth } from "./lib/auth";
import { trackPointer, useLiquidLens } from "./lib/glass";
import { checkHealth, useModuleChat } from "./lib/jarvis-chat";
import { FOCUS_MODULES, MODULES } from "./lib/modules";
import type { ModuleDef, ModuleId } from "./lib/modules";

/* One page per sidebar module. Each instance owns its own chat state through
   useModuleChat, so drafts, spinners, errors and resets never cross tabs.
   Pages stay mounted once opened (just hidden), so a reply that arrives while
   you are on another tab lands in the right place. */
function ModulePage({
  module,
  active,
  userInitial,
  onOpen,
}: {
  module: ModuleDef;
  active: boolean;
  userInitial: string;
  onOpen: (id: ModuleId) => void;
}) {
  const chat = useModuleChat(module.id, active);

  return (
    <section className="module-view" hidden={!active} aria-label={module.label}>
      <div className="heading">
        <div>
          <h1>{module.title}</h1>
          <p>{module.description}</p>
        </div>
        {chat.messages.length > 0 && (
          <button type="button" className="soft-button" onClick={() => void chat.reset()} disabled={chat.loading}>
            <Icon name="refresh" size={15} /> New conversation
          </button>
        )}
      </div>

      {chat.notice && <div className="notice" role="status">{chat.notice}</div>}

      {module.id === "overview" && (
        <>
          <h2 className="section-title">Focus areas</h2>
          <section className="cards">
            {FOCUS_MODULES.map((focus) => (
              <button
                type="button"
                className={`card surface accent-${focus.accent}`}
                key={focus.id}
                onClick={() => onOpen(focus.id)}
                onPointerMove={trackPointer}
              >
                <span className="card-icon"><Icon name={focus.icon} size={21} /></span>
                <h3>{focus.label}</h3>
                <p>{focus.cardText}</p>
                <span className="card-open">Open <Icon name="chevron" size={14} /></span>
              </button>
            ))}
          </section>
          <h2 className="section-title">Ask JARVIS</h2>
        </>
      )}

      <ModuleChat
        module={module}
        messages={chat.messages}
        draft={chat.draft}
        loading={chat.loading}
        error={chat.error}
        userInitial={userInitial}
        onDraftChange={chat.setDraft}
        onSend={(text) => void chat.send(text)}
      />

      <p className="principle">
        <Icon name="shield" size={15} />
        Your records are the source of truth. Each tab keeps its own conversation memory, so nothing carries over between them.
      </p>
    </section>
  );
}

export default function Home() {
  const router = useRouter();
  const { user, loading: authLoading, logout, resendVerification } = useAuth();
  const [activeId, setActiveId] = useState<ModuleId>("overview");
  const [visited, setVisited] = useState<ModuleId[]>(["overview"]);
  const [backendStatus, setBackendStatus] = useState<"checking" | "online" | "offline">("checking");
  const [currentDate, setCurrentDate] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const [verifyNotice, setVerifyNotice] = useState("");
  const menuRef = useRef<HTMLDivElement>(null);

  const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
  const { ref: sidebarRef, style: sidebarStyle, defs: sidebarDefs } = useLiquidLens<HTMLElement>(22, 14);
  const { ref: topbarRef, style: topbarStyle, defs: topbarDefs } = useLiquidLens<HTMLElement>(18, 10);

  useEffect(() => {
    if (!authLoading && !user) {
      router.replace("/login");
    }
  }, [authLoading, user, router]);

  useEffect(() => {
    if (!menuOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    const onPointerDown = (event: PointerEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("pointerdown", onPointerDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("pointerdown", onPointerDown);
    };
  }, [menuOpen]);

  // Read the current date only in the browser. Next.js prerenders Client
  // Components on the server, so Date must not be read during render.
  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      setCurrentDate(
        new Intl.DateTimeFormat("en-IN", { weekday: "long", day: "numeric", month: "long" }).format(new Date())
      );
    });
    return () => window.cancelAnimationFrame(frame);
  }, []);

  useEffect(() => {
    let mounted = true;

    async function verify() {
      try {
        await checkHealth();
        if (mounted) setBackendStatus("online");
      } catch {
        if (mounted) setBackendStatus("offline");
      }
    }

    verify();
    const interval = setInterval(verify, 8000);
    return () => {
      mounted = false;
      clearInterval(interval);
    };
  }, []);

  useEffect(() => {
    if (process.env.NODE_ENV !== "production" || !("serviceWorker" in navigator)) return;

    const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
    void navigator.serviceWorker
      .register(`${basePath}/service-worker.js`, {
        scope: `${basePath}/`,
        updateViaCache: "none",
      })
      .catch((error: unknown) => {
        console.error("JARVIS offline support could not be enabled.", error);
      });
  }, []);

  function handleRetryConnection() {
    setBackendStatus("checking");
    checkHealth()
      .then(() => setBackendStatus("online"))
      .catch(() => setBackendStatus("offline"));
  }

  function open(id: ModuleId) {
    setActiveId(id);
    setVisited((previous) => (previous.includes(id) ? previous : [...previous, id]));
    window.scrollTo({ top: 0 });
  }

  if (authLoading || !user) {
    return (
      <main className="app auth-page">
        <div className="backdrop" aria-hidden="true">
          <div className="blob blob-a" />
          <div className="blob blob-b" />
          <div className="blob blob-c" />
        </div>
        <section className="auth-card surface" aria-label="Loading JARVIS">
          <div className="auth-status" role="status">Opening your private workspace…</div>
        </section>
      </main>
    );
  }

  const userInitial = (user.display_name || user.email || "U").trim().charAt(0).toUpperCase();
  const activeIndex = Math.max(0, MODULES.findIndex((module) => module.id === activeId));
  const statusText = backendStatus === "online" ? "Service online" : backendStatus === "checking" ? "Connecting" : "Offline";

  return (
    <main className="app">
      <div className="backdrop" aria-hidden="true">
        <div className="blob blob-a" />
        <div className="blob blob-b" />
        <div className="blob blob-c" />
      </div>

      {/* Glass: navigation (sidebar on desktop, floating dock on phones) */}
      <aside ref={sidebarRef} className="sidebar glass" style={sidebarStyle} onPointerMove={trackPointer}>
        {sidebarDefs}
        <button type="button" className="brand" onClick={() => open("overview")} aria-label="JARVIS overview">
          <span className="brand-mark"><Image src={`${basePath}/app-logo.png`} alt="" width={42} height={42} /></span>
          <span className="brand-name">JARVIS</span>
        </button>
        <nav className="nav" aria-label="Main navigation" style={{ "--i": activeIndex, "--n": MODULES.length } as CSSProperties}>
          <span className="nav-lens" aria-hidden="true" />
          {MODULES.map((module) => (
            <button
              type="button"
              key={module.id}
              className={`nav-item ${activeId === module.id ? "active" : ""}`}
              onClick={() => open(module.id)}
              aria-current={activeId === module.id ? "page" : undefined}
              aria-label={module.label}
              title={module.label}
            >
              <Icon name={module.icon} size={19} />
              <span className="nav-label">{module.label}</span>
            </button>
          ))}
        </nav>
      </aside>

      <div className="main">
        {/* Glass: top bar that page content scrolls underneath */}
        <header ref={topbarRef} className="topbar glass" style={topbarStyle} onPointerMove={trackPointer}>
          {topbarDefs}
          <div className="topbar-left">
            <span className="topbar-title">{MODULES[activeIndex].label}</span>
            <span className="topbar-date">{currentDate || "Your workspace"}</span>
          </div>
          <div className="topbar-right">
            <InstallAppButton />
            <button
              type="button"
              className="pill"
              onClick={handleRetryConnection}
              title="Click to refresh connection status"
              aria-label={`Server status: ${statusText}. Click to refresh.`}
            >
              <span className={`dot ${backendStatus}`} />{statusText}
            </button>
            <div className="account-wrap" ref={menuRef}>
              <button
                type="button"
                className="avatar"
                onClick={() => setMenuOpen((prev) => !prev)}
                aria-haspopup="menu"
                aria-expanded={menuOpen}
                aria-label={`Account menu for ${user.display_name}`}
              >
                {userInitial}
              </button>
              {menuOpen && (
                <div className="account-menu" role="menu" aria-label="Account options">
                  <div className="account-meta">
                    <strong>{user.display_name}</strong>
                    <span>{user.email}</span>
                    <small className={user.email_verified ? "verified" : "unverified"}>
                      {user.email_verified ? "Email verified" : "Email not verified"}
                    </small>
                  </div>
                  {!user.email_verified && (
                    <button
                      type="button"
                      className="account-item"
                      role="menuitem"
                      onClick={() => {
                        void resendVerification()
                          .then(() => setVerifyNotice("Verification email prepared."))
                          .catch(() => setVerifyNotice("Could not prepare verification email."));
                      }}
                    >
                      Resend verification email
                    </button>
                  )}
                  {verifyNotice && <p className="account-note" role="status">{verifyNotice}</p>}
                  <button
                    type="button"
                    className="account-item danger"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      void logout().then(() => router.replace("/login"));
                    }}
                  >
                    Sign out
                  </button>
                </div>
              )}
            </div>
          </div>
        </header>

        <section className="content">
          {MODULES.filter((module) => visited.includes(module.id)).map((module) => (
            <ModulePage key={module.id} module={module} active={module.id === activeId} userInitial={userInitial} onOpen={open} />
          ))}
        </section>
      </div>
    </main>
  );
}
