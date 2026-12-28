"use client";

import { useState, useSyncExternalStore } from "react";
import Image from "next/image";
import Link from "next/link";
import { STATIC_HOST_MESSAGE, useAuth } from "../lib/auth";
import {
  clearConfiguredApiUrl,
  getSavedApiUrl,
  isStaticBackendMissing,
  isStaticPagesHost,
  setConfiguredApiUrl,
} from "../lib/jarvis-chat";
import { Icon } from "./Icon";

const emptySubscribe = () => () => {};

export function AuthShell({
  title,
  subtitle,
  children,
  footer,
}: {
  title: string;
  subtitle: string;
  children: React.ReactNode;
  footer?: React.ReactNode;
}) {
  const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
  const { serverUnreachable } = useAuth();
  const isStatic = useSyncExternalStore(
    emptySubscribe,
    () => isStaticPagesHost(),
    () => false,
  );
  const staticMissing = useSyncExternalStore(
    emptySubscribe,
    () => isStaticBackendMissing(),
    () => false,
  );
  const savedUrl = useSyncExternalStore(
    emptySubscribe,
    () => getSavedApiUrl(),
    () => "",
  );
  const showServerForm = staticMissing || (isStatic && serverUnreachable);
  const [serverUrl, setServerUrl] = useState("");
  const [serverError, setServerError] = useState("");

  function handleConnect(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setServerError("");
    try {
      setConfiguredApiUrl(serverUrl);
      window.location.reload();
    } catch (caught) {
      setServerError(caught instanceof Error ? caught.message : "Enter a valid HTTPS server URL.");
    }
  }

  function handleClearSavedUrl() {
    clearConfiguredApiUrl();
    window.location.reload();
  }

  return (
    <main className="app auth-page">
      <div className="backdrop" aria-hidden="true">
        <div className="blob blob-a" />
        <div className="blob blob-b" />
        <div className="blob blob-c" />
      </div>

      <section className="auth-card surface" aria-labelledby="auth-heading">
        <Link href="/login" className="brand auth-brand" aria-label="JARVIS sign in">
          <span className="brand-mark">
            <Image src={`${basePath}/app-logo.png`} alt="" width={42} height={42} />
          </span>
          <span className="brand-name">JARVIS</span>
        </Link>

        <div className="auth-header">
          <h1 id="auth-heading">{title}</h1>
          <p>{subtitle}</p>
        </div>

        {showServerForm &&
          (serverUnreachable && isStatic ? (
            <form className="auth-form" onSubmit={handleConnect} noValidate style={{ marginBottom: 16 }}>
              <div
                className="auth-status"
                role="status"
                style={{
                  textAlign: "left",
                  padding: "10px 14px",
                  borderRadius: 14,
                  border: "1px solid var(--line)",
                  background: "color-mix(in srgb, var(--solid) 75%, transparent)",
                  fontSize: 13,
                  lineHeight: 1.45,
                  overflowWrap: "anywhere",
                }}
              >
                {savedUrl
                  ? `Saved backend URL (${savedUrl}) could not be reached. Switch to standalone User-ID mode or connect a working HTTPS backend below.`
                  : STATIC_HOST_MESSAGE}
              </div>
              {serverError && <div className="auth-error" role="alert">{serverError}</div>}
              <div className="auth-field">
                <label htmlFor="jarvis-server-url">Backend Server URL</label>
                <div className="auth-password-wrap">
                  <input
                    id="jarvis-server-url"
                    name="server_url"
                    type="url"
                    placeholder="https://jarvis-backend.onrender.com"
                    value={serverUrl}
                    onChange={(e) => setServerUrl(e.target.value)}
                    style={{ paddingRight: 96 }}
                    required
                  />
                  <button type="submit" className="auth-toggle">Connect</button>
                </div>
                {savedUrl && (
                  <button
                    type="button"
                    className="auth-link strong"
                    onClick={handleClearSavedUrl}
                    style={{ alignSelf: "flex-start", background: "none", border: 0, padding: 0, cursor: "pointer", fontSize: 12.5 }}
                  >
                    Use standalone mode (User ID only)
                  </button>
                )}
              </div>
            </form>
          ) : null)}

        {children}

        {staticMissing && (
          <details style={{ marginTop: 14, fontSize: 12.5, color: "var(--muted)" }}>
            <summary style={{ cursor: "pointer", textAlign: "center" }}>
              Connect hosted backend (optional)
            </summary>
            <form className="auth-form" onSubmit={handleConnect} noValidate style={{ marginTop: 10 }}>
              {serverError && <div className="auth-error" role="alert">{serverError}</div>}
              <div className="auth-field">
                <label htmlFor="jarvis-server-url-opt">Backend Server URL</label>
                <div className="auth-password-wrap">
                  <input
                    id="jarvis-server-url-opt"
                    name="server_url"
                    type="url"
                    placeholder="https://jarvis-backend.onrender.com"
                    value={serverUrl}
                    onChange={(e) => setServerUrl(e.target.value)}
                    style={{ paddingRight: 96 }}
                    required
                  />
                  <button type="submit" className="auth-toggle">Connect</button>
                </div>
              </div>
            </form>
          </details>
        )}

        {footer && <div className="auth-footer">{footer}</div>}

        <p className="auth-security-note">
          <Icon name="shield" size={14} />
          Your workspace data is isolated strictly to your account.
        </p>
      </section>
    </main>
  );
}
