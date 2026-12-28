"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AuthShell } from "../components/AuthShell";
import { forgotPasswordRequest, forgotSchema, useAuth } from "../lib/auth";

export default function ForgotPasswordPage() {
  const router = useRouter();
  const { loading, standalone } = useAuth();
  const [userId, setUserId] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!loading && standalone) {
      router.replace("/login");
    }
  }, [loading, standalone, router]);

  if (standalone) {
    return (
      <AuthShell
        title="Reset password."
        subtitle="Passwords are not used in standalone browser mode."
        footer={<Link href="/login" className="auth-link strong">Back to sign in</Link>}
      >
        <div className="auth-status" role="status">Redirecting to User ID sign in…</div>
      </AuthShell>
    );
  }

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setMessage("");
    const parsed = forgotSchema.safeParse({ user_id: userId });
    if (!parsed.success) {
      setError(parsed.error.issues[0]?.message ?? "Enter your User ID.");
      return;
    }

    setSubmitting(true);
    try {
      const msg = await forgotPasswordRequest(parsed.data.user_id);
      setMessage(msg);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not prepare reset link.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthShell
      title="Reset password."
      subtitle="Enter your User ID to prepare a single-use password reset link."
      footer={<Link href="/login" className="auth-link strong">Back to sign in</Link>}
    >
      <form className="auth-form" onSubmit={(e) => void handleSubmit(e)} noValidate>
        {error && <div className="auth-error" role="alert">{error}</div>}
        {message && <div className="auth-success" role="status">{message}</div>}

        <div className="auth-field">
          <label htmlFor="forgot-id">User ID</label>
          <input
            id="forgot-id"
            name="user_id"
            type="text"
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            placeholder="Enter your ID"
            value={userId}
            onChange={(e) => setUserId(e.target.value)}
            required
            disabled={submitting}
          />
        </div>

        <button type="submit" className="primary auth-submit" disabled={submitting}>
          {submitting ? "Preparing…" : "Prepare reset link"}
        </button>
      </form>
    </AuthShell>
  );
}
