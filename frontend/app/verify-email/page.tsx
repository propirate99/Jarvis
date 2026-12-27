"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { AuthShell } from "../components/AuthShell";
import { verifyEmailRequest } from "../lib/auth";

function VerifyEmailInner() {
  const params = useSearchParams();
  const token = params.get("token") ?? "";
  const [status, setStatus] = useState<"pending" | "ok" | "error">(token ? "pending" : "error");
  const [detail, setDetail] = useState(token ? "" : "Verification token is missing.");

  useEffect(() => {
    if (!token) return;
    let active = true;
    verifyEmailRequest(token)
      .then(() => {
        if (active) setStatus("ok");
      })
      .catch((caught) => {
        if (!active) return;
        setStatus("error");
        setDetail(caught instanceof Error ? caught.message : "Verification failed.");
      });
    return () => {
      active = false;
    };
  }, [token]);

  return (
    <AuthShell
      title={status === "ok" ? "Email verified." : status === "error" ? "Link invalid." : "Verifying email…"}
      subtitle={status === "ok" ? "Your account is verified and ready." : "Confirming your verification link."}
      footer={<Link href="/" className="auth-link strong">Continue to JARVIS</Link>}
    >
      {status === "pending" && <div className="auth-status" role="status">Verifying…</div>}
      {status === "ok" && <div className="auth-success" role="status">Thank you — your email address is verified.</div>}
      {status === "error" && <div className="auth-error" role="alert">{detail}</div>}
    </AuthShell>
  );
}

export default function VerifyEmailPage() {
  return (
    <Suspense fallback={<AuthShell title="Verifying email…" subtitle="Please wait."><div className="auth-status">Loading…</div></AuthShell>}>
      <VerifyEmailInner />
    </Suspense>
  );
}
