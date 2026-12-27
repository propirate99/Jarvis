"use client";

import Image from "next/image";
import Link from "next/link";
import { Icon } from "./Icon";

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
