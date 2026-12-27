"use client";

import { useState, useSyncExternalStore } from "react";
import Image from "next/image";
import Link from "next/link";
import { STATIC_HOST_MESSAGE } from "../lib/auth";
import { isStaticBackendMissing, setConfiguredApiUrl } from "../lib/jarvis-chat";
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
  const staticMissing = useSyncExternalStore(
    emptySubscribe,
    () => isStaticBackendMissing(),
    () => false,
  );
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

        {staticMissing && (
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
              }}
            >
              {STATIC_HOST_MESSAGE}
            </div>
            {serverError && <div className="auth-error" role="alert">{serverError}</div>}
            <div className="auth-field">
              <label htmlFor="jarvis-server-url">Backend Server URL</label>
              <div className="auth-password-wrap">
                <input
                  id="jarvis-server-url"
                  name="server_url"
                  type="url"
                  placeholder="https://your-tunnel.trycloudflare.com"
                  value={serverUrl}
                  onChange={(e) => setServerUrl(e.target.value)}
                  style={{ paddingRight: 96 }}
                  required
                />
                <button type="submit" className="auth-toggle">Connect</button>
              </div>
            </div>
          </form>
        )}

        {children}

        {footer && <div className="auth-footer">{footer}</div>}

        <p className="auth-security-note">
          <Icon name="shield" size={14} />
          Your workspace data is isolated strictly to your account.
        </p>
      </section>
    </main>
  );
}
