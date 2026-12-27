"use client";

import { useState } from "react";
import Link from "next/link";
import { AuthShell } from "../components/AuthShell";
import { forgotPasswordRequest, forgotSchema } from "../lib/auth";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setMessage("");
    const parsed = forgotSchema.safeParse({ email });
    if (!parsed.success) {
      setError(parsed.error.issues[0]?.message ?? "Enter a valid email address.");
      return;
    }

    setSubmitting(true);
    try {
      const msg = await forgotPasswordRequest(parsed.data.email);
      setMessage(msg);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not send reset link.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthShell
      title="Reset password."
      subtitle="Enter your account email and we will prepare a single-use reset link."
      footer={<Link href="/login" className="auth-link strong">Back to sign in</Link>}
    >
      <form className="auth-form" onSubmit={(e) => void handleSubmit(e)} noValidate>
        {error && <div className="auth-error" role="alert">{error}</div>}
        {message && <div className="auth-success" role="status">{message}</div>}

        <div className="auth-field">
          <label htmlFor="forgot-email">Email</label>
          <input
            id="forgot-email"
            name="email"
            type="email"
            autoComplete="email"
            inputMode="email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
            disabled={submitting}
          />
        </div>

        <button type="submit" className="primary auth-submit" disabled={submitting}>
          {submitting ? "Sending…" : "Send reset link"}
        </button>
      </form>
    </AuthShell>
  );
}
